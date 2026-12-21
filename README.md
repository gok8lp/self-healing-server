# mizar

> **mizar**: Self-healing scripts for a Docker home server. Named after the famous double star in the Big Dipper's handle.

Scripts and systemd timers that let a Docker home server fix its common problems, and stop trying when a restart cannot help. What is left goes to an AI agent for a diagnosis, then to your phone.

Built with AI coding agents (Claude Code, Codex, Gemini); designed, tested and used daily by me.

The design follows one lesson. When a VPN subscription expired on my server, the old script restarted the VPN container about 80 times in 20 hours and cut off every container behind it. So: **a self-healing system needs a "gave up" state.** Most scripts here are small state machines for that reason.

## What it handles

| Problem | How it is noticed | What happens | When it stops |
| --- | --- | --- | --- |
| Service down | `systemctl is-active`, checked twice | Restart | Reports if the restart fails |
| Container crashed | Exit code is not 0 | `docker start` | Skips `restart: no` and `intentionally-stopped` |
| Container unhealthy | Docker health check | Restart after 10, 20 and 40 minutes | After 3 restarts: one message, then one quiet retry every 6 hours |
| Disk filling up | Growth over the last 6+ hours | Message if it will be full within 3 days | Optional cleanup of `/` only |
| No internet | Ping | Restart the network service | At most every 30 minutes |
| Containers stuck in an old VPN network | Started before the VPN container's last start | Restart them | At most every 10 minutes per container |
| Bad container update | Not healthy within 10 minutes | Go back to the old image and put it on hold | Databases are only reported, never updated |
| Reboot required | `/var/run/reboot-required` | Reboot at 05:00 and report | Not while a VM, backup or upgrade runs; at most every 3 days |
| Anything that lasts 45 minutes | `health-watch` | AI session writes a diagnosis | See below |

```
self-heal ───── every 3 min ──> restart ──> gave up ─┐
netns-repair ── every 2 min                          │
health-watch ── every 15 min ──> still there after 45 min ──> ai-handoff ──> AI session ──> report
update-containers ── Sunday      known issue? duplicate? limit? ──> no session                 │
planned-reboot ───── 05:00                                                                     │
repair-queue <── restart requests from an unprivileged agent        notify (ntfy, Telegram) <──┘
```

### Unhealthy containers

```
healthy ──unhealthy──> TROUBLED ──3 restarts did not help──> GAVE_UP
   ^                      │  ^                                  │
   └──1 good hour── WATCHING ┘<────────────healthy──────────────┘
```

`starting` does not count as healthy. Treating it as recovered resets the counter after every restart, which is how endless restart loops begin.

## When the AI is called

`health-watch` hands a problem over once it has lasted 45 minutes. Then `ai-handoff` looks for reasons not to start a session:

- A line in `known-issues.txt` matches: no session, one reminder per day.
- The same problem was handed over in the last 6 hours.
- Another session is running, or 6 sessions were started today.

The session runs `AI_COMMAND` (default `claude -p --permission-mode plan`) as an unprivileged user in its own systemd unit with a 30-minute limit. Any command that reads a prompt from standard input and prints its answer works.

## Security limits

- **The AI only diagnoses by default.** It runs without root, with `NoNewPrivileges`, and proposes commands for you to run. If you give `AI_USER` more rights, a log line written by an attacker can reach an agent with those rights.
- **Log excerpts leave the server** when `AI_HANDOFF=1`: the last 40 log lines of the affected service go to your AI provider. Logs can contain secrets. The setting is off by default.
- `repair-queue` accepts one action, restart, for targets in `repair-allow.conf` that already run. 6 per hour, 15 minutes between restarts of one target. The queue folder belongs to the agent, so the script does not follow links in it.
- The scripts run as root, because restarting services and containers needs it. Read them before you install them.

## Install

Requires a Linux server with systemd 248 or newer, Docker, bash and Python 3.9 or newer. No Python packages.

```bash
sudo git clone https://github.com/gok8lp/mizar /opt/self-healing-server
cd /opt/self-healing-server
sudo mkdir -p /etc/self-healing-server
sudo cp -n conf/* /etc/self-healing-server/
sudo mv -n /etc/self-healing-server/config.env.example /etc/self-healing-server/config.env
sudo chmod 600 /etc/self-healing-server/config.env
sudo nano /etc/self-healing-server/config.env
```

Look at what it would do. A dry run works on a copy of the state and changes nothing:

```bash
sudo bin/self-heal --dry-run
sudo bin/health-watch --dry-run
sudo bin/planned-reboot --dry-run
```

Then turn on the parts you want:

```bash
sudo cp systemd/* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now self-heal.timer health-watch.timer
sudo bin/notify --level INFO "Test message"
```

Optional parts:

| Part | Enable | Needs |
| --- | --- | --- |
| VPN network repair | `netns-repair.timer` | `VPN_CONTAINER` |
| Container updates | `update-containers.timer` | [Cup](https://github.com/sergi0g/cup) at `CUP_URL`; fill `update-notify-only` first |
| Night reboot | `planned-reboot.timer planned-reboot-report.service` | `REBOOT_BLOCKERS`; a root disk that unlocks without a password |
| AI diagnosis | `ai-handoff.timer` | `AI_HANDOFF=1`, `AI_USER` signed in to its AI tool, `AI_PATH` |
| Restart queue | `repair-queue.path` | `repair-allow.conf` and the folders below |

```bash
# agent = the account that may ask for restarts
sudo install -d -o agent -g agent /var/lib/self-healing-queue/repair /var/lib/self-healing-queue/result
echo '{"type":"container","name":"whoami","action":"restart","reason":"no answer on port 80"}' > /var/lib/self-healing-queue/repair/1.json
```

### Skip jobs that need the VPN

A job that depends on another container should be skipped while that container is down, not fail and cause its own alarm:

```ini
# /etc/systemd/system/my-job.service.d/vpn.conf
[Service]
ExecCondition=/opt/self-healing-server/bin/container-ready gluetun %n
```

### Kernel hangs

No script helps when the kernel hangs. Set `RuntimeWatchdogSec=60` in `/etc/systemd/system.conf` and check that `/sys/class/watchdog/watchdog0/state` says `active`. If there is no such device, your distribution may block the watchdog driver of your board; loading it with a small `modprobe` service works where `/etc/modules-load.d` is ignored because of the blocklist.

## Looking inside

| Question | Command |
| --- | --- |
| State of an unhealthy container | `sudo cat /var/lib/self-healing-server/health-<name>` |
| Result of the last updates | `sudo cat /var/lib/self-healing-server/last-update.json` |
| Allow an image again after a rollback | delete its line in `/etc/self-healing-server/update-hold` |
| Mute a known problem | add `2026-01-31 :: regex :: note` to `known-issues.txt` |
| All messages | `sudo cat /var/lib/self-healing-server/notifications.log` |

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests run the real scripts against fake `docker` and `systemctl` commands and move the clock, for example through a nine-hour outage.

This repository is a generalized version of the scripts on my own server, with the names and paths of that machine replaced by a configuration file.

## License

MIT
