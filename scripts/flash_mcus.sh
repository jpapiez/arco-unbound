#!/bin/bash
# flash_mcus.sh — build & flash the Arco's MCUs, selectable.
# State 2026-06 (Katapult + host MCU + kernel fixes).
#
# Usage:
#   bash flash_mcus.sh              # interactive menu
#   bash flash_mcus.sh all          # all three
#   bash flash_mcus.sh f407         # main board only
#   bash flash_mcus.sh f103         # toolhead only (Katapult)
#   bash flash_mcus.sh host         # Linux host MCU only
#   bash flash_mcus.sh f407 f103    # combination
#
# REQUIREMENT for f103: the Katapult bootloader is installed once (auto-offered below).
#
# Driven by the display (arcoscreen, ownmcu.py) -- the SSH menu above stays the other way in:
#   bash flash_mcus.sh --ui display [--install-katapult] f407 f103 host
# In that mode nothing is read from a terminal. With f103 selected it first looks whether the toolhead
# carries Katapult; without it (and without --install-katapult) it asks "katapult-open" -- the toolhead has
# to be opened with the power off -- and on "no" stops before anything is flashed, so the owner opens it
# and the display starts again with --install-katapult. Every line for the display goes to stdout as
# "::<event>" (katapult/start/step/result/ask/powercycle/finished/fail), questions are answered with one line on stdin
# ("yes" or anything else), and the build output goes to printer_data/logs/arco-mcuflash.log. Root comes
# from the root-owned helper /usr/local/sbin/arco-mcuflash (sudoers, no password; see optimize-boot.sh),
# the F407's DFU write from the udev rule beside it. arcoscreen is the caller, so it is never paused.

# set -e disabled: the menu's "nothing selected" test returns non-zero on a *valid*
# selection (sum != 0), which under set -e aborted the script right after choosing.
# Build/flash steps do their own explicit error handling (|| return 1 / || echo).
# set -e
KLIPPER_DIR="${ARCO_KLIPPER_DIR:-/home/mks/klipper}"
KATAPULT_DIR="${ARCO_KATAPULT_DIR:-/home/mks/katapult}"
# Per-TOOLHEAD marker: records that the Katapult bootloader is flashed onto THIS printer's F103.
# NOT the presence of the katapult repo (that ships with the image) — the recipient's F103 still
# carries the factory firmware. Stripped during image sanitizing.
# This script is meant to run WITHOUT sudo (it elevates the few steps that need it), and then $HOME is
# right. Run with sudo anyway -- which people do -- and $HOME becomes /root: the marker below lands
# where nothing looks for it, and worse, the printer_MCU.cfg edits further down write to a path that
# does not exist and fail silently. The comment beside that edit already says its absence is "one line
# of scrollback nobody re-reads". The mirror script, revert-to-buster/flash-buster-mcus.sh, had the
# same defect and it cost a real revert on 2026-08-10.
ARCO_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then
  _h=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$_h" ] && ARCO_HOME="$_h"
fi
KATAPULT_MARK="$ARCO_HOME/.arco-unbound/katapult-f103.done"
# Since 2026-11-30 the record holds Katapult's answer and no longer spares the question: the toolhead is asked
# every time (see katapult_probe), and a record whose board stays silent or answers differently counts as not done.
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"     # the kit's scripts; the run below works inside $KLIPPER_DIR
# A toolhead that got Katapult under Arco Unleashed carries it still; the old record counts as well.
_OLD_MARK="$ARCO_HOME/.config/arco-unleashed/katapult-f103.done"
if [ ! -f "$KATAPULT_MARK" ] && [ -f "$_OLD_MARK" ]; then
  mkdir -p "$(dirname "$KATAPULT_MARK")" 2>/dev/null && cp "$_OLD_MARK" "$KATAPULT_MARK" 2>/dev/null
fi

# ── the display host ──────────────────────────────────────────────────────────────────────────────
# arcoscreen is a systemd USER service of mks, not a system unit, so `sudo systemctl stop arcoscreen`
# finds nothing. It does not hold an MCU port, but it keeps talking to Klipper and the AMS through
# Moonraker: while we deliberately hold Klipper down and reset MCUs it would retry, send G-code into a
# half-reset machine and paint error pages that are only the flash itself. So it pauses for the
# duration -- and is only started again if it was running when we came in.
_display_ctl(){   # start|stop|is-active
  local uid; uid=$(id -u mks 2>/dev/null || echo 1000)
  if [ "$(id -u)" = 0 ]; then
    sudo -u mks XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user "$1" arcoscreen 2>/dev/null
  else
    systemctl --user "$1" arcoscreen 2>/dev/null
  fi
}
UI=term; KATAPULT_OK=0
_args=()
for _a in "$@"; do case "$_a" in
  --ui=display|--display) UI=display;;
  --ui) ;;                                   # "--ui display": the word after it is caught below
  display) [ "${_prev:-}" = --ui ] && UI=display || _args+=("$_a");;
  --install-katapult) KATAPULT_OK=1;;        # the display already asked the owner and the toolhead is open
  *) _args+=("$_a");;
esac; _prev="$_a"; done
set -- ${_args[@]+"${_args[@]}"}
export ARCO_MCU_UI="$UI"

DISPLAY_WAS_ACTIVE=0
[ "$UI" = term ] && _display_ctl is-active >/dev/null && DISPLAY_WAS_ACTIVE=1
display_pause(){ [ "$DISPLAY_WAS_ACTIVE" = 1 ] && { _display_ctl stop || true; }; return 0; }
display_resume(){ [ "$DISPLAY_WAS_ACTIVE" = 1 ] && { _display_ctl start || true; }; return 0; }

# ── talking to the display ────────────────────────────────────────────────────────────────────────
MCU_LOG="$ARCO_HOME/printer_data/logs/arco-mcuflash.log"
if [ "$UI" = display ]; then
  exec 3>&1                                  # fd 3: the "::" lines for arcoscreen
  mkdir -p "$(dirname "$MCU_LOG")" 2>/dev/null
  exec >>"$MCU_LOG" 2>&1
  echo "=== $(date '+%F %T') flash from the display: $* (katapult-ok=$KATAPULT_OK)"
fi
FAIL_SENT=0        # a "fail <reason>" went out: the abort handler further down adds no second one
ev(){
  [ "$UI" = display ] || return 0
  case "$1" in fail*) FAIL_SENT=1;; esac
  printf '::%s\n' "$*" >&3; echo "  [display] $*"
}
# ask <id>: the display shows the matching page and answers with a line; true on "yes"
ask(){ local a=""; ev "ask $1"; read -r a || a=""; echo "  answer to $1: ${a:-<none>}"; [ "$a" = yes ]; }
# the few root steps: through the helper when the display drives, plain sudo at the terminal
priv(){
  if [ "$UI" = display ]; then sudo -n /usr/local/sbin/arco-mcuflash "$1"; return; fi
  case "$1" in
    klipper-stop)  sudo systemctl stop klipper ;;
    klipper-start) sudo systemctl start klipper ;;
  esac
}

# ── one flash at a time, and never while the panel itself is being written ───────────────────────
# The lock file as fd 9. /run/lock and /tmp are sticky directories, and with fs.protected_regular (on in
# Bookworm) opening ANOTHER user's file there with O_CREAT is refused -- to root as well. The display runs
# this as mks, a terminal under sudo as root, so `exec 9>` on the other's file failed and the two ended up
# on different files or none: no exclusion at all. An existing file is therefore opened read-only (flock
# works on any open descriptor); only a missing one is created, and made readable for the other user.
# The braces matter: `exec 9<f 2>/dev/null` would send the whole script's stderr to /dev/null for good
# (the earlier line did exactly that); `{ exec ...; } 2>/dev/null` silences only the open itself.
# install-katapult.sh and revert-to-buster/flash-buster-mcus.sh carry the same function.
# ARCO_MCU_LOCKS (space-separated paths) is for the tests only (2026-12-14): a test run took the real lock of the
# machine it ran on and could stand in the way of a flash there.
mcu_lock_open(){
  local L
  for L in ${ARCO_MCU_LOCKS:-/run/lock/arco-mcuflash.lock /tmp/arco-mcuflash.lock}; do
    if [ -e "$L" ]; then
      { exec 9<"$L"; } 2>/dev/null && return 0
    elif { exec 9>>"$L"; } 2>/dev/null; then
      chmod 0644 "$L" 2>/dev/null
      return 0
    elif [ -e "$L" ]; then                 # created by the other side in the same instant
      { exec 9<"$L"; } 2>/dev/null && return 0
    fi
  done
  return 1
}
mcu_lock_open
if ! flock -n 9; then
  echo "Another MCU flash is running (from the display or another SSH session) -- wait for it."
  ev "fail busy"; exit 1
fi
# ── not while a print is running ────────────────────────────────────────────────────────────────
# This script stops Klipper. The display asks before it starts us (ownmcu.py), the SSH menu did not
# (`unbound` -> 1 calls this file directly), and neither did a call by hand: a running print lost its
# host without a word. Asked here, in the script that does the stopping, before the menu and before
# anything is touched. Moonraker not answering is no refusal -- see _print-guard.sh.
# Asked a SECOND time right before Klipper is stopped (2026-11-30): between this first answer and the stop
# lie the menu, which waits for the owner as long as they like, and the wait for a running display flash.
# A print started from the web interface or the panel in that time was stopped all the same. The first
# question stays, so nobody picks from a menu only to be refused afterwards.
PRINT_GUARD=0
if . "$(dirname "$0")/_print-guard.sh" 2>/dev/null; then
  PRINT_GUARD=1
else
  echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
fi
refuse_if_printing(){
  [ "$PRINT_GUARD" = 1 ] || return 0
  arco_refuse_if_printing "flashing an MCU stops Klipper" && return 0
  ev "fail printing"; exit 1
}
refuse_if_printing

# The display flash takes ~10 minutes (~15 at 115200), and pausing arcoscreen (below, at the terminal)
# would cut it off mid-upload. From the display this cannot happen: arcoscreen starts the MCU flash only
# once its own flash is settled.
DFS="$ARCO_HOME/.arco-unbound/display-flash.state"
if [ "$UI" = term ] && [ "$(cut -d' ' -f1 "$DFS" 2>/dev/null)" = running ] && [ "$DISPLAY_WAS_ACTIVE" = 1 ]; then
  echo ">> The display firmware is being written right now. Waiting for it to finish (Ctrl+C to leave)..."
  while [ "$(cut -d' ' -f1 "$DFS" 2>/dev/null)" = running ] && _display_ctl is-active >/dev/null; do
    pct=$(grep -oE 'display flash [0-9]+%' "$ARCO_HOME/arcoscreen.log" 2>/dev/null | tail -1 | grep -oE '[0-9]+%')
    printf '\r   display flash %s   ' "${pct:-...}"
    sleep 10
  done
  echo; echo "   display flash: $(cut -d' ' -f1 "$DFS" 2>/dev/null)"
fi
[ "$UI" = display ] && [ $# -eq 0 ] && { ev "fail nothing-selected"; exit 1; }

# ---- parse selection ----
DO_F407=0; DO_F103=0; DO_HOST=0

show_menu() {
  clear 2>/dev/null || true
  cat <<'EOF'

   /=================================================\
   |        Arco Unbound  ·  Flash MCUs               |
   |=================================================|
   |  What should be built & flashed?                |
   |                                                 |
   |   1)  Main board     STM32F407   (USB-DFU)      |
   |   2)  Toolhead MKS_THR STM32F103 (Katapult)     |
   |   3)  Linux host MCU             (CPU temp)     |
   |                                                 |
   |   a)  All three                                 |
   |   q)  Cancel                                    |
   \=================================================/

EOF
  read -rp "   Select (e.g. 1  or  '1 3'  or  a): " sel
  case "$sel" in
    q|Q) echo "Cancelled."; exit 0;;
    a|A|all) DO_F407=1; DO_F103=1; DO_HOST=1;;
    *) for t in $sel; do case "$t" in
         1) DO_F407=1;; 2) DO_F103=1;; 3) DO_HOST=1;;
         *) echo "   ignoring '$t'";;
       esac; done;;
  esac
  [ $((DO_F407+DO_F103+DO_HOST)) -eq 0 ] && { echo "Nothing selected."; exit 0; }
}

if [ $# -eq 0 ]; then
  show_menu                      # interactive menu
else
  for a in "$@"; do case "$a" in
    all)  DO_F407=1; DO_F103=1; DO_HOST=1;;
    f407) DO_F407=1;;
    f103) DO_F103=1;;
    host) DO_HOST=1;;
    *) echo "Unknown: $a"; echo "Usage: bash flash_mcus.sh [all|f407|f103|host ...]  (no args = menu)"; exit 1;;
  esac; done
fi
echo "Selection:  F407=$DO_F407  F103=$DO_F103  Host=$DO_HOST"
NEED_POWERCYCLE=0   # set when an MCU (F407/F103) is flashed -> it only boots the new firmware after a power-cycle
# A write that began and broke off in this run (2026-12-14): the main board's DFU download (flash_f407, "may be partly
# written") or the toolhead's write through Katapult (flash_f103, the "partial" record). Each board waits in its
# bootloader until the power goes, and only there can it be written again -- see reflash_names further down.
F407_WRITE_FAILED=0
F103_PARTIAL=0
reflash_now(){ [ "$F407_WRITE_FAILED" = 1 ] || [ "$F103_PARTIAL" = 1 ]; }
cd "$KLIPPER_DIR" || { echo "ERROR: $KLIPPER_DIR not found"; exit 1; }

KLIPPER_WAS_ACTIVE=0
systemctl is-active --quiet klipper 2>/dev/null && KLIPPER_WAS_ACTIVE=1

# ── never leave the printer down ────────────────────────────────────────────────────────────────
# From here to the last lines of this file Klipper is stopped and, at the terminal, the display paused.
# Ctrl+C, an SSH session that drops, a kill, the display service going away (it is our parent in display
# mode) -- each of them used to end the script right there, with both left down and nothing on the panel
# to say why (audit 2026-11-26). The handler puts back what THIS run stopped, and only that:
#   * Klipper is started again if it was running when we came in -- unless an MCU was already written.
#     Then the rule of the regular end applies: it stays stopped until the power-cycle.
#   * the display is resumed if we paused it.
# The regular end does both itself and sets RESTORED, so nothing is started twice.
# No password may be needed here -- the terminal can be gone: sudo -n, then the root helper the display
# uses (sudoers, no password), and when neither works the line to type is printed.
STOPPED=0          # 1 once Klipper has been asked to stop
RESTORED=0         # 1 once the regular end has put things back (or left Klipper down for the power-cycle)
_klipper_start_again(){
  if [ "$UI" = display ]; then priv klipper-start; return; fi
  if [ "$(id -u)" = 0 ]; then systemctl start klipper; return; fi
  sudo -n systemctl start klipper 2>/dev/null && return 0
  sudo -n /usr/local/sbin/arco-mcuflash klipper-start 2>/dev/null
}
_restore_on_abort(){
  local rc=$?
  trap - EXIT; trap '' INT TERM HUP PIPE
  if [ "$STOPPED" = 1 ] && [ "$RESTORED" = 0 ]; then
    local reflash=""
    declare -F reflash_names >/dev/null && reflash=$(reflash_names)   # defined further down
    echo ""
    echo "!! flash_mcus.sh ended before it was done (exit $rc) -- putting back what it stopped."
    if reflash_now; then
      # a write broke off in this run (2026-12-14): Klipper started now would take the toolhead out of Katapult, and
      # the next flash needs the board where the write left it -- as at the regular end (reflash_names)
      echo "   A write broke off: Klipper stays stopped. FIRST flash $reflash again, THEN power-cycle the printer."
    elif [ "${NEED_POWERCYCLE:-0}" = 1 ] && [ -n "$reflash" ]; then
      echo "   An MCU was written: Klipper stays stopped. FIRST flash $reflash again, THEN power-cycle the printer."
    elif [ "${NEED_POWERCYCLE:-0}" = 1 ]; then
      echo "   An MCU was written: Klipper stays stopped. POWER-CYCLE the printer (off ~10 s, then on)."
    elif [ "$KLIPPER_WAS_ACTIVE" = 1 ]; then
      if _klipper_start_again; then echo "   Klipper started again."
      else echo "   Klipper could NOT be started from here -- run:  sudo systemctl start klipper"; fi
    fi
    declare -F toolhead_empty_msg >/dev/null && toolhead_empty_msg     # defined further down
    display_resume
    if [ "${NEED_POWERCYCLE:-0}" = 1 ]; then
      # An MCU was written and Klipper stays down for the power-cycle (2026-12-14): "fail aborted" alone made the
      # display say "Klipper was started again" and keep no power-cycle stage. Its own reason, then the power-cycle
      # line, so the display shows the power-cycle page and keeps the stage for the check after it.
      [ "$FAIL_SENT" = 1 ] || ev "fail aborted-written"
      sync 2>/dev/null || true                # the owner cuts the power next; the rootfs commits every 120 s only
      ev "powercycle"
    elif reflash_now; then
      # not "aborted": that one says Klipper was started again (2026-12-14)
      [ "$FAIL_SENT" = 1 ] || ev "fail aborted-reflash"
    else
      [ "$FAIL_SENT" = 1 ] || ev "fail aborted"
    fi
  fi
  exit "$rc"
}
trap _restore_on_abort EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
trap 'exit 141' PIPE

refuse_if_printing                 # the second question, see the print guard above: nothing is stopped yet
echo ">> Stopping Klipper (frees the MCU serial ports) and pausing the display..."
if ! priv klipper-stop 2>/dev/null && [ "$UI" = display ]; then
  echo "!! the root helper did not run (sudo -n /usr/local/sbin/arco-mcuflash) -- optimize-boot.sh not run yet?"
  ev "fail root-helper"; exit 1
fi
STOPPED=1
display_pause
# systemctl returns as soon as the unit reports 'stopped', but the kernel releases the MCU serial fds a
# beat later. The F407's 1200-baud DFU touch and Katapult both need the port genuinely free, so settle
# before touching them: a missing settle — or a klipper that never actually stopped — is the most likely
# reason a flash silently doesn't take. And say so if it is still up, rather than failing cryptically
# three steps later. (revert-to-buster/flash-buster-mcus.sh has done this all along; this one, the script
# every recipient actually runs, did not.)
sleep 2
# At the terminal this was a warning and the run went on (2026-12-14): flash_usb.py and flashtool.py then worked on
# ports Klipper still held. It ends here in both modes, before anything is touched; the handler above puts the
# display back.
if systemctl is-active --quiet klipper 2>/dev/null; then
  echo "!! Klipper is STILL running — 'sudo systemctl stop klipper' may have failed (sudo?)."
  echo "   Nothing was flashed: Klipper holds the MCU ports. Stop it by hand, then run this again."
  ev "fail klipper-running"; exit 1
fi

# Does THIS toolhead's F103 carry the Katapult bootloader? The katapult repo shipping with the image is
# NOT proof, so it is asked. flashtool flags (per --help):
#   -r  "request the bootloader AND exit"        -> kicks a running Klipper F103 into Katapult
#   -s  "connect to bootloader and print status" -> answers ONLY if Katapult is actually present
# -r is harmless on a board WITHOUT Katapult: the F103 just resets back to its own app.
FT="$KATAPULT_DIR/scripts/flashtool.py"
# Katapult's status answer (version, block size, application start, MCU type): what the toolhead says about
# itself over the UART. install-katapult.sh keeps it in the record, and the record counts only while the board
# gives the same answer (2026-11-30): it used to skip the question altogether, so a toolhead swapped for one
# without Katapult -- or one whose Katapult never answered -- was never offered the installation again.
KATAPULT_ANSWER=""
katapult_ident(){ grep -E '^(Software Version|Protocol Version|Block Size|Application Start|MCU type):'; }
katapult_answers(){
  local out
  python3 "$FT" -r -d /dev/ttyS0 -b 250000 || true
  sleep 2
  out=$(python3 "$FT" -s -d /dev/ttyS0 -b 250000 2>/dev/null) || return 1
  KATAPULT_ANSWER=$(printf '%s\n' "$out" | katapult_ident)
  return 0
}
katapult_probe(){
  local rec=""
  [ -f "$KATAPULT_MARK" ] && rec=$(katapult_ident < "$KATAPULT_MARK")
  if katapult_answers; then
    if [ -n "$rec" ] && [ -n "$KATAPULT_ANSWER" ] && [ "$rec" != "$KATAPULT_ANSWER" ]; then
      echo "[F103] the Katapult record here was made on another toolhead or Katapult -- not counted;"
      echo "       this toolhead's Katapult answers, so the record is renewed after the flash."
    fi
    return 0
  fi
  if [ -f "$KATAPULT_MARK" ]; then         # recorded: a slow answer gets one more chance before it counts as gone
    echo "[F103] Katapult is recorded for this toolhead but did not answer -- asking once more ..."
    katapult_answers && return 0
    echo "[F103] still no answer: the record does not fit this toolhead (swapped, or erased since) -- not counted."
  fi
  return 1
}
# Run the toolhead flash again: after the mass erase the F103 holds nothing (install-katapult.sh writes the
# record before the erase, the firmware write below removes it).
F103_STATE="$ARCO_HOME/.arco-unbound/f103-flash.state"
# First word "partial" (2026-12-14): the firmware write through Katapult began and broke off (flash_f103). Katapult is
# still on the toolhead; written again before the power goes, it heals.
_f103_state(){   # <text>: written as the owner, also when this runs under sudo
  mkdir -p "$(dirname "$F103_STATE")" 2>/dev/null && printf '%s\n' "$1" > "$F103_STATE" 2>/dev/null \
    || { echo "  (could not write $F103_STATE)"; return 1; }
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    chown "$SUDO_USER": "$(dirname "$F103_STATE")" "$F103_STATE" 2>/dev/null
  fi
  return 0
}
f103_partial(){ [ "$(cut -d' ' -f1 "$F103_STATE" 2>/dev/null)" = partial ]; }
# The boards to flash again BEFORE the power-cycle (2026-12-14), as words for the last lines; empty when none. The
# main board when its write failed in this run, the toolhead when its write broke off (this run, or the record of an
# earlier one). When a write broke off in THIS run (reflash_now), Klipper stays stopped -- at the regular end and in
# the abort handler: started, it takes the toolhead out of the Katapult that still waits for the next write, and a
# main board left in DFU gains nothing from it but "Unable to connect".
reflash_names(){
  local n=""
  [ "$F407_WRITE_FAILED" = 1 ] && n="the main board (F407)"
  if [ "$F103_PARTIAL" = 1 ] || f103_partial; then n="${n:+$n and }the toolhead (F103)"; fi
  printf '%s' "$n"
}
# One write through Katapult. F103_BEGAN=1 once Katapult took the connection: from then on blocks may be written, and
# a failure is no longer "nothing written". flashtool says "... Connected" after the connect, then "Flashing ...",
# "Write complete", "Verifying"; before it only "Attempting to connect". Without a file to keep its words the write
# counts as begun.
F103_BEGAN=0
f103_write(){
  local out rc
  out=$(mktemp 2>/dev/null) || out=""
  if [ -z "$out" ]; then
    F103_BEGAN=1
    python3 "$FT" -d /dev/ttyS0 -b 250000 -f "$BIN"
    return
  fi
  python3 "$FT" -d /dev/ttyS0 -b 250000 -f "$BIN" 2>&1 | tee "$out"
  rc=${PIPESTATUS[0]}
  # At the start of a line only (2026-12-14): "connected" anywhere also took an error's "disconnected" for a begun
  # write, and the toolhead was reported as possibly incomplete when nothing had been written.
  grep -qiE '^[[:space:]]*((katapult|canboot) connected|protocol version:|flashing|write complete|verif)' "$out" \
    && F103_BEGAN=1
  rm -f "$out"
  return "$rc"
}
# Katapult asked for once more: a running firmware hands over to it, a waiting Katapult takes the request as before
f103_rerequest(){ python3 "$FT" -r -d /dev/ttyS0 -b 250000 >/dev/null 2>&1 || true; sleep 2; }
toolhead_empty_msg(){
  [ -f "$F103_STATE" ] || return 0
  echo ""
  if f103_partial; then
    echo "!! The toolhead (F103) firmware write broke off: its firmware may be INCOMPLETE."
    echo "   Do NOT switch the printer off yet -- Katapult still waits on the toolhead, and after a power-cycle the"
    echo "   incomplete firmware may start instead. Run the toolhead flash again right now:"
    echo "     on the display:  More -> Power -> Flash MCU firmware, Toolhead (F103)"
    echo "     over SSH:        bash $SELF_DIR/flash_mcus.sh f103"
    return 0
  fi
  echo "!! The toolhead (F103) is erased and has no working firmware now. A power-cycle does NOT help."
  echo "   Run the toolhead flash again, the full way with BOOT and RESET (Katapult first, then the firmware):"
  echo "     on the display:  More -> Power -> Flash MCU firmware, Toolhead (F103)"
  echo "     over SSH:        bash $SELF_DIR/flash_mcus.sh --install-katapult f103"
  echo "   Until then Klipper cannot reach the toolhead."
}

# From the display the toolhead question comes FIRST, before anything is written: installing Katapult
# needs the toolhead open, and opening it needs the power off -- so the owner learns it now, opens it,
# and the whole selection then runs in one go after the power-on, instead of a half-flashed printer
# waiting for a screwdriver.
KATAPULT_SEEN=0
if [ "$UI" = display ] && [ "$DO_F103" = 1 ] && [ "$KATAPULT_OK" = 0 ]; then
  ev "step f103 probe"
  if katapult_probe; then
    KATAPULT_SEEN=1; ev "katapult yes"
  else
    ev "katapult no"
    if ask katapult-open; then
      KATAPULT_OK=1                          # "the toolhead is open already": install it on the way
    else
      echo ">> toolhead not open yet -- nothing flashed; the display starts again after the power-on"
      [ "$KLIPPER_WAS_ACTIVE" = 1 ] && priv klipper-start
      RESTORED=1
      ev "result f103 needs-open"; ev "finished"; exit 0
    fi
  fi
fi

# An existing config.stm32f407/f103 is used as it is, and it may be one made by hand for another board or
# another bootloader offset. Built from that, the firmware lands where this board's bootloader does not
# jump to (the DFU fallback below also writes to the fixed 0x8008000). So the chip and the application
# address are checked after olddefconfig has settled the file, before anything is built or written.
mcu_config_ok(){   # $1 = config file  $2 = CONFIG_MCU  $3 = CONFIG_FLASH_APPLICATION_ADDRESS
  local f="$KLIPPER_DIR/$1"
  if grep -qx "CONFIG_MCU=\"$2\"" "$f" 2>/dev/null && grep -qx "CONFIG_FLASH_APPLICATION_ADDRESS=$3" "$f" 2>/dev/null; then
    return 0
  fi
  echo "  $1 does not build for this board: wanted CONFIG_MCU=\"$2\" and CONFIG_FLASH_APPLICATION_ADDRESS=$3, found:"
  grep -E '^CONFIG_(MCU|FLASH_APPLICATION_ADDRESS)=' "$f" 2>/dev/null | sed 's/^/    /'
  echo "  Nothing built or flashed. Move $KLIPPER_DIR/$1 aside and run this again: the kit then writes its own."
  return 1
}

# ─────────────────────────────────────────
build_f407() {
  ev "start f407"; ev "step f407 build"
  echo "[F407] building..."
  if [ ! -f "$KLIPPER_DIR/config.stm32f407" ]; then
    echo "  config.stm32f407 missing -> writing template"
    cat > "$KLIPPER_DIR/config.stm32f407" << 'EOF'
CONFIG_MACH_STM32=y
CONFIG_BOARD_DIRECTORY="stm32"
CONFIG_MCU="stm32f407xx"
CONFIG_CLOCK_FREQ=168000000
CONFIG_USBSERIAL=y
CONFIG_FLASH_SIZE=0x80000
CONFIG_FLASH_BOOT_ADDRESS=0x8000000
CONFIG_RAM_START=0x20000000
CONFIG_RAM_SIZE=0x20000
CONFIG_STACK_SIZE=512
CONFIG_FLASH_APPLICATION_ADDRESS=0x8008000
CONFIG_STM32_SELECT=y
CONFIG_MACH_STM32F407=y
CONFIG_MACH_STM32F4=y
CONFIG_MACH_STM32F4x5=y
CONFIG_HAVE_STM32_USBOTG=y
CONFIG_STM32_USB_DOUBLE_BUFFER_TX=y
CONFIG_HAVE_STM32_CANBUS=y
CONFIG_HAVE_STM32_USBCANBUS=y
CONFIG_STM32_DFU_ROM_ADDRESS=0x1fff0000
CONFIG_STM32_FLASH_START_8000=y
CONFIG_CLOCK_REF_FREQ=8000000
CONFIG_STM32F0_TRIM=16
CONFIG_STM32_USB_PA11_PA12=y
CONFIG_USB=y
CONFIG_USB_VENDOR_ID=0x1d50
CONFIG_USB_DEVICE_ID=0x614e
CONFIG_USB_SERIAL_NUMBER_CHIPID=y
CONFIG_USB_SERIAL_NUMBER="12345"
CONFIG_WANT_ADC=y
CONFIG_WANT_SPI=y
CONFIG_WANT_SOFTWARE_SPI=y
CONFIG_WANT_I2C=y
CONFIG_WANT_SOFTWARE_I2C=y
CONFIG_WANT_HARD_PWM=y
CONFIG_WANT_BUTTONS=y
CONFIG_WANT_TMCUART=y
CONFIG_WANT_NEOPIXEL=y
CONFIG_WANT_PULSE_COUNTER=y
CONFIG_WANT_ST7920=y
CONFIG_WANT_HD44780=y
CONFIG_WANT_ADXL345=y
CONFIG_WANT_LIS2DW=y
CONFIG_WANT_BMI160=y
CONFIG_WANT_MPU9250=y
CONFIG_WANT_ICM20948=y
CONFIG_WANT_THERMOCOUPLE=y
CONFIG_WANT_HX71X=y
CONFIG_WANT_ADS131M0X=y
CONFIG_WANT_ADS1220=y
CONFIG_WANT_LDC1612=y
CONFIG_WANT_SENSOR_ANGLE=y
CONFIG_NEED_SENSOR_BULK=y
CONFIG_WANT_TRIGGER_ANALOG=y
CONFIG_NEED_SOS_FILTER=y
CONFIG_CANBUS_FREQUENCY=1000000
CONFIG_INLINE_STEPPER_HACK=y
CONFIG_HAVE_STEPPER_OPTIMIZED_BOTH_EDGE=y
CONFIG_WANT_STEPPER_OPTIMIZED_BOTH_EDGE=y
CONFIG_HAVE_GPIO=y
CONFIG_HAVE_GPIO_ADC=y
CONFIG_HAVE_GPIO_SPI=y
CONFIG_HAVE_GPIO_SDIO=y
CONFIG_HAVE_GPIO_I2C=y
CONFIG_HAVE_GPIO_HARD_PWM=y
CONFIG_HAVE_STRICT_TIMING=y
CONFIG_HAVE_CHIPID=y
CONFIG_HAVE_BOOTLOADER_REQUEST=y
EOF
  else echo "  using existing config.stm32f407"; fi
  make clean KCONFIG_CONFIG=config.stm32f407
  make olddefconfig KCONFIG_CONFIG=config.stm32f407
  mcu_config_ok config.stm32f407 stm32f407xx 0x8008000 || { ev "result f407 fail config"; return 1; }
  make KCONFIG_CONFIG=config.stm32f407 -j4
  build_ok f407
}
# The build is judged here, before anything is put into a bootloader or erased (2026-12-14). It was left to the flash
# step: for the toolhead that came after the Katapult install, whose mass erase left a toolhead with Katapult and no
# firmware for a build that had failed (out/ owned by root after a `sudo bash flash_mcus.sh`, a full disk). make's
# exit status and the file it leaves; `make clean` above removed the old one.
build_ok(){   # $1 = f407 | f103, right after its make; uses make's exit status
  local rc=$?
  if [ "$rc" = 0 ] && [ -f "$KLIPPER_DIR/out/klipper.bin" ]; then return 0; fi
  echo "[$(echo "$1" | tr a-z A-Z)] the build FAILED (make exit $rc) -- nothing was written to this MCU."
  echo "       See the make output above; a common cause is $KLIPPER_DIR/out owned by root after 'sudo bash ...'."
  ev "result $1 fail build"
  return 1
}
# Which F407 is this printer's? (2026-11-30) The first USB match was taken and written into printer_MCU.cfg: with
# a second F407 on the USB (a spare board on the bench, a second printer's board) that could flash the wrong one
# and point Klipper at it. The configured [mcu] serial wins when it is among the boards; without it exactly one
# board is taken, and with several and none configured nothing is flashed -- as set-mcu-serial.sh does.
F407_CFG="$ARCO_HOME/printer_data/config/printer_MCU.cfg"
BYID="${ARCO_BYID_DIR:-/dev/serial/by-id}"
f407_configured(){ awk '/^\[mcu\][[:space:]]*$/{f=1;next} /^\[/{f=0} f && /^serial[[:space:]]*:/{sub(/^serial[[:space:]]*:[[:space:]]*/,""); sub(/[[:space:]]+$/,""); print; exit}' "$F407_CFG" 2>/dev/null; }
F407_DEV=""; F407_AMBIGUOUS=0
f407_pick(){   # F407_DEV: the board to flash ('' for none); F407_AMBIGUOUS=1 when several and none configured
  local cur c n=0
  F407_DEV=""; F407_AMBIGUOUS=0
  cur=$(f407_configured)
  for c in "$BYID"/usb-Klipper_stm32f407xx_*; do
    [ -e "$c" ] || continue
    [ -n "$cur" ] && [ "$c" = "$cur" ] && { F407_DEV="$c"; return 0; }
    n=$((n + 1)); F407_DEV="$c"
  done
  [ "$n" -gt 1 ] && { F407_DEV=""; F407_AMBIGUOUS=1; }
  return 0
}
flash_f407() {
  local dev fdev
  f407_pick; dev="$F407_DEV"
  if [ "$F407_AMBIGUOUS" = 1 ]; then
    echo "[F407] $(ls -1d "$BYID"/usb-Klipper_stm32f407xx_* 2>/dev/null | wc -l) F407 boards connected and none of them is the one"
    echo "       in $F407_CFG -- not choosing one, nothing flashed:"
    ls -1d "$BYID"/usb-Klipper_stm32f407xx_* 2>/dev/null | sed 's/^/         /'
    echo "       Unplug the board that is not this printer's, or set the [mcu] serial in printer_MCU.cfg, then re-run."
    ev "result f407 fail ambiguous"
    return 1
  fi
  if [ -n "$dev" ]; then
    fdev="$dev"; echo "[F407] flashing (DFU via reboot-request) -> $dev"
  elif lsusb 2>/dev/null | grep -qi "0483:df11"; then
    fdev="0483:df11"; echo "[F407] already in DFU (0483:df11) -> flashing directly"
  else
    echo "[F407] NOT reachable — neither a Klipper serial nor a DFU device."
    echo "       • The main board goes into DFU by software: its running firmware is asked to restart into it."
    echo "         There are no buttons for this on the main board (only the toolhead has BOOT and RESET)."
    echo "       • Switch the printer off, wait 10 s, switch it on, wait until it has started, then re-run."
    echo "         A board that waits in DFU already shows up with:  lsusb | grep 0483:df11"
    ev "result f407 fail unreachable"
    return 1
  fi
  # NB: a *successful* DFU download still exits non-zero here because dfu-util's auto-leave ('detach')
  # fails on this board ("can't detach"). So judge success by "File downloaded successfully", not $?.
  ev "step f407 flash"
  local nosudo=""; [ "$UI" = display ] && nosudo="NOSUDO=1"     # the udev rule gives dialout the DFU device
  local out; out=$(make flash KCONFIG_CONFIG=config.stm32f407 FLASH_DEVICE="$fdev" $nosudo 2>&1); echo "$out"
  if echo "$out" | grep -qiE "File downloaded successfully|Download[[:space:]]+done"; then
    echo "[F407] firmware WRITTEN OK.  (dfu-util's 'can't detach' is expected on this board — harmless;"
    echo "       the F407 stays in DFU until a POWER-CYCLE, which then boots the new firmware.)"
    NEED_POWERCYCLE=1
    # the chip-ID serial is stable across the flash -> keep printer_MCU.cfg pointing at the right one
    if [ -n "$dev" ]; then
      local cfg="$F407_CFG"
      [ "$(f407_configured)" = "$dev" ] || { [ -f "$cfg" ] && grep -q "stm32f407xx_" "$cfg" && { cp "$cfg" "$cfg.bak"; \
        sed -i -E "s#^serial:.*stm32f407xx_.*#serial: $dev#" "$cfg"; echo "  printer_MCU.cfg serial -> $dev"; }; }
    else
      echo "  (flashed via DFU — after the power-cycle, set the F407 serial: bash scripts/set-mcu-serial.sh)"
    fi
    ev "result f407 ok"
  else
    # `make flash` goes through Klipper's flash_usb.py, which does the 1200-baud touch and then waits
    # only 100 ms after the sysfs path reappears before calling dfu-util -- and on this board the chip
    # is not always usable as DFU by then. It reports "No DFU capable USB device available" and stops,
    # while the F407 arrives in DFU a moment later and sits there waiting. Seen on hardware 2026-08-10
    # on the revert path, which uses the same helper; running the script again succeeded instantly.
    #
    # So look again, for the CONDITION rather than a fixed delay, and finish the job here. Not fixed in
    # flash_usb.py itself on purpose: that is Klipper's file, and a Klipper update would take the patch
    # with it -- the same trap as mcu.py. dfu-util is called without flash_usb.py's `-p <buspath>`,
    # which pins the OLD bus path and would miss the device if it re-enumerated elsewhere.
    echo "[F407] flash_usb.py did not complete — checking whether the chip reached DFU anyway ..."
    local _i _dfu=0
    for _i in 1 2 3 4 5 6 7 8 9 10; do
      lsusb 2>/dev/null | grep -qi "0483:df11" && { _dfu=1; break; }
      sleep 1
    done
    if [ "$_dfu" = 1 ] && [ -f "$KLIPPER_DIR/out/klipper.bin" ]; then
      echo "[F407] it did — flashing directly with dfu-util ..."
      local dfu=(sudo dfu-util); [ "$UI" = display ] && dfu=(dfu-util)
      out=$("${dfu[@]}" -a 0 -s 0x8008000:leave -D "$KLIPPER_DIR/out/klipper.bin" 2>&1); echo "$out"
      if echo "$out" | grep -qiE "File downloaded successfully|Download[[:space:]]+done"; then
        echo "[F407] firmware WRITTEN OK.  ('can't detach' is expected — it stays in DFU until a POWER-CYCLE.)"
        NEED_POWERCYCLE=1
        echo "  (flashed via DFU — after the power-cycle, set the F407 serial: bash scripts/set-mcu-serial.sh)"
        ev "result f407 ok"
        return 0
      fi
    fi
    # Not "was NOT written" (2026-12-14): dfu-util erases and writes sector by sector, so a download that
    # stopped part-way can leave half a firmware. This board has no boot button -- only its running firmware
    # can ask for DFU -- so the way out is to write again while the chip still waits in DFU (it stays there
    # until the power is cut; flash_f407 writes a board found in DFU directly).
    echo "[F407] FLASH FAILED — no 'File downloaded successfully' above. The firmware may be PARTLY written."
    echo "       Do NOT switch the printer off: the main board has no boot button, its DFU mode is asked for by"
    echo "       the running firmware, and a half-written firmware may not be able to do that after a power cut."
    echo "       Run the flash again right now, while the board still waits in DFU mode"
    echo "       (lsusb | grep 0483:df11 shows it):"
    echo "         bash $SELF_DIR/flash_mcus.sh f407      (or: unbound -> 1 -> 1)"
    F407_WRITE_FAILED=1
    ev "result f407 fail write"
    return 1
  fi
}

# ─────────────────────────────────────────
build_f103() {
  ev "start f103"; ev "step f103 build"
  echo "[F103] building (Katapult offset 0x8002000)..."
  if [ ! -f "$KLIPPER_DIR/config.stm32f103" ]; then
    echo "  config.stm32f103 missing -> writing template"
    cat > "$KLIPPER_DIR/config.stm32f103" << 'EOF'
CONFIG_MACH_STM32=y
CONFIG_BOARD_DIRECTORY="stm32"
CONFIG_MCU="stm32f103xe"
CONFIG_CLOCK_FREQ=72000000
CONFIG_SERIAL=y
CONFIG_FLASH_SIZE=0x10000
CONFIG_FLASH_BOOT_ADDRESS=0x8000000
CONFIG_RAM_START=0x20000000
CONFIG_RAM_SIZE=0x5000
CONFIG_STACK_SIZE=512
CONFIG_FLASH_APPLICATION_ADDRESS=0x8002000
CONFIG_STM32_SELECT=y
CONFIG_MACH_STM32F103=y
CONFIG_MACH_STM32F1=y
CONFIG_HAVE_STM32_USBFS=y
CONFIG_STM32_USB_DOUBLE_BUFFER_TX=y
CONFIG_HAVE_STM32_CANBUS=y
CONFIG_STM32_DFU_ROM_ADDRESS=0
CONFIG_STM32_FLASH_START_2000=y
CONFIG_CLOCK_REF_FREQ=8000000
CONFIG_STM32F0_TRIM=16
CONFIG_STM32_SERIAL_USART1=y
CONFIG_SERIAL_BAUD=250000
CONFIG_USB_VENDOR_ID=0x1d50
CONFIG_USB_DEVICE_ID=0x614e
CONFIG_USB_SERIAL_NUMBER="12345"
CONFIG_WANT_ADC=y
CONFIG_WANT_SPI=y
CONFIG_WANT_SOFTWARE_SPI=y
CONFIG_WANT_I2C=y
CONFIG_WANT_SOFTWARE_I2C=y
CONFIG_WANT_HARD_PWM=y
CONFIG_WANT_BUTTONS=y
CONFIG_WANT_TMCUART=y
CONFIG_WANT_NEOPIXEL=y
CONFIG_WANT_PULSE_COUNTER=y
CONFIG_WANT_ST7920=y
CONFIG_WANT_HD44780=y
CONFIG_WANT_ADXL345=y
CONFIG_WANT_LIS2DW=y
CONFIG_WANT_BMI160=y
CONFIG_WANT_MPU9250=y
CONFIG_WANT_ICM20948=y
CONFIG_WANT_THERMOCOUPLE=y
CONFIG_WANT_HX71X=y
CONFIG_WANT_ADS131M0X=y
CONFIG_WANT_ADS1220=y
CONFIG_WANT_LDC1612=y
CONFIG_WANT_SENSOR_ANGLE=y
CONFIG_NEED_SENSOR_BULK=y
CONFIG_WANT_TRIGGER_ANALOG=y
CONFIG_NEED_SOS_FILTER=y
CONFIG_CANBUS_FREQUENCY=1000000
CONFIG_INLINE_STEPPER_HACK=y
CONFIG_HAVE_STEPPER_OPTIMIZED_BOTH_EDGE=y
CONFIG_WANT_STEPPER_OPTIMIZED_BOTH_EDGE=y
CONFIG_HAVE_GPIO=y
CONFIG_HAVE_GPIO_ADC=y
CONFIG_HAVE_GPIO_SPI=y
CONFIG_HAVE_GPIO_I2C=y
CONFIG_HAVE_GPIO_HARD_PWM=y
CONFIG_HAVE_STRICT_TIMING=y
CONFIG_HAVE_CHIPID=y
CONFIG_HAVE_BOOTLOADER_REQUEST=y
EOF
  else echo "  using existing config.stm32f103 (Katapult)"; fi
  make clean KCONFIG_CONFIG=config.stm32f103
  make olddefconfig KCONFIG_CONFIG=config.stm32f103
  mcu_config_ok config.stm32f103 stm32f103xe 0x8002000 || { ev "result f103 fail config"; return 1; }
  make KCONFIG_CONFIG=config.stm32f103 -j4
  build_ok f103     # before install_katapult_inline and its mass erase (see build_ok)
}
# ARCO_KATAPULT_INLINE: tells the installer we are flashing the firmware straight after, so it leaves Klipper
# stopped and the toolhead sitting in Katapult instead of starting Klipper and forcing us to stop it again a line
# later. It also jumps into Katapult itself now (-g), so the flash below connects on the first try rather than
# after a "flash didn't take" retry. Its failure ends the toolhead here (the terminal path used to write on
# regardless); after the erase the installer itself has said that only the toolhead flash brings it back.
install_katapult_inline(){
  if ! ARCO_KATAPULT_INLINE=1 ARCO_DISPLAY_PAUSED=1 bash "$SELF_DIR/install-katapult.sh"; then
    echo "[F103] Katapult was NOT installed -- no firmware written to the toolhead."
    ev "result f103 fail katapult"; return 1
  fi
  [ "$UI" = term ] && { sudo systemctl stop klipper 2>/dev/null || true; }   # belt and braces if it started anyway
  return 0
}
flash_f103() {
  # Katapult on this toolhead? See katapult_answers above; -f (write + verify) needs the device sitting
  # in Katapult already.
  local BIN="$KLIPPER_DIR/out/klipper.bin"

  if [ "$KATAPULT_OK" = 1 ]; then
    # --install-katapult (or "the toolhead is open already" on the display) always installs (2026-11-30): a
    # Katapult record used to win over it, and an owner who had opened the toolhead on purpose got no install.
    echo "[F103] installing Katapult (asked for; the toolhead is open)"
    install_katapult_inline || return 1
  elif [ "$KATAPULT_SEEN" = 1 ]; then
    echo "[F103] Katapult answered a moment ago -> flashing."
    python3 "$FT" -r -d /dev/ttyS0 -b 250000 || true; sleep 2
  else
    echo "[F103] probing the toolhead for Katapult (request bootloader, then ask its status)..."
    if katapult_probe; then
      echo "[F103] Katapult DETECTED on this toolhead -> flashing."
    elif [ "$UI" = display ]; then
      ev "result f103 fail no-katapult"; return 1
    else
      echo "[F103] NO Katapult detected — this F103 still runs old/stock firmware (no bootloader)."
      # The old one-liner weighted these backwards: it warned about [s], which cannot break anything,
      # and made [i] sound trivial although it is the one needing a screwdriver and two covers off.
      echo "      [i] install Katapult — NEEDS THE TOOLHEAD OPEN: two covers off, BOOT and RESET"
      echo "          reachable, printer running. One-time; no button is needed for any flash after."
      echo "      [s] try flashing anyway — SAFE to attempt. flashtool speaks Katapult's protocol, so"
      echo "          without Katapult nothing answers and nothing is written; you just get an error."
      echo "          Use it if you think the probe above misread a toolhead that does have Katapult."
      read -rp "      [i]nstall / [s]kip the probe and try / [c]ancel: " a
      case "$a" in
        i|I|y|Y|j|J)
          install_katapult_inline || return 1 ;;
        s|S)
          echo "      flashing anyway (a successful write will confirm Katapult)." ;;
        *)
          echo "      Cancelled — no F103 flash."; return 0 ;;
      esac
    fi
  fi

  # --- write + verify (the F103 should be sitting in Katapult now) ---
  echo "[F103] flashing Klipper via Katapult (writes + verifies)..."
  ev "step f103 flash"
  local f103ok=0
  F103_BEGAN=0
  f103_write && f103ok=1
  if [ "$f103ok" != 1 ]; then
    # Once more by itself before anyone is asked for a button (2026-12-14): after a write that broke off, Katapult
    # usually still waits and takes the next one; the request (-r) reaches a toolhead whose firmware still runs.
    echo "  the write did not complete -- asking for Katapult again and writing once more ..."
    f103_rerequest
    f103_write && f103ok=1
  fi
  if [ "$f103ok" != 1 ]; then
    # Then the button (2026-12-14). One tap starts a firmware that is on the toolhead, and the write used to follow
    # straight on with Katapult no longer there: the request (-r) now comes after the tap. Two quick taps stay in
    # Katapult with or without a firmware -- only when this Katapult was built with double-reset detection, which the
    # build config of the last install says (CONFIG_ENABLE_DOUBLE_RESET in $KATAPULT_DIR/.config).
    local taps=once
    grep -q '^CONFIG_ENABLE_DOUBLE_RESET=y' "$KATAPULT_DIR/.config" 2>/dev/null && taps=twice
    if [ "$UI" = display ]; then
      ask "reset-$taps" && { f103_rerequest; f103_write && f103ok=1; }
    else
      if [ "$taps" = twice ]; then
        echo "  flash didn't take — tap RESET on the toolhead TWICE, quickly (no BOOT), then press ENTER..."
      else
        echo "  flash didn't take — tap RESET on the toolhead ONCE (no BOOT), then press ENTER..."
      fi
      read -r
      f103_rerequest
      f103_write && f103ok=1
    fi
  fi
  if [ "$f103ok" != 1 ]; then
    if [ "$F103_BEGAN" = 1 ]; then
      # Not "was NOT written" (2026-12-14): Katapult took the connection, so the write began and broke off. Kept for
      # the end of this run and for the display (f103-flash.state "partial"), with the way out: write again while
      # Katapult still waits -- a power-cycle may start the incomplete firmware.
      F103_PARTIAL=1
      _f103_state "partial $(date '+%F %T') -- firmware write broke off, run the toolhead flash again before switching off"
      echo "[F103] FLASH FAILED — the write began and did not complete. The toolhead's firmware may be INCOMPLETE."
      echo "       Do NOT switch the printer off: Katapult still waits on the toolhead now. Run the toolhead flash"
      echo "       again right now:  bash $SELF_DIR/flash_mcus.sh f103   (or on the display: More -> Power ->"
      echo "       Flash MCU firmware, Toolhead (F103))"
      ev "result f103 fail partial"
    else
      echo "[F103] FLASH FAILED — Katapult never took the connection, nothing was written."
      echo "       If Katapult is NOT on this F103 yet:  bash $SELF_DIR/flash_mcus.sh --install-katapult f103"
      echo "       (toolhead open, BOOT and RESET)."
      ev "result f103 fail write"
    fi
    return 1
  fi
  # a REAL flash succeeded -> record that Katapult is present on this F103 (self-heals migrated printers), with
  # the answer it gave this run; a record from the installer a moment ago already holds it and stays
  if [ -n "$KATAPULT_ANSWER" ] || [ ! -f "$KATAPULT_MARK" ]; then
    mkdir -p "$(dirname "$KATAPULT_MARK")" && printf '%s\n%s\n' "$(date '+%F %T')" "$KATAPULT_ANSWER" \
      > "$KATAPULT_MARK" 2>/dev/null || true
  fi
  # Katapult and the firmware are on the toolhead and written + verified: no longer an empty toolhead
  rm -f "$F103_STATE" 2>/dev/null || true
  echo "[F103] firmware WRITTEN OK (Katapult).  Needs a POWER-CYCLE to boot the new app cleanly"
  echo "       (otherwise Klipper races the toolhead reset and reports 'Serial connection closed')."
  NEED_POWERCYCLE=1
  ev "result f103 ok"
}

# ─────────────────────────────────────────
setup_host() {
  ev "start host"; ev "step host build"
  echo "[Host MCU] building + installing..."
  cat > "$KLIPPER_DIR/config.linux" << 'EOF'
CONFIG_MACH_LINUX=y
CONFIG_BOARD_DIRECTORY="linux"
CONFIG_CLOCK_FREQ=50000000
CONFIG_HAVE_GPIO=y
CONFIG_HAVE_GPIO_SPI=y
CONFIG_HAVE_GPIO_I2C=y
CONFIG_HAVE_GPIO_HARD_PWM=y
CONFIG_HAVE_GPIO_BITBANGING=y
EOF
  make clean KCONFIG_CONFIG=config.linux
  make olddefconfig KCONFIG_CONFIG=config.linux
  # a failed build stops here (2026-12-14), named as such: it used to go on to the install, which then failed on a
  # missing klipper.elf and was reported as a failed install
  if ! make KCONFIG_CONFIG=config.linux -j4; then
    echo "[Host MCU] the build FAILED -- nothing installed (see the make output above)."
    ev "result host fail build"; return 1
  fi
  if [ "$UI" = display ]; then
    ev "step host flash"
    # Klipper's `make flash` runs its installer with sudo; the root helper does the same three things
    # (copy klipper.elf, the unit without -r, restart) from a root-owned copy.
    if priv host-mcu-install; then sleep 1; [ -e /tmp/klipper_host_mcu ] && { ev "result host ok"; return 0; }; fi
    ev "result host fail install"; return 1
  fi
  make flash KCONFIG_CONFIG=config.linux   # installs /usr/local/bin/klipper_mcu (sudo used internally)
  # Service + IMPORTANT: remove '-r' (realtime sched_setscheduler fails on this kernel -> exit 255)
  sudo cp "$KLIPPER_DIR/scripts/klipper-mcu.service" /etc/systemd/system/
  sudo sed -i 's| -r -I| -I|' /etc/systemd/system/klipper-mcu.service
  sudo systemctl daemon-reload
  sudo systemctl enable klipper-mcu
  sudo systemctl restart klipper-mcu
  sleep 1
  ls -l /tmp/klipper_host_mcu && echo "  host MCU socket ok" || echo "  WARN: no socket — check status!"
}

# ---- run ----
[ "$DO_F407" = 1 ] && { { build_f407 && flash_f407; } || echo "[F407] not flashed (see message above)"; }
[ "$DO_F103" = 1 ] && { { build_f103 && flash_f103; } || echo "[F103] not flashed (see message above)"; }
[ "$DO_HOST" = 1 ] && { setup_host && echo "[Host] done"; }

# The F407's chip id is read off the running board BEFORE it is put into DFU (it is burned into the chip and
# survives the flash), so flash_f407 normally writes it into printer_MCU.cfg by itself. That read is
# impossible in exactly one case: the board was ALREADY in DFU when we started, because a DFU device does not
# announce a Klipper serial. The placeholder then stays, Klipper cannot connect, and the reason is one line
# of scrollback nobody re-reads. Say it at the end, where it is the last thing on screen.
_cfg="$ARCO_HOME/printer_data/config/printer_MCU.cfg"
if [ "$DO_F407" = 1 ] && grep -q 'CHANGE-your-chip-id' "$_cfg" 2>/dev/null; then
  echo ""
  echo "############################################################################"
  echo "  !! printer_MCU.cfg still has the chip-id PLACEHOLDER — Klipper will NOT"
  echo "     connect to the F407 until this is fixed."
  echo ""
  echo "     Your board's id could not be read (it was already in DFU when this"
  echo "     started). After the power-cycle below, with the printer running, do:"
  echo ""
  echo "         bash $(dirname "$0")/set-mcu-serial.sh && sudo systemctl restart klipper"
  echo "############################################################################"
fi
# an erased toolhead (install-katapult.sh) is not fixed by the power-cycle below: say it last but one
toolhead_empty_msg

# A write that broke off (main board or toolhead) is flashed again before the power goes: the banner says so, and
# when it broke off in this run Klipper stays stopped also when nothing else was written (2026-12-14, see
# reflash_names). It used to start Klipper after a toolhead-only or main-board-only run, which took the toolhead out
# of Katapult, and the display waited for that Klipper before it said anything.
REFLASH=$(reflash_names)
if [ "$NEED_POWERCYCLE" = 1 ] || reflash_now; then
  echo ""
  echo "############################################################################"
  if [ -n "$REFLASH" ]; then                               # see the FLASH FAILED lines above
    echo "  FIRST flash $REFLASH again (see above), THEN power-cycle the printer."
  else
    echo "  POWER-CYCLE THE PRINTER NOW  --  full power OFF (~10 s), then ON."
  fi
  echo ""
  if [ "$NEED_POWERCYCLE" = 1 ]; then
    echo "  The flashed MCU(s) only boot the new firmware after a hardware reset"
    echo "  (the F407 leaves DFU, the F103 leaves Katapult). Klipper auto-starts on"
    echo "  boot and will then connect -- check the 'Loaded MCU' lines in Mainsail."
    echo "  (Klipper is left STOPPED on purpose; the power-cycle starts it cleanly.)"
  else
    echo "  Klipper is left STOPPED on purpose: the board waits for the next flash"
    echo "  where this one left it. The power-cycle after that flash starts Klipper."
  fi
  echo "############################################################################"
  # The display comes back anyway: a frozen last frame reads as a hung printer, while arcoscreen
  # itself shows "Klipper not connected" until the power-cycle -- which is the truth.
  display_resume
  RESTORED=1
  if [ "$NEED_POWERCYCLE" = 1 ]; then
    sync 2>/dev/null || true                # the owner cuts the power next; the rootfs commits every 120 s only
    ev "powercycle"
  else
    ev "finished"        # the display has the "result ... fail write|partial" line and says it at once
  fi
else
  echo ">> Starting Klipper + display..."
  priv klipper-start
  display_resume
  RESTORED=1
  ev "finished"                                            # we paused it above — put the display back
  sleep 3
  systemctl status klipper --no-pager | head -5
  echo ""
  echo "=== Done === Check the 'Loaded MCU' lines in Mainsail."
fi
