import datetime
import os
import time

T0 = 1_800_000_000


def restarts(world, name):
    return sum(a.startswith("docker restart") and a.endswith(name) for a in world.actions)


def test_gives_up_during_a_long_outage(world):
    world.container("vpn", health="unhealthy")
    for t in range(T0, T0 + 5 * 3600, 300):                      # five hours, every 5 minutes
        world.run("self-heal", now=t)
    assert restarts(world, "vpn") == 3
    assert sum("restarts did not help" in m for m in world.messages) == 1
    assert (world.state / "health-vpn").read_text().startswith("GAVE_UP 3")
    for t in range(T0 + 5 * 3600, T0 + 9 * 3600, 300):           # one quiet retry 6 hours after giving up
        world.run("self-heal", now=t)
    assert restarts(world, "vpn") == 4


def test_counter_survives_a_short_recovery(world):
    world.container("app", health="unhealthy")
    world.run("self-heal", now=T0)
    world.run("self-heal", now=T0 + 600)
    assert restarts(world, "app") == 1
    world.container("app", health="starting")                    # starting is not healthy
    world.run("self-heal", now=T0 + 700)
    assert (world.state / "health-app").read_text().startswith("TROUBLED 1")
    world.container("app", health="healthy")
    world.run("self-heal", now=T0 + 800)
    world.container("app", health="unhealthy")
    world.run("self-heal", now=T0 + 900)
    assert (world.state / "health-app").read_text().startswith("TROUBLED 1")
    world.container("app", health="healthy")
    world.run("self-heal", now=T0 + 1000)
    world.run("self-heal", now=T0 + 1000 + 3600)
    assert not (world.state / "health-app").exists()


def test_crashed_containers(world):
    world.container("crashed", running="false", exit="1")
    world.container("finished", running="false", exit="0")
    world.container("manual", running="false", exit="1", policy="no")
    world.container("parked", running="false", exit="1")
    (world.conf / "intentionally-stopped").write_text("parked\n")
    world.run("self-heal", now=T0)
    assert world.actions == ["docker start crashed"]


def test_down_service_is_restarted(world):
    world.config(CRITICAL_SERVICES="docker tunnel")
    world.write("active", "docker\n")
    world.run("self-heal", now=T0)
    assert world.actions == ["systemctl restart tunnel"]
    assert "restart FAILED" in world.messages[0]


def test_disk_forecast(world):
    gb = 1048576
    for hour in range(0, 9):
        world.write("df", f"header\n/dev/sda1 {(500 + 10 * hour) * gb} {(200 - 10 * hour) * gb} 75% /data\n")
        world.run("self-heal", now=T0 + hour * 3600)
    assert sum("/data will be full in about" in m for m in world.messages) == 1
    assert "240 GB per day" in world.messages[0]


def test_dry_run_changes_nothing(world):
    world.container("app", health="unhealthy")
    world.container("crashed", running="false", exit="1")
    world.run("self-heal", now=T0)
    before = {p: p.read_text() for p in world.state.rglob("*") if p.is_file()}
    n = len(world.actions)
    out = world.run("self-heal", "--dry-run", now=T0 + 700).stdout
    assert "would run: docker restart app" in out and "would run: docker start crashed" in out
    assert len(world.actions) == n
    assert before == {p: p.read_text() for p in world.state.rglob("*") if p.is_file()}


def test_netns_repair(world):
    world.config(VPN_CONTAINER="vpn")
    world.container("vpn", health="healthy", started="2027-01-15T07:00:00Z")
    world.container("stale", network="container:idvpn", started="2027-01-15T06:00:00Z")
    world.container("fine", network="container:idvpn", started="2027-01-15T07:01:00Z")
    world.container("other", started="2027-01-15T06:00:00Z")
    world.container("protected", network="container:vpn", started="2027-01-15T06:00:00Z")
    world.container("orphan", network="container:deadbeef", started="2027-01-15T06:00:00Z")
    (world.conf / "never-restart").write_text("protected\n")
    t = int(datetime.datetime(2027, 1, 15, 8, tzinfo=datetime.timezone.utc).timestamp())
    world.run("netns-repair", now=t)
    assert world.actions == ["docker restart -t 30 stale"]
    text = "\n".join(world.messages)
    assert "protected is still in the old" in text and "orphan is attached to a deleted" in text


def test_container_ready(world):
    world.container("vpn", health="healthy")
    assert world.run("container-ready", "vpn").returncode == 0
    world.container("vpn", health="unhealthy")
    assert world.run("container-ready", "vpn").returncode == 1
    assert world.run("container-ready", "missing").returncode == 1


def test_planned_reboot_decisions(world):
    required, uptime = world.dir / "reboot-required", world.dir / "uptime"
    uptime.write_text("200000.0 1.0\n")
    world.config(REBOOT_REQUIRED_FILE=required, UPTIME_FILE=uptime, REBOOT_BLOCKERS="backup.service",
                 AFTER_REBOOT_WAIT="0")
    assert "no reboot required" in world.run("planned-reboot").stdout
    required.write_text("")
    world.write("active", "backup.service\n")
    assert "backup.service is running" in world.run("planned-reboot").stdout
    world.write("active", "")
    assert "would reboot now" in world.run("planned-reboot", "--dry-run").stdout
    assert world.actions == []
    world.run("planned-reboot")
    assert len(world.actions) == 1 and world.actions[0].startswith("shutdown -r +1")
    world.run("planned-reboot", "--after")
    assert "Planned reboot finished" in world.messages[-1]
    assert "loop protection" in world.run("planned-reboot").stdout
    old = time.time() - 4 * 86400
    os.utime(world.state / "reboot-done", (old, old))
    uptime.write_text("3600.0 1.0\n")
    assert "less than one day" in world.run("planned-reboot").stdout
