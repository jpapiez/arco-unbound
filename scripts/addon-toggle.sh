#!/bin/bash
# addon-toggle.sh — enable/disable your AddOn.cfg (custom optimizations) in printer.cfg.
# Toggles the `[include AddOn.cfg]` line. AddOn.cfg = the kit's optional features plus your own tweaks.
# Usage:  bash addon-toggle.sh on|off|status
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
CFG="$HOME/printer_data/config/printer.cfg"
ADDON="$HOME/printer_data/config/AddOn.cfg"
[ -f "$CFG" ] || { echo "ERROR: $CFG not found"; exit 1; }

present(){ grep -qE '^[[:space:]]*#?[[:space:]]*\[include AddOn\.cfg\]' "$CFG"; }
state(){
  if grep -qE '^[[:space:]]*\[include AddOn\.cfg\]' "$CFG"; then echo ON
  elif grep -qE '^[[:space:]]*#[[:space:]]*\[include AddOn\.cfg\]' "$CFG"; then echo OFF
  else echo MISSING; fi
}

# printer.cfg's plain board fan follows the include as it really is after the sed (review 1.0.12): "off" used to
# switch the plain fan on whatever the sed had done, and an include the sed did not match (or one switched on
# again by hand) then claimed PA2 twice -- "pin PA2 used multiple times", and Klipper did not start. Every Klipper
# start checks it once more (addon_features.py --sync in apply-addon-merge.sh).
board_fan_follow(){
  local now; now="$(state)"
  if [ "$now" = ON ]; then
    python3 "$DIR/addon_features.py" --include "$ADDON" "$CFG" on \
      || echo "  !! could not check the board fan block in printer.cfg -- see AddOn features (board_fan)"
  else
    python3 "$DIR/addon_features.py" --include "$ADDON" "$CFG" off \
      || echo "  !! could not switch printer.cfg's [output_pin board_fan] on -- the board fan may not run"
  fi
}

case "${1:-status}" in
  on)
    # An include is only safe once the file behind it exists -- klipper refuses to start on a
    # missing include, and this is the only place that writes it. Seed it before, not after.
    if [ ! -f "$ADDON" ]; then
      bash "$DIR/install-addon-cfg.sh" "$ADDON" || {
        echo "ERROR: AddOn.cfg is missing and could not be seeded -- refusing to add an include"
        echo "       to a file that does not exist (klipper would not start). printer.cfg untouched."
        exit 1; }
    fi
    if present; then
      sed -i 's|^\([[:space:]]*\)#[[:space:]]*\(\[include AddOn\.cfg\]\)|\1\2|' "$CFG"
    elif grep -qE '^\[include [^]]*unbound_macro\.cfg\]' "$CFG"; then
      # Same place the printer.cfg template has it: right after the kit's macro file, whose macros
      # several AddOn features extend.
      sed -i '0,/^\[include [^]]*unbound_macro\.cfg\]/{/^\[include [^]]*unbound_macro\.cfg\]/a [include AddOn.cfg]
}' "$CFG"
      echo "  (AddOn.cfg include was missing -> added after unbound_macro.cfg)"
    else
      sed -i '1a [include AddOn.cfg]' "$CFG"
      echo "  (AddOn.cfg include was missing -> added near top)"
    fi
    # (2026-12-14) the board fan: AddOn.cfg's PID fan and printer.cfg's plain [output_pin board_fan] claim the same
    # pin. Back on, the plain one is commented again while AddOn.cfg's feature board_fan is on. (Review 1.0.12) The
    # fan follows the state the file really has now, not the one asked for: see board_fan_follow.
    board_fan_follow
    echo "AddOn.cfg: $(state)"
    ;;
  off)
    sed -i 's|^\([[:space:]]*\)\(\[include AddOn\.cfg\]\)|\1# \2|' "$CFG"
    # (2026-12-14) the PID board fan of AddOn.cfg goes with the include, and PA2 was then driven by nothing: the plain
    # [output_pin board_fan] of printer.cfg comes on instead, as the features menu does for board_fan alone.
    board_fan_follow
    echo "AddOn.cfg: $(state)"
    # A script interface, so no question here (the menu asks); but the effect is too big to leave unsaid.
    # (2026-12-14) Klipper does not stop a print on an unknown command, so the kit keeps fallbacks of its own: G30
    # stops a print with a message instead of printing without a mesh, M600 and M601 only pause. The core sections
    # ([respond], [save_variables], [exclude_object], the MCU timing) are in the kit's unbound_macro.cfg.
    echo "WARNING: the bed mesh step of the kit's slicer profile UNBOUND (G30) and the two-step filament change"
    echo "         (M600) are in AddOn.cfg. Without it a print sliced with UNBOUND stops at G30 with a message,"
    echo "         and M600 only pauses. The adaptive profiles measure their own mesh. On again: bash addon-toggle.sh on"
    ;;
  status) echo "AddOn.cfg: $(state)";;
  *) echo "Usage: bash addon-toggle.sh on|off|status"; exit 1;;
esac

[ "${1:-}" = status ] || echo "Run RESTART in Mainsail (or: sudo systemctl restart klipper) to apply."
