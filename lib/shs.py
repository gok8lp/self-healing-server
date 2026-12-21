"""Shared by the Python scripts: configuration, small file helpers, notifications."""
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = Path(os.environ.get("SHS_CONFIG", "/etc/self-healing-server/config.env"))
CONF_DIR = CONFIG_FILE.parent


def _load(path):
    """Read KEY=VALUE lines the way the shell scripts do (values in the file win over the environment)."""
    values = dict(os.environ)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key.isidentifier():
            values[key] = " ".join(shlex.split(value, comments=True))
    return values


CONFIG = _load(CONFIG_FILE)
STATE_DIR = Path(CONFIG.get("STATE_DIR") or "/var/lib/self-healing-server")


def setting(name, default=""):
    return CONFIG.get(name) or default


def now():
    return int(os.environ.get("SHS_NOW") or time.time())


def run(cmd, timeout=60, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


def read_list(name):
    """First word of every line in a list file of the config folder; # starts a comment."""
    try:
        lines = (CONF_DIR / name).read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.split()[0] for ln in lines if ln.strip() and not ln.lstrip().startswith("#")}


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def log(message):
    try:
        run(["logger", "-t", "self-healing", "--", message], timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def notify(level, message):
    try:
        run([str(ROOT / "bin" / "notify"), "--level", level, message], timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"notification failed: {e}")
