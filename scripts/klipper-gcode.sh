#!/bin/bash
# klipper-gcode.sh — send ONE line of G-code to Klipper through Moonraker and print what Klipper answered.
#
#   bash klipper-gcode.sh [--timeout S] 'ARCO_AMS_STATUS'
#   bash klipper-gcode.sh 'ARCO_AMS_REFILL ENABLE=1'
#
# Exit status: 0 = Klipper ran it, 1 = Klipper refused it (its error is printed), 2 = Moonraker or Klipper
# is not reachable / not ready (nothing was sent).
#
# How the answer is collected: POST /printer/gcode/script only says "ok" -- the text a command prints with
# respond_info goes to the console, not into that reply. So the console's own store (/server/gcode_store)
# is read afterwards and every response that arrived since just before the request is printed. Same host,
# same clock, so the time stamps compare. Uses http://127.0.0.1:7125 (a trusted client in moonraker.conf);
# MOONRAKER_URL overrides it. Python stdlib only.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail

TIMEOUT=120
while [ $# -gt 0 ]; do
  case "$1" in
    --timeout) TIMEOUT="${2:-120}"; shift 2;;
    -h|--help) sed -n 2,13p "$0"; exit 0;;
    --) shift; break;;
    *) break;;
  esac
done
[ $# -ge 1 ] && [ -n "$1" ] || { echo "usage: bash klipper-gcode.sh [--timeout S] 'G-CODE LINE'" >&2; exit 2; }

exec python3 - "$TIMEOUT" "$*" <<'PY'
import json, os, sys, time, urllib.error, urllib.request

timeout, script = float(sys.argv[1]), sys.argv[2]
base = os.environ.get('MOONRAKER_URL', 'http://127.0.0.1:7125').rstrip('/')

def call(path, body=None, t=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data,
                                 headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=t) as r:
        return json.load(r).get('result')

try:
    info = call('/server/info', t=5)
except Exception as e:
    print('Moonraker is not answering on %s (%s)' % (base, e))
    sys.exit(2)
if info.get('klippy_state') != 'ready':
    print('Klipper is not ready (state: %s) - nothing sent.' % info.get('klippy_state'))
    sys.exit(2)

start = time.time() - 0.5
rc, err = 0, None
try:
    call('/printer/gcode/script', {'script': script}, t=timeout)
except urllib.error.HTTPError as e:
    rc = 1
    try:
        err = json.load(e).get('error', {}).get('message')
    except Exception:
        err = str(e)
except Exception as e:
    print('no answer within %.0f s (%s) - the command may still be running.' % (timeout, e))
    sys.exit(2)

time.sleep(0.3)                     # let the last respond_info reach the store
try:
    store = call('/server/gcode_store?count=200').get('gcode_store', [])
except Exception:
    store = []
shown = []
for item in store:
    if item.get('time', 0) >= start and item.get('type') == 'response':
        msg = item.get('message', '')
        msg = msg[3:] if msg.startswith('// ') else msg
        shown.append(msg)
        print(msg)
if rc and err and not any(err in m for m in shown):   # Klipper's "!! ..." usually is in the store already
    print('Error: %s' % err)
sys.exit(rc)
PY
