"""scripts/preflight.sh: what the Sunday run needs on the Mac (Tailscale and the two ssh tunnels to the homelab server's
databases: mip on 127.0.0.1:15434 and dk-rag on 127.0.0.1:15433) is checked first, Tailscale is started if missing (the
tunnels are only checked), and what stays down is reported with a macOS notification (once a day). Docker is not needed
and never touched. Run against stand-in `tailscale`, `docker`, `open`, `lsof` and `osascript` programs: nothing here
touches the real ones."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "preflight.sh"

TAILSCALE = '#!/bin/bash\n[ -f "$STUB/ts_up" ]\n'
DOCKER = '#!/bin/bash\necho "docker $*" >>"$STUB/calls"\nexit 1\n'  # must never be called: the Mac runs no database
OPEN = """#!/bin/bash
echo "open $*" >>"$STUB/calls"
[ "$2" = Tailscale ] && [ -f "$STUB/open_starts_ts" ] && touch "$STUB/ts_up"
exit 0
"""
# `lsof -nP -iTCP:<port> -sTCP:LISTEN`: a listener exists when the matching flag file does (ports 15434 mip, 15433 rag)
LSOF = """#!/bin/bash
echo "lsof $*" >>"$STUB/lsof_calls"
for a in "$@"; do
  case "$a" in
    -iTCP:15434) [ -f "$STUB/mip_tunnel_up" ]; exit ;;
    -iTCP:15433) [ -f "$STUB/rag_tunnel_up" ]; exit ;;
    -iTCP:*) [ -f "$STUB/other_port_up" ]; exit ;;
  esac
done
exit 1
"""
OSASCRIPT = '#!/bin/bash\necho "$*" >>"$STUB/notifications"\n'


@pytest.fixture
def mac(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    stand_ins = (("tailscale", TAILSCALE), ("docker", DOCKER), ("open", OPEN), ("lsof", LSOF), ("osascript", OSASCRIPT))
    for name, body in stand_ins:
        f = stub / name
        f.write_text(body)
        f.chmod(0o755)
    state = tmp_path / "state"
    env = {"PATH": f"{stub}:/usr/bin:/bin", "STUB": str(stub), "PREFLIGHT_WAIT": "1", "PREFLIGHT_POLL": "0.1",
           "PREFLIGHT_STATE": str(state), "HOME": str(tmp_path)}  # fmt: skip

    def run(**extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(SCRIPT)], env={**env, **extra}, capture_output=True, text=True, timeout=60,
                              check=False)  # fmt: skip

    def have(*flags: str) -> None:
        for f in flags:
            (stub / f).touch()

    def read(name: str) -> str:
        p = stub / name
        return p.read_text() if p.exists() else ""

    return run, have, read, state


def test_everything_up_starts_nothing_and_says_nothing(mac):
    run, have, read, _ = mac
    have("ts_up", "mip_tunnel_up", "rag_tunnel_up")
    r = run()
    assert r.returncode == 0 and "preflight ok" in r.stdout
    assert read("calls") == "" and read("notifications") == ""
    assert "-iTCP:15434" in read("lsof_calls") and "-iTCP:15433" in read("lsof_calls")  # both tunnel ports are checked


def test_a_stopped_tailscale_is_started_and_waited_for(mac):
    run, have, read, _ = mac
    have("open_starts_ts", "mip_tunnel_up", "rag_tunnel_up")  # opening the app brings it up
    r = run()
    assert r.returncode == 0 and "preflight ok" in r.stdout
    assert read("calls").strip() == "open -ga Tailscale" and read("notifications") == ""


def test_docker_is_never_started_or_asked_about(mac):
    run, have, read, _ = mac
    have("ts_up", "mip_tunnel_up", "rag_tunnel_up")  # no database runs on the Mac: nothing to start, nothing to check
    r = run()
    assert r.returncode == 0 and "docker" not in read("calls") and "Docker" not in read("calls")


def test_what_stays_down_is_reported_once_a_day_and_blocks_the_run(mac):
    run, have, read, state = mac
    have("mip_tunnel_up", "rag_tunnel_up")  # Tailscale stays off and opening it does nothing
    first = run()
    assert first.returncode == 1 and "Tailscale is not connected" in first.stdout
    notes = read("notifications")
    assert "DK Intelligence" in notes and "Tailscale is not connected" in notes and "retries every hour" in notes
    assert (state / ".preflight_notified").exists()
    second = run()  # the same day: still blocked, but no second notification
    assert second.returncode == 1 and read("notifications") == notes


def test_every_missing_piece_is_named(mac):
    run, _, read, _ = mac
    r = run()  # nothing is up and nothing can be started
    assert r.returncode == 1
    for piece in ("Tailscale is not connected", "tunnel to the server's mip database",
                  "tunnel to the server's dk-rag database"):  # fmt: skip
        assert piece in r.stdout
    assert "mip database" in read("notifications")


def test_a_down_mip_tunnel_blocks_the_run_names_the_port_and_is_not_started(mac):
    run, have, read, _ = mac
    have("ts_up", "rag_tunnel_up")  # everything but the tunnel to the server's mip
    r = run()
    assert r.returncode == 1
    assert "tunnel to the server's mip database is not listening on 127.0.0.1:15434" in r.stdout
    assert "launchctl kickstart" in r.stdout and "com.dhakakacchi.homelab-tunnel" in r.stdout
    assert "dk-rag" not in r.stdout  # the other tunnel is fine and not blamed
    assert "mip database" in read("notifications") and read("calls") == ""  # reported, and nothing was started


def test_a_down_dk_rag_tunnel_blocks_the_run_and_does_not_blame_mip(mac):
    run, have, read, _ = mac
    have("ts_up", "mip_tunnel_up")
    r = run()
    assert r.returncode == 1
    assert "tunnel to the server's dk-rag database is not listening on 127.0.0.1:15433" in r.stdout
    assert "mip database" not in r.stdout and read("calls") == ""


def test_the_mip_port_can_be_overridden_to_prove_a_closed_port_is_caught(mac):
    run, have, _, _ = mac
    have("ts_up", "mip_tunnel_up", "rag_tunnel_up")  # the real mip port is open, the overridden one is not
    r = run(PREFLIGHT_MIP_PORT="59999")
    assert r.returncode == 1 and "mip database is not listening on 127.0.0.1:59999" in r.stdout


def test_the_weekly_script_calls_preflight_only_once_a_run_is_due_and_keeps_its_exit_code():
    weekly = (SCRIPT.parent / "weekly.sh").read_text()
    due = weekly.index('"this week: DUE"')
    assert due < weekly.index("bash scripts/preflight.sh") < weekly.index("caffeinate -is")
    assert "exit 75" in weekly and os.access(SCRIPT, os.X_OK)
