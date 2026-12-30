"""Trusted launcher identity backed by HMAC-signed credentials.

Trust model:
    Human / Harness Trusted Launcher
        -> Trusted Agent Identity (signed token, bound to agent id, role and expiry)
        -> Runtime API (verify signature, role, permission)
        -> Execute Action

`amps init` creates .amps/trust/ with mode 0700, an HMAC key (identity.key) and a
human credential (human.token), both mode 0600. `amps-agent` is the trusted launcher:
a human session uses its human token to issue a short-lived signed agent credential,
strips AMPS_HUMAN_TOKEN from the child environment and launches the agent process with
AMPS_IDENTITY_TOKEN. An agent cannot mint or escalate a credential by setting
environment variables alone.

Trust boundary: processes able to read .amps/trust/ can forge credentials. Harness
permission rules deny agent file access to .amps/trust/** and to authorizations.json;
harnesses that cannot enforce that boundary are reported as `restricted` and do not
claim strong identity isolation.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import agents, util
from .errors import PermissionError_, UsageError

ENV_HUMAN_TOKEN = "AMPS_HUMAN_TOKEN"
ENV_AGENT_TOKEN = "AMPS_IDENTITY_TOKEN"
ENV_LEGACY_ROLE = "AMPS_ROLE"
ENV_AGENT_ID = "AMPS_AGENT_ID"
ENV_INSTALL_CODE = "AMPS_INSTALL_CODE"
INSTALL_CODE_REL = Path(".amps") / "install.code"
TOKEN_VERSION = "v1"
SIGNATURE_FIELDS = (
    "id",
    "kind",
    "output_path",
    "ticket_id",
    "actor",
    "status",
    "command",
    "exit_code",
    "epoch",
    "evidence_type",
    "submission_eligible",
    "version",
    "started_at",
    "finished_at",
    "stdout_hash",
    "stderr_hash",
)
DEFAULT_TTL_SECONDS = 3600
MAX_TTL_SECONDS = 86400


@dataclass(frozen=True)
class Identity:
    subject: str
    role: str
    token_kind: str  # "human" or "agent"
    source: str  # "human_token", "signed_token", "explicit_api"
    jti: str = None

    @property
    def is_human(self):
        return self.role == "human"

    def to_dict(self):
        return {
            "subject": self.subject,
            "role": self.role,
            "token_kind": self.token_kind,
            "source": self.source,
            "jti": self.jti,
        }


def trust_dir(ws):
    return ws.dir / "trust"


def key_path(ws):
    return trust_dir(ws) / "identity.key"


def human_token_path(ws):
    return trust_dir(ws) / "human.token"


def issued_dir(ws):
    return trust_dir(ws) / "issued"


def _write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def install_code_path(home=None):
    """Path to the single-use installer bootstrap code in the user's home directory."""
    return Path(home).resolve() / INSTALL_CODE_REL if home is not None else Path.home() / INSTALL_CODE_REL


def _verify_bootstrap():
    """Require the installer-issued single-use code before creating human authority."""
    path = install_code_path()
    file_code = ""
    try:
        file_code = path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    env_code = os.environ.get(ENV_INSTALL_CODE, "").strip()
    code = env_code or file_code
    if not code or (file_code and env_code and env_code != file_code):
        raise PermissionError_(
            "bootstrap requires the AMPS installer code; run `scripts/install.sh` first",
            hint="install AMPS from the trusted installer, then run `amps init`",
        )
    if file_code:
        try:
            path.unlink()
        except OSError as exc:
            raise PermissionError_("could not consume the single-use installer code") from exc


def ensure_trust(ws):
    """Create the trust directory, HMAC key and human token if absent. Returns the human token.

    First-time bootstrap requires the installer-issued single-use code so an agent
    process that merely clears environment variables cannot mint human authority.
    """
    if not key_path(ws).exists() or not human_token_path(ws).exists():
        _verify_bootstrap()
    trust_dir(ws).mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(trust_dir(ws), 0o700)
    except OSError:
        pass
    issued_dir(ws).mkdir(parents=True, exist_ok=True)
    key_file = key_path(ws)
    if not key_file.exists():
        _write_private(key_file, secrets.token_hex(32) + "\n")
    human_file = human_token_path(ws)
    if not human_file.exists():
        token = "ht." + secrets.token_urlsafe(32)
        _write_private(human_file, token + "\n")
    return human_file.read_text(encoding="utf-8").strip()


def human_token(ws):
    path = human_token_path(ws)
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").strip()


def _secret_key(ws):
    path = key_path(ws)
    if not path.exists():
        raise PermissionError_("trust store is not initialized; run `amps init` first")
    try:
        key = path.read_text(encoding="utf-8").strip().encode("utf-8")
    except OSError as exc:
        raise PermissionError_("trust key is unreadable") from exc
    if len(key) < 32:
        raise PermissionError_("trust key is invalid")
    return key


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(key, payload_text):
    return _b64url(hmac.new(key, payload_text.encode("utf-8"), hashlib.sha256).digest())


def issue_agent_token(ws, agent_id, role, ttl_seconds=DEFAULT_TTL_SECONDS, issued_by="human"):
    """Issue a signed agent credential. Must be called from a trusted human session."""
    if role not in agents.ROLES:
        raise UsageError("unknown agent role", role=role, allowed=list(agents.ROLES))
    if not isinstance(agent_id, str) or not agents.AGENT_ID_PATTERN.match(agent_id):
        raise UsageError("invalid agent id: must match [a-zA-Z0-9][a-zA-Z0-9._-]{1,63}", agent=agent_id)
    if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
        raise UsageError(
            f"--ttl-seconds must be an integer between 1 and {MAX_TTL_SECONDS}",
            ttl_seconds=ttl_seconds,
        )
    key = _secret_key(ws)
    now = int(time.time())
    jti = secrets.token_hex(16)
    payload = {
        "v": TOKEN_VERSION,
        "sub": agent_id,
        "role": role,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": jti,
    }
    payload_text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    encoded = _b64url(payload_text.encode("utf-8"))
    signature = _sign(key, encoded)
    token = f"{TOKEN_VERSION}.{encoded}.{signature}"
    record = {
        "jti": jti,
        "subject": agent_id,
        "role": role,
        "issued_at": util.to_iso(datetime.fromtimestamp(now, timezone.utc)),
        "expires_at": util.to_iso(datetime.fromtimestamp(now + ttl_seconds, timezone.utc)),
        "issued_by": issued_by,
        "revoked": False,
    }
    _write_private(issued_dir(ws) / f"{jti}.json", json.dumps(record, indent=2) + "\n")
    ws.event("identity_issued", jti=jti, subject=agent_id, role=role, issued_by=issued_by)
    return {"token": token, "jti": jti, "subject": agent_id, "role": role, "expires_at": record["expires_at"]}


def verify_agent_token(ws, token, expected_role=None):
    """Verify signature, registry, revocation and expiry. Denies on any failure."""
    if not isinstance(token, str) or not token:
        raise PermissionError_("missing signed agent credential")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise PermissionError_("malformed agent credential")
    _, encoded, signature = parts
    try:
        expected = _sign(_secret_key(ws), encoded)
        if not hmac.compare_digest(expected, signature):
            raise PermissionError_("agent credential signature is invalid")
        payload = json.loads(_unb64url(encoded).decode("utf-8"))
    except PermissionError_:
        raise
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise PermissionError_("agent credential is unreadable") from exc
    if not isinstance(payload, dict) or payload.get("v") != TOKEN_VERSION:
        raise PermissionError_("agent credential version is unsupported")
    jti = payload.get("jti")
    subject = payload.get("sub")
    role = payload.get("role")
    exp = payload.get("exp")
    if not isinstance(jti, str) or not isinstance(subject, str) or role not in agents.ROLES:
        raise PermissionError_("agent credential has invalid claims")
    if not isinstance(exp, (int, float)) or exp <= int(time.time()):
        raise PermissionError_("agent credential has expired")
    record_path = issued_dir(ws) / f"{jti}.json"
    try:
        with record_path.open("r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as exc:
        raise PermissionError_("agent credential is not registered") from exc
    if record.get("revoked") or record.get("subject") != subject or record.get("role") != role:
        raise PermissionError_("agent credential has been revoked or altered")
    try:
        recorded_expiry = util.parse_iso(record.get("expires_at"))
    except Exception as exc:
        raise PermissionError_("agent credential has an invalid expiry record") from exc
    if recorded_expiry <= util.now_utc():
        raise PermissionError_("agent credential has expired")
    if expected_role is not None and role != expected_role:
        raise PermissionError_("agent credential role is not authorized for this action", role=role)
    return Identity(subject=subject, role=role, token_kind="agent", source="signed_token", jti=jti)


def verify_human_token(ws, token):
    """Verify the human session credential with a constant-time comparison."""
    expected = human_token(ws)
    if not expected or not isinstance(token, str) or not hmac.compare_digest(expected, token.strip()):
        raise PermissionError_("human credential is missing or invalid")
    return Identity(subject="human", role="human", token_kind="human", source="human_token")


def list_issued(ws):
    directory = issued_dir(ws)
    if not directory.exists():
        return []
    records = []
    for path in sorted(directory.glob("*.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return records


def revoke_issued(ws, jti):
    if not isinstance(jti, str) or not jti or "/" in jti or "\\" in jti:
        raise UsageError("invalid credential id", jti=jti)
    path = issued_dir(ws) / f"{jti}.json"
    if not path.exists():
        raise PermissionError_("agent credential is not registered", jti=jti)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PermissionError_("agent credential record is unreadable", jti=jti) from exc
    if not record.get("revoked"):
        record["revoked"] = True
        _write_private(path, json.dumps(record, indent=2) + "\n")
        ws.event("identity_revoked", jti=jti, subject=record.get("subject"))
    return record


def sign_evidence(ws, item):
    """Sign the immutable core of an executed evidence record with the trust key."""
    payload = {field: item.get(field) for field in SIGNATURE_FIELDS}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _sign(_secret_key(ws), text)


def verify_evidence_signature(ws, item):
    """Return True only for a runtime-executed record with a valid trust-key signature."""
    if not isinstance(item, dict):
        return False
    if item.get("evidence_type") != "runtime_executed" or not item.get("submission_eligible"):
        return False
    signature = item.get("signature")
    if not isinstance(signature, str) or not signature:
        return False
    try:
        return hmac.compare_digest(sign_evidence(ws, item), signature)
    except (PermissionError_, TypeError, ValueError):
        return False


def resolve_identity(ws):
    """Resolve the caller identity from trusted credentials; fail closed by default."""
    agent_token = os.environ.get(ENV_AGENT_TOKEN)
    human_creds = os.environ.get(ENV_HUMAN_TOKEN)
    if agent_token and human_creds:
        raise PermissionError_("conflicting identity credentials present in the environment")
    if agent_token:
        return verify_agent_token(ws, agent_token)
    if human_creds:
        return verify_human_token(ws, human_creds)
    raise PermissionError_(
        "no trusted identity: set AMPS_HUMAN_TOKEN for human sessions or launch agents with `amps-agent`",
        hint="run `amps identity env` in a human terminal, or `amps-agent --agent <id> --role <role> -- <cmd>`",
    )
