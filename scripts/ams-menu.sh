#!/bin/bash
# ams-menu.sh — the AMS entries of the `unbound` menu (a): status, driver stage, auto-refill, an AMS waiting in its
# update mode.
#
#   bash ams-menu.sh                interactive (what the menu calls)
#   bash ams-menu.sh status         ARCO_AMS_STATUS + P114 (slot status), through Moonraker
#   bash ams-menu.sh stage [status|motion]   show / set the arco_ams stage in printer.cfg (asks, then restarts)
#   bash ams-menu.sh refill [on|off]         show / switch the auto-refill (ARCO_AMS_REFILL ENABLE=0|1)
#   bash ams-menu.sh waiting                 an AMS waiting in its update mode: repeat the update (asks first)
#
# Everything that talks to the AMS goes through Klipper (klippy-extras/arco_ams) via klipper-gcode.sh; nothing
# here opens the AMS serial port itself (`waiting` runs the display's AMS updater, after arco_ams has handed the port
# over). The stage is a config value ([arco_ams] stage:), so changing it is
# an edit of printer.cfg plus a Klipper restart -- never during a print.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
source "$DIR/_arco-lib.sh"
PRINTER="${ARCO_CONFIG:-$HOME/printer_data/config}/printer.cfg"
G="$DIR/klipper-gcode.sh"

ams_status(){
  printf "${CW}   AMS driver (arco_ams)${C0}\n"
  bash "$G" ARCO_AMS_STATUS | sed 's/^/   /'
  local rc=${PIPESTATUS[0]}
  [ "$rc" = 2 ] && { printf "   ${CY}Klipper is not ready — no AMS status.${C0}\n"; return 1; }
  printf "\n${CW}   Slots (P114)${C0}\n"
  bash "$G" P114 | sed 's/^/   /'
  return 0
}

# The [arco_ams] stage in printer.cfg: prints the current value ("status" when the option is absent, which is
# arco_ams's own default) or MISSING when there is no [arco_ams] section at all.
stage_now(){
  python3 - "$PRINTER" <<'PY' 2>/dev/null || echo MISSING
import re, sys
sec, val = False, None
found = False
for ln in open(sys.argv[1], encoding='utf-8', errors='replace'):
    s = ln.strip()
    if s.startswith('#*#'):
        break
    if s.startswith('['):
        sec = s.split('#')[0].strip() == '[arco_ams]'
        found = found or sec
        continue
    if sec:
        m = re.match(r'^stage\s*[:=]\s*(\S+)', s)
        if m:
            val = m.group(1)
print((val or 'status') if found else 'MISSING')
PY
}

set_stage(){   # $1 = status|motion
  python3 - "$PRINTER" "$1" <<'PY'
import os, re, shutil, sys, tempfile
path, want = sys.argv[1], sys.argv[2]
src = open(path, encoding='utf-8', errors='surrogateescape').read()
nl = '\r\n' if '\r\n' in src else '\n'
lines = src.replace('\r\n', '\n').split('\n')
start = next((i for i, l in enumerate(lines) if l.strip().split('#')[0].strip() == '[arco_ams]'), None)
if start is None:
    sys.exit('no [arco_ams] section in printer.cfg')
end = start + 1
while end < len(lines) and not lines[end].strip().startswith('[') and not lines[end].startswith('#*#'):
    end += 1
for i in range(start + 1, end):
    if re.match(r'^\s*stage\s*[:=]', lines[i]):
        lines[i] = 'stage: %s' % want
        break
else:
    lines.insert(start + 1, 'stage: %s' % want)
shutil.copy2(path, path + '.ams-stage.bak')
# written beside the file and moved over it in one step: cut short half-way (a full disk, a power cut)
# the old file is still whole. Mode and owner stay; a link stays a link.
real = os.path.realpath(path)
fd, tmp = tempfile.mkstemp(prefix='.%s.' % os.path.basename(real), dir=os.path.dirname(real))
try:
    with os.fdopen(fd, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(nl.join(lines))
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(real):
        st = os.stat(real)
        os.chmod(tmp, st.st_mode & 0o7777)
        if (os.stat(tmp).st_uid, os.stat(tmp).st_gid) != (st.st_uid, st.st_gid):
            os.chown(tmp, st.st_uid, st.st_gid)
    else:
        os.chmod(tmp, 0o644)
    os.replace(tmp, real)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
}

ams_stage(){   # [status|motion]
  local cur; cur="$(stage_now)"
  if [ "$cur" = MISSING ]; then
    printf "   ${CY}printer.cfg has no [arco_ams] section${C0} — the AMS driver is not configured.\n"; return 1
  fi
  printf "   Stage now: ${CW}%s${C0}\n" "$cur"
  local want="${1:-}"
  if [ -z "$want" ]; then
    printf "   ${CC}status${C0}  the AMS is watched and reported, nothing moves filament\n"
    printf "   ${CC}motion${C0}  arco_ams also loads, unloads and changes colours (T0..T3)\n"
    printf "   Switch to [s]tatus / [m]otion / ENTER=back: "; read -r x
    case "$x" in s|S) want=status;; m|M) want=motion;; *) echo "  (unchanged)"; return 0;; esac
  fi
  case "$want" in status|motion) :;; *) echo "usage: ams-menu.sh stage [status|motion]"; return 1;; esac
  [ "$want" = "$cur" ] && { echo "   already $want."; return 0; }
  is_printing && { printf "   ${CY}A print is running — the stage changes with a Klipper restart. Later.${C0}\n"; return 1; }
  printf "   Set stage to ${CW}%s${C0} in printer.cfg (backup: printer.cfg.ams-stage.bak) and\n" "$want"
  printf "   restart Klipper? [y/N]: "; read -r y
  case "$y" in y|Y) :;; *) echo "  (unchanged)"; return 0;; esac
  set_stage "$want" || return 1
  echo "   printer.cfg: stage: $want"
  curl -s -m 5 -X POST "http://127.0.0.1:7125/printer/restart" >/dev/null 2>&1 \
    && echo "   Klipper restarting — check Mainsail for 'ready'." \
    || echo "   Restart Klipper yourself: RESTART in Mainsail, or sudo systemctl restart klipper"
}

ams_refill(){   # [on|off]
  local v=""
  case "${1:-}" in on) v=1;; off) v=0;; "") :;; *) echo "usage: ams-menu.sh refill [on|off]"; return 1;; esac
  if [ -z "$v" ]; then
    bash "$G" ARCO_AMS_REFILL | sed 's/^/   /'
    [ "${PIPESTATUS[0]}" = 2 ] && return 1
    printf "   ${CC}Auto-refill: when a spool runs out during a single-colour print with the AMS,\n"
    printf "   arco_ams continues from the next slot. New — watch the first print it acts in.${C0}\n"
    printf "   Switch [o]n / o[f]f / ENTER=back: "; read -r x
    case "$x" in o|O) v=1;; f|F) v=0;; *) echo "  (unchanged)"; return 0;; esac
  fi
  bash "$G" "ARCO_AMS_REFILL ENABLE=$v" | sed 's/^/   /'
}

# The AMS waits in its update mode (2026-12-14): an update broke off and the display's marker of it is gone (a new
# image, the settings reset, an update broken off under another system). The AMS then reports no version, arco_ams
# sees no AMS, and the display offers nothing. The update again, as a resume, from the owner's own firmware file --
# the model cannot be read from an AMS in that mode, so the owner confirms the one firmware/ams/known.json names for
# the file. The work is arcoscreen/updatepkg.py's (ams-rescue): the same checks and steps as the display's repeat.
AMS_BYID="${ARCO_BYID_DIR:-/dev/serial/by-id}"
AMS_COPY="$HOME/.config/unbound-updater/ams-firmware.bin"
ams_waiting(){
  local fw="" x port="" ports=() i
  is_printing && { printf "   ${CY}A print is running — later.${C0}\n"; return 1; }
  printf "   Only for an AMS that WAITS in its update mode after an update broke off: it reports no version\n"
  printf "   and does nothing else. An AMS that works is updated with the update package on the display.\n\n"
  [ -f "$AMS_COPY" ] && fw="$AMS_COPY"
  printf "   AMS firmware file (.bin)%s: " "${fw:+ [ENTER = $fw]}"; read -r x
  [ -n "$x" ] && fw="$x"
  [ -n "$fw" ] && [ -f "$fw" ] || { echo "   no such file — nothing done."; return 1; }
  # the steps below run from the kit folder (cd): a path typed relative to here would not be found there
  case "$fw" in /*) ;; *) fw="$PWD/$fw";; esac
  ( cd "$DIR/.." && python3 -m arcoscreen.updatepkg ams-rescue --firmware "$fw" ) | sed 's/^/   /'
  [ "${PIPESTATUS[0]}" = 0 ] || return 1
  for x in "$AMS_BYID"/*STM32_Virtual_ComPort*; do [ -e "$x" ] && ports+=("$x"); done
  if [ "${#ports[@]}" = 0 ]; then
    echo "   no AMS port ($AMS_BYID/*STM32_Virtual_ComPort*) — is the AMS on and its USB cable in? Nothing done."
    return 1
  elif [ "${#ports[@]}" = 1 ]; then
    port="${ports[0]}"
  else
    for i in "${!ports[@]}"; do printf "    %d) %s\n" "$((i + 1))" "${ports[$i]}"; done
    printf "   Which port is the waiting AMS? "; read -r x
    case "$x" in ''|*[!0-9]*) echo "  (nothing done)"; return 0;; esac
    [ "$x" -ge 1 ] && [ "$x" -le "${#ports[@]}" ] || { echo "  (nothing done)"; return 0; }
    port="${ports[$((x - 1))]}"
  fi
  printf "   Port: %s\n" "$port"
  printf "   Is the AMS on this port the model named above, and does it wait in its update mode? [y/N]: "
  read -r x
  case "$x" in y|Y) :;; *) echo "  (nothing done)"; return 0;; esac
  printf "   ${CY}Do not switch the AMS off or unplug it while this runs (about 5 minutes).${C0}\n"
  ( cd "$DIR/.." && python3 -m arcoscreen.updatepkg ams-rescue --firmware "$fw" --port "$port" --yes )
}

menu(){
  printf "${CW}   AMS${C0}\n\n"
  printf "    1) status            ${CC}(driver, units, slots)${C0}\n"
  printf "    2) stage             ${CC}(now: %s)${C0}\n" "$(stage_now)"
  printf "    3) auto-refill on/off\n"
  printf "    4) AMS waits in its update mode  ${CC}(repeat a broken-off update)${C0}\n"
  printf "   Select / ENTER=back: "; read -r x
  case "$x" in
    1) ams_status;;
    2) ams_stage;;
    3) ams_refill;;
    4) ams_waiting;;
    *) echo "  (back)";;
  esac
}

case "${1:-menu}" in
  menu)   menu;;
  status) ams_status;;
  stage)  ams_stage "${2:-}";;
  refill) ams_refill "${2:-}";;
  waiting) ams_waiting;;
  *) sed -n 2,9p "$0"; exit 1;;
esac
