#!/usr/bin/env bash
# kill_node.sh — simulate a node crash by killing the process listening on its address.
#
# Each server/player listens on its own (ip, port): the server defaults to
# 127.0.0.1:9000, and a player to the 127.0.0.x address it was started with on the
# default player port 8765. We kill with SIGKILL (-9) on purpose: the node dies
# WITHOUT sending a clean LEAVE_ROOM, which is exactly what lets us demo failure
# detection — the other players notice the dropped websocket connection / ping
# timeout and run a Bully election to pick a new host.
#
# Usage:
#   scripts/kill_node.sh 9000             # kill whatever listens on TCP :9000 (the server)
#   scripts/kill_node.sh 127.0.0.2:8765   # kill the player at that exact address
#   scripts/kill_node.sh 127.0.0.2        # same, assuming the default player port 8765
set -euo pipefail

PLAYER_PORT=8765

target="${1:-}"
if [ -z "$target" ]; then
  echo "usage: $0 <port | ip:port | ip>" >&2
  exit 2
fi

# Turn the target into an lsof internet-address selector.
if [[ "$target" == *:* ]]; then
  selector="@${target}"                 # ip:port, the exact node
elif [[ "$target" =~ ^[0-9]+$ ]]; then
  selector=":${target}"                 # bare port on any ip
else
  selector="@${target}:${PLAYER_PORT}"  # bare ip, assume the default player port
fi

pids="$(lsof -nP -iTCP"${selector}" -sTCP:LISTEN -t || true)"
if [ -z "$pids" ]; then
  echo "no node is listening on ${target}" >&2
  exit 1
fi

echo "killing node(s) on ${target}: $(echo "$pids" | tr '\n' ' ')"
# shellcheck disable=SC2086
kill -9 $pids
echo "done — watch the other players' logs in logs/ for the re-election"
