"""Bounded read-only lookup transport; invoked by the worker outside SQL transactions."""

import json
import os
from urllib.parse import urlsplit

import requests

from core.insurance_workflow import validate_request as insurance_request
from core.insurance_workflow import validate_response as insurance_response
from core.pharmacy_workflow import validate_request as pharmacy_request
from core.pharmacy_workflow import validate_response as pharmacy_response


class MockLookupClient:
    def __init__(self, url=None, timeout=(0.5, 1.0)):
        self.url = url or os.environ.get(self.environment_key, self.default_url)
        parsed = urlsplit(self.url)
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or parsed.username
            or parsed.password
            or parsed.path != self.endpoint
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(f"{self.service} URL must be http://127.0.0.1:<port>{self.endpoint}")
        self.timeout = timeout

    def check(self, payload):
        self.validate_request(payload)
        attempts = []
        with requests.Session() as session:
            session.trust_env = False  # No proxy or netrc credentials for the local synthetic service.
            for _ in range(2):
                attempt = self._attempt(session, payload)
                attempts.append(attempt)
                if attempt["outcome"] not in {"timeout", "server_error"}:
                    break
        return attempts

    def _attempt(self, session, payload):
        code = None
        outcome, failure, data = "invalid", "invalid_response", None
        try:
            with session.post(
                self.url, json=payload, timeout=self.timeout, allow_redirects=False, stream=True
            ) as response:
                code = response.status_code
                if code >= 500:
                    outcome, failure = "server_error", "server_error"
                elif code == 400:
                    failure = "invalid_request"
                elif code != 200:
                    failure = "unexpected_http_status"
                else:
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=4096):
                        body.extend(chunk)
                        if len(body) > 16384:
                            raise ValueError("Response exceeds the local contract size")
                    candidate = json.loads(body)
                    self.validate_response(payload, candidate)
                    data, outcome, failure = candidate, "success", None
        except requests.Timeout:
            outcome, failure = "timeout", "timeout"
        except requests.RequestException:
            outcome, failure = "server_error", "connection_error"
        except ValueError, TypeError, UnicodeError:
            outcome, failure = "invalid", "invalid_response"
        return {"outcome": outcome, "status_code": code, "response": data, "failure_code": failure}


class PharmacyClient(MockLookupClient):
    service = "Pharmacy"
    environment_key = "HWA_PHARMACY_URL"
    default_url = "http://127.0.0.1:5001/availability"
    endpoint = "/availability"
    validate_request = staticmethod(pharmacy_request)
    validate_response = staticmethod(pharmacy_response)


class InsuranceClient(MockLookupClient):
    service = "Insurance"
    environment_key = "HWA_INSURANCE_URL"
    default_url = "http://127.0.0.1:5002/eligibility"
    endpoint = "/eligibility"
    validate_request = staticmethod(insurance_request)
    validate_response = staticmethod(insurance_response)
