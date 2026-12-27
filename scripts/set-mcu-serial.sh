#!/bin/bash
# set-mcu-serial.sh — writes THIS printer's own F407 serial into printer_MCU.cfg, read from the board itself.
#
#   bash set-mcu-serial.sh          # by hand: write the F407 that is connected now (shows what it did)
#   bash set-mcu-serial.sh --auto   # guard 16 (apply-arco-extras.sh), before every klipper start
#
# Every STM32F407 has its own USB serial (the chip id; Klipper is built with CONFIG_USB_SERIAL_NUMBER_CHIPID=y),
# so the /dev/serial/by-id path differs per printer and can never come from a template or another printer.
# The image's printer_MCU.cfg carries a placeholder (...stm32f407xx_CHANGE-your-chip-id-if00), and nothing
# used to replace it: a freshly installed printer stopped at "mcu 'mcu': Unable to connect" until somebody
# ran this by hand (found on the test printer, 2026-11-13).
#
# --auto writes only when the answer is unambiguous, and never touches a setting that works:
#   * the configured [mcu] port exists                     -> nothing to do (also after every later update)
#   * it does not (placeholder, or a config copied from another printer), and exactly ONE F407 with
#     Klipper firmware is connected                        -> that one is written, the old file kept
#   * none (no Klipper firmware on the board yet: flash it, `unbound` -> 1) or several -> it says so and
#     changes nothing; it never guesses
# At boot the board's USB can come up a moment after this guard, so it waits up to ARCO_SERIAL_WAIT seconds
# (default 10) for the configured port or for a candidate. Only the serial line of the [mcu] section is
# edited; [mcu MKS_THR] (/dev/ttyS0) and [mcu rpi] are the same on every Arco and stay as they are. The new
# file is written beside the old one and moved over it in one step (owner and mode stay, also when this runs
# as root): cut short half-way -- a full disk, a power cut -- the old file is still whole.
set -uo pipefail
AUTO=0; [ "${1:-}" = "--auto" ] && AUTO=1
KITDIR="$(cd "$(dirname "$0")/.." && pwd)"
AHOME="$(dirname "$KITDIR")"              # the owner's home, from where the kit lives (not $HOME under sudo)
CFG="${ARCO_MCU_CFG:-$AHOME/printer_data/config/printer_MCU.cfg}"
BYID="${ARCO_BYID_DIR:-/dev/serial/by-id}"
WAIT="${ARCO_SERIAL_WAIT:-10}"
say(){ echo "set-mcu-serial: $*"; }
fail(){ say "$*"; [ "$AUTO" = 1 ] && exit 0; exit 1; }   # as a guard it never stops klipper from starting

[ -f "$CFG" ] || fail "no $CFG -- nothing to set"
current(){ awk '/^\[mcu\][[:space:]]*$/{f=1;next} /^\[/{f=0} f && /^serial[[:space:]]*:/{sub(/^serial[[:space:]]*:[[:space:]]*/,""); sub(/[[:space:]]+$/,""); print; exit}' "$CFG"; }
candidates(){ ls -1 "$BYID"/usb-Klipper_stm32f407xx_* 2>/dev/null; }
CUR="$(current)"

if [ "$AUTO" = 1 ]; then
  [ -n "$CUR" ] && [ -e "$CUR" ] && exit 0
  for _ in $(seq 1 "$WAIT"); do
    [ -n "$CUR" ] && [ -e "$CUR" ] && exit 0
    [ -n "$(candidates)" ] && break
    sleep 1
  done
  [ -n "$CUR" ] && [ -e "$CUR" ] && exit 0
fi

mapfile -t F < <(candidates)
# the configured board among several is this printer's: nothing to choose (2026-11-30; flash_mcus.sh prefers it too)
for c in "${F[@]}"; do
  [ -n "$CUR" ] && [ "$c" = "$CUR" ] && { say "already set: $CUR"; exit 0; }
done
case "${#F[@]}" in
  0) fail "no F407 with Klipper firmware under $BYID -- flash the board first (unbound -> 1), then restart klipper";;
  1) NEW="${F[0]}";;
  *) fail "${#F[@]} F407 boards connected, not choosing one: ${F[*]} -- set the [mcu] serial in $CFG by hand";;
esac
if [ "$NEW" = "$CUR" ]; then say "already set: $NEW"; exit 0; fi

BAK="$CFG.before-serial-$(date +%Y%m%d-%H%M%S)"
cp -p "$CFG" "$BAK" || fail "cannot back up $CFG; nothing changed"
REAL="$(readlink -f "$CFG")"                # a link stays a link; the file it points to is replaced
TMP="$(mktemp "$(dirname "$REAL")/.$(basename "$REAL").XXXXXX")" || fail "cannot write beside $CFG; nothing changed"
rewrite(){
  awk -v new="$NEW" '/^\[mcu\][[:space:]]*$/{f=1;print;next} /^\[/{f=0}
       f && !done && /^serial[[:space:]]*:/{print "serial: " new; done=1; next} {print}' "$REAL" > "$TMP" || return 1
  grep -qxF "serial: $NEW" "$TMP" || return 1
  chmod --reference="$REAL" "$TMP" || return 1
  chown --reference="$REAL" "$TMP" 2>/dev/null || return 1     # otherwise the file would change hands
  sync "$TMP" 2>/dev/null || true
  mv -f "$TMP" "$REAL"
}
rewrite || { rm -f "$TMP"; fail "could not rewrite $CFG; nothing changed (backup $BAK)"; }
say "printer_MCU.cfg [mcu] serial: ${CUR:-<none>} -> $NEW (previous file: $(basename "$BAK"))"
[ "$AUTO" = 1 ] || echo "Now restart the klipper service:  sudo systemctl restart klipper"
exit 0
