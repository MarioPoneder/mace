import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import __version__, budgets
from .errors import MaceError
from .util import atomic_write, dumps, now


@dataclass(frozen=True)
class Principal:
    id: str
    label: str
    writable: bool
    owner: bool = False
    # None: every project, including later ones. Otherwise the only project IDs this client can use.
    projects: frozenset | None = None


principal_context = ContextVar("mace_principal", default=None)
# A job or estimate that runs with another model of the selected provider than the saved one.
model_override = ContextVar("mace_model_override", default=None)
OWNER = Principal("owner", "human:owner", True, True)
BROWSER_SESSION_SECONDS = 365 * 86400
MAX_SCOPE_PROJECTS = 200
# Wrong pairing codes per minute before /api/pair answers 429. The right code always pairs.
PAIR_MISSES, PAIR_WINDOW = 10, 60
# Synthesis provider: (key name in secrets.json, environment variable that overrides it, if any).
PROVIDERS = {
    "openai": ("openai_key", "OPENAI_API_KEY"),
    "anthropic": ("anthropic_key", "ANTHROPIC_API_KEY"),
    "local": ("local_key", None),
}
LOCAL_DEFAULT_URL = "http://127.0.0.1:1234/v1"


def server_url(value):
    """Validate the owner's local model server URL: plain http(s), no credentials, query or fragment."""
    value = value.strip().rstrip("/")
    if not value:
        return ""
    parts = urlsplit(value)
    if (
        len(value) > 500
        or parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise MaceError(
            "VALIDATION_ERROR", "Server URL must be an http(s) address such as http://127.0.0.1:1234/v1."
        )
    return value


def project_scope(stored):
    return frozenset(json.loads(stored)) if stored else None


def authorize(principal, project_id, action):
    if principal is None:
        raise MaceError("AUTH_REQUIRED", "Pair this browser or provide a client token.", 401)
    if project_id is not None and principal.projects is not None and project_id not in principal.projects:
        # The same answer as for an unknown ID, and before the capability check: a scoped
        # client cannot learn which other projects exist.
        raise MaceError("PROJECT_NOT_FOUND", "Project not found.", 404)
    if action == "admin" and not principal.owner:
        raise MaceError("FORBIDDEN", "Only the paired owner can manage settings.", 403)
    if action == "write" and not principal.writable:
        raise MaceError("FORBIDDEN", "This client is read-only.", 403)
    # All clients act for one owner. Project-scoped lookups remain mandatory.


class Credentials:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.misses = deque()
        self.pairing_code = None
        self.pairing_deadline = 0
        with self.store.sql() as db:
            db.execute("DELETE FROM browser_sessions WHERE expires <= ?", (time.time(),))
        self.new_pairing_code()

    def new_pairing_code(self):
        with self.lock:
            self.pairing_code = secrets.token_urlsafe(18)
            self.pairing_deadline = time.monotonic() + 600
            return self.pairing_code

    def pair(self, code):
        """Exchange a one-time code from the owner's terminal for a browser session.

        Loopback access alone proves nothing: every local process and every agent
        that can send an HTTP request has it. The code travels through a channel
        that only the operating-system account can read.
        """
        with self.lock:
            if (
                self.pairing_code
                and time.monotonic() <= self.pairing_deadline
                and hmac.compare_digest(code.encode(), self.pairing_code.encode())
            ):
                self.misses.clear()
            else:
                # A wrong guess never spends the code: the code has 144 bits and cannot be guessed,
                # and spending it on wrong guesses would let any local process keep the owner from
                # pairing. The right code is compared first, so this limit slows only a guesser.
                moment = time.monotonic()
                while self.misses and moment - self.misses[0] >= PAIR_WINDOW:
                    self.misses.popleft()
                if len(self.misses) >= PAIR_MISSES:
                    raise MaceError("LIMIT_EXCEEDED", "Too many wrong pairing codes. Wait a minute.", 429)
                self.misses.append(moment)
                raise MaceError(
                    "AUTH_REQUIRED", "Invalid or expired pairing code. Run mace pair locally.", 401
                )
            session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            with self.store.sql() as db:
                db.execute("DELETE FROM browser_sessions WHERE expires <= ?", (time.time(),))
                db.execute(
                    "INSERT INTO browser_sessions VALUES (?,?,?)",
                    (
                        hashlib.sha256(session.encode()).hexdigest(),
                        csrf,
                        int(time.time()) + BROWSER_SESSION_SECONDS,
                    ),
                )
            self.pairing_code = None
            return session, csrf

    def session(self, token, remember=False):
        if not token:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        with self.store.sql() as db:
            entry = db.execute(
                "SELECT csrf FROM browser_sessions WHERE hash=? AND expires>?", (key, time.time())
            ).fetchone()
            if entry and remember:
                db.execute(
                    "UPDATE browser_sessions SET expires=? WHERE hash=?",
                    (int(time.time()) + BROWSER_SESSION_SECONDS, key),
                )
        return entry["csrf"] if entry else None

    def logout(self, token):
        with self.store.sql() as db:
            db.execute(
                "DELETE FROM browser_sessions WHERE hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
            )

    def scope(self, projects):
        """Validate the owner's project selection for a client. None allows every project."""
        if projects is None:
            return None
        ids = sorted(set(projects))
        if not 1 <= len(ids) <= MAX_SCOPE_PROJECTS:
            raise MaceError(
                "VALIDATION_ERROR", f"Select 1–{MAX_SCOPE_PROJECTS} projects, or allow all projects."
            )
        for project_id in ids:
            self.store.project(project_id)
        return dumps(ids)

    def create_client(self, label, writable=False, projects=None):
        if not label.strip() or len(label) > 100:
            raise MaceError("VALIDATION_ERROR", "Client label must contain 1–100 characters.")
        scope = self.scope(projects)
        token, client_id = secrets.token_urlsafe(40), secrets.token_hex(12)
        with self.store.sql() as db:
            db.execute(
                "INSERT INTO clients(id,label,hash,writable,created,projects) VALUES(?,?,?,?,?,?)",
                (
                    client_id,
                    label.strip(),
                    hashlib.sha256(token.encode()).hexdigest(),
                    writable,
                    now(),
                    scope,
                ),
            )
        return {
            "id": client_id,
            "token": token,
            "label": label,
            "writable": writable,
            "projects": json.loads(scope) if scope else None,
        }

    def set_projects(self, client_id, projects):
        """Narrow or widen a connection. The next request of that client uses the new scope."""
        scope = self.scope(projects)
        with self.store.sql() as db:
            changed = db.execute(
                "UPDATE clients SET projects=? WHERE id=? AND revoked=0", (scope, client_id)
            ).rowcount
        if not changed:
            raise MaceError("CLIENT_NOT_FOUND", "Connection not found or revoked.", 404)
        return {"id": client_id, "projects": json.loads(scope) if scope else None}

    def client(self, token):
        with self.store.sql() as db:
            row = db.execute(
                "SELECT * FROM clients WHERE hash=? AND revoked=0",
                (hashlib.sha256(token.encode()).hexdigest(),),
            ).fetchone()
        if not row:
            raise MaceError("AUTH_REQUIRED", "Invalid or revoked client token.", 401)
        return Principal(
            row["id"], "agent:" + row["id"], bool(row["writable"]), projects=project_scope(row["projects"])
        )

    def clients(self):
        with self.store.sql() as db:
            return {
                "items": [
                    {
                        **dict(r),
                        "projects": json.loads(r["projects"]) if r["projects"] else None,
                        "method": "oauth" if r["id"].startswith("oauth-") else "token",
                    }
                    for r in db.execute(
                        "SELECT id,label,writable,revoked,created,projects FROM clients ORDER BY created DESC"
                    )
                ]
            }

    def revoke(self, client_id):
        with self.store.sql() as db:
            db.execute("UPDATE clients SET revoked=1 WHERE id=?", (client_id,))
        return {"id": client_id, "revoked": True}

    def _secrets(self):
        path = self.store.root / "secrets.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def _stored(self):
        """Saved settings. A budget of None follows the selected model."""
        path = self.store.root / "settings.json"
        values = {
            "provider": "openai",
            "model": "",
            "base_url": LOCAL_DEFAULT_URL,
            "input_budget": None,
            "output_budget": None,
            "open_vault_requests": True,
            **(json.loads(path.read_text()) if path.exists() else {}),
        }
        if values["provider"] not in PROVIDERS:
            values["provider"] = "openai"
        if (values["input_budget"], values["output_budget"]) == budgets.LEGACY_DEFAULTS:
            # Saved by every installation before budgets followed the model, not chosen by the owner.
            values["input_budget"] = values["output_budget"] = None
        return values

    def settings(self, raw=False):
        values = self._stored()
        if model_override.get():
            values["model"] = model_override.get()
        limits = budgets.model_limits(values["provider"], values["model"])
        custom_output, custom_input = values["output_budget"], values["input_budget"]
        output = min(custom_output, limits.output_ceiling()) if custom_output else limits.automatic_output
        ceiling = limits.input_ceiling(output)
        values["output_budget"] = output
        values["input_budget"] = (
            min(custom_input, ceiling) if custom_input else limits.automatic_input(output)
        )
        secret_name, variable = PROVIDERS[values["provider"]]
        override = os.environ.get(variable, "") if variable else ""
        key = override or self._secrets().get(secret_name, "")
        if raw:
            return {**values, "api_key": key}
        return {
            **values,
            "budgets": {
                "input_custom": bool(custom_input),
                "output_custom": bool(custom_output),
                "max_input": ceiling,
                "max_output": limits.output_ceiling(),
                "context_tokens": limits.context,
                "model_known": limits.known,
            },
            "key_configured": bool(key),
            "key_suffix": key[-4:] if key else "",
            "environment_override": bool(override),
            "environment_variable": variable,
            "version": __version__,
        }

    def save_settings(
        self,
        provider=None,
        model=None,
        base_url=None,
        api_key=None,
        remove_key=False,
        input_budget=None,
        output_budget=None,
        automatic_budgets=False,
        open_vault_requests=None,
    ):
        with self.lock:
            values = self._stored()
            if provider is not None:
                if provider not in PROVIDERS:
                    raise MaceError("VALIDATION_ERROR", "Provider must be openai, anthropic, or local.")
                if provider != values["provider"] and model is None:
                    # A model ID belongs to one provider. Never send it to the other one.
                    values["model"] = ""
                values["provider"] = provider
            if model is not None:
                if len(model) > 150:
                    raise MaceError("VALIDATION_ERROR", "Model identifier is too long.")
                values["model"] = model.strip()
            if base_url is not None:
                values["base_url"] = server_url(base_url)
            if automatic_budgets:
                values["input_budget"] = values["output_budget"] = None
            # Custom budgets are checked against the model chosen in this same request.
            limits = budgets.model_limits(values["provider"], values["model"])
            if output_budget is not None:
                if not budgets.MINIMUM <= output_budget <= limits.output_ceiling():
                    raise MaceError(
                        "VALIDATION_ERROR",
                        f"Output budget must be {budgets.MINIMUM:,}–{limits.output_ceiling():,} for this model.",
                    )
                values["output_budget"] = output_budget
            if input_budget is not None:
                output = values["output_budget"] or limits.automatic_output
                ceiling = limits.input_ceiling(output)
                if not budgets.MINIMUM <= input_budget <= ceiling:
                    raise MaceError(
                        "VALIDATION_ERROR",
                        f"Input budget must be {budgets.MINIMUM:,}–{ceiling:,} for this model and output budget.",
                    )
                values["input_budget"] = input_budget
            if open_vault_requests is not None:
                values["open_vault_requests"] = bool(open_vault_requests)
            if api_key is not None or remove_key:
                if api_key and (len(api_key) > 512 or "\n" in api_key):
                    raise MaceError("VALIDATION_ERROR", "Invalid API key.")
                # Keys are per provider: setting or removing one leaves the other in place.
                saved = self._secrets()
                saved[PROVIDERS[values["provider"]][0]] = "" if remove_key else api_key.strip()
                atomic_write(self.store.root / "secrets.json", dumps(saved).encode())
            atomic_write(self.store.root / "settings.json", dumps(values).encode())
            return self.settings()
