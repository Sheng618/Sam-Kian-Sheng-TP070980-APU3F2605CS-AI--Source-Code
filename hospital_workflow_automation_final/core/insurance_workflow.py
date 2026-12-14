"""Eligibility contracts for fictional policies, separate from clinical and billing decisions."""

import re
from uuid import UUID

POLICIES = {
    "SYN-POL-000": ("eligible", "active_demo_policy"),
    "SYN-POL-001": ("ineligible", "inactive_demo_policy"),
    "SYN-POL-002": ("unknown", "eligibility_unconfirmed"),
}
SCENARIOS = ("normal", "timeout", "server_error", "malformed_response")
REQUEST_KEYS = {"request_id", "policy_id", "scenario", "synthetic"}
REASON_STATUS = {
    "active_demo_policy": "eligible",
    "inactive_demo_policy": "ineligible",
    "eligibility_unconfirmed": "unknown",
    "policy_not_found": "unknown",
}
REASON_MESSAGES = {
    "active_demo_policy": "The fictional policy fixture is marked eligible at this check.",
    "inactive_demo_policy": "The fictional policy fixture is marked ineligible at this check.",
    "eligibility_unconfirmed": "The fictional policy fixture has unconfirmed eligibility; staff review is needed.",
    "policy_not_found": "The policy is absent from the mock fixtures; eligibility is unknown.",
}
FAILURE_MESSAGES = {
    "timeout": "Local insurance service timed out; eligibility could not be checked.",
    "connection_error": "Local insurance service could not be reached; eligibility could not be checked.",
    "server_error": "Local insurance service returned a server error; eligibility could not be checked.",
    "invalid_response": "Local insurance response was invalid; eligibility could not be checked.",
    "invalid_request": "Local insurance service rejected the request; eligibility could not be checked.",
    "unexpected_http_status": "Local insurance service returned an unexpected HTTP status; eligibility could not be checked.",
}


def validate_request(payload):
    if not isinstance(payload, dict) or set(payload) != REQUEST_KEYS or payload["synthetic"] is not True:
        raise ValueError("Invalid synthetic insurance request")
    if not isinstance(payload["request_id"], str):
        raise ValueError("Request ID must be a UUID")  # noqa: TRY004 -- form validation contract.
    UUID(payload["request_id"])
    policy = payload["policy_id"]
    if not isinstance(policy, str) or not re.fullmatch(r"SYN-POL-[A-Z0-9][A-Z0-9-]{0,29}", policy):
        raise ValueError("Use a fictional SYN-POL- policy ID with 1–30 uppercase letters, digits or hyphens")
    if not isinstance(payload["scenario"], str) or payload["scenario"] not in SCENARIOS:
        raise ValueError("Select a supported simulation scenario")


def validate_response(payload, response):
    keys = {"request_id", "policy_id", "synthetic", "status", "reason_code"}
    if not isinstance(response, dict) or set(response) != keys:
        raise ValueError("Malformed insurance response")
    if response["synthetic"] is not True or any(
        response[key] != payload[key] for key in ("request_id", "policy_id")
    ):
        raise ValueError("Insurance response does not match its request")
    reason = response["reason_code"]
    if (
        not isinstance(reason, str)
        or reason not in REASON_STATUS
        or response["status"] != REASON_STATUS[reason]
    ):
        raise ValueError("Insurance status and reason must describe a supported eligibility outcome")


def validate_attempts(payload, attempts):
    """Revalidate evidence at agent and effect boundaries, including bounded retry metadata."""
    if not isinstance(attempts, list) or not 1 <= len(attempts) <= 2:
        raise ValueError("Expected one or two bounded HTTP attempts")
    for index, attempt in enumerate(attempts):
        if not isinstance(attempt, dict) or set(attempt) != {
            "outcome",
            "status_code",
            "response",
            "failure_code",
        }:
            raise ValueError("Invalid attempt fields")
        outcome, code, response, failure = (
            attempt[key] for key in ("outcome", "status_code", "response", "failure_code")
        )
        if code is not None and (type(code) is not int or not 100 <= code <= 599):
            raise ValueError("Invalid HTTP status")
        if outcome == "success":
            if code != 200 or failure is not None:
                raise ValueError("Invalid successful response metadata")
            validate_response(payload, response)
        else:
            valid = (
                (outcome == "timeout" and failure == "timeout" and (code is None or code == 200))
                or (
                    outcome == "server_error"
                    and failure == "connection_error"
                    and (code is None or code == 200)
                )
                or (
                    outcome == "server_error"
                    and failure == "server_error"
                    and code is not None
                    and code >= 500
                )
                or (outcome == "invalid" and failure == "invalid_request" and code == 400)
                or (outcome == "invalid" and failure == "invalid_response" and code == 200)
                or (
                    outcome == "invalid"
                    and failure == "unexpected_http_status"
                    and code is not None
                    and code not in (200, 400)
                    and code < 500
                )
            )
            if not valid or response is not None:
                raise ValueError("Invalid failure metadata")
        if index < len(attempts) - 1 and outcome not in ("timeout", "server_error"):
            raise ValueError("Only transient failures may be retried")
