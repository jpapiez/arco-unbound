#!/bin/bash
# display-flash.sh — write the Arco Unbound display firmware to the panel over /dev/ttyS1.
#
#   bash display-flash.sh [file.tft] [--baud 115200|230400]   (as mks, or as root: it switches to mks)
#
# Without a file it flashes the kit's own firmware/display/arco-unbound.tft. Without --baud: 230400 (~9 minutes,
# clean on the Arco 2026-11-15), falling back to 115200 (~15 minutes) when that fails, on this printer from then on.
# Nothing faster: 921600 froze the host twice, 460800 hung the panel (2026-11-09).
# The display service is the only writer on the panel UART, so it is stopped first and started again afterwards,
# also when the flash fails -- and also when this script is cut short (Ctrl+C, an SSH session that drops, a
# kill): until 2026-11-26 that left the service stopped and the panel dark until the next reboot. An interrupted
# flash is harmless: the panel waits in its update mode and arcoscreen flashes again on its next start, which is
# exactly the start the handler below gives it.
# Not while a print is running or paused (scripts/_print-guard.sh): the panel is dark for 10-15 minutes.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
KITDIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME=mks

as_mks() {
  if [ "$(id -un)" = "$USER_NAME" ]; then "$@"
  else sudo -u "$USER_NAME" XDG_RUNTIME_DIR="/run/user/$(id -u "$USER_NAME")" "$@"; fi
}

# Exit status: flashcli's (0 done, 1 the upload failed, 2 the panel is busy, 3 the file was refused, 4 --factory: the
# panel does not answer as the factory firmware), and 5 when this script refused before anything was sent (a print
# or an MCU flash is running): the panel is as it was. 5 is its own (2026-12-14): the way back to Buster
# (_arco-lib.sh, a_revert_to_buster) read the 1 it used to be as "the upload broke off, the panel waits in update mode".
REFUSED=5
echo "Arco Unbound - display firmware"
if . "$KITDIR/scripts/_print-guard.sh" 2>/dev/null; then
  arco_refuse_if_printing "flashing the display leaves the panel dark for 10 to 15 minutes" || exit "$REFUSED"
else
  echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
fi

# Not while an MCU flash runs (2026-12-14). The display drives that flash and answers its questions; stopping the
# display service took that away, and the flash ended at its next step, possibly with the toolhead erased.
# flash_mcus.sh waits for a running display flash; this is the other direction. Every MCU flash holds this lock for
# its whole run. The file is opened read-only, as the MCU scripts open one that is not theirs (fs.protected_regular),
# and only a shared lock is tried in a subshell, so it is dropped again at once. -E tells a held lock (75) from any
# other error; without flock nothing can be told and the flash goes on as before.
MCU_LOCKS="${ARCO_MCU_LOCKS:-/run/lock/arco-mcuflash.lock /tmp/arco-mcuflash.lock}"   # overridable for the tests only
mcu_flash_running(){
  command -v flock >/dev/null 2>&1 || return 1
  local L rc
  for L in $MCU_LOCKS; do
    [ -e "$L" ] || continue
    ( { exec 8<"$L"; } 2>/dev/null || exit 0; flock -n -s -E 75 8 ) 2>/dev/null; rc=$?
    [ "$rc" = 75 ] && return 0
  done
  return 1
}
if mcu_flash_running; then
  echo "!! An MCU firmware flash is running (from the display or another SSH session)."
  echo "   Do not switch the printer off. Run this again once that flash has finished."
  exit "$REFUSED"
fi

# One place starts the display service again, for every way out of this script.
STOPPED=0
start_display_again(){
  local rc=$?
  trap - EXIT; trap '' INT TERM HUP PIPE
  if [ "$STOPPED" = 1 ]; then
    if [ "$rc" -ge 129 ]; then
      echo ""
      echo "!! interrupted -- starting the display service again. If the upload had begun, the panel waits"
      echo "   in its update mode and the service flashes it again by itself (about 10 minutes)."
    fi
    as_mks systemctl --user start arcoscreen 2>/dev/null || true
  fi
  exit "$rc"
}
trap start_display_again EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
trap 'exit 141' PIPE

STOPPED=1
as_mks systemctl --user stop arcoscreen 2>/dev/null || true
sleep 1
cd "$KITDIR" || exit 1
as_mks python3 -m arcoscreen.flashcli "$@"
rc=$?
sleep 3                                      # the panel restarts after a flash; the service starts in the handler
exit $rc
