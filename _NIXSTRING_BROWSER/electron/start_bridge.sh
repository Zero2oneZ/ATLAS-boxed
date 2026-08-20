#!/usr/bin/env bash
# start_bridge.sh — Launch Electron + CDP bridge for /yabs (robust v2)
#
# Environment:
#   TARGET_URL    — URL to load (default http://localhost:7000/yabs)
#   CDP_PORT      — Chrome DevTools port (default 9222)
#   BRIDGE_PORT   — HTTP bridge port (default 7930)
#   NO_PANEL      — set to skip opening the Claude Bridge panel

set -euo pipefail

cd "$(dirname "$0")"

TARGET="${TARGET_URL:-http://localhost:7000/dashboard}"
CDP_PORT="${CDP_PORT:-9222}"
BRIDGE_PORT="${BRIDGE_PORT:-7930}"
ELECTRON_DIR="$(pwd)"
LOG="/tmp/yabs_bridge.log"
PIDFILE="/tmp/yabs_bridge_pids.txt"

echo "[launch] YABS bridge robust launcher"

# ── Cleanup stale processes ────────────────────────────────────────────────
if [[ -f "$PIDFILE" ]]; then
  while read -r pid; do
    kill "$pid" 2>/dev/null || true
  done < "$PIDFILE"
  rm -f "$PIDFILE"
fi
# Also kill any lingering yabs_bridge_daemon or electron on our ports
fuser -k "$BRIDGE_PORT"/tcp 2>/dev/null || true
fuser -k "$CDP_PORT"/tcp 2>/dev/null || true
sleep 1

# ── Launch main Electron with CDP ──────────────────────────────────────────
export TARGET_URL="$TARGET"
export DISABLE_YABS_BRIDGE="1"
export ELECTRON_ENABLE_LOGGING=1

nohup /run/current-system/sw/bin/nix shell nixpkgs#electron --command electron . \
  --no-sandbox \
  --remote-debugging-port="$CDP_PORT" \
  --remote-debugging-address=127.0.0.1 \
  > "$LOG" 2>&1 &
ELECTRON_PID=$!
echo "$ELECTRON_PID" >> "$PIDFILE"
echo "[launch] Electron PID $ELECTRON_PID (CDP :$CDP_PORT)"

# ── Wait for CDP ───────────────────────────────────────────────────────────
echo -n "[launch] waiting for CDP..."
for i in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:$CDP_PORT/json/list" > /dev/null 2>&1; then
    echo " OK"
    break
  fi
  sleep 0.5
  echo -n "."
done
if ! curl -sf "http://127.0.0.1:$CDP_PORT/json/list" > /dev/null 2>&1; then
  echo " FAILED"
  echo "[launch] ERROR: CDP never came up on port $CDP_PORT"
  echo "[launch] Check $LOG for Electron errors"
  exit 1
fi

# ── Launch bridge daemon ───────────────────────────────────────────────────
echo "[launch] Starting bridge daemon..."
nohup node yabs_bridge_daemon.js "$TARGET" > "$LOG" 2>&1 &
DAEMON_PID=$!
echo "$DAEMON_PID" >> "$PIDFILE"
echo "[launch] Bridge daemon PID $DAEMON_PID (HTTP :$BRIDGE_PORT)"

# ── Wait for bridge HTTP ────────────────────────────────────────────────────
echo -n "[launch] waiting for bridge..."
for i in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:$BRIDGE_PORT/state" > /dev/null 2>&1; then
    echo " OK"
    break
  fi
  sleep 0.5
  echo -n "."
done
if ! curl -sf "http://127.0.0.1:$BRIDGE_PORT/state" > /dev/null 2>&1; then
  echo " FAILED"
  echo "[launch] ERROR: Bridge daemon never came up on port $BRIDGE_PORT"
  exit 1
fi

# ── Open panel (optional) ──────────────────────────────────────────────────
if [[ -z "${NO_PANEL:-}" ]]; then
  echo "[launch] Opening Claude Bridge panel..."
  nohup /run/current-system/sw/bin/nix shell nixpkgs#electron --command electron \
    "$ELECTRON_DIR/devtools/claude_panel.html" --no-sandbox > /dev/null 2>&1 &
  PANEL_PID=$!
  echo "$PANEL_PID" >> "$PIDFILE"
  echo "[launch] Panel PID $PANEL_PID"
fi

# ── Health check ─────────────────────────────────────────────────────────────
echo ""
echo "=== YABS Bridge LIVE ==="
echo "  Main browser : http://localhost:$CDP_PORT (CDP)"
echo "  Bridge API   : http://127.0.0.1:$BRIDGE_PORT"
echo "  MCP endpoint : http://127.0.0.1:$BRIDGE_PORT/mcp"
echo "  Panel        : file://$ELECTRON_DIR/devtools/claude_panel.html"
echo "  Log          : $LOG"
echo "  PID file     : $PIDFILE"
echo "========================"
echo ""
echo "Stop all: rm -f $PIDFILE; cat $PIDFILE | xargs kill 2>/dev/null; fuser -k $BRIDGE_PORT/tcp $CDP_PORT/tcp 2>/dev/null"
