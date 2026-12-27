#!/bin/bash
# _print-guard.sh — "is a print running?" for the scripts that stop Klipper or take the panel away.
# Sourced, not run:   . "$(dirname "$0")/_print-guard.sh"
#
# Flashing an MCU stops Klipper, and flashing the display leaves the panel dark for a quarter of an hour.
# Until 2026-11-26 only one menu entry asked whether a print was running (display-menu.sh, f); the scripts
# themselves did not, so `unbound` -> 1, a direct call over SSH and the revert path all stopped Klipper in the
# middle of a print without a word -- a print cannot resume from where its host went away.
# The question belongs in the script that does the stopping, so no caller can forget it.
#
# It is asked through Moonraker (print_stats), exactly as selfflash/install-unbound.sh and _arco-lib.sh do.
# NO ANSWER IS NOT A REFUSAL: Klipper down, Moonraker down or no curl is precisely the situation in which
# these scripts are needed (an MCU that no longer connects is repaired by flashing it), and nothing prints
# while Klipper is down. That reason holds for the scripts that stop Klipper, not for a kit update, a channel switch
# or a settings restore: those use arco_refuse_if_printing_strict below (2026-12-14).
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

# printing | paused | standby | complete | cancelled | error | "" (nobody answered)
arco_print_state(){
  command -v curl >/dev/null 2>&1 || return 0
  curl -s --max-time 4 "${ARCO_MOONRAKER:-http://127.0.0.1:7125}/printer/objects/query?print_stats" 2>/dev/null \
    | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1
}

# arco_refuse_if_printing "<what the caller is about to do>"
# Returns 1 and says why while a print is running or paused; 0 otherwise. Call it BEFORE anything is stopped.
arco_refuse_if_printing(){
  local st; st="$(arco_print_state)" || st=""
  case "$st" in
    printing|paused)
      echo "!! This printer is $st right now, and $1."
      echo "   Wait until the print has finished (or cancel it), then run this again. Nothing was changed."
      return 1;;
  esac
  return 0
}

# arco_refuse_if_printing_strict "<what the caller is about to do>"   (2026-12-14)
# For the callers to whom "no answer" proves nothing: a kit update (the daily timer among them), a channel switch,
# a settings restore. Moonraker not answering does not mean Klipper is down -- a Moonraker restart or crash during a
# print looks exactly like that -- so the klipper service itself is asked then.
#   0  no print: Moonraker answered without one, or neither Moonraker nor the klipper service runs
#   1  a print is printing or paused (said, as arco_refuse_if_printing says it)
#   2  cannot be told: Moonraker gave no answer while the klipper service runs (said); the caller decides
# Moonraker answering without a print state (Klipper not ready, in error, starting) is no print: a print needs a
# ready Klipper, and an update is exactly what such a printer may need.
arco_refuse_if_printing_strict(){
  local out rc st
  if ! command -v curl >/dev/null 2>&1; then
    rc=127
  else
    out="$(curl -s --max-time 4 "${ARCO_MOONRAKER:-http://127.0.0.1:7125}/printer/objects/query?print_stats" 2>/dev/null)"
    rc=$?
  fi
  if [ "$rc" = 0 ]; then
    st="$(printf '%s\n' "$out" | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)"
    case "$st" in
      printing|paused)
        echo "!! This printer is $st right now, and $1."
        echo "   Wait until the print has finished (or cancel it), then run this again. Nothing was changed."
        return 1;;
    esac
    return 0
  fi
  if command -v systemctl >/dev/null 2>&1 && [ "$(systemctl is-active klipper 2>/dev/null)" = active ]; then
    echo "!! Moonraker does not answer, but Klipper is running: whether a print is running cannot be told,"
    echo "   and $1."
    return 2
  fi
  return 0
}

# After a 2 from arco_refuse_if_printing_strict, on a terminal: the owner may say that no print runs. 0 = go on.
arco_go_on_unknown(){
  local a
  printf "   Go on anyway? Only if you are sure no print is running. [y/N]: "
  read -r a || a=""
  case "$a" in y|Y) return 0;; esac
  echo "   Nothing was changed."
  return 1
}
