#!/bin/bash
# net-menu.sh — the network entries of the `unbound` menu (n): printer name, .local names, avahi.
#
#   bash net-menu.sh                 interactive (what the menu calls)
#   bash net-menu.sh names           which .local names this printer answers to
#   bash net-menu.sh name [NEW]      show / set the printer name (Mainsail's name; also a .local name)
#   bash net-menu.sh avahi install|uninstall|status    (tools/arco-mdns.sh; install/uninstall ask first)
#
# The printer name is Mainsail's own setting (Moonraker database, mainsail / general.printername), the same
# value the display's setup asks for. arcoscreen publishes it as an extra .local name (ASCII form: "Mein Arco"
# -> mein-arco.local) next to unbound.local, by itself or through avahi when avahi runs. The host name
# (/etc/hostname) is not changed here.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
KITDIR="$(cd "$DIR/.." && pwd)"
source "$DIR/_arco-lib.sh"
MR="http://127.0.0.1:7125"
MDNS="$KITDIR/tools/arco-mdns.sh"
# The display's own home (its flash state lives there), also when this runs under sudo -- as flash_mcus.sh finds it.
ARCO_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then
  _h=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$_h" ] && ARCO_HOME="$_h"
fi
DFS="${ARCO_DISPLAY_FLASH_STATE:-$ARCO_HOME/.arco-unbound/display-flash.state}"                 # overridable for the tests
MCU_LOCKS="${ARCO_MCU_LOCKS:-/run/lock/arco-mcuflash.lock /tmp/arco-mcuflash.lock}"               # overridable for the tests

# Is a firmware flash running that a display restart would cut off? (2026-12-14) The display firmware upload is
# done by the display host itself (~15 minutes; cut off, the panel stays in its update mode and the upload starts
# over), and an MCU flash started from the panel is driven by it. Prints what runs, returns 0 when one does.
# The MCU lock is tried shared and read-only in a subshell, as display-flash.sh does, so it is dropped at once.
flash_running(){
  local L rc
  if [ "$(cut -d' ' -f1 "$DFS" 2>/dev/null)" = running ]; then echo "the display firmware is being written"; return 0; fi
  command -v flock >/dev/null 2>&1 || return 1
  for L in $MCU_LOCKS; do
    [ -e "$L" ] || continue
    ( { exec 8<"$L"; } 2>/dev/null || exit 0; flock -n -s -E 75 8 ) 2>/dev/null; rc=$?
    [ "$rc" = 75 ] && { echo "an MCU firmware flash is running"; return 0; }
  done
  return 1
}

printer_name(){
  curl -s -m 4 "$MR/server/database/item?namespace=mainsail&key=general.printername" 2>/dev/null \
    | python3 -c 'import json,sys
try: print(json.load(sys.stdin)["result"]["value"] or "")
except Exception: print("")' 2>/dev/null
}
# The same slug arcoscreen uses for the .local name -- imported, so the two can never disagree.
slug_of(){
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from arcoscreen.mdns import slug; print(slug(sys.argv[2]))' \
    "$KITDIR" "$1" 2>/dev/null
}

n_names(){
  local host name s
  host="$(hostname 2>/dev/null)"
  name="$(printer_name)"
  printf "${CW}   .local names of this printer${C0}\n"
  printf "     http://%s.local/        ${CC}(host name)${C0}\n" "$host"
  [ "$host" = unbound ] || printf "     http://unbound.local/        ${CC}(published by the display host)${C0}\n"
  if [ -n "$name" ]; then
    s="$(slug_of "$name")"
    if [ -n "$s" ] && [ "$s" != "$host" ] && [ "$s" != unbound ]; then
      printf "     http://%s.local/        ${CC}(printer name \"%s\")${C0}\n" "$s" "$name"
    elif [ -z "$s" ]; then
      printf "     ${CC}(printer name \"%s\" has no ASCII letters — no extra .local name)${C0}\n" "$name"
    fi
  else
    printf "     ${CC}(no printer name set — no extra .local name)${C0}\n"
  fi
  printf "   Who answers: "
  if systemctl is-active --quiet avahi-daemon 2>/dev/null; then printf "${CG}avahi${C0}\n"
  else printf "systemd-resolved (host name) + the display host (the others)\n"; fi
  printf "   ${CC}A .local name only works where the network passes mDNS; the IP always works:${C0}\n"
  printf "     %s\n" "$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $2": http://"$4}' | sed 's#/[0-9]*$#/#' | tr '\n' ' ')"
}

n_name(){   # [NEW]
  local cur new s; cur="$(printer_name)"
  printf "   Printer name now: ${CW}%s${C0}\n" "${cur:-(not set)}"
  new="${1:-}"
  if [ -z "$new" ]; then
    printf "   New name (ENTER = keep, '-' = remove): "; read -r new
    [ -n "$new" ] || { echo "  (unchanged)"; return 0; }
  fi
  if [ "$new" = "-" ]; then
    curl -s -m 5 -X DELETE "$MR/server/database/item?namespace=mainsail&key=general.printername" >/dev/null 2>&1 \
      && echo "   printer name removed" || { echo "   Moonraker did not answer — nothing changed"; return 1; }
  else
    s="$(slug_of "$new")"
    printf "   Set the printer name to ${CW}%s${C0}%s? [y/N]: " "$new" "${s:+ (http://$s.local/)}"; read -r y
    case "$y" in y|Y) :;; *) echo "  (unchanged)"; return 0;; esac
    python3 -c 'import json,sys; print(json.dumps({"namespace":"mainsail","key":"general.printername","value":sys.argv[1]}))' "$new" \
      | curl -s -m 5 -X POST -H 'Content-Type: application/json' --data-binary @- "$MR/server/database/item" >/dev/null 2>&1 \
      && echo "   printer name set (Mainsail shows it after a reload)" \
      || { echo "   Moonraker did not answer — nothing changed"; return 1; }
  fi
  # arcoscreen reads the name when it starts; restarting it is the way to move the .local name now. Not while a
  # firmware flash runs (2026-12-14): the restart would cut it off. The name is stored either way.
  local busy
  if _display_is_active; then
    if busy="$(flash_running)"; then
      printf "   ${CY}%s — the display is not restarted now.${C0}\n" "$busy"
      echo "   The .local name follows at the display's next start (after the flash, or run this again then)."
    else
      _display_ctl restart && echo "   display restarted, so the .local name follows"
    fi
  fi
}

n_avahi(){   # install|uninstall|status
  [ -f "$MDNS" ] || { echo "   tools/arco-mdns.sh is not in this kit"; return 1; }
  case "${1:-status}" in
    status) bash "$MDNS" status | sed 's/^/   /';;
    install)
      # apt and the restart of systemd-resolved run on the two service cores, and load there is what gives
      # "Timer too close" (2026-12-14): not during a print, asked before the question.
      if is_printing; then
        echo "   A print is running or paused — installing avahi would load the host under it."
        echo "   Run this again once the print has finished. Nothing was changed."
        return 1
      fi
      printf "   ${CW}Install avahi${C0}: full mDNS (Mainsail shows up in network browsers, the names\n"
      printf "   keep working while the display host is stopped). Needs internet for the packages\n"
      printf "   when they are not in the image yet. Undo with 'uninstall'. Go ahead? [y/N]: "; read -r y
      case "$y" in y|Y) sudo bash "$MDNS" install;; *) echo "  (unchanged)";; esac;;
    uninstall)
      printf "   Switch avahi off and give mDNS back to systemd-resolved (the packages stay\n"
      printf "   installed)? [y/N]: "; read -r y
      case "$y" in y|Y) sudo bash "$MDNS" uninstall;; *) echo "  (unchanged)";; esac;;
    *) echo "usage: net-menu.sh avahi install|uninstall|status"; return 1;;
  esac
}

menu(){
  printf "${CW}   Network${C0}\n\n"
  n_names
  printf "\n    1) printer name\n"
  printf "    2) avahi: status\n"
  printf "    3) avahi: install    ${CC}(asks first)${C0}\n"
  printf "    4) avahi: uninstall  ${CC}(asks first)${C0}\n"
  printf "   Select / ENTER=back: "; read -r x
  case "$x" in
    1) n_name;;
    2) n_avahi status;;
    3) n_avahi install;;
    4) n_avahi uninstall;;
    *) echo "  (back)";;
  esac
}

case "${1:-menu}" in
  menu)  menu;;
  names) n_names;;
  name)  n_name "${2:-}";;
  avahi) n_avahi "${2:-status}";;
  *) sed -n 2,7p "$0"; exit 1;;
esac
