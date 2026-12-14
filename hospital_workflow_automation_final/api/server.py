"""Local authenticated React frontend server. Run with python -m api.server."""

import argparse
import inspect
import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Flask, g, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from api.activity import activity_detail, list_activity, recovery_events
from api.traces import build_trace
from core.access import MIN_PASSWORD_LENGTH, PERMISSIONS, Access, require_workspace, workspace_ids
from core.forecast_measurement import Measurement
from core.insurance_case_reads import case_list, policy_reference
from core.insurance_workflow import POLICIES
from core.insurance_workflow import SCENARIOS as INSURANCE_SCENARIOS
from core.lab_workflow import LAB_PANELS, LAB_REJECTION_REASONS
from core.pharmacy_workflow import INVENTORY
from core.pharmacy_workflow import SCENARIOS as PHARMACY_SCENARIOS
from core.scheduling import RESOURCES
from core.services import Services
from core.simulation_runtime import SimulationServices
from core.urgency_reference import CONSCIOUSNESS, FEATURES, LABELS, NUMERIC_BOUNDS
from storage.repository import ROOT, Repository
from storage.worker_runtime import read_worker_status

COOKIE_NAME = "hwa_session"
COMMANDS = (
    "register_patient",
    "register_first_visit",
    "start_visit",
    "set_encounter_age",
    "submit_observations",
    "acknowledge_alert",
    "decide_alert",
    "transfer_alert",
    "request_lab_panel",
    "transition_lab_request",
    "request_appointment",
    "request_review_appointment",
    "decide_appointment",
    "propose_schedule_priority",
    "decide_schedule_priority",
    "prepare_handover",
    "create_handover",
    "decide_handover",
    "submit_pharmacy_request",
    "create_pharmacy_collection",
    "decide_pharmacy_collection",
    "submit_insurance_request",
    "create_insurance_claim",
    "decide_insurance_claim",
    "create_insurance_case",
    "update_insurance_case",
    "retry_event",
)
ALLOWED_ORIGINS = frozenset(
    {
        "http://localhost:5000",
        "http://127.0.0.1:5000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }
)
AGENTS = [
    {
        "id": "coordinator",
        "title": "Coordinator",
        "department": "coordinator",
        "inputs": [
            "patient.registered",
            "visit.started",
            "risk.assessed",
            "forecast.assessed",
            "lab.evaluated",
        ],
        "responsibility": "Activate registrations and route advisory, forecast and laboratory work.",
        "outputs": "Saved registration state, staff reviews, lab updates or forecast.requested.",
    },
    {
        "id": "vitals_monitoring",
        "title": "Vitals Monitoring Agent",
        "department": "observations",
        "inputs": ["observations.submitted"],
        "responsibility": "Validate synthetic readings and their freshness.",
        "outputs": "vitals.assessed with validation evidence.",
    },
    {
        "id": "patient_risk",
        "title": "Patient Risk Agent",
        "department": "ml",
        "inputs": ["vitals.assessed", "forecast.requested"],
        "responsibility": "Save current urgency and independently process queued future forecasts with model and reference evidence.",
        "outputs": "risk.assessed for current urgency; forecast.assessed only when a queued forecast is ready.",
    },
    {
        "id": "lab_results",
        "title": "Lab Results Agent",
        "department": "laboratory",
        "inputs": ["lab.specimen_rejected", "lab.released"],
        "responsibility": "Report specimen rejection and classify verified results using synthetic thresholds.",
        "outputs": "lab.evaluated with evidence for the Coordinator.",
    },
    {
        "id": "scheduler",
        "title": "Scheduler Agent",
        "department": "scheduling",
        "inputs": ["schedule.requested"],
        "responsibility": "Assess resource availability and propose an unreserved slot.",
        "outputs": "Proposed or unavailable appointment; staff confirmation rechecks conflicts.",
    },
    {
        "id": "pharmacy",
        "title": "Pharmacy Agent",
        "department": "pharmacy",
        "inputs": ["pharmacy.requested"],
        "responsibility": "Check a read-only local mock inventory with bounded retries.",
        "outputs": "Available, unavailable, unknown or failed check and attempt history.",
    },
    {
        "id": "insurance",
        "title": "Insurance Agent",
        "department": "insurance",
        "inputs": ["insurance.requested"],
        "responsibility": "Check fictional policy eligibility through a local mock service.",
        "outputs": "Eligible, ineligible, unknown or failed check; physiological urgency is unchanged.",
    },
]
RUNS = (
    ("pilot_v2_baseline_v1", "Current urgency · Pilot V2 (Random Forest)"),
    ("forecast_v1", "Future forecast · Legacy LR baseline"),
    ("forecast_spline_v6", "Future forecast · Spline V6"),
)
RUN_METADATA_FILES = (
    "manifest.json",
    "metrics.json",
    "selected_model.json",
    "run_status.json",
    "data_provenance.json",
    "config_snapshot.json",
    "environment.json",
    "reload_verification.json",
    "reload_check.json",
)


def _model_runs(root):
    """Only fixed aggregate metadata; never open dataset records, OOF rows or model pickle files."""
    runs = []
    for identifier, title in RUNS:
        folder = Path(root) / identifier
        metadata, unavailable = {}, []
        filenames = ("offline_evidence.json",) if identifier == "forecast_spline_v6" else RUN_METADATA_FILES
        for filename in filenames:
            path = folder / filename
            if path.is_file():
                try:
                    metadata[path.stem] = json.loads(path.read_text(encoding="utf-8"))
                except OSError, ValueError:
                    unavailable.append(filename)
        card = folder / "model_card.md"
        try:
            model_card = card.read_text(encoding="utf-8") if card.is_file() else ""
        except OSError:
            model_card = ""
            unavailable.append(card.name)
        manifest = metadata.get("manifest", {})
        artifacts = sorted(manifest.get("files", {}))
        runs.append(
            {
                "id": identifier,
                "title": title,
                "available": bool(metadata),
                "metadata": metadata,
                "model_card": model_card,
                "artifacts": artifacts,
                "unavailable_files": unavailable,
            }
        )
    return {"runs": runs}


def _command_arguments(operation, body):
    if not isinstance(body, dict) or "token" in body:
        raise ValueError("Send a JSON object containing only the command fields")
    signature = inspect.signature(getattr(Services, operation))
    try:
        signature.bind(None, None, **body)
    except TypeError as error:
        raise ValueError("Command fields do not match this operation") from error
    integers = {"revision", "expected_revision", "priority", "quantity", "amount_sen", "age_years"}
    nullable = {
        "urgency",
        "source_alert_id",
        "task_id",
        "draft_id",
        "collector_reference",
        "age_years",
        "acknowledged_observation_id",
    }
    for name, value in body.items():
        if name in nullable and value is None:
            continue
        if name in integers:
            valid = type(value) is int
        elif name in {"approve", "reviewed", "authorised", "confirmed", "claim_if_open"}:
            valid = type(value) is bool
        elif name in {"snapshot", "expected_context", "details"}:
            valid = isinstance(value, dict)
        elif name == "tasks":
            valid = isinstance(value, list) and all(isinstance(task, str) for task in value)
        else:
            valid = isinstance(value, str)
        if not valid:
            raise ValueError(f"Invalid value type for {name}")
    # Reject non-standard NaN/Infinity before any persisted mutation.
    json.dumps(body, allow_nan=False)
    return body


def create_app(repository=None, testing=False):
    repository = repository or Repository()
    app = Flask(__name__, static_folder=None)
    app.config.update(
        TESTING=testing,
        AUTH_COOKIE_NAME=COOKIE_NAME,
        MAX_CONTENT_LENGTH=256 * 1024,
        FRONTEND_DIST=ROOT / "frontend/dist",
        CASES_INDEX=ROOT / "frontend/public/cases/index.json",
        MODEL_RUNS_ROOT=ROOT / "outputs/model_training",
        ALLOWED_ORIGINS=ALLOWED_ORIGINS | ({"http://localhost"} if testing else set()),
    )
    app.extensions["hwa_repository"] = repository
    access = Access(repository)
    services = Services(repository)
    simulation = SimulationServices(repository)
    measurement = Measurement.for_database(repository.path)

    def token():
        return request.cookies.get(app.config["AUTH_COOKIE_NAME"], "")

    def actor():
        with repository.read() as c:
            return Access.identity(c, token(), "read")

    def local_account_request():
        host = urlsplit(request.host_url).hostname
        return request.remote_addr in {"127.0.0.1", "::1"} and host in {"localhost", "127.0.0.1", "::1"}

    def account_body(*extra_fields):
        fields = {"username", "password", "confirm_password", *extra_fields}
        body = request.get_json()
        if (
            not isinstance(body, dict)
            or body.keys() != fields
            or not all(isinstance(value, str) and value for value in body.values())
        ):
            raise ValueError("Fill in all account fields")
        if body["password"] != body["confirm_password"]:
            raise ValueError("Passwords do not match")
        return body

    @app.before_request
    def validate_mutation_origin():
        if request.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("Origin") not in app.config["ALLOWED_ORIGINS"]:
                return jsonify(error="Request origin is not allowed", code="origin_denied"), 403
            if not request.is_json:
                return jsonify(error="Send application/json", code="invalid_content_type"), 415
        return None

    @app.before_request
    def reject_retired_context():
        if not request.path.startswith("/api/") or request.path.startswith("/api/auth/"):
            return None
        context = request.headers.get("X-HWA-Context", "main")
        if context == "simulation":
            return jsonify(
                error="Use the main patient list to select a simulated visit", code="not_found"
            ), 404
        if context != "main":
            raise ValueError("Invalid workflow context")
        return None

    @app.after_request
    def response_headers(response):
        if measurement and (attempt := getattr(g, "fsv_command", None)):
            measurement.record("command_response", **attempt, http_status=response.status_code)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(PermissionError)
    def permission_error(error):
        try:
            actor()
        except PermissionError:
            response = jsonify(
                error="Sign in again; the session is missing, expired or inactive",
                code="authentication_required",
            )
            response.status_code = 401
            response.delete_cookie(app.config["AUTH_COOKIE_NAME"], path="/", httponly=True, samesite="Strict")
            return response
        return jsonify(error=str(error), code="permission_denied"), 403

    @app.errorhandler(ValueError)
    def validation_error(error):
        message = str(error)
        conflict = any(
            term in message.lower()
            for term in (
                "changed",
                "refresh",
                "different content",
                "reused",
                "already",
                "conflict",
                "booked",
                "no longer",
            )
        )
        if message == "Encounter not found":
            return jsonify(error=message, code="not_found"), 404
        return jsonify(
            error=message, code="stale_state" if conflict else "validation_error"
        ), 409 if conflict else 400

    @app.errorhandler(TypeError)
    @app.errorhandler(AttributeError)
    def input_type_error(_error):
        return jsonify(
            error="Invalid command value; review the submitted fields", code="validation_error"
        ), 400

    @app.errorhandler(sqlite3.IntegrityError)
    def integrity_error(_error):
        return jsonify(
            error="A record with these identifiers exists or a required linked record is missing",
            code="record_conflict",
        ), 409

    @app.errorhandler(sqlite3.OperationalError)
    def database_error(_error):
        return jsonify(
            error="Database is unavailable; initialize it and align HWA_DB for all services",
            code="database_unavailable",
        ), 503

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description, code="request_error"), error.code
        return error

    @app.errorhandler(Exception)
    def unexpected_error(error):
        app.logger.error("API request failed (%s)", type(error).__name__)
        return jsonify(
            error="The request could not be completed; review local server logs", code="server_error"
        ), 500

    @app.post("/api/auth/login")
    def login():
        body = request.get_json()
        if (
            not isinstance(body, dict)
            or set(body) != {"username", "password"}
            or not all(isinstance(value, str) for value in body.values())
        ):
            raise ValueError("Username and password strings are required")
        try:
            session_token = access.login(body["username"], body["password"])
        except PermissionError:
            return jsonify(error="Invalid credentials", code="invalid_credentials"), 401
        with repository.read() as c:
            identity = Access.identity(c, session_token, "read")
        response = jsonify(actor=identity)
        response.set_cookie(
            app.config["AUTH_COOKIE_NAME"],
            session_token,
            max_age=8 * 60 * 60,
            path="/",
            httponly=True,
            secure=request.is_secure,
            samesite="Strict",
        )
        return response

    @app.post("/api/auth/logout")
    def logout():
        actor()
        if request.get_json() != {}:
            raise ValueError("Send an empty JSON object to sign out")
        access.logout(token())
        response = jsonify(result=None)
        response.delete_cookie(app.config["AUTH_COOKIE_NAME"], path="/", httponly=True, samesite="Strict")
        return response

    @app.get("/api/auth/session")
    def session():
        identity = actor()
        return jsonify(actor=identity, workspaces=workspace_ids(identity["role"]))

    @app.route("/api/auth/setup", methods=["GET", "POST"])
    def account_setup():
        if not local_account_request():
            return jsonify(error="Account setup is only available locally", code="local_access_required"), 403
        if request.method in {"GET", "HEAD"}:
            with repository.read() as c:
                setup_required = not Access.users_exist(c)
            return jsonify(
                setup_required=setup_required,
                min_password_length=MIN_PASSWORD_LENGTH,
                roles=[
                    {
                        "id": role,
                        "label": "Administrator" if role == "admin" else role.replace("_", " ").title(),
                    }
                    for role in PERMISSIONS
                ],
            )
        body = account_body()
        try:
            access.bootstrap_admin(body["username"], body["password"])
        except PermissionError as error:
            return jsonify(error=str(error), code="bootstrap_disabled"), 409
        return jsonify(result=None), 201

    @app.post("/api/auth/create-user")
    def create_account():
        if not local_account_request():
            return jsonify(
                error="Account creation is only available locally", code="local_access_required"
            ), 403
        body = account_body("role", "admin_username", "admin_password")
        try:
            provisioning_token = access.login(
                body["admin_username"], body["admin_password"], lifetime=timedelta(minutes=5)
            )
        except PermissionError:
            return jsonify(error="Invalid administrator credentials", code="invalid_credentials"), 401
        try:
            services.create_user(provisioning_token, body["username"], body["password"], body["role"])
        except PermissionError:
            return jsonify(
                error="An administrator must authorise account creation", code="permission_denied"
            ), 403
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            return jsonify(error="This username is already in use", code="record_conflict"), 409
        finally:
            access.logout(provisioning_token)
        return jsonify(result=None), 201

    @app.get("/api/activity")
    def activity():
        return jsonify(list_activity(repository, token(), request.args))

    @app.get("/api/activity/recovery")
    def activity_recovery():
        return jsonify(recovery_events(repository, token(), request.args.get("page", "1")))

    @app.get("/api/activity/<source>/<path:identity>")
    def saved_activity(source, identity):
        detail = activity_detail(repository, token(), source, identity)
        if detail is None:
            return jsonify(error="This saved activity was not found", code="not_found"), 404
        return jsonify(detail)

    @app.get("/api/snapshot")
    def snapshot():
        identity, state = services.snapshot(token())
        workspaces = workspace_ids(identity["role"])
        worker_status = read_worker_status(repository) if "models" in workspaces else None
        return jsonify(
            actor=identity,
            simulation_enabled=True,
            workspaces=workspaces,
            worker_status=worker_status,
            workflow_summary=state.get("workflow_summary", []),
            state=state,
        )

    @app.get("/api/simulation/runs")
    def simulation_runs():
        return jsonify(simulation.runs(token(), request.args.get("selected")))

    @app.post("/api/simulation/runs")
    def simulation_start():
        body = request.get_json()
        if not isinstance(body, dict) or set(body) - {"destination", "pattern", "speed", "replay_run_id"}:
            raise ValueError("Unsupported simulation configuration")
        return jsonify(simulation.start(token(), **body))

    @app.get("/api/simulation/runs/<run_id>")
    def simulation_detail(run_id):
        try:
            after = int(request.args["after"]) if "after" in request.args else None
            limit = int(request.args.get("limit", 600))
        except TypeError, ValueError:
            raise ValueError("Cursor and sample limit must be integers") from None
        return jsonify(simulation.detail(token(), run_id, after, limit))

    @app.post("/api/simulation/runs/<run_id>/control")
    def simulation_control(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"action"}:
            raise ValueError("A simulation control action is required")
        return jsonify(simulation.control(token(), run_id, body["action"]))

    @app.post("/api/commands/<operation>")
    def command(operation):
        identity = actor()
        if operation not in COMMANDS:
            return jsonify(error="Unknown command", code="not_found"), 404
        arguments = _command_arguments(operation, request.get_json())
        if measurement and operation in {
            "submit_observations", "acknowledge_alert", "decide_alert", "transfer_alert", "retry_event",
        }:
            fields = {
                key: arguments[key]
                for key in ("alert_id", "expected_revision", "decision_id", "command_id", "event_id")
                if isinstance(arguments.get(key), str) or type(arguments.get(key)) is int
            }
            g.fsv_command = dict(
                http_attempt_id=str(uuid4()), operation=operation,
                actor=identity["username"], role=identity["role"], **fields,
            )
            measurement.record("command_received", **g.fsv_command)
        return jsonify(result=getattr(services, operation)(token(), **arguments))

    @app.get("/api/encounters/<encounter_id>/trace")
    def encounter_trace(encounter_id):
        return jsonify(build_trace(repository, token(), encounter_id))

    @app.get("/api/model-runs")
    def model_runs():
        require_workspace(actor(), "models")
        return jsonify(_model_runs(app.config["MODEL_RUNS_ROOT"]))

    @app.get("/api/insurance/cases")
    @app.get("/api/insurance/cases/<case_id>")
    def insurance_cases(case_id=None):
        return jsonify(case_list(repository, token(), case_id))

    @app.get("/api/insurance/policies")
    def insurance_policies():
        require_workspace(actor(), "insurance")
        return jsonify(policy_reference(repository))

    @app.get("/api/cases")
    def cases():
        actor()
        path = Path(app.config["CASES_INDEX"])
        if not path.is_file():
            return jsonify(cases=[], unavailable="Packaged recorded cases have not been generated")
        contents = json.loads(path.read_text(encoding="utf-8"))
        return jsonify(contents if isinstance(contents, dict) else {"cases": contents})

    @app.get("/api/config")
    def config():
        actor()
        commands = {
            name: {
                field: {"required": parameter.default is inspect.Parameter.empty}
                for field, parameter in inspect.signature(getattr(Services, name)).parameters.items()
                if field not in {"self", "token"}
            }
            for name in COMMANDS
        }
        return jsonify(
            features=FEATURES,
            labels=LABELS,
            numeric_bounds=NUMERIC_BOUNDS,
            consciousness=CONSCIOUSNESS,
            resources=RESOURCES,
            lab_panels=LAB_PANELS,
            lab_rejection_reasons=LAB_REJECTION_REASONS,
            pharmacy_inventory=INVENTORY,
            pharmacy_scenarios=PHARMACY_SCENARIOS,
            insurance_policies=POLICIES,
            insurance_scenarios=INSURANCE_SCENARIOS,
            permissions={role: sorted(values) for role, values in PERMISSIONS.items()},
            agents=AGENTS,
            commands=commands,
        )

    @app.get("/")
    @app.get("/<path:path>")
    def frontend(path=""):
        if path == "api" or path.startswith("api/"):
            return jsonify(error="Endpoint not found", code="not_found"), 404
        dist = Path(app.config["FRONTEND_DIST"]).resolve()
        target = (dist / path).resolve()
        if not target.is_relative_to(dist):
            return "Not found", 404
        if target.is_file():
            return send_from_directory(dist, path)
        if path.startswith(("assets/", "cases/")) or Path(path).suffix:
            return "Not found", 404
        if (dist / "index.html").is_file():
            return send_from_directory(dist, "index.html")
        return "Frontend build unavailable. Run npm ci and npm run build in frontend/.", 503

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    repository = Repository()
    repository.initialize()
    app = create_app(repository)
    app.config["ALLOWED_ORIGINS"] = ALLOWED_ORIGINS | {
        f"http://localhost:{args.port}",
        f"http://127.0.0.1:{args.port}",
    }
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
