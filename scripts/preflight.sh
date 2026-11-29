#!/usr/bin/env bash
# What the Sunday run needs on this Mac, checked BEFORE it starts (called by scripts/weekly.sh once a run is due):
#   Tailscale connected (the run reaches the VPS through it) and the two ssh tunnels to the homelab server's databases,
#   both from the launchd agent com.dhakakacchi.homelab-tunnel: 127.0.0.1:15434 -> the market database `mip` (the
#   market snapshot reads it) and 127.0.0.1:15433 -> the knowledge-pack database `rag`. Nothing runs in Docker on this
#   Mac any more (mip moved to the server in M4.9, dk-rag in M4.4), so Docker is not checked and no container is started.
#   Tailscale is started if possible and waited for; the tunnels are only checked, not started.
#   If something stays down: a macOS notification (at most once a day) and exit 1; the run does NOT start, and launchd
#   tries again at the next hour. A run that started without them would fail or quietly skip steps (2026-10-25).
# Not Telegram: the bot token lives on the VPS only (CLAUDE.md rule 4), and with Tailscale down the VPS is unreachable.
# Knobs (tests): PREFLIGHT_MIP_PORT / PREFLIGHT_RAG_PORT tunnel ports to check (default 15434 / 15433), PREFLIGHT_WAIT seconds to wait per piece (default 90), PREFLIGHT_POLL seconds between looks (default 3),
#   PREFLIGHT_STATE folder for the once-a-day notification marker (default data/logs).
set -uo pipefail
WAIT="${PREFLIGHT_WAIT:-90}"
POLL="${PREFLIGHT_POLL:-3}"
STATE="${PREFLIGHT_STATE:-data/logs}"
problems=()

tailscale_ok() { tailscale status >/dev/null 2>&1; }
RAG_TUNNEL_PORT="${PREFLIGHT_RAG_PORT:-15433}"
MIP_TUNNEL_PORT="${PREFLIGHT_MIP_PORT:-15434}"
tunnel_ok() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; } # ssh -L 127.0.0.1:<port> -> a database on the server
wait_for() { # poll a check until it passes or WAIT seconds have gone by
  local end=$((SECONDS + WAIT))
  while true; do
    "$@" && return 0
    ((SECONDS >= end)) && return 1
    sleep "$POLL"
  done
}

if ! tailscale_ok; then
  echo "preflight: Tailscale is not connected; opening it"
  open -ga Tailscale >/dev/null 2>&1 || true
  wait_for tailscale_ok || problems+=("Tailscale is not connected")
fi
for pair in "$MIP_TUNNEL_PORT:mip" "$RAG_TUNNEL_PORT:dk-rag"; do
  port="${pair%%:*}"; name="${pair#*:}"
  if ! tunnel_ok "$port"; then
    wait_for tunnel_ok "$port" || problems+=("the tunnel to the server's $name database is not listening on 127.0.0.1:$port (restart it: launchctl kickstart -k gui/$(id -u)/com.dhakakacchi.homelab-tunnel)")
  fi
done

if [ ${#problems[@]} -gt 0 ]; then
  msg=$(IFS=';'; echo "${problems[*]}")
  echo "preflight FAILED: ${msg//;/; }"
  today=$(date +%F)
  mark="$STATE/.preflight_notified"
  if [ "$(cat "$mark" 2>/dev/null)" != "$today" ]; then
    osascript -e "display notification \"${msg//;/; }. Sunday training waits and retries every hour.\" with title \"DK Intelligence\"" >/dev/null 2>&1 || true
    mkdir -p "$STATE" && echo "$today" >"$mark"
  fi
  exit 1
fi
echo "preflight ok: Tailscale and the tunnels to the server's mip and dk-rag databases are up"
