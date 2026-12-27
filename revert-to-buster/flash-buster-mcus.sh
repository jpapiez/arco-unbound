#!/bin/bash
# flash-buster-mcus.sh — reflash the Arco's MCUs back to Buster (Klipper v0.11) firmware, straight from
# the .bin files next to THIS script (e.g. a USB stick). Run it on the RUNNING Bookworm system (Arco
# Unbound) — it has all the tools (katapult flashtool, dfu-util, modern Python). Do it as the LAST step
# here, then swap the eMMC to Buster. Klipper will NOT reconnect on Bookworm afterwards — that's expected
# (v0.13 host + v0.11 MCUs). Fully reversible: re-run scripts/flash_mcus.sh to go back to v0.13.
#
# Usage:  bash <path-to-stick>/flash-buster-mcus.sh            # menu
#         bash .../flash-buster-mcus.sh f103|f407|all          # non-interactive
#         bash .../flash-buster-mcus.sh check                  # check both files and tools, change nothing
#
# Exit status: 0 done (or `check` passed) -- 1 nothing was stopped for good and nothing written: a check failed,
# a print runs, cancelled -- 3 a board was touched and the run did not complete; the last lines say what state
# each board is in. The setup menu's way back to Buster tells 1 and 3 apart (2026-11-30).
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
F103_BIN=$(ls "$DIR"/arco-f103-*.bin 2>/dev/null | head -1)
F407_BIN=$(ls "$DIR"/arco-f407-*.bin 2>/dev/null | head -1)
# $HOME under sudo is ROOT'S home, and katapult and klipper live in the printer user's. Run from the
# setup menu this happened to work, because the menu keeps HOME; run the way the script's own header
# suggests -- `sudo bash flash-buster-mcus.sh` -- it looked for /root/katapult, did not find it, and
# reported "Katapult flashtool not found" on a printer that has it. Seen on hardware 2026-08-10, in the
# middle of a revert, which is the worst moment for a tool to claim something is missing.
ARCO_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then
  _h=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$_h" ] && ARCO_HOME="$_h"
fi
KATAPULT="$ARCO_HOME/katapult/scripts/flashtool.py"
TTY="${ARCO_F103_TTY:-/dev/ttyS0}"          # toolhead serial (F103)
BAUD="${ARCO_F103_BAUD:-250000}"            # must match the Buster printer.cfg [mcu ...] baud (default 250000)
F407_ADDR=0x8008000                         # F407 app offset (32 KiB) — matches the factory bootloader layout
say(){ echo "  $*"; }
# The .bin must match SHA256SUMS.txt beside it before it goes anywhere near a chip. A stick copy that is
# truncated or damaged would otherwise be written as it is, and a half-written MCU on the way back to
# Buster is one only opening the printer reaches. No list, no entry, or a different hash: not flashed.
SUMS="$DIR/SHA256SUMS.txt"
bin_ok(){         # $1 = .bin path -> 0 only when SHA256SUMS.txt lists it with the same sha256
  local name want have
  name=${1##*/}
  if [ ! -f "$SUMS" ]; then say "SHA256SUMS.txt is missing next to this script -- $name NOT flashed."; return 1; fi
  want=$(tr -d '\r' < "$SUMS" | awk -v n="$name" '{ f = $2; sub(/^\*/, "", f); if (f == n) { print tolower($1); exit } }')
  if [ -z "$want" ]; then say "$name is not listed in SHA256SUMS.txt -- NOT flashed."; return 1; fi
  have=$(sha256sum "$1" 2>/dev/null); have=${have%% *}
  if [ "$have" != "$want" ]; then
    say "$name does NOT match SHA256SUMS.txt (damaged or incomplete copy?) -- NOT flashed."
    say "Copy the revert-to-buster folder onto the stick again, then run this again."
    return 1
  fi
  say "$name: checksum OK"
}

# What a board's step needs before anything is stopped (2026-11-30). Each board used to be checked on its own turn,
# so with a good F103 file and a damaged F407 one the F103 was flashed ("F103 OK") and the run stopped at the main
# board: one chip on Buster firmware, one on the firmware it had, and a printer no system drives. Every selected
# board is checked first now; one that cannot be done stops the run before Klipper is touched.
ready_f103(){
  [ -n "$F103_BIN" ] || { say "no arco-f103-*.bin next to this script -- the F103 cannot be flashed."; return 1; }
  if [ ! -f "$KATAPULT" ]; then
    say "Katapult flashtool not found at $KATAPULT."
    say "Get it:  git clone https://github.com/Arksine/katapult ~/katapult"
    return 1
  fi
  bin_ok "$F103_BIN"
}
ready_f407(){
  [ -n "$F407_BIN" ] || { say "no arco-f407-*.bin next to this script -- the F407 cannot be flashed."; return 1; }
  bin_ok "$F407_BIN"
}
ready_all(){      # $1 $2 = DO103 DO407
  local ok=0
  if [ "$1" = 1 ]; then ready_f103 || ok=1; fi
  if [ "$2" = 1 ]; then ready_f407 || ok=1; fi
  return "$ok"
}

echo "== Buster (v0.11) MCU reflash — from $DIR =="
say "F103 firmware: ${F103_BIN:-NOT FOUND}"
say "F407 firmware: ${F407_BIN:-NOT FOUND}"
[ -n "$F103_BIN$F407_BIN" ] || { echo "No arco-f103-*.bin / arco-f407-*.bin next to this script."; exit 1; }

# `check`: the setup menu asks this before its one confirmation of the way back (2026-11-30). Reads the files,
# stops and writes nothing, so it needs neither the print guard nor the lock.
if [ "${1:-}" = check ]; then
  if ready_all 1 1; then say "both MCU files and the tools are ready."; exit 0; fi
  say "NOT ready -- nothing was stopped or written."
  exit 1
fi

# Not while a print is running: this stops Klipper, and a print cannot resume from where its host went
# away. The same question scripts/_print-guard.sh asks for the kit's own flash scripts, written out here
# because this file runs from a stick, without the kit beside it. Asked through Moonraker; when nobody
# answers (Klipper down, no curl) nothing is refused -- nothing prints then.
_ps=""
if command -v curl >/dev/null 2>&1; then
  _ps=$(curl -s --max-time 4 "${ARCO_MOONRAKER:-http://127.0.0.1:7125}/printer/objects/query?print_stats" 2>/dev/null \
        | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)
fi
case "$_ps" in
  printing|paused)
    echo "This printer is $_ps right now, and flashing the MCUs stops Klipper."
    echo "Wait until the print has finished (or cancel it), then run this again. Nothing was changed."
    exit 1;;
esac

# One MCU flash at a time: the lock scripts/flash_mcus.sh and the display's MCU flash take, so neither
# resets a chip while this writes it. This file runs from a stick and may meet a system without flock;
# then it goes on as before.
# The lock file as fd 9, opened exactly as scripts/flash_mcus.sh does (see the comment there): an existing
# file read-only, since fs.protected_regular refuses O_CREAT on another user's file in a sticky directory.
# ARCO_MCU_LOCKS (space-separated paths) is for the tests only (2026-12-14), as in scripts/flash_mcus.sh.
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
if command -v flock >/dev/null 2>&1; then
  mcu_lock_open
  if ! flock -n 9; then
    echo "Another MCU flash is running (from the display or an SSH session) -- wait for it, then run this again."
    exit 1
  fi
fi

SEL="${1:-}"
if [ -z "$SEL" ]; then
  echo; echo "  Flash which?  [1] F103 (toolhead)  [2] F407 (mainboard)  [a] both  [c] cancel"
  read -rp "  > " k
  case "$k" in 1) SEL=f103;; 2) SEL=f407;; a|A) SEL=all;; *) echo "cancelled"; exit 0;; esac
fi
DO103=0; DO407=0
case "$SEL" in f103) DO103=1;; f407) DO407=1;; all) DO103=1; DO407=1;; *) echo "unknown: $SEL"; exit 2;; esac
if ! ready_all "$DO103" "$DO407"; then
  echo
  echo "== NOT STARTED =="
  say "Nothing was stopped or written: Klipper, the display and both boards are as they were."
  say "Copy the revert-to-buster folder onto the stick again (or install what is named above), then run this again."
  exit 1
fi

# Every failure below used to be a printed line and nothing else, so the script exited 0 whatever
# happened -- the last statement is a say(). Read by a human that is fine; called from anything it is
# dangerous. The setup menu runs this and then arms the eMMC restore, and a silent success on a failed
# flash would arm it with the MCUs still on v0.13: Buster host, v0.13 chips, and no tooling left to
# reach them without opening the printer. So failures are collected and reported in the exit status.
FAILED=""
note_fail(){ FAILED="$FAILED $1"; }

# What each board went through, for the last word of the run -- and of a run that is cut short. Klipper is stopped
# below; until the first chip is asked into its bootloader nothing has changed, and a way out there (a failed tool
# install, Ctrl+C, an SSH session that drops) used to leave Klipper and the display stopped until the next reboot
# (audit 2026-11-30). WROTE says whether that moment has passed.
STOPPED=0; WROTE=0
F103_STATE=untouched; F407_STATE=untouched
board_line(){     # $1 = F103|F407, $2 = its state
  case "$2" in
    untouched)  say "$1: not touched -- it still runs the firmware it had.";;
    bootloader) say "$1: waits in its bootloader, nothing written -- a power-cycle starts the firmware it had.";;
    writing)    say "$1: the write was cut off -- its firmware is incomplete. Do NOT switch off; run this again now.";;
    failed)     say "$1: the write did not complete -- its firmware may be incomplete. Run this again before switching off.";;
    nodfu)      say "$1: asked into DFU, never appeared there, nothing written -- switch off and on, then run this again.";;
    done)       say "$1: Buster firmware (v0.11) written.";;
  esac
}
board_states(){
  [ "$DO103" = 1 ] && board_line F103 "$F103_STATE"
  [ "$DO407" = 1 ] && board_line F407 "$F407_STATE"
  return 0
}

# The display host arcoscreen is a systemd USER service of mks. It holds no MCU port, but it keeps
# sending G-code through Moonraker and would paint error pages while the chips sit in bootloaders.
# Paused for the flash, started again at the end only if it was running.
_display_ctl(){   # start|stop|is-active
  local uid; uid=$(id -u mks 2>/dev/null || echo 1000)
  if [ "$(id -u)" = 0 ]; then
    sudo -u mks XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user "$1" arcoscreen 2>/dev/null
  else
    systemctl --user "$1" arcoscreen 2>/dev/null
  fi
}
DISPLAY_WAS_ACTIVE=0
_display_ctl is-active >/dev/null && DISPLAY_WAS_ACTIVE=1
display_resume(){ if [ "$DISPLAY_WAS_ACTIVE" = 1 ]; then _display_ctl start || true; fi; }
KLIPPER_WAS_ACTIVE=0
systemctl is-active --quiet klipper 2>/dev/null && KLIPPER_WAS_ACTIVE=1

# One place for every way out once Klipper is stopped. Before the first write it all goes back as it was. After it
# Klipper stays off (a v0.13 host cannot talk to a chip on v0.11, and one still on v0.13 waits for the run to be
# repeated), and a run cut short says what each board is in.
on_exit(){
  local rc=$?
  trap - EXIT; trap '' INT TERM HUP PIPE
  if [ "$STOPPED" = 1 ]; then
    if [ "$WROTE" = 0 ]; then
      if [ "$rc" -ge 129 ]; then
        echo; echo "!! interrupted before anything was written -- Klipper and the display start again."
      fi
      if [ "$KLIPPER_WAS_ACTIVE" = 1 ]; then sudo systemctl start klipper 2>/dev/null || true; fi
    elif [ "$rc" -ge 129 ]; then
      echo; echo "!! interrupted while the MCUs were being flashed. Where each board stands:"
      board_states
      say "Run this again to finish; Klipper stays stopped until then."
      rc=3
    fi
    display_resume
  fi
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
trap 'exit 141' PIPE

STOPPED=1
echo; say "Stopping Klipper (frees the serial ports) and pausing the display..."
sudo systemctl stop klipper 2>/dev/null || true
if [ "$DISPLAY_WAS_ACTIVE" = 1 ]; then _display_ctl stop || true; fi
# systemctl returns as soon as the unit is 'stopped', but the kernel releases the MCU serial
# fds a beat later. The F407 1200-baud DFU touch and Katapult both need the port truly free,
# so settle before touching them. (A missing settle — or a klipper that never actually stopped —
# is the most likely reason an F407 flash silently doesn't take.)
sleep 2
if systemctl is-active --quiet klipper 2>/dev/null; then
  say "WARNING: Klipper is STILL running — 'sudo systemctl stop klipper' may have failed (sudo?)."
  say "         The flash will likely fail. Stop it manually, then re-run this script."
fi
command -v dfu-util   >/dev/null 2>&1 || sudo apt-get install -y dfu-util
python3 -c 'import serial' 2>/dev/null || sudo apt-get install -y python3-serial

# The files and the flashtool were checked before Klipper was stopped (ready_all).
if [ "$DO103" = 1 ]; then
  echo; echo "== F103 (toolhead) via Katapult =="
  WROTE=1; F103_STATE=bootloader
  say "requesting bootloader (F103 -> Katapult, no button)..."
  python3 "$KATAPULT" -r -d "$TTY" -b "$BAUD" || say "(request nonzero — may already be in Katapult)"
  sleep 2
  say "flashing $(basename "$F103_BIN") ..."
  F103_STATE=writing
  if python3 "$KATAPULT" -d "$TTY" -b "$BAUD" -f "$F103_BIN"; then say "F103 OK"; F103_STATE=done; else
    # once more by itself first, then the button (2026-12-14, as scripts/flash_mcus.sh): Katapult usually still waits
    # after a write that broke off. A tap starts a firmware that is on the toolhead, so Katapult is asked for after
    # it; two quick taps keep Katapult only when it was built with double-reset detection (its last build config).
    say "didn't take — asking for Katapult again and writing once more ..."
    python3 "$KATAPULT" -r -d "$TTY" -b "$BAUD" || true
    sleep 2
    if python3 "$KATAPULT" -d "$TTY" -b "$BAUD" -f "$F103_BIN"; then say "F103 OK"; F103_STATE=done; else
      _taps=ONCE
      grep -q '^CONFIG_ENABLE_DOUBLE_RESET=y' "$ARCO_HOME/katapult/.config" 2>/dev/null && _taps="TWICE, quickly"
      say "still not -- tap RESET on the toolhead $_taps (no BOOT), then press ENTER..."; read -r
      python3 "$KATAPULT" -r -d "$TTY" -b "$BAUD" || true
      sleep 2
      if python3 "$KATAPULT" -d "$TTY" -b "$BAUD" -f "$F103_BIN"; then say "F103 OK"; F103_STATE=done
      else say "F103 FAILED"; F103_STATE=failed; note_fail F103; fi
    fi
  fi
fi

# A *successful* DFU download still exits NON-ZERO on this board: dfu-util's auto-leave ('detach') fails
# with "can't detach", which is harmless — the F407 simply stays in DFU until the power-cycle. Judging by
# $? therefore reports FAILED on a flash that worked, and sends the user back through BOOT0 for nothing.
# Judge by the download message instead, exactly as scripts/flash_mcus.sh does.
dfu_ok() {
  local out; out=$("$@" 2>&1); echo "$out"
  echo "$out" | grep -qiE "File downloaded successfully|Download[[:space:]]+done"
}

# Which F407 is this printer's? (2026-12-14, the rule of f407_pick in scripts/flash_mcus.sh) The first match of three
# patterns was taken, the last of them any Klipper USB device: with no F407 under its name another Klipper board (an
# accelerometer, say) got the 1200-baud touch, and with two F407 on the USB the first one was written with v0.11. The
# configured [mcu] serial wins when it is among the boards; without it exactly one board is taken. Several boards and
# none configured -- or more than one board already waiting in DFU, where dfu-util cannot be told which -- and
# nothing is written.
BYID="${ARCO_BYID_DIR:-/dev/serial/by-id}"
F407_CFG="$ARCO_HOME/printer_data/config/printer_MCU.cfg"
F407_SERIAL=""; F407_AMBIGUOUS=0; F407_WHY=""
f407_configured(){ awk '/^\[mcu\][[:space:]]*$/{f=1;next} /^\[/{f=0} f && /^serial[[:space:]]*:/{sub(/^serial[[:space:]]*:[[:space:]]*/,""); sub(/[[:space:]]+$/,""); print; exit}' "$F407_CFG" 2>/dev/null; }
f407_pick(){
  local cur c n=0 dfu
  F407_SERIAL=""; F407_AMBIGUOUS=0; F407_WHY=""
  dfu=$(lsusb 2>/dev/null | grep -ci 0483:df11)
  if [ "${dfu:-0}" -gt 1 ]; then
    F407_AMBIGUOUS=1; F407_WHY="$dfu boards wait in DFU mode (0483:df11)"; return 0
  fi
  cur=$(f407_configured)
  for c in "$BYID"/*stm32f407*; do
    [ -e "$c" ] || continue
    [ -n "$cur" ] && [ "$c" = "$cur" ] && { F407_SERIAL="$c"; return 0; }
    n=$((n + 1)); F407_SERIAL="$c"
  done
  if [ "$n" -gt 1 ]; then
    F407_SERIAL=""; F407_AMBIGUOUS=1
    F407_WHY="$n F407 boards are connected and none of them is the one in printer_MCU.cfg"
  fi
  return 0
}

# A board that failed leaves the next one alone (2026-11-30): repeating the run is safe, and one board changed is
# less to explain than two.
if [ "$DO407" = 1 ] && [ -n "$FAILED" ]; then
  echo; say "F407 left alone: the F103 did not complete."
elif [ "$DO407" = 1 ]; then
  echo; echo "== F407 (mainboard) via USB-DFU =="
  FLASH_USB="$ARCO_HOME/klipper/scripts/flash_usb.py"
  f407_pick
  if [ "$F407_AMBIGUOUS" = 1 ]; then
    say "F407 NOT flashed: $F407_WHY -- not choosing one, nothing written."
    say "Unplug the board that is not this printer's (or set the [mcu] serial in $F407_CFG), then run this again."
    note_fail F407
  elif lsusb 2>/dev/null | grep -qi 0483:df11; then
    say "F407 already in DFU -> flashing $(basename "$F407_BIN") -> $F407_ADDR ..."
    WROTE=1; F407_STATE=writing
    if dfu_ok sudo dfu-util -a 0 -s "${F407_ADDR}:leave" -D "$F407_BIN"; then
      say "F407 OK  ('can't detach' above is expected — it stays in DFU until the power-cycle)"; F407_STATE=done
    else say "F407 FAILED — no 'File downloaded successfully' above."; F407_STATE=failed; note_fail F407; fi
  elif [ -f "$FLASH_USB" ] && [ -n "$F407_SERIAL" ]; then
    # No button: Klipper's flash_usb.py reboots the running F407 into DFU (1200-baud touch), then dfu-util
    # writes at the app address. Same path 'make flash' uses.
    say "reboot-to-DFU (no button) + flash via flash_usb.py: $F407_SERIAL"
    WROTE=1; F407_STATE=writing
    if ( cd "$ARCO_HOME/klipper" && dfu_ok python3 "$FLASH_USB" -t stm32f407xx -d "$F407_SERIAL" -s "$F407_ADDR" "$F407_BIN" ); then
      say "F407 OK  ('can't detach' above is expected — it stays in DFU until the power-cycle)"; F407_STATE=done
    else
      # flash_usb.py does the 1200-baud touch and the dfu-util call back to back, and on this board the
      # chip is not always enumerated as DFU by the time dfu-util looks: it reports "No DFU capable USB
      # device available" and gives up, while the F407 arrives in DFU a moment later and sits there.
      # Seen on hardware 2026-08-10 -- the first attempt failed, and running the whole script again
      # succeeded instantly through the 'already in DFU' branch above. So look again here instead of
      # sending the user round the loop: the chip is usually already waiting.
      say "flash_usb.py did not complete — checking whether the F407 reached DFU anyway ..."
      _dfu=0
      for _i in 1 2 3 4 5 6 7 8 9 10; do
        lsusb 2>/dev/null | grep -qi 0483:df11 && { _dfu=1; break; }
        sleep 1
      done
      if [ "$_dfu" = 1 ]; then
        say "it did — flashing directly ..."
        if dfu_ok sudo dfu-util -a 0 -s "${F407_ADDR}:leave" -D "$F407_BIN"; then
          say "F407 OK  ('can't detach' above is expected — it stays in DFU until the power-cycle)"; F407_STATE=done
        else say "F407 FAILED — no 'File downloaded successfully' above."; F407_STATE=failed; note_fail F407; fi
      else
        say "F407 FAILED — it never appeared in DFU. Switch the printer off and on, then run this again."
        F407_STATE=nodfu; note_fail F407
      fi
    fi
  else
    say "flash_usb.py or the F407 serial not found. If the main board waits in DFU already (after an earlier try),"
    say "press ENTER to write it. Otherwise press ENTER, switch the printer off and on, and run this again"
    say "(the main board goes into DFU by software; it has no buttons for that)."
    read -r
    if lsusb 2>/dev/null | grep -qi 0483:df11; then
      WROTE=1; F407_STATE=writing
      if dfu_ok sudo dfu-util -a 0 -s "${F407_ADDR}:leave" -D "$F407_BIN"; then
        say "F407 OK  ('can't detach' above is expected — it stays in DFU until the power-cycle)"; F407_STATE=done
      else say "F407 FAILED — no 'File downloaded successfully' above."; F407_STATE=failed; note_fail F407; fi
    else say "no DFU device (0483:df11) — F407 NOT flashed."; note_fail F407; fi
  fi
fi

echo
if [ -n "$FAILED" ]; then
  echo "== NOT DONE =="
  say "FAILED:$FAILED — read the messages above; nothing else should be attempted yet."
  say "Do NOT put the Buster image on the eMMC now. A Buster system (Klipper v0.11)"
  say "cannot talk to an MCU still running the Unbound firmware (v0.14, v0.13 on older installs), and once the eMMC is swapped the"
  say "tools that reach these chips are gone — only opening the printer would help."
  if [ "$WROTE" = 0 ]; then
    say "Nothing was written to either board; Klipper and the display start again."
    say "Fix the cause and run this again; it is safe to repeat."
    exit 1
  fi
  say "Where each board stands:"
  board_states
  say "Fix the cause and run this again; it is safe to repeat."
  exit 3
fi
echo "== DONE =="
say "POWER-CYCLE the printer, then swap the eMMC to Buster and boot it."
say "(Klipper won't reconnect on Bookworm now — expected. To undo: scripts/flash_mcus.sh puts the Unbound firmware back.)"
exit 0
