#!/bin/bash
# apply-addon-merge.sh — guard wrapper around addon_merge.py: deliver new #@FEAT blocks to AddOn.cfg
# no matter how the update arrived.
#
# WHY A GUARD AND NOT ONLY selfupdate.sh. The merge was first wired into after_update(), which is what
# the setup menu and UNBOUND_UPDATE run. Moonraker's update manager does not go through it -- a web
# interface update is a plain `git pull` -- so the most convenient route, the button in the browser,
# delivered the scripts and silently skipped the config. An owner lost a whole night's work that way on
# 2026-08-15 and still had no startup banner and no welcome dialog, with nothing to indicate why. A
# delivery mechanism that the most-used path does not trigger is not a delivery mechanism.
#
# WHY THE SHAPE IS CAREFUL, and how this differs from the other guards. The rest of them RESTORE: they
# know the correct content of a file and put it back after something destroyed it. This one ADDS to a
# file that belongs to the owner, which is a one-time migration rather than a repair -- and a migration
# that runs on every boot would repeat any mistake on every boot. Getting it wrong once during an update
# costs an update; getting it wrong here costs a printer that will not start again. Hence the rule the
# tool already enforces: append whole blocks from the kit's own template, never edit a block that is
# present (except a #@REVISE and, for the beta, the kit-owned pieces), refuse anything that would
# redefine a section already declared anywhere in the config directory, and record every block added so a
# hand-deletion stays deleted.
#
# CHEAP EXIT FIRST. The steady state is "nothing to do", and reaching that answer for the merge costs two
# greps and a comm. The full merge only starts when a feature in the template is genuinely absent here AND
# has not been merged before (or a #@REVISE / #@RETIRE / #@REMOVE has something to do). Otherwise python
# starts once for the short `refresh`: the few pieces the kit owns during the beta (addon_merge.py,
# KIT_OWNED) are brought to the kit's version whatever was edited in them, and that compare runs every start.
#
# Usage:  bash apply-addon-merge.sh          (ExecStartPre guard; also fine by hand)
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

# ${HOME:-} rather than $HOME: this runs from systemd, and with `set -u` an unset HOME would abort the
# script -- which is how optimize-boot.sh once died under systemd.
ARCO_HOME="${HOME:-/home/mks}"
CFG="$ARCO_HOME/printer_data/config/AddOn.cfg"
TPL="$DIR/../config/templates/AddOn.cfg.template"
STATE="$ARCO_HOME/.arco-unbound/addon-seeded-features"
# Written by Arco Unleashed; read as well, so a printer that came over keeps its record (addon_merge.py does the same).
STATE_OLD="$ARCO_HOME/.arco-unleashed/addon-seeded-features"

# ONE-TIME printer.cfg SAFETY VALUES (2026-11-26). Not AddOn.cfg, but it belongs here for the same reason this
# guard exists: a one-time migration of a file the owner owns, which has to arrive however the update came. The
# template got a real idle timeout, min_temp -20 and a stricter verify_heater; migrate-printer-cfg.py changes
# only lines that still carry the OLD template value, leaves the SAVE_CONFIG block alone, keeps a backup, and
# writes a marker so it never runs again. It runs before the AddOn.cfg exits below so it is not skipped by
# them. The cheap exit is the marker test: no python start once it is done. Its own timeout stays well inside
# the 30 s of this ExecStartPre, and whatever it returns, klipper starts.
PCFG_MARK="$ARCO_HOME/.arco-unbound/printer-cfg-safety-migrated"
if [ ! -e "$PCFG_MARK" ] && [ -f "$ARCO_HOME/printer_data/config/printer.cfg" ] \
   && [ -f "$DIR/migrate-printer-cfg.py" ] && command -v python3 >/dev/null 2>&1; then
  HOME="$ARCO_HOME" timeout 15 python3 "$DIR/migrate-printer-cfg.py" \
      --config "$ARCO_HOME/printer_data/config/printer.cfg" --state "$PCFG_MARK" 2>&1 | sed 's/^/  /' || true
fi

# THE BOARD FAN FOLLOWS THE REAL STATE, at every start (review 1.0.12). printer.cfg's plain [output_pin board_fan]
# and AddOn.cfg's PID fan claim the same pin (PA2). The menus switch the plain one when they switch AddOn.cfg or its
# board_fan feature -- but an include switched on again by hand, or a form of it the menus did not match, left both
# claiming PA2: "pin PA2 used multiple times", and Klipper did not start. addon_features.py --sync makes the plain
# fan on exactly when nothing else drives PA2 (AddOn.cfg only counts while it is included). It runs on the way out,
# after the merge below (which may bring a board_fan block), whichever exit is taken. It writes nothing when all is
# in order; a change is said here and backed up as printer.cfg.boardfan.bak.
board_fan_sync(){
  local p="$ARCO_HOME/printer_data/config/printer.cfg"
  [ -f "$p" ] && [ -f "$DIR/addon_features.py" ] && command -v python3 >/dev/null 2>&1 || return 0
  timeout 10 python3 "$DIR/addon_features.py" --sync "$ARCO_HOME/printer_data/config/AddOn.cfg" "$p" 2>&1 \
    | sed 's/^/  /' || true
}
trap board_fan_sync EXIT

# Nothing to merge into, or nothing to merge from. Not an error: a base-image install has no AddOn.cfg
# until install-addon-cfg.sh creates one, and that path already writes the full template.
[ -f "$CFG" ] || exit 0
[ -f "$TPL" ] || exit 0
command -v python3 >/dev/null 2>&1 || exit 0

feats(){ grep -oE '^#@FEAT[[:space:]]+[^[:space:]]+' "$1" 2>/dev/null | awk '{print $2}' | sort -u; }

want="$(feats "$TPL")"
[ -n "$want" ] || exit 0          # a template with no blocks is a broken template, not a reason to act

# "known" is what must NOT be offered again: what the config already carries, plus everything ever
# merged. The second half matters — without it a block the owner deleted by hand would look missing
# forever and start python on every single boot to be told no.
known="$( { feats "$CFG"; cat "$STATE" "$STATE_OLD" 2>/dev/null; } | sort -u )"
missing="$(comm -23 <(printf '%s\n' "$want") <(printf '%s\n' "$known") 2>/dev/null)"

# A #@REVISE names a block the printer ALREADY has, so it adds no feature id and the comparison above
# cannot see it -- without this the merge would never be started for one. Compare the block itself,
# with the off-sentinel stripped so a feature the owner switched off is not mistaken for a stale one.
# POSIX character classes are avoided inside awk on purpose: mawk 1.3.3 does not have them, and this
# script is expected to keep working on any Debian awk, not only on the image's.
blk(){ awk -v id="$2" 'BEGIN{ re = "^#@FEAT[ \t]+" id "[ \t]*[|]" }
                       $0 ~ re { f=1 }
                       f { sub(/^#:off:/, ""); gsub(/\r/, ""); sub(/[ \t]+$/, ""); print }
                       f && /^#@ENDFEAT/ { exit }' "$1" 2>/dev/null; }
stale=""
for id in $(grep -oE '^#@REVISE[[:space:]]+[^[:space:]]+' "$TPL" 2>/dev/null | awk '{print $2}' | sort -u); do
  here="$(blk "$CFG" "$id")"
  [ -n "$here" ] || continue      # not in this file: the add path and the seeded record decide
  [ "$here" = "$(blk "$TPL" "$id")" ] || { stale="$id"; break; }
done


# A #@RETIRE names a block that should be GONE, and a #@REMOVE a loose section that should be gone (the
# extras Arco Unbound no longer ships). Neither adds a feature id, so neither shows up above -- and a printer
# that came over from Arco Unleashed with [arco_tool_gate] still in its AddOn.cfg would keep a section whose
# extra is gone, which stops klippy. So: is anything the template wants gone still here?
leftover=""
for id in $(grep -oE '^#@RETIRE[[:space:]]+[^[:space:]]+' "$TPL" 2>/dev/null | awk '{print $2}' | sort -u); do
  grep -qE "^#@FEAT[[:space:]]+${id}[[:space:]]*[|]" "$CFG" 2>/dev/null && { leftover="$id"; break; }
done
if [ -z "$leftover" ]; then
  while IFS= read -r sec; do
    [ -n "$sec" ] || continue
    grep -qxF "[$sec]" "$CFG" 2>/dev/null && { leftover="[$sec]"; break; }
  done < <(sed -nE 's/^#@REMOVE[[:space:]]+(.+[^[:space:]])[[:space:]]*[|].*$/\1/p' "$TPL" 2>/dev/null)
fi

# Nothing to merge: only the kit-owned pieces are compared (addon_merge.py KIT_OWNED, 2026-11-27). That costs
# one python start per klipper start, and it keeps the list of those pieces in one place instead of a copy of
# it here. It prints nothing and writes nothing when they are current.
if [ -z "$missing" ] && [ -z "$stale" ] && [ -z "$leftover" ]; then
  python3 "$DIR/addon_merge.py" refresh "$CFG" "$TPL" 2>&1 | sed 's/^/  /'
  exit 0
fi

if [ -n "$missing" ]; then
  echo "  AddOn.cfg: $(printf '%s\n' "$missing" | grep -c .) new feature(s) in the template — merging"
elif [ -n "$stale" ]; then
  echo "  AddOn.cfg: the template carries a newer '$stale' — merging"
else
  echo "  AddOn.cfg: '$leftover' was withdrawn by the kit — merging"
fi
python3 "$DIR/addon_merge.py" apply "$CFG" "$TPL" 2>&1 | sed 's/^/  /'

# Never fail the unit. The '-' prefix on the ExecStartPre already covers this, but a guard that returns
# non-zero also writes a failure line into the journal for something that is not a failure — a skipped
# block is a correct outcome, not a fault.
exit 0
