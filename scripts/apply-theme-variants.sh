#!/bin/bash
# apply-theme-variants.sh — carry Mainsail-theme changes from the kit into an installed theme.
#
# WHY THIS EXISTS. The theme is deliberately not a Mainsail fork: Mainsail reads
# printer_data/config/.theme/, so the styling survives every Mainsail update. What nobody wired up
# is the other direction — the theme is COPIED into the config directory once, at install, and
# nothing ever refreshed it. A kit update changed theme/mainsail/variants/ in the clone and the
# printer went on serving its months-old copy, with the update reporting success: delivery that
# stops one step short of the machine.
#
# WHAT IT DOES. Before every klipper start (ExecStartPre, drop-in 26), compare the kit's variant
# tree with the installed one and copy what differs. If anything changed AND a variant is currently
# active, rebuild .theme/ through the kit's own switcher, so the change is actually on screen after
# a hard reload rather than merely on disk.
#
# 🔴 IT NEVER INSTALLS. A missing .theme-variants/ means the owner has not set the theme up (or
# chose stock Mainsail and removed it), and that is an answer, not a gap. Installing it from here
# would hand a theme to someone who did not ask for one, at a boot they were not watching.
#
# 🔴 IT NEVER DELETES. Only add-or-update, exactly like apply-arco-extras.sh. A file that
# disappeared from the kit leaves a stale copy behind, which is the cheap failure; mirroring
# deletions would let a kit change remove a variant somebody added by hand.
#
# unbound-theme-macros.cfg IS THE KIT'S (2026-11-27). It is a Klipper config file included by printer.cfg.
# A missing one is put in place (the Arco Unbound printer.cfg template includes it, and a missing include
# stops klippy outright). An existing one that differs from the kit's -- line endings aside -- is replaced
# by it, hand edits included, with the old one kept as unbound-theme-macros.cfg.pre-refresh.bak (one
# backup, the newest state before a refresh). That is the beta rule that also covers the kit-owned pieces
# of AddOn.cfg (addon_merge.py, KIT_OWNED): SWITCH_THEME got a lock against running in a print, and a
# printer that already had the file would otherwise never get it. The file keeps its own line endings.
#
# THE FLUIDD THEME (2026-12-26). .fluidd-theme/custom.css had the same gap: copied once, never refreshed. An installed
# one that is ours (first line) follows the kit now, the old one is kept as custom.css.pre-refresh.bak. Where the
# folder is missing, or the file is somebody else's, nothing happens.
#
# 🔴 IT DOES NOT TOUCH .theme-state. Which variant is active is the owner's choice; this only
# refreshes what that choice renders.
#
# 🔴 IT DOES NOT TOUCH .theme-variants/local.css EITHER, and that is load-bearing rather than
# incidental. This script is the reason that file has to exist: editing a variant's custom.css by
# hand used to stick forever, and refreshing from the kit made it volatile. local.css sits BESIDE
# the variants, and the loop below only ever copies out of the kit's variants/ subfolders, so it is
# out of reach here by construction. unbound-theme.sh appends it last when it builds .theme/.
#
# Idempotent and cheap: a byte compare per file, a no-op in milliseconds when already current.
#
# Usage:  bash apply-theme-variants.sh [config-dir]
set -u
SELFDIR="$(cd "$(dirname "$0")" && pwd)"
CFG="${1:-${ARCO_CONFIG:-$HOME/printer_data/config}}"
SRC="$SELFDIR/../theme/mainsail"
VAR="$CFG/.theme-variants"

# 🔴 SILENT ON A BOOT, TALKATIVE IN A SHELL. This runs before every klipper start, so a line per
# boot would be journal noise for a script that usually has nothing to do -- but the same silence
# made a hand run useless: on 19.08.2026 an owner ran it to find out why the theme had not arrived
# and got back nothing at all, which is indistinguishable from a script that bailed out on its
# first line. Whoever is watching a terminal wants the reasoning; the journal does not.
say() { if [ -t 1 ]; then echo "$@"; fi; return 0; }

# The include printer.cfg needs. Before the "not installed" exit below on purpose: SWITCH_THEME without
# the variants only reports that the theme is not set up, but a missing include file stops klippy.
if [ -d "$CFG" ] && [ ! -e "$CFG/unbound-theme-macros.cfg" ] && [ -f "$SRC/unbound-theme-macros.cfg" ] \
   && grep -qE '^[[:space:]]*\[include[[:space:]]+unbound-theme-macros\.cfg\]' "$CFG/printer.cfg" 2>/dev/null; then
  install -m644 "$SRC/unbound-theme-macros.cfg" "$CFG/unbound-theme-macros.cfg" \
    && echo "  theme: put the missing unbound-theme-macros.cfg in place (printer.cfg includes it)"
fi

# An existing one is brought to the kit's version (see the top). Before the "not installed" exit as well: the
# macro file is read by klippy whether or not the variants are there. Written to a temp file in the same
# folder and renamed over it, so a power loss leaves the old or the new file, never half of one.
TM="$CFG/unbound-theme-macros.cfg"
if [ -f "$TM" ] && [ -f "$SRC/unbound-theme-macros.cfg" ] \
   && ! cmp -s <(tr -d '\r' < "$SRC/unbound-theme-macros.cfg") <(tr -d '\r' < "$TM"); then
  TMR="$(readlink -f "$TM" 2>/dev/null || echo "$TM")"     # a symlink keeps its link; the file behind it is replaced
  tmp="$(mktemp "$(dirname "$TMR")/.unbound-theme-macros.cfg.XXXXXX")" || tmp=""
  if [ -n "$tmp" ]; then
    if grep -q $'\r' "$TM"; then
      awk '{ sub(/\r$/, ""); printf "%s\r\n", $0 }' "$SRC/unbound-theme-macros.cfg" > "$tmp"
    else
      cat "$SRC/unbound-theme-macros.cfg" > "$tmp"
    fi
    if [ -s "$tmp" ] && cp -p "$TMR" "$TM.pre-refresh.bak" \
       && { chmod --reference="$TMR" "$tmp" 2>/dev/null || chmod 644 "$tmp"; } \
       && { sync "$tmp" 2>/dev/null || true; } && mv -f "$tmp" "$TMR"; then
      echo "  theme: refreshed unbound-theme-macros.cfg to the kit's version;" \
           "previous file kept as unbound-theme-macros.cfg.pre-refresh.bak"
    else
      rm -f "$tmp"
      echo "  theme: WARN could not refresh unbound-theme-macros.cfg; it stays as it was"
    fi
  else
    echo "  theme: WARN could not refresh unbound-theme-macros.cfg (no temp file); it stays as it was"
  fi
fi

# The Fluidd theme, before the exits below: it does not depend on the Mainsail one. Written beside it and renamed.
FT="$CFG/.fluidd-theme/custom.css"
FS="$SELFDIR/../theme/fluidd/custom.css"
if [ -f "$FT" ] && [ -s "$FS" ] && ! cmp -s "$FS" "$FT" \
   && head -n 1 "$FT" | grep -q 'ARCO UN[A-Z]* .*BOOKWORM EDITION'; then
  if cp -p "$FT" "$FT.pre-refresh.bak" && install -m644 "$FS" "$FT.new" && mv -f "$FT.new" "$FT"; then
    echo "  theme: updated the Fluidd theme (previous file: custom.css.pre-refresh.bak) — hard-reload Fluidd (Ctrl+F5)"
  else
    rm -f "$FT.new"
    echo "  theme: WARN could not update the Fluidd theme; it stays as it was"
  fi
fi

# Nothing to copy from (older kit layout) or nothing to copy into (theme not installed).
if [ ! -d "$SRC/variants" ]; then
  say "  theme: no $SRC/variants in this kit — nothing to copy from."
  exit 0
fi
if [ ! -d "$VAR" ]; then
  say "  theme: $VAR does not exist, so the Arco theme is not installed here."
  say "  theme: install it first:  bash $SELFDIR/../theme/mainsail/setup-theme-macros.sh"
  exit 0
fi

# The switcher runs as a separate script and resolves the config dir through $HOME. systemd does
# set HOME for a User= unit, but this script can also be run by hand from a shell that does not —
# so the value is derived from the config path we were actually given rather than assumed.
AHOME="$(cd "$CFG/../.." 2>/dev/null && pwd)"
[ -n "$AHOME" ] || AHOME="${HOME:-}"

changed=0
for d in shared voron-light voron-dark; do
  [ -d "$SRC/variants/$d" ] || continue
  for f in "$SRC/variants/$d"/*; do
    [ -f "$f" ] || continue
    dst="$VAR/$d/$(basename "$f")"
    if [ ! -f "$dst" ] || ! cmp -s "$f" "$dst"; then
      install -Dm644 "$f" "$dst" && changed=1
      echo "  theme: updated $d/$(basename "$f")"
    fi
  done
done

# The switcher itself is ours too, and it went stale the same way.
if [ -f "$SRC/unbound-theme.sh" ]; then
  dst="$CFG/unbound-theme.sh"
  if [ ! -f "$dst" ] || ! cmp -s "$SRC/unbound-theme.sh" "$dst"; then
    install -Dm755 "$SRC/unbound-theme.sh" "$dst" && changed=1
    echo "  theme: updated unbound-theme.sh"
  fi
fi

if [ "$changed" != 1 ]; then
  # The commonest outcome by far, and the one that has to be legible when somebody is asking
  # "why has my theme not changed?" -- the answer is here, not in a missing message.
  say "  theme: the installed variants already match the kit; nothing to do."
  say "  theme: active variant: $(cat "$CFG/.theme-state" 2>/dev/null || echo unknown)"
  exit 0
fi

# Rebuilding is what makes the update visible. Only for a variant that is actually active: 'stock'
# means the owner turned the theme off, and .theme/ does not exist — recreating it here would turn
# their theme back on behind their back.
state="$(cat "$CFG/.theme-state" 2>/dev/null || echo stock)"
case "$state" in
  light|dark)
    if HOME="$AHOME" sh "$CFG/unbound-theme.sh" "$state" >/dev/null 2>&1; then
      echo "  theme: rebuilt .theme/ ($state) — hard-reload Mainsail (Ctrl+F5) to see it"
    else
      echo "  theme: WARN could not rebuild .theme/ ($state); the variants are updated, run"
      echo "  theme:      sh $CFG/unbound-theme.sh $state"
    fi
    ;;
  *)
    echo "  theme: variants updated; stock Mainsail is active, so nothing was rebuilt"
    ;;
esac
exit 0
