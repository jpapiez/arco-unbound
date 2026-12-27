#!/bin/bash
# emergency-repair.sh — one action for "something broke".
#
# The printer normally repairs itself: klipper.service runs idempotent ExecStartPre guards, so a Klipper
# update, a Moonraker "hard recover" or a reboot heals before klippy imports anything. This is for the
# times that was not enough — and for the things no guard covers.
#
# It deliberately does NOT ask what went wrong. Somebody whose printer just stopped working does not
# know whether it was a Klipper update, a Moonraker update or a "hard recover", and making them diagnose
# before they may repair is the wrong burden at the worst moment. Every step here is idempotent and
# check-first, so running all of them is always safe and a healthy printer is a no-op.
#
# What it covers beyond the guards:
#   * [arco_mcu_timing] missing from AddOn.cfg — without it the MCU timing widening is never applied and
#     homing can fail with "Timer too close", with nothing pointing at the cause.
#   * root-owned files in ~/klipper or ~/moonraker — Moonraker runs as the printer user, so it cannot
#     write git refs and every update fails with "Git Command 'fetch origin --prune' failed", while the
#     repository itself looks perfectly healthy. This one cost a real diagnosis session.
#
# Usage:  bash emergency-repair.sh [--no-restart]
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
# The owner's home, derived from where the kit lives -- not $HOME, which is /root under sudo.
AHOME="$(dirname "$(cd "$DIR/.." && pwd)")"
KL="${ARCO_KLIPPER:-$AHOME/klipper}"
MR="${ARCO_MOONRAKER:-$AHOME/moonraker}"
CFG="${ARCO_CONFIG:-$AHOME/printer_data/config}"
RESTART=1
[ "${1:-}" = "--no-restart" ] && RESTART=0

FIXED=0
step(){ printf '\n>> %s\n' "$*"; }
fixed(){ FIXED=$((FIXED+1)); printf '   FIXED: %s\n' "$*"; }
okay(){ printf '   ok: %s\n' "$*"; }
warn(){ printf '   WARN: %s\n' "$*"; }
# Sub-scripts do their own repairs, so the summary has to hear about them or it lies: a run where
# apply-arco-extras.sh reinstalled a module and declared its config section would still have ended with
# "Nothing needed repairing", because only this script's own steps incremented the counter.
CHANGE_MARKERS='installed/updated|declared \[|replaced by the kit|removed klippy/extras|added the Arco Unbound update console'
run(){
  [ -f "$DIR/$1" ] || { warn "$1 not found next to this script"; return; }
  local out; out="$(bash "$DIR/$1" "${@:2}" 2>&1)"
  printf '%s\n' "$out" | sed 's/^/   /'
  if printf '%s\n' "$out" | grep -qE "$CHANGE_MARKERS"; then FIXED=$((FIXED+1)); fi
}

echo "=============================================================="
echo "  Arco Unbound — emergency repair"
echo "  Safe to run at any time; on a healthy printer it changes nothing."
echo "=============================================================="

step "1/4  Our Klipper modules (arco_ams, arco_mcu_timing, ...) — reinstall whatever is missing"
run apply-arco-extras.sh "$KL"

step "2/4  MCU timing declaration in AddOn.cfg"
# The extra only runs when the config asks for it. A config restored from an older backup, or an
# AddOn.cfg edited by hand, can silently drop the section — and with it the timing widening.
if [ ! -f "$CFG/AddOn.cfg" ]; then
  warn "no AddOn.cfg at $CFG — skipped"
elif grep -qs '^\[arco_mcu_timing\]' "$CFG"/*.cfg "$DIR"/../config/*.cfg; then
  # anywhere counts -- a second copy of the section would be a duplicate-section config error
  okay "[arco_mcu_timing] present"
else
  cat >> "$CFG/AddOn.cfg" <<'EOF'

# -----------------------------------------------------------------------------
# MCU host timing (re-added by emergency-repair). Without this section the timing
# widening is never applied and homing can fail with "Timer too close".
# ARCO_MCU_TIMING reports the values actually in effect.
# -----------------------------------------------------------------------------
[arco_mcu_timing]
EOF
  fixed "added [arco_mcu_timing] to AddOn.cfg"
fi

step "3/4  Repository ownership — the reason 'update Moonraker' can fail"
# The repositories belong to the printer user, never to whoever runs this: under `sudo unbound` that is
# root, and handing Klipper and Moonraker to root is the very failure this step repairs. So the owner is
# the one of the home the kit lives in, else the user behind sudo; root is never the answer.
OWN_U="$(stat -c %U "$AHOME" 2>/dev/null)"
[ -n "$OWN_U" ] && [ "$OWN_U" != root ] && [ "$OWN_U" != UNKNOWN ] || OWN_U="${SUDO_USER:-}"
[ "$OWN_U" = root ] && OWN_U=""
[ -n "$OWN_U" ] || { [ "$(id -u)" != 0 ] && OWN_U="$(id -un)"; }
OWN_G="$( [ -n "$OWN_U" ] && id -gn "$OWN_U" 2>/dev/null)"
for repo in "$KL" "$MR"; do
  [ -d "$repo" ] || continue
  name=$(basename "$repo")
  if [ -z "$OWN_U" ] || [ -z "$OWN_G" ]; then
    warn "$name: cannot tell which user the printer runs as (the home $AHOME belongs to root) — skipped"
    continue
  fi
  n=$(find "$repo" ! -user "$OWN_U" 2>/dev/null | wc -l)
  if [ "$n" = 0 ]; then
    okay "$name owned correctly"
  elif chown -R "$OWN_U:$OWN_G" "$repo" 2>/dev/null \
    || sudo -n chown -R "$OWN_U:$OWN_G" "$repo" 2>/dev/null; then
    fixed "$name: $n files did not belong to $OWN_U — its update button would have failed"
  else
    warn "$name: $n files do not belong to $OWN_U and this needs root. Run:"
    warn "  sudo chown -R $OWN_U:$OWN_G $repo"
  fi
done

step "4/4  Restart and check"
if [ "$RESTART" = 1 ]; then
  sudo -n systemctl restart klipper 2>/dev/null || sudo systemctl restart klipper 2>/dev/null \
    || warn "could not restart klipper — do it by hand: sudo systemctl restart klipper"
  sleep 12
fi
state=$(curl -s --max-time 10 http://127.0.0.1:7125/printer/info 2>/dev/null \
        | sed -n 's/.*"state":"\([a-z]*\)".*/\1/p')
msg=$(curl -s --max-time 10 http://127.0.0.1:7125/printer/info 2>/dev/null \
        | sed -n 's/.*"state_message":"\([^"]*\)".*/\1/p')

echo
echo "=============================================================="
if [ "$FIXED" = 0 ]; then
  echo "  Nothing needed repairing."
else
  echo "  Repaired $FIXED item(s)."
fi
case "$state" in
  ready)   echo "  Klipper: ready — ${msg:-Printer is ready}";;
  "")      echo "  Klipper: no answer from Moonraker on :7125. Check: systemctl status klipper moonraker";;
  *)       echo "  Klipper: $state — ${msg:-see klippy.log}"
           echo "  If it still refuses to start, the message in Mainsail names the section it choked on."
           echo "  The self-heal guards can be checked from the setup menu (unbound > guards), or with:"
           echo "      bash $DIR/check-guards.sh";;
esac
echo "=============================================================="
