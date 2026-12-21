# shellcheck shell=bash
# Shared by the shell scripts: configuration, dry-run mode, rate-limited notifications.
LIB_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BIN_DIR=$(cd "$LIB_DIR/../bin" && pwd)
SHS_CONFIG=${SHS_CONFIG:-/etc/self-healing-server/config.env}
# shellcheck source=/dev/null
[ -r "$SHS_CONFIG" ] && . "$SHS_CONFIG"
CONF_DIR=$(dirname "$SHS_CONFIG")
STATE_DIR=${STATE_DIR:-/var/lib/self-healing-server}
DRY_RUN=0
[ "${1:-}" = --dry-run ] && DRY_RUN=1

if [ "$DRY_RUN" = 1 ]; then
  # Work on a throwaway copy of the state, so a dry run changes nothing.
  real_state=$STATE_DIR
  STATE_DIR=$(mktemp -d)
  trap 'rm -rf "$STATE_DIR"' EXIT
  [ -d "$real_state" ] && cp -a "$real_state/." "$STATE_DIR/" 2>/dev/null
fi
mkdir -p "$STATE_DIR"

now() { echo "${SHS_NOW:-$(date +%s)}"; }        # tests set SHS_NOW to move the clock
log() { logger -t "$(basename "$0")" -- "$*" 2>/dev/null; [ "$DRY_RUN" = 1 ] && echo "log: $*"; return 0; }

act() {  # run a command that changes the system, or only print it in a dry run
  if [ "$DRY_RUN" = 1 ]; then echo "would run: $*"; else "$@" >/dev/null 2>&1; fi
}

notify() {  # notify <key> <level> <message> [seconds]: at most one message per key in that time
  local file="$STATE_DIR/notified-${1//\//_}" level=$2 msg=$3 every=${4:-3600} last
  last=$(cat "$file" 2>/dev/null || echo 0)
  [ $(( $(now) - last )) -lt "$every" ] && return 0
  now > "$file"
  if [ "$DRY_RUN" = 1 ]; then echo "would notify [$level] $msg"
  else "$BIN_DIR/notify" --level "$level" "$msg" >/dev/null 2>&1; fi
}

in_list() { grep -qxF -- "$1" "$CONF_DIR/$2" 2>/dev/null; }          # in_list <name> <file in CONF_DIR>
container() { docker inspect -f "$2" "$1" 2>/dev/null; }             # container <name> <format>
restart_policy() { container "$1" '{{.HostConfig.RestartPolicy.Name}}'; }
