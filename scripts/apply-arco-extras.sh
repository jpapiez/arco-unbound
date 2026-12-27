#!/bin/bash
# apply-arco-extras.sh — install Arco Unbound's own Klipper extras into klippy/extras/.
#
# What it installs, from the kit's klippy-extras/:
#   * every *.py there (arco_mcu_timing, arco_virtual_pins, arco_presence_sensor, unbound_soak, unbound_zsave, unbound_filecheck, unbound_switches, unbound_filament_temp, gcode_shell_command)
#   * the arco_ams/ package, as a DIRECTORY of copies
#
# COPIES, not symlinks. They are untracked files in Klipper's tree, so a normal Klipper update
# (`git pull`) leaves them alone -- but Moonraker's "hard recover" (`git reset --hard` + `git clean`)
# and a re-clone delete them, and printer.cfg declares [arco_ams]: klippy then refuses the config
# outright. This runs as klipper drop-in 16, an ExecStartPre before every klipper start (see
# optimize-boot.sh), so the modules are on disk BEFORE klippy parses their config sections, and the
# installed copies follow the kit after an update. A symlink into the kit would survive neither a kit
# move nor a kit that is briefly half-updated.
#
# Idempotent + check-first: copies only when the target is missing or differs from the kit copy
# (byte compare). A no-op in ms when already current.
#
# Usage:  bash apply-arco-extras.sh [path-to-klipper]
set -e
SELFDIR="$(cd "$(dirname "$0")" && pwd)"
KITDIR="$(cd "$SELFDIR/.." && pwd)"
# The owner's home, derived from where the kit lives -- not $HOME, which is not what you expect when
# this runs under sudo or from a root context.
AHOME="$(dirname "$KITDIR")"
KL="${1:-$AHOME/klipper}"
SRC="$KITDIR/klippy-extras"
DEST="$KL/klippy/extras"
[ -d "$DEST" ] || { echo "ERROR: $DEST not found (pass the klipper path as arg 1)."; exit 1; }
[ -d "$SRC" ]  || { echo "ERROR: $SRC not found — the kit is incomplete."; exit 1; }

# gcode_shell_command.py is third-party (not ours), but the kit's macros declare
# [gcode_shell_command ...] sections (the update console among them) — so without it klippy refuses
# the config outright: "Section 'gcode_shell_command ...' is not a valid config section", printer
# halted. An AddOn.cfg out in the field can also carry shell-command sections we did not ship. A
# Klipper "hard recover" deleted it once and took the printer down with it (2026-07-21). It is a base
# dependency, so it is restored on every start like the rest.
# arco_mcu_timing.py replaces the old sed patch of klippy/mcu.py. Editing that TRACKED core file left
# Klipper's repo permanently dirty, and Moonraker refuses to update a dirty repo — so the printer
# could never take a Klipper update at all. Setting the same three values from an UNTRACKED extra
# keeps the tree pristine and the update button usable.
# arco_presence_sensor.py registers the AMS / USB-stick connection indicators under the object name
# Mainsail and Fluidd read filament sensors from. Missing it does not merely hide the indicators:
# their [arco_presence_sensor ...] sections arrive with the same update, and a section whose module
# is absent is not a missing feature, it is a refused config.
# 🔴 A NEW EXTRA NEEDS NO EDIT HERE: every *.py in klippy-extras/ is installed. That is the point -- a
# hand-kept list is how a config section once arrived whose module did not, and klippy then refused
# the WHOLE config on a printer that worked a minute ago.
for src in "$SRC"/*.py; do
  [ -f "$src" ] || continue
  f="$(basename "$src")"; dst="$DEST/$f"
  if [ -L "$dst" ] || [ ! -f "$dst" ] || ! cmp -s "$src" "$dst"; then
    rm -f "$dst"
    install -Dm644 "$src" "$dst"
    echo "  installed/updated klippy/extras/$f"
  else
    echo "  klippy/extras/$f already current"
  fi
done

# --- the arco_ams package ---------------------------------------------------------------------------
# A directory, so a module can be added to or removed from the package without touching this script.
# On the development printer klippy/extras/arco_ams was a SYMLINK into a source checkout; that is
# replaced by real copies here, because the kit -- not a checkout somewhere else -- is the source of
# truth from now on. (rm on the link removes the link, never what it points at.)
PKG_SRC="$SRC/arco_ams"
PKG_DST="$DEST/arco_ams"
if [ -d "$PKG_SRC" ]; then
  if [ -L "$PKG_DST" ]; then
    rm -f "$PKG_DST"
    echo "  klippy/extras/arco_ams was a symlink — replaced by the kit's copies"
  elif [ -e "$PKG_DST" ] && [ ! -d "$PKG_DST" ]; then
    rm -f "$PKG_DST"
  fi
  mkdir -p "$PKG_DST"
  pkg_changed=0
  for src in "$PKG_SRC"/*.py; do
    [ -f "$src" ] || continue
    f="$(basename "$src")"; dst="$PKG_DST/$f"
    if [ -L "$dst" ] || [ ! -f "$dst" ] || ! cmp -s "$src" "$dst"; then
      rm -f "$dst"
      install -m644 "$src" "$dst"
      echo "  installed/updated klippy/extras/arco_ams/$f"
      pkg_changed=1
    fi
  done
  # A module the kit dropped from the package must not linger: the package is ours alone, and a stale
  # module is one an import could still find. Only *.py, and only inside our own directory.
  for dst in "$PKG_DST"/*.py; do
    [ -f "$dst" ] || continue
    if [ ! -f "$PKG_SRC/$(basename "$dst")" ]; then
      rm -f "$dst"
      echo "  removed klippy/extras/arco_ams/$(basename "$dst") (no longer part of the kit)"
      pkg_changed=1
    fi
  done
  [ "$pkg_changed" = 1 ] || echo "  klippy/extras/arco_ams/ already current"
fi

# --- keep them out of Klipper's git status ----------------------------------------------------------
# Moonraker lists untracked files in klippy/extras as an "anomaly" of the Klipper repo, and klippy.log
# names them on every start. They are ours on purpose, so they go into the clone's own .git/info/exclude
# (local only, never committed, survives a git pull). Ignored files also survive a `git clean` without
# -x, though this script brings them back anyway. Only appended, never rewritten: lines another tool put
# there stay.
EXC="$KL/.git/info/exclude"
if [ -d "$KL/.git" ]; then
  mkdir -p "$KL/.git/info"
  [ -f "$EXC" ] || { : > "$EXC"; chown --reference="$KL/.git" "$EXC" 2>/dev/null || true; }
  for ent in "$SRC"/*.py "$PKG_SRC"; do
    [ -e "$ent" ] || continue
    pat="/klippy/extras/$(basename "$ent")"
    [ -d "$ent" ] && pat="$pat/"
    grep -qxF "$pat" "$EXC" || { echo "$pat" >> "$EXC"; echo "  .git/info/exclude: $pat"; }
  done
fi

# --- extras the kit no longer ships -----------------------------------------------------------------
# arco_tool_gate, arco_fila_status and arco_sdcard_select belonged to the older Arco Unleashed kit and
# served software Arco Unbound does not have. Removed from klippy/extras -- but ONLY when no config file
# still declares their section: deleting a module whose section is still declared turns a harmless
# leftover into a config klippy refuses, which is the one outcome this script exists to prevent.
CFGDIR="${ARCO_CONFIG:-$AHOME/printer_data/config}"
for mod in arco_tool_gate arco_fila_status arco_sdcard_select; do
  [ -e "$DEST/$mod.py" ] || continue
  if grep -qsE "^\[$mod\]" "$CFGDIR"/*.cfg 2>/dev/null; then
    echo "  WARN: klippy/extras/$mod.py is no longer part of the kit, but [$mod] is still declared"
    echo "        in $CFGDIR — left in place. Remove the section, and the next start removes the module."
    continue
  fi
  rm -f "$DEST/$mod.py" "$DEST/__pycache__/$mod".*.pyc 2>/dev/null || true
  echo "  removed klippy/extras/$mod.py (no longer part of the kit)"
done

# --- the other half: the module must also be DECLARED, or installing it changes nothing -------------
#
# Installing a module without its [section] is a no-op: klippy never loads it. That shipped once: the
# kit template carried the section, the DEPLOYED AddOn.cfg did not, and nothing reconciled the two --
# firstrun does not re-deploy AddOn.cfg, so a config written by an older kit keeps whatever sections it
# was born with, forever. [arco_mcu_timing] is the case that matters most: without it the MCU timing
# widening is never applied and homing can fail with "Timer too close", with nothing pointing at why.
#
# Scope is deliberately narrow: only [arco_*] sections whose module THIS kit installs (a *.py or a
# package in klippy-extras/). A section from the template whose module is not shipped would be a
# refused config, not a feature. User macros are left alone -- someone may legitimately move or delete
# those, and appending a second copy of a section that lives in another file would break the config.
TPL="$KITDIR/config/templates/AddOn.cfg.template"
ADDON="$CFGDIR/AddOn.cfg"
if [ -f "$TPL" ] && [ -f "$ADDON" ]; then
  # 🔴 ONLY SECTIONS THAT SIT OUTSIDE EVERY #@FEAT BLOCK. Anything inside one belongs to
  # addon_merge, which delivers the whole block -- and this script runs FIRST (drop-in 16 against
  # 24). Appending such a section here would leave addon_merge to find it already declared, refuse
  # the block as a collision, and drop the rest of the feature on the floor without a word.
  for sec in $(awk '
      /^#@FEAT /   { inblk = 1; next }
      /^#@ENDFEAT/ { inblk = 0; next }
      !inblk && /^\[arco_[a-z_0-9]+\]/ { gsub(/[][]/, "", $0); print }
    ' "$TPL" | sort -u); do
    # only a section whose module this kit actually installs
    [ -f "$SRC/$sec.py" ] || [ -d "$SRC/$sec" ] || continue
    # present ANYWHERE counts -- the owner's config dir or the kit's own included config files --
    # never create a duplicate of a section that lives somewhere else
    if grep -qsE "^\[$sec\]" "$CFGDIR"/*.cfg "$KITDIR"/config/*.cfg 2>/dev/null; then continue; fi
    # lift the section from the template together with the comment block explaining it. It ends at
    # the first blank line, the next section, or a #@ marker -- whichever comes first: running on to
    # the next [section] alone once carried the opening #@FEAT line of the block after it along, an
    # unclosed feature marker in AddOn.cfg that addon_merge would then trip over.
    blk=$(awk -v s="[$sec]" '
      $0 == s { for (i = 1; i <= n; i++) print buf[i]; print; found = 1; next }
      found && (/^\[/ || /^#@/ || /^[[:space:]]*$/) { exit }
      found { print; next }
      /^#/ { buf[++n] = $0; next }
      { n = 0 }
    ' "$TPL")
    if [ -n "$blk" ]; then
      printf '\n%s\n' "$blk" >> "$ADDON"
      echo "  AddOn.cfg: declared [$sec] (the module was installed but never loaded without it)"
    fi
  done
fi

# --- the update console -----------------------------------------------------------------------------
#
# Same reconciliation problem, different shape. UNBOUND_UPDATE / UNBOUND_UPDATE_CHECK are macros, not
# [arco_*] declarations, so the loop above deliberately does not carry them: its narrow scope exists
# because a user may legitimately move or delete their OWN macros. These are not the user's. They are
# the Arco Unbound kit's command surface -- the only way to update it without leaving Mainsail or
# Fluidd -- and a printer whose AddOn.cfg was written by an older kit would otherwise never get them,
# forever, which is precisely the failure this file's header describes.
#
# Gated on the shell-command section rather than the macros: it is the one piece here that cannot
# meaningfully live anywhere else, and a second copy of it would be a duplicate-section config error.
# Marker-delimited in the template so the block travels with its own explanation.
# Only a MISSING block is appended here. One that is there is brought to the template's version by
# addon_merge.py (drop-in 24, KIT_OWNED, 2026-11-27): the block is the kit's during the beta.
if [ -f "$TPL" ] && [ -f "$ADDON" ] \
   && grep -q '^\[gcode_shell_command arco_selfupdate\]' "$TPL" \
   && ! grep -qs '^\[gcode_shell_command arco_selfupdate\]' "$CFGDIR"/*.cfg "$KITDIR"/config/*.cfg 2>/dev/null; then
  blk=$(awk '/^# >>> arco-update-console/{f=1} f{print} /^# <<< arco-update-console/{exit}' "$TPL")
  if [ -n "$blk" ]; then
    printf '\n%s\n' "$blk" >> "$ADDON"
    echo "  AddOn.cfg: added the Arco Unbound update console (UNBOUND_UPDATE / UNBOUND_UPDATE_CHECK)"
  fi
fi

# --- the F407's serial ------------------------------------------------------------------------------
#
# printer_MCU.cfg comes from the template with a placeholder for the main board's USB serial, which is
# that board's own chip id; a fresh install then stopped at "mcu 'mcu': Unable to connect" (2026-11-13).
# Here, before klippy opens the port, the board's real by-id path is written -- only when the configured
# one does not exist and exactly one F407 with Klipper firmware is connected (set-mcu-serial.sh --auto,
# which never fails this guard and never changes a port that works).
[ -f "$SELFDIR/set-mcu-serial.sh" ] && bash "$SELFDIR/set-mcu-serial.sh" --auto || true
