#!/bin/bash
# display-menu.sh — the display entries of the `unbound` menu (d): firmware version, re-flash, restart, key click.
#
#   bash display-menu.sh            interactive (what the menu calls)
#   bash display-menu.sh version    print the display firmware versions and the state of the last flash
#   bash display-menu.sh restart    restart the display service (arcoscreen)
#   bash display-menu.sh click on|off|status
#   bash display-menu.sh autoflash on|off|status   on (default): a fresh install or an interrupted flash of its own
#        is finished by itself, another firmware on the panel is only replaced after the question in Mainsail /
#        Fluidd; off: the display is never flashed or asked about by itself (~/.arco-unbound/display-flash.never)
#
# The panel itself is driven by arcoscreen (systemd USER service of mks). Exactly one program writes to the panel
# UART, so nothing here talks to /dev/ttyS1: the version comes from what arcoscreen recorded, flashing goes
# through scripts/display-flash.sh (which stops arcoscreen and takes the panel lock), and settings are changed
# with arcoscreen stopped, because it keeps its settings in memory and would write its own copy back.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
KITDIR="$(cd "$DIR/.." && pwd)"
source "$DIR/_arco-lib.sh"

FWDIR="$KITDIR/firmware/display"
STATE="$HOME/.arco-unbound/display-flash.state"
# Written by arcoscreen when the panel answers its version query (FW_MARKER in arcoscreen/ownfirmware.py). When it
# is missing, the last line of its log is the best there is.
PANEL_VER="$HOME/.config/arcoscreen/display.version"
SETTINGS="$HOME/.config/arcoscreen/ownpanel.json"
LOG="$HOME/arcoscreen.log"

d_version(){
  local kitver="?" st
  [ -f "$FWDIR/VERSION" ] && kitver="$(tr -d '\r\n' < "$FWDIR/VERSION")"
  printf "   Kit ships:       ${CW}%s${C0}" "$kitver"
  if [ -f "$FWDIR/arco-unbound.tft" ]; then
    printf "  (%s)\n" "$(du -h "$FWDIR/arco-unbound.tft" | cut -f1)"
  else
    printf "  ${CY}(firmware file missing: firmware/display/arco-unbound.tft)${C0}\n"
  fi
  if [ -s "$PANEL_VER" ]; then
    printf "   Panel reports:   ${CW}%s${C0}\n" "$(head -1 "$PANEL_VER" | tr -d '\r')"
  else
    local l; l="$(grep -E 'display firmware|HMI version|Unbound display firmware' "$LOG" 2>/dev/null | tail -1)"
    if [ -n "$l" ]; then printf "   Last log line:   %s\n" "${l:0:200}"
    else printf "   Panel reports:   ${CC}(not recorded yet — the display checks it at every start)${C0}\n"; fi
  fi
  st="$(cat "$STATE" 2>/dev/null)"
  case "${st%% *}" in
    done)    printf "   Last flash:      ${CG}finished${C0}\n";;
    running) printf "   Last flash:      ${CY}running, or interrupted${C0} — the display resumes it at its next start\n";;
    failed)  printf "   Last flash:      ${CR}failed${C0} (attempts: %s) — re-flash from here\n" "${st#* }";;
    *)       printf "   Last flash:      ${CC}none recorded${C0}\n";;
  esac
  if _display_is_active; then printf "   Display service: ${CG}running${C0}\n"
  else printf "   Display service: ${CY}stopped${C0}\n"; fi
}

d_flash(){
  local file="" f n=0
  # A .tft on the stick is offered as well -- a newer build, or the one a release carries as an asset.
  local cands=()
  [ -f "$FWDIR/arco-unbound.tft" ] && cands+=("$FWDIR/arco-unbound.tft")
  for f in "$HOME/printer_data/gcodes/USB"/*.tft; do [ -f "$f" ] && cands+=("$f"); done
  if [ "${#cands[@]}" = 0 ]; then
    printf "${CR}   No display firmware found${C0} — neither firmware/display/arco-unbound.tft\n"
    printf "   nor a .tft on the USB stick. Nothing was changed.\n"; return 1
  fi
  if [ "$(print_state)" = printing ] || [ "$(print_state)" = paused ]; then
    printf "${CY}   A print is running.${C0} The display would be dark for about 15 minutes —\n"
    printf "   flash it after the print. Nothing was changed.\n"; return 1
  fi
  printf "   Firmware files:\n"
  for f in "${cands[@]}"; do n=$((n+1)); printf "     ${CW}%s)${C0} %s  ${CC}(%s)${C0}\n" "$n" "$f" "$(du -h "$f" | cut -f1)"; done
  if [ "$n" = 1 ]; then file="${cands[0]}"
  else
    printf "   Which one? [1-%s] / ENTER=back: " "$n"; read -r x
    case "$x" in ''|*[!0-9]*) echo "  (nothing done)"; return 0;; esac
    { [ "$x" -ge 1 ] && [ "$x" -le "$n" ]; } || { echo "  (nothing done)"; return 0; }
    file="${cands[$((x-1))]}"
  fi
  printf "\n   Flash ${CW}%s${C0} at 115200 baud?\n" "$(basename "$file")"
  printf "   It takes about ${CW}15 minutes${C0}; the display is dark meanwhile. 115200 is\n"
  printf "   the slow rate that always worked on the Arco. If it is interrupted, the panel\n"
  printf "   waits in its update mode and the display flashes again at its next start.\n"
  printf "   Go ahead? [y/N]: "; read -r y
  case "$y" in y|Y) : ;; *) echo "  (nothing done)"; return 0;; esac
  bash "$DIR/display-flash.sh" "$file" --baud 115200
}

d_restart(){
  printf "   restarting the display service (arcoscreen)...\n"
  _display_ctl restart && printf "   ${CG}done${C0} — the panel shows its start page in a few seconds.\n" \
    || printf "   ${CR}restart failed${C0} — see: systemctl --user status arcoscreen\n"
}

click_now(){   # -> on | off (arcoscreen's default is off)
  python3 -c 'import json,sys
try: print("on" if json.load(open(sys.argv[1])).get("click") else "off")
except Exception: print("off")' "$SETTINGS" 2>/dev/null || echo off
}

d_click(){   # on|off|status
  local cur; cur="$(click_now)"
  case "${1:-status}" in
    status) printf "   Key click: ${CW}%s${C0}\n" "${cur:-off}"; return 0;;
    on|off) :;;
    *) echo "usage: display-menu.sh click on|off|status"; return 1;;
  esac
  [ "$cur" = "$1" ] && { printf "   Key click is already %s.\n" "$1"; return 0; }
  # arcoscreen holds its settings in memory and writes the whole file on every change of its own, so an edit
  # made while it runs would be overwritten. Stop, write, start -- a few seconds of dark panel.
  local was=0; _display_is_active && was=1
  [ "$was" = 1 ] && _display_ctl stop
  python3 - "$SETTINGS" "$1" <<'PY'
import json, os, sys
path, on = sys.argv[1], sys.argv[2] == 'on'
try:
    with open(path) as f:
        data = json.load(f)
except (OSError, ValueError):
    data = {}
data['click'] = on
os.makedirs(os.path.dirname(path), exist_ok=True)
tmp = path + '.tmp'
with open(tmp, 'w') as f:
    json.dump(data, f, indent=1)
os.replace(tmp, path)
PY
  local rc=$?
  [ "$was" = 1 ] && _display_ctl start
  [ "$rc" = 0 ] && printf "   Key click ${CW}%s${C0}.\n" "$1" || printf "   ${CR}could not write %s${C0}\n" "$SETTINGS"
}

NEVER="$HOME/.arco-unbound/display-flash.never"
autoflash_now(){ [ -e "$NEVER" ] && echo off || echo on; }
d_autoflash(){
  case "${1:-status}" in
    status) printf "   Automatic display flash: ${CW}%s${C0}\n" "$(autoflash_now)";;
    on)  rm -f "$NEVER" || return 1
         printf "   Automatic display flash ${CW}on${C0}: a fresh install or an interrupted flash is finished by itself;\n"
         printf "   another firmware on the panel is only replaced after the question in Mainsail / Fluidd.\n";;
    off) mkdir -p "$(dirname "$NEVER")" && : > "$NEVER" || return 1
         printf "   Automatic display flash ${CW}off${C0}: the display is never flashed or asked about by itself.\n"
         printf "   f) here and the installer still flash it.\n";;
    *) echo "usage: display-menu.sh autoflash on|off|status"; return 1;;
  esac
}

menu(){
  printf "${CW}   Display${C0}\n\n"
  d_version
  printf "\n    v) show the versions again\n"
  printf "    f) re-flash the display firmware ${CC}(115200 baud, ~15 min)${C0}\n"
  printf "    r) restart the display service\n"
  printf "    k) key click on/off              ${CC}(now: %s)${C0}\n" "$(click_now)"
  printf "    a) automatic display flash on/off ${CC}(now: %s)${C0}\n" "$(autoflash_now)"
  printf "   Select / ENTER=back: "; read -r x
  case "$x" in
    v|V) d_version;;
    f|F) d_flash;;
    r|R) d_restart;;
    k|K) if [ "$(click_now)" = on ]; then d_click off; else d_click on; fi;;
    a|A) if [ "$(autoflash_now)" = on ]; then d_autoflash off; else d_autoflash on; fi;;
    *) echo "  (back)";;
  esac
}

case "${1:-menu}" in
  menu)    menu;;
  version) d_version;;
  restart) d_restart;;
  click)   d_click "${2:-status}";;
  autoflash) d_autoflash "${2:-status}";;
  *) sed -n 2,10p "$0"; exit 1;;
esac
