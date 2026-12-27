#!/bin/bash
# channel.sh — switch this kit between the stable channel (main) and the beta channel.
#
#   bash channel.sh            what channel am I on, and what would the other one change?
#   bash channel.sh beta       follow the beta branch from now on
#   bash channel.sh alpha      experimental; asks for the access phrase
#   bash channel.sh stable     go back to main
#   bash channel.sh phrase     (maintainer) turn a new access phrase into the line to commit
#
# HOW LITTLE THIS HAS TO DO. The update path already follows whatever branch the clone is on:
# selfupdate.sh computes BRANCH from HEAD, and apply-update-manager.sh writes `primary_branch:` into
# moonraker.conf from the same place -- as an ExecStartPre guard, so it re-asserts it before every
# klipper start. Switching the branch is therefore the whole job; Moonraker's update manager and the
# setup menu both follow by themselves at the next start. Nothing here writes moonraker.conf.
#
# WHY A BETA CHANNEL AT ALL. Everything that reached a printer used to reach every printer at once, so
# the first person to find a problem was an owner on stable rather than one on beta. beta is main plus the commits
# that have not earned their way over yet: no parallel history, no duplicated merges, and `stable` is
# always an ancestor of `beta` rather than a fork of it.
#
# 🔴 beta MUST NEVER BE FORCE-PUSHED. On 2026-08-14 main's history was rewritten and every clone made
# before it stopped being able to pull -- two owners' printers had to be repaired by hand, and Moonraker
# reported it only as "INVALID" with no reason. A channel that does that to the people testing for you is
# worse than no channel. Same repository rule as main: no force push, no deletion.
#
# WHAT SWITCHING BACK DOES NOT UNDO. Files come back, configuration does not. A beta feature that was
# merged into AddOn.cfg stays there, because that file belongs to the owner and this script will not
# edit it. Going back to stable therefore LISTS what beta added instead of removing it -- switch those
# features off in the menu if you do not want them.
set -uo pipefail
# Never ask for a GitHub login. Against a private, moved or renamed repository git otherwise stops at
# "Username for 'https://github.com':" -- seen at the start of the setup menu (the update check runs
# there), where nobody has one to give and the menu simply hung. With these, a fetch fails at once
# and the caller says "could not reach" instead.
export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/true
DIR="$(cd "$(dirname "$0")" && pwd)"
KIT="$(cd "$DIR/.." && pwd)"
# Same marker selfupdate.sh uses, and deliberately outside the kit: an untracked file in the repository
# is what makes the next pull refuse.
RECONCILE_MARK="$(cd "$KIT/.." && pwd)/printer_data/.arco-reconcile-pending"
cd "$KIT" || exit 1

C0=$'\033[0m'; CG=$'\033[0;32m'; CY=$'\033[1;33m'; CW=$'\033[1;37m'; CR=$'\033[0;31m'
STABLE=main
BETA=beta
ALPHA=alpha

# ── the alpha gate, and what it is honestly worth ─────────────────────────────────────────────────
# Anyone who can clone this repository can run `git checkout -B alpha origin/alpha`, so nothing here
# can be access control and it is not written as if it were. What it is: a lock against activating an
# experimental channel by accident or on a whim, and a way to make switching a deliberate act somebody
# had to be invited into. That is the actual risk -- not somebody reading the code, but somebody's
# working printer quietly following a branch built for breaking things.
#
# The salt is not a secret either; it only stops the hash being looked up in a table. Rotate the phrase
# with `channel.sh phrase`, which prints the replacement line without ever storing the phrase anywhere.
ALPHA_SALT="arco-alpha-2026"
ALPHA_HASH="d31a679b6b4f543b1de4d3c7b452c0e52c337695b5c50b1da8973df2a97a15da"

[ -d .git ] || {
  echo "This kit is a flat copy from the image, not a clone, so it has no channels yet."
  echo "Adopt it first:  bash $DIR/selfupdate.sh adopt"
  exit 1; }

now(){ git rev-parse --abbrev-ref HEAD 2>/dev/null; }

# The kit's VERSION file names the version, as on the login banner (optimize-boot.sh). git describe alone is
# the last tag, which can be releases behind (v1.0.6 on a kit that is 1.0.8), so it is only added when it says
# something else. Without a VERSION file it is git describe, as before.
kit_version(){
  local v d
  v="$(head -n 1 VERSION 2>/dev/null | tr -dc 'A-Za-z0-9._+-')"
  d="$(git describe --tags 2>/dev/null | head -n 1)"
  if [ -z "$v" ]; then printf '%s' "${d:-?}"; return 0; fi
  if [ -n "$d" ] && [ "$d" != "v$v" ] && [ "$d" != "$v" ]; then printf '%s (%s)' "$v" "$d"; else printf '%s' "$v"; fi
}

# Refuse rather than stash. A channel switch is not the moment to quietly pocket somebody's edits --
# selfupdate.sh stashes because an update is expected to carry local changes along, but here the honest
# answer is to say what is in the way and let the owner decide.
dirty_check(){
  local m; m="$(git status --porcelain --untracked-files=no 2>/dev/null)"
  [ -z "$m" ] && return 0
  echo "${CR}   Local changes to tracked files — not switching:${C0}"
  printf '%s\n' "$m" | sed 's/^/     /'
  echo "   Keep them (git stash) or discard them (git checkout -- .), then run this again."
  return 1
}

fetch(){
  git fetch --quiet --tags --force origin 2>/dev/null || {
    echo "${CR}   Could not reach GitHub.${C0} A channel switch needs the network."; return 1; }
}

# Features that live in AddOn.cfg but are NOT in the channel we are moving to. These are what a beta
# feature left behind -- named, never removed.
leftovers(){ # $1 = ref whose template to compare against
  local cfg="$HOME/printer_data/config/AddOn.cfg"
  [ -f "$cfg" ] || return 0
  local tpl; tpl="$(git show "$1:config/templates/AddOn.cfg.template" 2>/dev/null)" || return 0
  [ -n "$tpl" ] || return 0
  local have want extra
  have="$(grep -oE '^#@FEAT[[:space:]]+[^[:space:]]+' "$cfg" | awk '{print $2}' | sort -u)"
  want="$(printf '%s\n' "$tpl" | grep -oE '^#@FEAT[[:space:]]+[^[:space:]]+' | awk '{print $2}' | sort -u)"
  extra="$(comm -23 <(printf '%s\n' "$have") <(printf '%s\n' "$want"))"
  [ -n "$extra" ] || return 0
  echo "${CY}   Your AddOn.cfg carries features this channel does not ship:${C0}"
  printf '%s\n' "$extra" | sed 's/^/     /'
  echo "   They are left exactly as they are. Switch them off under 'AddOn features' if you"
  echo "   do not want them — nothing here edits your config."
}

hash_of(){ printf '%s' "$ALPHA_SALT:$1" | sha256sum | cut -d' ' -f1; }

# Reads with -s so the phrase is not left on screen or in the scrollback of whoever is watching.
# Three tries, then it stops -- not because that defeats anybody (see the note on the gate above), but
# because a prompt that keeps asking reads as broken rather than as refused.
alpha_gate(){
  echo "${CR}   ALPHA is experimental.${C0} It carries changes that have not been tried anywhere else"
  echo "   and it can break a printer that works today. beta is the channel for helping test;"
  echo "   this one is for helping build."
  local ans
  for _ in 1 2 3; do
    printf "   Access phrase: "; read -rs ans; echo
    [ -n "$ans" ] || { echo "   (nothing entered)"; continue; }
    [ "$(hash_of "$ans")" = "$ALPHA_HASH" ] && return 0
    echo "${CR}   Not that one.${C0}"
  done
  echo "   Ask whoever runs the project for the phrase."
  return 1
}

# Maintainer helper. Prints the line to commit and never writes the phrase anywhere -- not to a file,
# not to the shell history, not to the screen.
phrase(){
  local a b
  printf "   New access phrase: "; read -rs a; echo
  printf "   Again:             "; read -rs b; echo
  [ -n "$a" ] || { echo "   Empty — nothing to do."; return 1; }
  [ "$a" = "$b" ] || { echo "${CR}   They do not match.${C0}"; return 1; }
  echo
  echo "   Replace this line in scripts/channel.sh and commit it:"
  echo "${CW}ALPHA_HASH=\"$(hash_of "$a")\"${C0}"
  echo
  echo "   The salt stays as it is. Everyone already on alpha keeps working until they switch again."
}

status(){
  local b; b="$(now)"
  case "$b" in
    "$ALPHA")  echo "   Channel: ${CR}alpha${C0}  (branch $b) — experimental";;
    "$BETA")   echo "   Channel: ${CY}beta${C0}  (branch $b)";;
    "$STABLE") echo "   Channel: ${CG}stable${C0}  (branch $b)";;
    # On no branch (detached HEAD) nothing can be updated (2026-12-14); a switch puts the kit onto a branch again.
    HEAD)      echo "   Channel: ${CR}none${C0} — the kit is on no branch (detached HEAD), so it cannot be updated."
               echo "   Put it back on a channel:  bash $DIR/channel.sh stable   (or beta)";;
    *)         echo "   Channel: ${CW}$b${C0} — none of $STABLE/$BETA/$ALPHA. Updates follow this branch.";;
  esac
  echo "   Version: $(kit_version)"
  fetch || return 0
  # Compare against the next channel DOWN the promotion chain (alpha → beta → main), because that is
  # the one whose difference is meaningful: it is what this printer is carrying ahead of the calmer
  # channel. From stable the useful comparison is the other way, towards beta.
  local other
  case "$b" in
    "$ALPHA") other="$BETA";;
    "$BETA")  other="$STABLE";;
    *)        other="$BETA";;
  esac
  git rev-parse --verify -q "origin/$other" >/dev/null || {
    echo "   (no origin/$other on GitHub yet)"; return 0; }
  local ahead behind
  ahead="$(git rev-list --count "HEAD..origin/$other" 2>/dev/null || echo 0)"
  behind="$(git rev-list --count "origin/$other..HEAD" 2>/dev/null || echo 0)"
  # One sentence per case, in plain words. The first version said "$ahead commit(s) it has that you do
  # not, $behind that you have and it does not" -- correct, and nobody should have to parse a sentence
  # to learn whether they are behind.
  if   [ "$ahead" -eq 0 ] && [ "$behind" -eq 0 ]; then echo "   Same as ${other}."
  elif [ "$behind" -eq 0 ]; then echo "   ${other} is $ahead commit(s) further on:"
  elif [ "$ahead" -eq 0 ];  then echo "   You are $behind commit(s) ahead of ${other}."
  else echo "   ${other} is $ahead commit(s) further on, and you have $behind it does not:"
  fi
  [ "$ahead" -gt 0 ] && git log --oneline --no-decorate "HEAD..origin/$other" 2>/dev/null | head -10 | sed 's/^/     /'
  return 0
}

switch_to(){ # $1 = branch
  local target="$1"
  [ "$(now)" = "$target" ] && { echo "   Already on $target."; status; return 0; }
  # Not while a print is running or paused (2026-12-14): printer.cfg includes the kit's macro file straight from
  # this folder, and files switched under a running print can stop it at the next Klipper restart. Asked before
  # anything is fetched or checked out, so a refusal changes nothing. No answer from Moonraker while the klipper
  # service runs proves nothing either way (2026-12-14): on a terminal the owner is asked, otherwise it is refused.
  if . "$DIR/_print-guard.sh" 2>/dev/null; then
    local pg=0
    arco_refuse_if_printing_strict "switching the channel replaces the kit's files under the running print" || pg=$?
    if [ "$pg" = 2 ]; then
      if [ -t 0 ] && [ -t 1 ]; then arco_go_on_unknown && pg=0
      else echo "   Nothing was changed; run it again once Moonraker answers."
      fi
    fi
    [ "$pg" = 0 ] || return 1
  else
    echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
  fi
  dirty_check || return 1
  fetch || return 1
  git rev-parse --verify -q "origin/$target" >/dev/null || {
    echo "${CR}   There is no '$target' branch on GitHub.${C0}"; return 1; }
  # The switch itself runs in selfupdate.sh (2026-12-14): under the update lock, so the daily update cannot change the
  # clone at the same time, and with the update marker, so a power cut in the middle is repaired at the next update.
  # It moves the local branch onto origin's and attaches HEAD to it, as `git checkout -B` did here before.
  bash "$DIR/selfupdate.sh" switch "$target" 2>&1 | sed 's/^/   /'
  [ "${PIPESTATUS[0]}" = 0 ] || return 1
  sync
  echo "${CG}   Now on $target — $(kit_version)${C0}"
  leftovers "origin/$target"
  # The new channel's after-update, as an update runs it (2026-12-14): the kit's Klipper modules onto disk and the
  # AddOn.cfg features of the new files. Without it the switched config/unbound_macro.cfg could name a section whose
  # module was not copied yet, and a FIRMWARE_RESTART before the next service start ended in "not a valid config
  # section". It is the switched-to selfupdate.sh that runs, so the new channel's own steps.
  local arc=0
  echo
  echo "   After-update of the new files:"
  bash "$KIT/scripts/selfupdate.sh" after 2>&1 | sed 's/^/   /'
  arc="${PIPESTATUS[0]}"
  [ "$arc" = 0 ] || echo "${CR}   The after-update failed (exit code $arc). Run it again:  bash $KIT/scripts/selfupdate.sh after${C0}"

  # ARM THE ROOT-SIDE SETUP. The first version of this script did not, and the hole showed up the first
  # time it was used on a real printer: the switch worked, moonraker.conf followed, and the login banner
  # still said nothing about the channel -- because that line lives under /etc and only optimize-boot.sh
  # writes it, as root, from the reconcile at boot. "Restart klipper to finish" was true for everything a
  # guard owns and quietly false for everything else.
  #
  # It arms UNCONDITIONALLY rather than asking check-guards.sh first. A channel switch can move the kit
  # any distance in either direction, and check-guards only sees systemd drop-ins -- it once reported
  # "all present" on a printer whose hostname had never been set. Guessing wrong here is silent, and
  # optimize-boot.sh is idempotent, so arming when nothing changed costs one boot's worth of no-ops.
  # The subshell is not decoration. `: > "$f" 2>/dev/null` does NOT silence a failing redirection: the
  # shell reports that itself, before the command runs, so the 2>/dev/null never applies to it. Without
  # the parentheses an unwritable path prints a raw "No such file or directory" with a line number
  # immediately above the sentence explaining the same thing in words.
  if ( : > "$RECONCILE_MARK" ) 2>/dev/null; then
    sync                        # the marker is seconds old when the plug is pulled; commit=120
    echo
    echo "${CW}   Two things finish this:${C0}"
    # MOONRAKER, not klipper. apply-update-manager.sh is an ExecStartPre on moonraker.service --
    # it edits moonraker.conf, which only Moonraker reads. Restarting klipper does nothing for it,
    # and this line said otherwise for as long as it existed: on 2026-08-23 a switch to alpha left
    # the clone on alpha and the update manager tracking main, because the advice was followed.
    echo "     1) sudo systemctl restart moonraker  — moonraker.conf follows the channel"
    echo "        (its update panel keeps showing the old channel until the next refresh)"
    echo "     2) power-cycle the printer once     — everything that needs root, e.g. the"
    echo "        login banner, which lives under /etc and no guard touches"
    echo "   In a hurry, 2) can be done now instead:"
    echo "     sudo bash $DIR/optimize-boot.sh"
  else
    echo
    echo "${CR}   Could not arm the root-side setup${C0} ($RECONCILE_MARK is not writable)."
    echo "   Run it by hand:  sudo bash $DIR/optimize-boot.sh"
    echo "   Then:            sudo systemctl restart moonraker"
  fi
  [ "$arc" = 0 ]
}

case "${1:-status}" in
  status|"") status;;
  beta)      switch_to "$BETA";;
  # The gate runs BEFORE anything is fetched or moved, so a wrong phrase leaves the printer exactly
  # where it was and costs nothing but the prompt.
  alpha)     alpha_gate && switch_to "$ALPHA";;
  stable|main) switch_to "$STABLE";;
  phrase)    phrase;;
  *) echo "usage: bash channel.sh [status|beta|alpha|stable|phrase]"; exit 1;;
esac
