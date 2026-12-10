import json
import os
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("TGPULL_CONFIG_DIR", Path.home() / ".config" / "tgpull"))
CREDENTIALS_FILE = CONFIG_DIR / "credentials.json"
STATE_FILE = CONFIG_DIR / "state.json"
SESSION_BASE = CONFIG_DIR / "session"
SESSION_FILE = SESSION_BASE.with_suffix(".session")
INBOX_ROOT = Path(os.environ.get("TGPULL_INBOX", Path.home() / "tg-inbox"))

INBOX_TITLE = "tg-pull inbox"
INBOX_ABOUT = (
    "Forward messages here, then run tg-pull (or /tg in Claude Code). "
    "The tg-pull tool on your computer reads this channel."
)


@dataclass
class Credentials:
    api_id: int
    api_hash: str


def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)


def write_private(path: Path, data: dict) -> None:
    ensure_config_dir()
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_credentials() -> Credentials | None:
    api_id = os.environ.get("TGPULL_API_ID")
    api_hash = os.environ.get("TGPULL_API_HASH")
    if api_id and api_hash:
        return Credentials(int(api_id), api_hash)
    if not CREDENTIALS_FILE.exists():
        return None
    data = json.loads(CREDENTIALS_FILE.read_text())
    return Credentials(int(data["api_id"]), data["api_hash"])


def save_credentials(creds: Credentials) -> None:
    write_private(CREDENTIALS_FILE, {"api_id": creds.api_id, "api_hash": creds.api_hash})


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    return json.loads(STATE_FILE.read_text())


def save_state(state: dict) -> None:
    write_private(STATE_FILE, state)


def protect_session() -> None:
    for path in (SESSION_FILE, SESSION_FILE.with_suffix(".session-journal")):
        if path.exists():
            os.chmod(path, 0o600)
