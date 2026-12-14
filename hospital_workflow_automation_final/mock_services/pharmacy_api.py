"""Local, stateless, read-only pharmacy simulation. Run with python -m mock_services.pharmacy_api."""

import argparse
import time

from flask import Flask, jsonify, request

from core.pharmacy_workflow import INVENTORY, validate_request


def create_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096

    @app.get("/health")
    def health():
        return jsonify(service="mock_pharmacy", synthetic=True)

    @app.post("/availability")
    def availability():
        payload = request.get_json(silent=True)
        try:
            validate_request(payload)
        except ValueError, TypeError, AttributeError:
            return jsonify(error="Invalid synthetic inventory request", synthetic=True), 400
        scenario = payload["scenario"]
        if scenario == "timeout":
            time.sleep(1.5)  # Deliberately longer than the client's one-second read timeout.
        if scenario == "server_error":
            return jsonify(error="Simulated service failure", synthetic=True), 503
        if scenario == "malformed_response":
            return "not-json", 200, {"Content-Type": "application/json"}
        stock = INVENTORY.get(payload["medication_code"])
        status = (
            "unknown" if stock is None else "available" if stock >= payload["quantity"] else "unavailable"
        )
        return jsonify(
            **{key: payload[key] for key in ("request_id", "medication_code", "quantity", "synthetic")},
            status=status,
            available_quantity=stock,
        )

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5001)
    args = parser.parse_args()
    create_app().run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
