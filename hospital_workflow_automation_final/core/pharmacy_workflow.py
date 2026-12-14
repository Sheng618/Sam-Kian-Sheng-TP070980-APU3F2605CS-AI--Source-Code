"""Contracts for synthetic inventory checks, never treatment or dispensing."""

import re
from uuid import UUID

INVENTORY = {"MED-DEMO-A": 24, "MED-DEMO-B": 0, "MED-DEMO-C": 5}
SCENARIOS = ("normal", "timeout", "server_error", "malformed_response")
REQUEST_KEYS = {"request_id", "medication_code", "quantity", "scenario", "synthetic"}


def validate_request(payload):
    if not isinstance(payload, dict) or set(payload) != REQUEST_KEYS or payload["synthetic"] is not True:
        raise ValueError("Invalid synthetic pharmacy request")
    if not isinstance(payload["request_id"], str):
        raise ValueError("Request ID must be a UUID")  # noqa: TRY004 -- form validation contract.
    UUID(payload["request_id"])
    code = payload["medication_code"]
    if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,39}", code):
        raise ValueError("Use an item code of 1–40 uppercase letters, digits or hyphens")
    if type(payload["quantity"]) is not int or not 1 <= payload["quantity"] <= 1000:
        raise ValueError("Quantity must be a whole number from 1 to 1000")
    if payload["scenario"] not in SCENARIOS:
        raise ValueError("Select a supported simulation scenario")


def validate_response(payload, response):
    keys = {"request_id", "medication_code", "quantity", "synthetic", "status", "available_quantity"}
    if not isinstance(response, dict) or set(response) != keys:
        raise ValueError("Malformed pharmacy response")
    if (
        response["synthetic"] is not True
        or any(response[key] != payload[key] for key in ("request_id", "medication_code", "quantity"))
        or type(response["quantity"]) is not int
    ):
        raise ValueError("Pharmacy response does not match its request")
    stock = response["available_quantity"]
    if response["status"] == "unknown":
        if stock is not None:
            raise ValueError("Unknown items cannot have an inventory count")
    elif response["status"] in ("available", "unavailable"):
        if type(stock) is not int or not 0 <= stock <= 1_000_000:
            raise ValueError("Invalid inventory count")
        expected = "available" if stock >= payload["quantity"] else "unavailable"
        if response["status"] != expected:
            raise ValueError("Inventory status contradicts the requested quantity")
    else:
        raise ValueError("Unknown pharmacy response status")


def validate_attempts(payload, attempts):
    """Check persisted effects as well as responses at the HTTP boundary."""
    if not isinstance(attempts, list) or not 1 <= len(attempts) <= 2:
        raise ValueError("Expected one or two bounded HTTP attempts")
    for index, attempt in enumerate(attempts):
        if set(attempt) != {"outcome", "status_code", "response", "failure_code"}:
            raise ValueError("Invalid attempt fields")
        outcome, code, response, failure = (
            attempt[k] for k in ("outcome", "status_code", "response", "failure_code")
        )
        if code is not None and (type(code) is not int or not 100 <= code <= 599):
            raise ValueError("Invalid HTTP status")
        if outcome == "success":
            if code != 200 or failure is not None:
                raise ValueError("Invalid successful response metadata")
            validate_response(payload, response)
        else:
            allowed = {
                "timeout": {"timeout"},
                "server_error": {"connection_error", "server_error"},
                "invalid": {"invalid_response", "invalid_request", "unexpected_http_status"},
            }
            if outcome not in allowed or failure not in allowed[outcome] or response is not None:
                raise ValueError("Invalid failure metadata")
        if index < len(attempts) - 1 and outcome not in ("timeout", "server_error"):
            raise ValueError("Only transient failures may be retried")


FAILURE_MESSAGES = {
    "timeout": "Local pharmacy service timed out; availability is unknown.",
    "connection_error": "Local pharmacy service could not be reached; availability is unknown.",
    "server_error": "Local pharmacy service returned a server error; availability is unknown.",
    "invalid_response": "Local pharmacy response was invalid; availability is unknown.",
    "invalid_request": "Local pharmacy service rejected the request; availability is unknown.",
    "unexpected_http_status": "Local pharmacy service returned an unexpected HTTP status; availability is unknown.",
}
