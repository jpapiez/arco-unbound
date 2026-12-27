#!/bin/bash
# unbound_setup.sh — the `unbound` menu (/usr/local/bin/unbound runs this; `unleashed` is an alias that
# says it was renamed). Everything the owner of an Arco Unbound printer does over SSH, in one place.
# Usage:  unbound      (or: bash ~/arco-unbound/scripts/unbound_setup.sh)
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
source "$DIR/_arco-lib.sh"

menu() {
  header
  # Every line below fits 80 COLUMNS. PuTTY opens 80x24 by default, and anything wider wraps
  # mid-word. Descriptions that do not fit get a continuation line rather than a longer one.
  # Colour escapes carry no display width, so measure without them.
  printf "${CY}   FIRST INSTALL:${C0}\n"
  # Asked, not asserted (mcu_state in _arco-lib.sh: the same rule as the display). All four fit 80 columns.
  case "$(mcu_state)" in
    CURRENT)   printf "    1)  Flash MCUs            ${CG}(MCUs on Klipper's version — nothing to do)${C0}\n";;
    DIFFERENT) printf "    1)  Flash MCUs            ${CY}(MCUs work · update recommended)${C0}\n";;
    OLD)       printf "    1)  Flash MCUs            ${CR}(MCUs older than v0.13 — flash them!)${C0}\n";;
    *)         printf "    1)  Flash MCUs            ${CC}(klipper is not up — cannot check)${C0}\n";;
  esac
  printf "                              ${CC}F407 (DFU) · F103 (Katapult) · host MCU${C0}\n\n"
  printf "${CY}   BACKUP + MAINTENANCE:${C0}\n"
  printf "    2)  Save / restore SETTINGS ${CC}(the numbers you measured — quick, no reboot)${C0}\n"
  printf "    i)  Save the WHOLE SYSTEM   ${CC}(every file, as one image — reboots)${C0}\n"
  printf "                              ${CC}also: restore an image · go back to Buster${C0}\n"
  printf "    3)  Self-heal guards      ${CC}(check · switch single guards on/off)${C0}\n"
  printf "    r)  Emergency repair      ${CR}(halted, update broke something)${C0}\n\n"
  printf "${CY}   PRINTER:${C0}\n"
  printf "    4)  Features              ${CC}(AddOn.cfg · Mainsail theme · Fluidd)${C0}\n"
  printf "    d)  Display               ${CC}(firmware version · re-flash · restart · click)${C0}\n"
  printf "    a)  AMS                   ${CC}(status · stage · auto-refill)${C0}\n"
  printf "    n)  Network               ${CC}(printer name · .local names · avahi)${C0}\n"
  printf "    b)  Beacon probe          ${CR}(EXPERIMENTAL — not hardware-tested)${C0}\n"
  printf "    s)  Sensorless XY homing  ${CC}(ALTERNATIVE — only if a switch failed)${C0}\n\n"
  printf "${CY}   UPDATE:${C0}\n"
  printf "    6)  Check for updates     ${CC}(kit · git)${C0}\n"
  printf "    c)  Update channel        ${CC}(stable, or beta to test new features early)${C0}\n\n"
  printf "    q)  Quit\n\n"
}

startup_update_check "$0"

while true; do
  menu
  read -rp "   Select: " c
  case "$c" in
    1) a_flash;          pause;;
    2) a_recover;        pause;;
    i|I) a_image_backup; pause;;
    3) a_guards;         pause;;
    r|R) a_emergency;    pause;;
    4) a_addon;          pause;;
    d|D) a_display;      pause;;
    a|A) a_ams;          pause;;
    n|N) a_net;          pause;;
    b|B) a_beacon;       pause;;
    s|S) a_sensorless;   pause;;
    6) a_selfupdate;     pause;;
    c|C) a_channel;      pause;;
    q|Q) echo "Bye."; exit 0;;
    *) ;;
  esac
done
