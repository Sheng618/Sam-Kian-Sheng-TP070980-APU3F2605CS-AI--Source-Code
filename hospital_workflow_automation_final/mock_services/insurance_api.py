"""Local stateless eligibility simulation. Run with python -m mock_services.insurance_api."""

import argparse
import time

from flask import Flask, jsonify, request

from core.insurance_workflow import POLICIES, validate_request


def create_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096

    @app.get("/health")
    def health():
        return jsonify(service="mock_insurance", synthetic=True)

    @app.post("/eligibility")
    def eligibility():
        payload = request.get_json(silent=True)
        try:
            validate_request(payload)
        except ValueError, TypeError, AttributeError:
            return jsonify(error="Invalid synthetic eligibility request", synthetic=True), 400
        if payload["scenario"] == "timeout":
            time.sleep(1.5)
        if payload["scenario"] == "server_error":
            return jsonify(error="Simulated service failure", synthetic=True), 503
        if payload["scenario"] == "malformed_response":
            return "not-json", 200, {"Content-Type": "application/json"}
        status, reason = POLICIES.get(payload["policy_id"], ("unknown", "policy_not_found"))
        return jsonify(
            **{key: payload[key] for key in ("request_id", "policy_id", "synthetic")},
            status=status,
            reason_code=reason,
        )

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5002)
    args = parser.parse_args()
    create_app().run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
