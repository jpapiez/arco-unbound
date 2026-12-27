#!/bin/bash
# apply-web-seeds.sh — the web-interface seeds, in order, from ONE Type=simple unit.
#
# They used to be three ExecStart= lines of a Type=oneshot unit (arco-console-filters.service), because
# only oneshot allows more than one ExecStart. The price of that shape: multi-user.target is ordered
# after every service it wants, and a oneshot counts as "started" only when it has EXITED -- so the
# 20-odd seconds this spends polling for Moonraker held "Startup finished" for the whole boot, on every
# boot. Measured 2026-09-05: 22.9 s of the 82 s to multi-user.target, on a printer that had nothing to
# seed. A Type=simple unit is "started" the moment it forks, and its single ExecStart is this script.
#
# Steps, in order:
#   1. the guard repair (see below) -- before anything waits for Moonraker
#   2. the old console filter OUT: Arco Unbound has no module whose log noise needs hiding, so the
#      filter the earlier kit seeded (id arco-unleashed-phrozen-noise) is removed from Mainsail and Fluidd
#      where it is still present. Only that id -- every filter of the owner's own stays.
#   3. the macro groups (apply-macro-groups.py)
#   4. the Fluidd runout card (only on an untouched dashboard)
# The macro groups decide nothing about the unit's result; every step is best-effort.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

# ── the way in for a printer whose guards were truncated ─────────────────────────────────────────
# This has nothing to do with the web interfaces, and it is here on purpose. A power-cycle can leave the
# klipper drop-ins present and 0 bytes long (commit=120), which takes out the only root-privileged
# ExecStartPre and with it the ability to install anything -- including a unit that would repair it.
# What still runs is this file, because its unit is a FULL unit file, runs as root, and calls a script
# from the kit clone: a normal update therefore changes what it does, and that is the only lever that
# reaches a machine already in that state. It runs BEFORE the Moonraker wait below so a printer whose
# Moonraker never comes up is still repaired, and it can never take this script down with it.
# --detach: repair-guards.sh hands the long part to systemd and returns.
[ -f "$DIR/repair-guards.sh" ] && bash "$DIR/repair-guards.sh" --detach || true

API=http://127.0.0.1:7125

# Wait for Moonraker. Two minutes is generous; on a first boot Moonraker is up long before that, and if
# it never comes the seeds are simply skipped this boot -- nothing here is urgent.
for _ in $(seq 1 60); do
  curl -fsS --max-time 3 "$API/server/info" >/dev/null 2>&1 && break
  sleep 2
done
if ! curl -fsS --max-time 3 "$API/server/info" >/dev/null 2>&1; then
  echo "[web-seeds] Moonraker did not answer — nothing seeded"
  exit 0
fi

# ── 2. the withdrawn console filter ─────────────────────────────────────────────────────────────────
# Removed by its id only. If the owner switched it off or edited it, it is still the kit's entry and
# still filters nothing that exists any more, so it goes either way; a filter with any other id is
# never looked at.
/usr/bin/python3 - "$API" <<'PY' || true
import json, sys, urllib.request

api = sys.argv[1]
FID = "arco-unleashed-phrozen-noise"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(api + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def get(ns, key):
    try:
        return call("GET", "/server/database/item?namespace=%s&key=%s" % (ns, key))["result"]["value"]
    except Exception:
        return None


def put(ns, key, value):
    call("POST", "/server/database/item", {"namespace": ns, "key": key, "value": value})


# Mainsail keeps a dict keyed by id: {id: {name, bool, regex}}
cur = get("mainsail", "console.consolefilters")
if isinstance(cur, dict) and FID in cur:
    cur = dict(cur)
    cur.pop(FID)
    put("mainsail", "console.consolefilters", cur)
    print("[web-seeds] mainsail: removed the old console filter %s" % FID)

# Fluidd keeps a list: [{id, enabled, name, type, value}]
cur = get("fluidd", "console.consoleFilters")
if isinstance(cur, list) and any(isinstance(f, dict) and f.get("id") == FID for f in cur):
    put("fluidd", "console.consoleFilters",
        [f for f in cur if not (isinstance(f, dict) and f.get("id") == FID)])
    print("[web-seeds] fluidd: removed the old console filter %s" % FID)
PY

# ── 3. macro groups, 4. Fluidd card ─────────────────────────────────────────────────────────────────
/usr/bin/python3 "$DIR/apply-macro-groups.py" || true
# The Fluidd card seed (--seed) refuses the moment a layout exists, so it only ever fills an untouched dashboard.
/usr/bin/python3 "$DIR/../theme/fluidd/show-runout-card.py" --seed || true
exit 0
