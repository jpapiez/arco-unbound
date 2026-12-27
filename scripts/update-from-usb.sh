#!/bin/bash
# update-from-usb.sh — update this kit from a tarball on a USB stick, with no network.
#
#   bash scripts/update-from-usb.sh [/path/to/kit.tar]
#
# WHY: a printer without internet -- or one that cannot reach the repository, which is private for
# now -- has nothing for scripts/selfupdate.sh to pull from, so an owner with a flashed printer could not
# get a kit fix without reflashing the whole eMMC. A stick and this script are enough.
#
# THE PART THAT MATTERS. It NEVER extracts over the live kit. It unpacks beside it and then renames
# the directories, because a rename leaves the running script's inode alone while extracting on top
# of it truncates the very file bash is still reading — that is not theoretical, it happened here on
# 2026-07-29: a script was replaced mid-run, bash carried on at its old byte offset, skipped the step
# that writes firmware and left a toolhead erased with nothing on it.
set -uo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
# Which kit are we updating? Normally the one this script sits in. But there is a bootstrap case, and an
# owner hit it on 2026-07-30: to get this script at all on a printer whose installed kit predates it,
# you have to unpack it somewhere first -- /tmp/scripts, say. Then $KIT is /tmp, its parent is /, and the
# script tries to create a work directory at the filesystem root: "//tmp.incoming-...: Permission denied",
# followed by a misleading "bad or truncated tarball" when nothing could be extracted into it.
# So: if this script is not sitting inside something that looks like the kit, update the INSTALLED one.
kit_looking() { [ -f "$1/scripts/unbound_setup.sh" ] && [ -f "$1/config/templates/AddOn.cfg.template" ]; }
if ! kit_looking "$KIT"; then
  for cand in "${ARCO_KIT:-}" "$HOME/arco-unbound" /home/mks/arco-unbound; do
    [ -n "$cand" ] && kit_looking "$cand" && { KIT="$(cd "$cand" && pwd)"; break; }
  done
  if ! kit_looking "$KIT"; then
    echo "Cannot tell which kit to update."
    echo "This script is running from $(dirname "$0"), which is not inside a kit, and there is no"
    echo "installed kit at ~/arco-unbound either. Point it at one:"
    echo "  ARCO_KIT=/path/to/arco-unbound bash $0 <tarball>"
    exit 1
  fi
  echo "  running from outside a kit — updating the installed one at $KIT"
fi
PARENT="$(dirname "$KIT")"
NAME="$(basename "$KIT")"
STAMP="$(date +%Y%m%d-%H%M)"
USBDIR="${ARCO_USB:-$HOME/printer_data/gcodes/USB}"

TAR="${1:-}"
if [ -z "$TAR" ]; then
  TAR=$(ls -1t "$USBDIR"/kit*.tar "$USBDIR"/arco-unbound*.tar 2>/dev/null | head -1)
  [ -n "$TAR" ] && echo "  found on the stick: $TAR"
fi
[ -z "$TAR" ] || [ -f "$TAR" ] || { echo "No such file: $TAR"
                   echo "Check the name — the stick holds: $(ls -1 "$USBDIR"/*.tar 2>/dev/null | tr '\n' ' ')"; exit 1; }
[ -f "$TAR" ] || { echo "No kit tarball given and none found in $USBDIR."
                   echo "Build one on the PC from a clone:  git archive -o kit.tar HEAD"
                   echo "then copy it to the stick and run this again."; exit 1; }

# A kit that was adopted has real git history; replacing it with a flat copy would throw that away
# and leave the owner unable to update the normal way afterwards.
# Without a network a clone updates from the USB update package (the folder UNBOUND-UPDATE/ on the stick,
# run from the display's update page or by hand with its unbound-install.sh); with one, selfupdate.sh does it.
if [ -d "$KIT/.git" ]; then
  echo "This kit is a git clone — a tarball would replace it with a flat copy and lose its history."
  echo "Without a network: put the USB update package (the folder UNBOUND-UPDATE/) on the stick and"
  echo "  open the update page on the display, or run  bash <stick>/UNBOUND-UPDATE/unbound-install.sh <the .bundle in it>"
  echo "With a network:    bash $KIT/scripts/selfupdate.sh update"
  exit 1
fi

# Not while a print is running or paused (2026-12-14), as selfupdate.sh, channel.sh and the display refuse: this swaps
# the whole kit folder, and printer.cfg includes the kit's macro file from it. scripts/_print-guard.sh beside this
# script, or the installed kit's when this one runs from somewhere else (the bootstrap case above).
PG=""
for cand in "$(dirname "$0")/_print-guard.sh" "$KIT/scripts/_print-guard.sh"; do
  [ -f "$cand" ] && { PG="$cand"; break; }
done
if [ -n "$PG" ] && . "$PG" 2>/dev/null; then
  pg=0
  if declare -F arco_refuse_if_printing_strict >/dev/null; then
    arco_refuse_if_printing_strict "an update swaps the kit's files under the running print" || pg=$?
  else
    arco_refuse_if_printing "an update swaps the kit's files under the running print" || pg=1
  fi
  if [ "$pg" = 2 ]; then
    if [ -t 0 ] && declare -F arco_go_on_unknown >/dev/null; then arco_go_on_unknown && pg=0
    else echo "   Nothing was changed; run it again once Moonraker answers."
    fi
  fi
  [ "$pg" = 0 ] || exit 1
else
  echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
fi

NEW="$PARENT/$NAME.incoming-$STAMP"
rm -rf "$NEW"; mkdir -p "$NEW"
tar -xf "$TAR" -C "$NEW" \
  || { echo "extract FAILED — bad or truncated tarball"; rm -rf "$NEW"; exit 1; }

# Refuse anything that is not recognisably this kit, before it can replace a working one.
for must in scripts/unbound_setup.sh scripts/_arco-lib.sh config/templates/AddOn.cfg.template; do
  [ -f "$NEW/$must" ] || { echo "REFUSING: the tarball has no $must — is it really the kit?"
                           rm -rf "$NEW"; exit 1; }
done
echo "  extracted $(find "$NEW" -type f | wc -l) files"
if [ -f "$NEW/.kit-commit" ]; then
  echo "  incoming commit: $(cut -c1-8 < "$NEW/.kit-commit")"
  [ -f "$KIT/.kit-commit" ] && echo "  installed now:   $(cut -c1-8 < "$KIT/.kit-commit")"
fi
# Only forward without a question (2026-12-14): an older tarball used to replace a newer kit with nothing but the two
# commit lines above. The VERSION files decide (sort -V); an older one is put in only when the owner says so, and
# never without a terminal to ask on. Without a VERSION on either side there is nothing to compare: as before.
ver(){ head -n 1 "$1/VERSION" 2>/dev/null | tr -dc '0-9A-Za-z.+-'; }
V_NEW="$(ver "$NEW")"; V_OLD="$(ver "$KIT")"
if [ -n "$V_NEW" ] && [ -n "$V_OLD" ]; then
  echo "  incoming version: $V_NEW   installed now: $V_OLD"
  if [ "$V_NEW" != "$V_OLD" ] && [ "$(printf '%s\n%s\n' "$V_NEW" "$V_OLD" | sort -V | tail -n 1)" = "$V_OLD" ]; then
    echo "  The tarball ($V_NEW) is OLDER than the installed kit ($V_OLD)."
    a=""
    if [ -t 0 ]; then
      printf "  Put the older kit in anyway? [y/N]: "; read -r a || a=""
    fi
    case "$a" in
      y|Y) echo "  going back to $V_NEW, as asked";;
      *)   echo "  Nothing was changed."; rm -rf "$NEW"; exit 1;;
    esac
  fi
fi

# git archive carries the modes from the commit, but a tarball built on Windows can arrive with
# everything 644. Restore the bit rather than discovering it at the next menu run.
chmod +x "$NEW"/scripts/*.sh "$NEW"/scripts/wifi-portal/*.sh "$NEW"/tools/*.sh "$NEW"/selfflash/*.sh 2>/dev/null || true

# The display firmware is in git (firmware/display/arco-unbound.tft), so a current tarball brings its own. An
# older or hand-made tarball without it would leave the display host with nothing to compare against or flash:
# then carry the installed one across. Copied, not moved: the old kit stays intact until the swap.
if [ -f "$KIT/firmware/display/arco-unbound.tft" ] && [ ! -f "$NEW/firmware/display/arco-unbound.tft" ]; then
  mkdir -p "$NEW/firmware/display"
  if cp -a "$KIT/firmware/display/arco-unbound.tft" "$NEW/firmware/display/" 2>/dev/null; then
    echo "  carried the display firmware across (not part of the tarball)"
  else
    echo "  REFUSING: could not carry firmware/display/arco-unbound.tft across. Nothing was changed."
    rm -rf "$NEW"; exit 1
  fi
fi

# The rootfs is mounted commit=120 (see selfupdate.sh): the unpacked files go onto the eMMC BEFORE the
# swap, and the renames after it, or a power-cut in the next two minutes brings back a kit of empty or cut
# files under the new name.
sync
OLD="$PARENT/$NAME.replaced-$STAMP"
# The second rename failing used to leave NO kit under its name ("SWAP FAILED — the old kit is at ..."), and at the
# next start neither Klipper (it includes the kit's macro file) nor the display found their files (2026-12-14). The
# old kit goes back under its name first.
if ! mv "$KIT" "$OLD"; then
  echo "SWAP FAILED — could not move the installed kit aside. Nothing was changed."
  rm -rf "$NEW"; exit 1
fi
if ! mv "$NEW" "$KIT"; then
  if mv "$OLD" "$KIT"; then
    echo "SWAP FAILED — the new kit could not be put in place; the installed kit is back where it was."
    echo "The unpacked tarball is left at $NEW"
  else
    echo "SWAP FAILED — and the installed kit could not be put back either. Put it back by hand NOW:"
    echo "  mv \"$OLD\" \"$KIT\""
  fi
  exit 1
fi
sync
echo "  swapped in. Previous kit kept at $OLD"

# The new kit's after-update, as the USB package and an online update run it (2026-12-14): the guards checked (and
# the root-side setup armed when one is missing), the Klipper modules copied, the AddOn.cfg features merged. It used
# to be only a hint to run check-guards.sh. The NEW kit's script, from its new place.
# Only a kit whose selfupdate.sh runs `after` on a flat copy (from 1.0.12 on, the `after) ;;` case in its flat-copy
# branch): an older one -- a tarball of 1.0.11 or before, put in on purpose above -- answers with "nothing to pull
# from" and exit 1, which used to make every such swap a failed after-update (2026-12-14). It is asked by its file,
# not by its version, so a hand-made tarball is judged by what it carries.
AFTER_RC=0
echo
if [ -f "$KIT/scripts/selfupdate.sh" ] && ! grep -qE '^[[:space:]]*after\)[[:space:]]*;;' "$KIT/scripts/selfupdate.sh"; then
  echo "  The new kit's selfupdate.sh cannot run its after-update on a flat copy (an older kit), so nothing ran"
  echo "  after the swap. The guards bring it at the next start of the klipper service; check them with:"
  echo "    bash $KIT/scripts/check-guards.sh"
elif [ -f "$KIT/scripts/selfupdate.sh" ]; then
  echo "  After-update of the new kit:"
  bash "$KIT/scripts/selfupdate.sh" after 2>&1 | sed 's/^/    /'
  AFTER_RC="${PIPESTATUS[0]}"
  if [ "$AFTER_RC" != 0 ]; then
    echo "  !! The after-update failed (exit code $AFTER_RC). Run it again:  bash $KIT/scripts/selfupdate.sh after"
  fi
else
  echo "  The new kit has no scripts/selfupdate.sh, so nothing ran after the swap. Check the guards:"
  echo "    bash $KIT/scripts/check-guards.sh"
fi

cat <<TXT

=== Updated ===
 This script is still running from the OLD copy — that is deliberate and safe, a
 rename does not disturb a file bash already has open. The new one takes effect
 the next time you start something.

 The update lands when the klipper SERVICE starts — Klipper's own RESTART /
 FIRMWARE_RESTART does not run the guards. Config features, Klipper extras and
 the Mainsail theme all arrive then:
   sudo systemctl restart klipper
 The display runs from the kit directly; restart it to pick up the new code:
   systemctl --user restart arcoscreen

 If anything is wrong, the previous kit is intact at:
   $OLD
TXT
exit "$AFTER_RC"
