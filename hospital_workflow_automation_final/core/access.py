import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

from core.events import utcnow

MIN_PASSWORD_LENGTH = 12
PERMISSIONS = {
    "admin": frozenset(
        {
            "read",
            "register",
            "retry",
            "manage_users",
            "observe",
            "review_alert",
            "request_lab",
            "collect_lab_specimen",
            "manage_lab",
            "schedule",
            "handover",
            "request_pharmacy",
            "request_pharmacy_collection",
            "manage_pharmacy_collection",
            "request_insurance",
            "request_insurance_claim",
            "manage_insurance_claim",
        }
    ),
    "nurse": frozenset(
        {
            "read",
            "register",
            "observe",
            "review_alert",
            "request_lab",
            "collect_lab_specimen",
            "schedule",
            "handover",
            "request_pharmacy",
            "request_pharmacy_collection",
            "request_insurance",
            "request_insurance_claim",
        }
    ),
    "doctor": frozenset({"read", "use_insurance_cases"}),
    "scheduler": frozenset({"read", "schedule"}),
    "pharmacy": frozenset(
        {"read", "request_pharmacy", "request_pharmacy_collection", "manage_pharmacy_collection"}
    ),
    "insurance": frozenset(
        {"read", "request_insurance", "request_insurance_claim", "manage_insurance_claim"}
    ),
    "insurer_assessor": frozenset({"read", "use_insurance_cases"}),
    "viewer": frozenset({"read"}),
}

INSURANCE_STAFF_ROLES = {"doctor", "insurer_assessor"}
WORKSPACES = (
    "hospital",
    "inbox",
    "patients",
    "journey",
    "observations",
    "forecasts",
    "labs",
    "scheduling",
    "handovers",
    "pharmacy",
    "insurance",
    "activity",
    "models",
)

ROLE_WORKSPACES = {
    "admin": WORKSPACES,
    "viewer": WORKSPACES,
    "nurse": tuple(workspace for workspace in WORKSPACES if workspace != "activity"),
    "scheduler": ("hospital", "journey", "scheduling"),
    "pharmacy": ("hospital", "journey", "pharmacy"),
    "insurance": ("hospital", "journey", "insurance"),
    "doctor": ("insurance",),
    "insurer_assessor": ("insurance",),
}


def workspace_ids(role):
    return ROLE_WORKSPACES.get(role, ())


def require_workspace(actor, workspace):
    if workspace not in workspace_ids(actor["role"]):
        raise PermissionError("This workspace is not available for your role")


class Access:
    def __init__(self, repository):
        self.repo = repository

    @staticmethod
    def users_exist(c):
        return bool(c.execute("SELECT EXISTS (SELECT 1 FROM users)").fetchone()[0])

    def bootstrap_admin(self, username, password):
        """Local initial provisioning, only while the user table is empty."""
        self.validate_user(username, password, "admin")
        password_hash = generate_password_hash(password)
        with self.repo.transaction() as c:
            if self.users_exist(c):
                raise PermissionError("Bootstrap is disabled after the first user")
            c.execute(
                "INSERT INTO users(username,password_hash,role) VALUES (?,?,?)",
                (username, password_hash, "admin"),
            )
            self.repo.audit(c, username, "bootstrap", "Initial local administrator")

    @staticmethod
    def validate_user(username, password, role):
        if not username.strip() or len(username) > 80 or len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(
                f"Use a nonempty username and at least {MIN_PASSWORD_LENGTH} password characters"
            )
        if role not in PERMISSIONS:
            raise ValueError("Unknown role")

    @staticmethod
    def identity(c, token, permission):
        digest = hashlib.sha256((token or "").encode()).hexdigest()
        row = c.execute(
            """SELECT u.username,COALESCE(i.role,u.role) AS role FROM sessions s JOIN users u
            ON s.username=u.username LEFT JOIN insurance_staff_roles i ON i.username=u.username
            WHERE s.token_hash=? AND s.expires_at>?
            AND u.active=1""",
            (digest, utcnow()),
        ).fetchone()
        if not row or permission not in PERMISSIONS.get(row["role"], ()):
            raise PermissionError("Sign in with a role allowed to perform this action")
        return dict(row)

    def login(self, username, password, *, lifetime=timedelta(hours=8)):
        with self.repo.read() as c:
            user = c.execute("SELECT * FROM users WHERE username=? AND active=1", (username,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            with self.repo.transaction() as c:
                self.repo.audit(c, "anonymous", "login", "Invalid credentials", "denied")
            raise PermissionError("Invalid credentials")
        token = secrets.token_urlsafe(32)
        expires = (datetime.now(UTC) + lifetime).isoformat()
        with self.repo.transaction() as c:
            c.execute(
                "INSERT INTO sessions VALUES (?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), username, expires),
            )
            self.repo.audit(c, username, "login", "Local session started")
        return token

    def logout(self, token):
        with self.repo.transaction() as c:
            c.execute(
                "DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
            )
