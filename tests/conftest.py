"""A fake server: `docker` and `systemctl` are small shell scripts that read and log to a temp folder."""
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

DOCKER = r"""#!/bin/sh
C=$WORLD/containers
get() { cat "$C/$1/$2" 2>/dev/null; }
case "$1" in
  inspect)
    [ "$2" = -f ] || { [ -d "$C/$2" ]; exit; }
    [ -d "$C/$4" ] || exit 1
    case "$3" in
      *RestartPolicy*) get "$4" policy || echo always ;;
      *ExitCode*) get "$4" exit || echo 0 ;;
      *Health*) get "$4" health ;;
      *Running*) get "$4" running || echo true ;;
      *StartedAt*) get "$4" started ;;
      *NetworkMode*) get "$4" network || echo bridge ;;
      *.Id*) echo "id$4" ;;
    esac ;;
  ps)
    for d in "$C"/*/; do
      n=$(basename "$d"); h=$(get "$n" health); r=$(get "$n" running || echo true)
      case "$*" in
        *status=exited*) [ "$r" = false ] && echo "$n" ;;
        *health=unhealthy*) [ "$h" = unhealthy ] && echo "$n" ;;
        *Status*) [ "$r" = false ] && echo "$n|Exited (1)" || echo "$n|Up 2 hours ($h)" ;;
        *) [ "$r" = true ] && echo "$n" ;;
      esac
    done; exit 0 ;;
  logs) echo "log line of $4" ;;
  *) echo "docker $*" >> "$WORLD/actions" ;;
esac
"""
SYSTEMCTL = r"""#!/bin/sh
case "$1" in
  is-active) for u in "$@"; do :; done; grep -qxF "$u" "$WORLD/active" 2>/dev/null ;;
  is-enabled) echo enabled ;;
  --failed) cat "$WORLD/failed" 2>/dev/null ;;
  show) grep -qxF "$2" "$WORLD/active" 2>/dev/null && echo active || echo inactive ;;
  *) echo "systemctl $*" >> "$WORLD/actions" ;;
esac
"""
LOG_ONLY = '#!/bin/sh\necho "$(basename "$0") $*" >> "$WORLD/actions"\n'
DF = "#!/bin/sh\ncat \"$WORLD/df\" 2>/dev/null || echo header\n"


class World:
    def __init__(self, tmp):
        self.dir, self.conf, self.state = tmp / "world", tmp / "conf", tmp / "state"
        fake = tmp / "fakebin"
        for d in (self.dir / "containers", self.conf, fake):
            d.mkdir(parents=True)
        scripts = {"docker": DOCKER, "systemctl": SYSTEMCTL, "df": DF, "logger": "#!/bin/sh\n",
                   "pgrep": "#!/bin/sh\nexit 1\n", "virsh": "#!/bin/sh\n", "journalctl": "#!/bin/sh\necho journal\n",
                   "shutdown": LOG_ONLY, "systemd-run": LOG_ONLY}
        for name, text in scripts.items():
            (fake / name).write_text(text)
            (fake / name).chmod(0o755)
        self.config(CRITICAL_SERVICES="", NET_CHECK_HOSTS="", SETTLE="0")
        self.env = dict(os.environ, WORLD=str(self.dir), SHS_CONFIG=str(self.conf / "config.env"),
                        PATH=f"{fake}:{os.environ['PATH']}")

    def config(self, **values):
        with open(self.conf / "config.env", "a") as f:
            f.write(f"STATE_DIR={self.state}\n" + "".join(f'{k}="{v}"\n' for k, v in values.items()))

    def container(self, name, **fields):
        d = self.dir / "containers" / name
        d.mkdir(exist_ok=True)
        for k, v in fields.items():
            (d / k).write_text(f"{v}\n")

    def write(self, name, text):
        (self.dir / name).write_text(text)

    def run(self, script, *args, now=None):
        env = dict(self.env, **({"SHS_NOW": str(now)} if now else {}))
        p = subprocess.run([ROOT / "bin" / script, *args], env=env, capture_output=True, text=True, timeout=60)
        assert "Traceback" not in p.stderr, p.stderr
        return p

    @property
    def actions(self):
        f = self.dir / "actions"
        return f.read_text().splitlines() if f.exists() else []

    @property
    def messages(self):
        f = self.state / "notifications.log"
        return f.read_text().splitlines() if f.exists() else []


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


@pytest.fixture
def load(world, monkeypatch):
    """Import a script from bin/ as a module, with the fake server's configuration."""
    def _load(name):
        for k in ("WORLD", "SHS_CONFIG", "PATH"):
            monkeypatch.setenv(k, world.env[k])
        monkeypatch.delitem(sys.modules, "shs", raising=False)
        loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ROOT / "bin" / name))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        return module
    return _load
