#!/bin/bash
# addon-features.sh - whiptail checklist to enable/disable individual AddOn.cfg features.
# Toggles the #@FEAT ... #@ENDFEAT blocks (via addon_features.py) + the board_fan<->printer.cfg
# coupling, then restarts Klipper and verifies it comes back up. Run from the setup menu.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
ADDON="${ADDON:-$HOME/printer_data/config/AddOn.cfg}"
PRINTER="${PRINTER:-$HOME/printer_data/config/printer.cfg}"
PY="$DIR/addon_features.py"

[ -f "$ADDON" ] || { echo "AddOn.cfg not found: $ADDON"; exit 1; }
command -v whiptail >/dev/null 2>&1 || { echo "whiptail missing (sudo apt install whiptail)"; exit 1; }

# 0) A feature the kit has withdrawn (#@RETIRE in the template) is not offered (2026-12-14). auto_mode carried the
# print start of the kit's slicer profiles: switched off here without a question, every print sliced with them
# stopped after the mesh; those macros are fixed in unbound_macro.cfg now. A withdrawn block still in AddOn.cfg (no
# Klipper start since the update) is taken out first by the same merge an update runs, backup included. Should the
# merge leave it in place, it is still not listed, and the apply below switches it off: switched off, a copy here
# cannot win over the kit's fixed one.
TPL="$DIR/../config/templates/AddOn.cfg.template"
RETIRED=" $(grep -oE '^#@RETIRE[[:space:]]+[^[:space:]]+' "$TPL" 2>/dev/null | awk '{print $2}' | tr '\n' ' ')"
for id in $RETIRED; do
  if grep -qE "^#@FEAT[[:space:]]+${id}[[:space:]]*[|]" "$ADDON" 2>/dev/null; then
    echo "AddOn.cfg still carries '$id', which the kit has withdrawn - bringing AddOn.cfg up to date first:"
    python3 "$DIR/addon_merge.py" apply "$ADDON" "$TPL" 2>&1 | sed 's/^/  /'
    break
  fi
done

# 1) feature list:  id<TAB>state<TAB>desc (withdrawn ones left out)
mapfile -t FEATS < <(python3 "$PY" --list "$ADDON" | awk -F'\t' -v r="$RETIRED" 'index(r, " " $1 " ") == 0')
[ "${#FEATS[@]}" -gt 0 ] || { echo "No #@FEAT blocks found in $ADDON."; exit 1; }

# 2) build whiptail --checklist args (tag item state) + measure widest content
args=()
maxtag=0; maxdesc=0
for f in "${FEATS[@]}"; do
  id="${f%%$'\t'*}"; rest="${f#*$'\t'}"; state="${rest%%$'\t'*}"; desc="${rest#*$'\t'}"
  args+=( "$id" "$desc" "$state" )
  [ "${#id}"   -gt "$maxtag"  ] && maxtag=${#id}
  [ "${#desc}" -gt "$maxdesc" ] && maxdesc=${#desc}
done

# 3) size the box to fit the content, clamped to the terminal (no truncated descriptions)
cols=$(tput cols 2>/dev/null || echo 80); rows=$(tput lines 2>/dev/null || echo 24)
width=$(( maxtag + maxdesc + 16 ))          # [*] prefix + tag/desc gap + borders + scrollbar
[ "$width" -gt $(( cols - 2 )) ] && width=$(( cols - 2 ))
[ "$width" -lt 60 ] && width=60
listh=${#FEATS[@]}
height=$(( listh + 8 ))
if [ "$height" -gt $(( rows - 2 )) ]; then
  height=$(( rows - 2 )); listh=$(( height - 8 )); [ "$listh" -lt 3 ] && listh=3
fi

# 4) the checklist
SEL=$(whiptail --title "Arco Unbound - AddOn Features" \
  --checklist "Space = toggle, Tab -> <Ok>. Enabled features:" \
  "$height" "$width" "$listh" "${args[@]}" 3>&1 1>&2 2>&3) || { echo "(cancelled - nothing changed)"; exit 0; }
SEL=$(echo "$SEL" | tr -d '"')

# 4) warn before turning G30 off. The feature id is g30_measure; the old check looked for "g30", which
# no block carries, so it asked on every run and never kept the answer.
# (2026-12-14) The text said a print "stops with 'Unknown command'": Klipper only writes that line and prints on, so
# such a print ran without any mesh. The kit's unbound_macro.cfg has a G30 of its own now that stops the print.
if printf '%s\n' "${FEATS[@]}" | grep -q $'^g30_measure\tON' && ! printf ' %s ' $SEL | grep -q ' g30_measure '; then
  if ! whiptail --title "Warning: G30" --yesno \
      "G30 OFF = no bed mesh step for the kit's slicer profile UNBOUND.\nA print sliced with it stops at G30 with a message, before the first layer.\nThe adaptive profiles measure their own mesh and are not affected.\n\nReally disable it?" 13 78; then
    SEL="$SEL g30_measure"
  fi
fi

# 5) change summary (before = FEATS, after = SEL); bail out if nothing changed
echo; echo "=== Changes ==="
nchg=0
for f in "${FEATS[@]}"; do
  id="${f%%$'\t'*}"; rest="${f#*$'\t'}"; old="${rest%%$'\t'*}"
  if printf ' %s ' $SEL | grep -q " $id "; then new=ON; else new=OFF; fi
  if [ "$old" != "$new" ]; then printf "   %-12s %s -> %s\n" "$id" "$old" "$new"; nchg=$((nchg+1)); fi
done
# A withdrawn block the merge left in place (step 0) and that is still ON counts as a change of its own: the apply
# switches every block that is not selected off, and it is never selected (not listed). Without this, a checklist
# with no other change ended here and the block stayed on (review 1.0.11).
for id in $RETIRED; do
  if python3 "$PY" --list "$ADDON" 2>/dev/null | awk -F'\t' -v id="$id" '$1 == id && $2 == "ON" {f=1} END {exit !f}'; then
    printf "   %-12s ON -> OFF (withdrawn by the kit)\n" "$id"; nchg=$((nchg+1))
  fi
done
if [ "$nchg" -eq 0 ]; then echo "   (no change - nothing to do)"; exit 0; fi

# 6) apply (writes .addon.bak first; board_fan also (un)comments printer.cfg)
python3 "$PY" --apply "$ADDON" "$PRINTER" "$SEL"
echo "   -> AddOn.cfg written (.addon.bak saved)."

# Not under a print (2026-12-14): a RESTART ends it, and the question below has Yes preselected. Writing the file was
# harmless (Klipper reads it at its next restart), so only the restart is left out. No answer from Moonraker is not
# a print.
if . "$DIR/_print-guard.sh" 2>/dev/null; then
  pst="$(arco_print_state)" || pst=""
  case "$pst" in
    printing|paused)
      echo "   A print is $pst: Klipper is not restarted now. The changes are written and take effect at the"
      echo "   next Klipper restart - restart it after the print."
      exit 0;;
  esac
else
  echo "   !! scripts/_print-guard.sh is missing -- could not check whether a print is running."
fi

# 7) restart + VERIFY (the "complete & check")
if ! whiptail --title "Klipper restart" --yesno \
    "$nchg change(s) applied.\n\nRestart Klipper now and verify?" 9 64; then
  echo "   Not restarted - changes take effect after a RESTART."
  exit 0
fi
printf "   Restarting, waiting for klippy "
# No sudo fallback with a password baked in. It used to be `echo makerbase | sudo -S ...`: clear text in
# a public repository, broken for anyone who changed their password -- which the manual recommends --
# and silent when it failed. Moonraker can restart the service without root if the gcode RESTART is not
# enough; and if Moonraker itself cannot be reached, the wait below times out and says so, which is
# already the honest outcome.
curl -s -m 5 -X POST "http://localhost:7125/printer/gcode/script?script=RESTART" >/dev/null 2>&1 \
  || curl -s -m 25 -X POST "http://localhost:7125/machine/services/restart?service=klipper" >/dev/null 2>&1 \
  || true
sleep 3
ok=-1; msg=""
for _ in $(seq 1 25); do
  R=$(curl -s -m 4 "http://localhost:7125/printer/info" 2>/dev/null)
  if echo "$R" | grep -qE '"state":[ ]*"ready"'; then ok=1; break; fi
  if echo "$R" | grep -qE '"state":[ ]*"(error|shutdown)"'; then
    ok=0; msg=$(echo "$R" | python3 -c "import sys,json;print(json.load(sys.stdin)['result'].get('state_message','')[:300])" 2>/dev/null); break
  fi
  printf "."; sleep 2
done
echo
if [ "$ok" = 1 ]; then
  active=$(python3 "$PY" --list "$ADDON" | awk -F'\t' '$2=="ON"' | wc -l)
  echo "   [OK] COMPLETE - Klipper ready, $active features active."
elif [ "$ok" = 0 ]; then
  echo "   [FAIL] Klipper reports a config error:"
  echo "$msg" | sed 's/^/        /'
  if whiptail --title "Error - roll back?" --yesno \
      "Config error after toggling.\n\nRestore AddOn.cfg + printer.cfg from backup (.addon.bak) and restart?" 11 68; then
    [ -f "$ADDON.addon.bak" ] && cp "$ADDON.addon.bak" "$ADDON"
    [ -f "$PRINTER.addon.bak" ] && cp "$PRINTER.addon.bak" "$PRINTER"
    curl -s -m 5 -X POST "http://localhost:7125/printer/gcode/script?script=FIRMWARE_RESTART" >/dev/null 2>&1
    echo "   Backup restored, FIRMWARE_RESTART sent."
  fi
else
  echo "   [?] Timeout waiting for klippy - check status in Mainsail."
fi
