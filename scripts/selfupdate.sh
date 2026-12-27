#!/bin/bash
# selfupdate.sh — check for / apply updates to the Arco Unbound kit from GitHub.
# Requires the kit to be a GIT CLONE on the printer:
#   git clone https://github.com/solutionphil/arco-unbound ~/arco-unbound
#
# Usage:
#   bash selfupdate.sh check        # is a newer version on GitHub? (show changelog)
#   bash selfupdate.sh update       # pull the latest (fast-forward)
#   bash selfupdate.sh adopt        # make the image's flat copy updatable (one time, keeps your files)
#   bash selfupdate.sh auto on|off  # daily auto-update via systemd timer
#   bash selfupdate.sh after        # only the after-update steps (unbound-install.sh runs it after a USB update)
set -uo pipefail
# Never ask for a GitHub login. Against a private, moved or renamed repository git otherwise stops at
# "Username for 'https://github.com':" -- seen at the start of the setup menu (the update check runs
# there), where nobody has one to give and the menu simply hung. With these, a fetch fails at once
# and the caller says "could not reach" instead.
export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/true
DIR="$(cd "$(dirname "$0")" && pwd)"
KIT="$(cd "$DIR/.." && pwd)"
SVC=/etc/systemd/system/arco-kit-update.service
TMR=/etc/systemd/system/arco-kit-update.timer
# "This kit needs optimize-boot.sh run once, and it needs root." Written here as the klipper user,
# acted on at the next boot by root-hook.sh (guard 19), which is the one guard that runs as root.
#
# Deliberately NOT inside the kit: an untracked file in the repository is what makes the next `git pull`
# refuse, and we have already lost an update to exactly that. printer_data is beside the kit, is the
# owner's, and survives kit updates.
RECONCILE_MARK="$(cd "$KIT/.." && pwd)/printer_data/.arco-reconcile-pending"
cd "$KIT" || exit 1

# Overridable so a fork can be adopted instead, and so the adoption path can be exercised against a
# local repository without a network -- which is the only way to test it before the repo is public.
REMOTE_URL="${ARCO_KIT_REMOTE:-https://github.com/solutionphil/arco-unbound}"

# ── adoption ──────────────────────────────────────────────────────────────────────────────────────
# The kit inside the shipped image is a FLAT COPY (git archive output; there is deliberately no .git,
# because bundling the full history would bloat the image and hand every recipient the project's whole
# past). The consequence went unnoticed for a long time: this script requires a clone, so menu item 6
# dead-ended for EVERY image user with "not a git clone -> updates not possible". Making the repository
# public would not have changed that -- there was nothing on the printer to pull into.
#
# Adoption turns the flat copy into a clone in place, without re-downloading the kit: init, add the
# remote, fetch, then point HEAD at the commit the copy was built from. That last part is why the bake
# stamps .kit-commit -- the release build does that. Knowing it means `check` can show a real
# changelog ("14 new commits, here they are") instead of an undifferentiated diff, and any local edits
# the owner made stay visible as modifications rather than being silently reverted.
#
# `reset --mixed`, never --hard: it moves HEAD and the index but does not touch a single file on disk.
# A wrong guess about the baseline therefore costs a confusing `git status`, not somebody's work.
adopt(){
  if [ -d .git ]; then echo "Already a git clone — nothing to adopt."; return 0; fi
  command -v git >/dev/null 2>&1 || { echo "git is not installed."; return 1; }
  echo "This kit is a flat copy, so it cannot pull updates yet."
  echo "Adopting it: the files stay exactly as they are, and git is taught where they came from."
  git init -q . || { echo "git init failed"; return 1; }
  local created_git=1          # we made it in this run, so we may remove it again on failure
  git remote add origin "$REMOTE_URL" 2>/dev/null || git remote set-url origin "$REMOTE_URL"
  echo "  fetching $REMOTE_URL ..."
  # GIT_TERMINAL_PROMPT=0 is not optional here. Against a private or moved repository git otherwise
  # asks for a username on the terminal and the setup menu simply stops, with no indication that it is
  # waiting for input rather than working. Fail fast and say why instead.
  if ! GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/true git fetch --quiet origin 2>/dev/null; then
    echo "  fetch FAILED — no internet, or the repository is not publicly reachable."
    # Leave NOTHING behind. A half-initialised .git is worse than none: the next attempt would see a
    # directory that looks like a clone, skip adoption entirely, and then fail in 'check' against a
    # repository with no refs -- an error much harder to read than this one. Only ever removes the
    # .git this function created moments ago, never a real clone.
    if [ "$created_git" = 1 ] && [ ! -e .git/refs/remotes/origin/HEAD ]; then
      rm -rf .git && echo "  Left exactly as it was; run this again when online."
    fi
    return 1
  fi
  local base=""
  if [ -f .kit-commit ]; then
    base="$(tr -dc '0-9a-f' < .kit-commit | head -c 40)"
    git cat-file -e "$base^{commit}" 2>/dev/null || {
      echo "  the stamped commit ${base:0:8} is not in the fetched history — falling back"; base=""; }
  fi
  if [ -z "$base" ]; then
    base="$(git rev-parse origin/main 2>/dev/null)"
    echo "  no usable build stamp; assuming this copy matches the latest published version."
    echo "  If it does not, 'git status' will show the difference — nothing is overwritten."
  else
    echo "  this copy was built from ${base:0:8}"
  fi
  git reset --mixed -q "$base" || { echo "  could not set the baseline"; return 1; }
  # update-ref, NOT `git branch -f`: git refuses to force-move a branch that is currently checked out,
  # and after `git init` with init.defaultBranch=main that is precisely the branch being created here.
  # The old line hid that behind `2>/dev/null || true`, and the next line then pointed HEAD at a branch
  # that had never been written. update-ref has no such restriction.
  git update-ref refs/heads/main "$base" || { echo "  could not create the main branch"; return 1; }
  git symbolic-ref HEAD refs/heads/main
  git branch -q --set-upstream-to=origin/main main 2>/dev/null || true
  # Never report success without checking it. This function used to print "Adopted. Updates work from
  # now on." unconditionally -- and on 2026-08-14 a printer in the field had a .git/refs/heads/main that a
  # power cut had left as an EMPTY FILE. Every git command answered "reference broken", Moonraker showed
  # the kit as version "?" and INVALID, and nothing anywhere connected the two. One cheap check turns an
  # hour of guessing into a sentence, and names the repair instead of describing the damage.
  if ! git rev-parse --verify -q HEAD >/dev/null 2>&1; then
    echo "  ADOPTION INCOMPLETE — HEAD does not resolve to a commit." >&2
    echo "  The branch reference is missing or unreadable. Repair it with:" >&2
    echo "    cd $PWD && rm -f .git/refs/heads/main \\" >&2
    echo "      && git update-ref refs/heads/main origin/main \\" >&2
    echo "      && git symbolic-ref HEAD refs/heads/main && git reset --hard main" >&2
    return 1
  fi
  echo "Adopted. Updates work from now on."
  if ! git diff --quiet 2>/dev/null; then
    echo "Note: some files differ from that baseline — your own edits, or files the image adjusted."
    echo "They are untouched; 'update' stashes them before pulling. See them with: git -C $KIT status"
  fi
  return 0
}

_cr_say(){ echo "$*"; }   # for the clone-repair block below
# >>> clone-repair >>>
# This block is the same, byte for byte, in scripts/unbound-install.sh and scripts/selfupdate.sh: the USB installer
# runs from the stick and must not lean on the printer's copy, which may be the damaged thing. tests/test_clone_repair.py
# compares the two. Each script defines _cr_say (its own message prefix) before it, and runs it inside the kit.
#
# A power loss in the middle of an update can leave the clone so that every later update fails: an empty or cut file
# under .git/refs or in .git/HEAD, a leftover index.lock, an empty or broken index, files half switched over. So before
# an update changes the clone it leaves a marker (CR_MARK: the state before, the state it is heading for, the branch,
# forward or bridge), synced, and removes it only once the clone is consistent again: updated, or put back cleanly.
# At the start of the next run cr_repair finds the marker, or a clone git cannot read, and puts the clone onto ONE of
# the two states the marker names -- the target when it and all it reaches are in the clone, otherwise the state
# before -- never onto anything else. Without a marker it restores only the state the branch's reflog (or ORIG_HEAD)
# names last, and only when that is a released kit state.
# What it never does: move a branch away from the owner's own commits, touch an untracked file other than the kit's
# own leftovers of the interrupted switch (byte for byte the kit's version), or drop a changed tracked file: those go
# into the stash first or, when even that is impossible, into a folder beside the clone.
CR_MARK=".git/arco-update-in-progress"
CR_MUTEX=".git/arco-update.mutex"     # not *.lock: the repair removes git's leftover *.lock files
CR_WHY=""
CR_PROBE=""

_cr_sha(){ [[ "${1:-}" =~ ^[0-9a-f]{40}$ ]]; }

cr_mark_write(){   # $1 = state before, $2 = target, $3 = branch, $4 = forward|bridge|channel, $5 = channel: branch left
  _cr_sha "$1" && _cr_sha "$2" && [ -n "${3:-}" ] || return 1
  printf 'old=%s\nnew=%s\nbranch=%s\nkind=%s\nfrom=%s\ntime=%s\n' "$1" "$2" "$3" "${4:-forward}" "${5:-}" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$CR_MARK.tmp" 2>/dev/null || { rm -f "$CR_MARK.tmp"; return 1; }
  sync
  mv -f "$CR_MARK.tmp" "$CR_MARK" 2>/dev/null || { rm -f "$CR_MARK.tmp"; return 1; }
  sync
}
cr_mark_clear(){
  [ -e "$CR_MARK" ] || [ -e "$CR_MARK.tmp" ] || return 0
  rm -f "$CR_MARK" "$CR_MARK.tmp"
  sync
}
_cr_field(){ sed -n "/^$1=/{s/^$1=//p;q;}" "$CR_MARK" 2>/dev/null; }

# One update at a time: the USB installer and selfupdate.sh (panel, console, daily timer) share this lock, held until
# the script ends. `selfupdate.sh after`, which the installer runs while holding it, does not take it.
cr_lock(){
  command -v flock >/dev/null 2>&1 || return 0
  { exec 9>>"$CR_MUTEX"; } 2>/dev/null || return 0
  flock -w "${ARCO_LOCK_WAIT:-20}" 9    # seconds; the override is for the tests
}

_cr_git_busy(){   # a git process at work in this clone right now (Moonraker's update manager polls it as well)
  local p c cwd here
  here="$(pwd -P)"
  for p in /proc/[0-9]*; do
    { read -r c < "$p/comm"; } 2>/dev/null || continue
    [ "$c" = git ] || continue
    cwd="$(readlink "$p/cwd" 2>/dev/null)" || continue
    case "$cwd" in "$here"|"$here"/*) return 0;; esac
  done
  return 1
}

_cr_head_ok(){ grep -qxE 'ref: refs/heads/[^[:space:]]+|[0-9a-f]{40}' .git/HEAD 2>/dev/null; }
_cr_index_ok(){   # git reads a cut index without a word (entries with a null SHA), so its own checksum is checked
  local n sum end
  n="$(stat -c %s .git/index 2>/dev/null)" || return 1
  [ "$n" -gt 32 ] && [ "$(head -c 4 .git/index 2>/dev/null)" = DIRC ] || return 1
  end="$(tail -c 20 .git/index | od -An -tx1 | tr -d ' \n')"
  [ "$end" = 0000000000000000000000000000000000000000 ] && return 0     # index.skipHash: no checksum written
  sum="$(head -c "$((n - 20))" .git/index | sha1sum | cut -d' ' -f1)"
  [ "$sum" = "$end" ]
}
_cr_stale_locks(){ find .git -path .git/objects -prune -o -type f -name '*.lock' -print 2>/dev/null; }
_cr_reftext(){ head -c 200 ".git/$1" 2>/dev/null | tr -d '\n'; }   # $1 = path under .git
_cr_packed(){ [ -f .git/packed-refs ] && awk -v r="$1" '$2 == r && length($1) == 40 { print $1; exit }' .git/packed-refs 2>/dev/null; }
_cr_reflog_last(){   # $1 = reflog under .git (logs/...): its newest well-formed new value
  [ -f ".git/$1" ] || return 0
  awk 'length($2) == 40 && $2 ~ /^[0-9a-f]+$/ && $2 !~ /^0+$/ { v = $2 } END { if (v != "") print v }' ".git/$1" 2>/dev/null
}
_cr_broken_refs(){   # loose refs under .git/refs whose file holds neither a SHA nor a symbolic ref
  local f v
  while IFS= read -r f; do
    v="$(_cr_reftext "${f#.git/}")"
    _cr_sha "$v" && continue
    case "$v" in 'ref: refs/'*) continue;; esac
    printf '%s\n' "${f#.git/}"
  done < <(find .git/refs -type f ! -name '*.lock' 2>/dev/null)
}
_cr_only_branch(){   # the one local branch there is, if there is exactly one
  local all
  all="$( { find .git/refs/heads -type f ! -name '*.lock' 2>/dev/null | sed 's#^\.git/refs/heads/##'
            [ -f .git/packed-refs ] && awk '$2 ~ /^refs\/heads\// { sub(/^refs\/heads\//, "", $2); print $2 }' .git/packed-refs
          } | sort -u)"
  [ -n "$all" ] && [ "$(wc -l <<<"$all")" -eq 1 ] && printf '%s\n' "$all"
}

# Is the repair needed? Cheap on a healthy clone, and silent: a healthy clone runs exactly as before.
cr_needed(){
  [ -e "$CR_MARK" ] && return 0
  _cr_head_ok || return 0
  git rev-parse -q --verify 'HEAD^{commit}' >/dev/null 2>&1 || return 0
  git --no-optional-locks status --porcelain --untracked-files=no >/dev/null 2>&1 || return 0
  _cr_index_ok || return 0
  [ -z "$(_cr_stale_locks)" ] || return 0
  [ -z "$(_cr_broken_refs)" ] || return 0
  return 1
}

# Read-only questions about objects go to a throw-away bare repository that borrows the clone's object store: they
# work even while the clone's HEAD is unreadable, and they change nothing in it.
_cr_pgit(){ git --git-dir="$CR_PROBE" "$@"; }
_cr_is_commit(){ _cr_sha "${1:-}" && [ "$(_cr_pgit cat-file -t "$1" 2>/dev/null)" = commit ]; }
_cr_complete(){   # $1 = commit: it and everything it reaches (history, trees, files) are in the clone
  local objs chk
  _cr_is_commit "$1" || return 1
  objs="$(_cr_pgit rev-list --objects "$1" 2>/dev/null)" || return 1
  chk="$(cut -d' ' -f1 <<<"$objs" | _cr_pgit cat-file --batch-check 2>/dev/null)" || return 1
  grep -q ' missing$' <<<"$chk" && return 1
  return 0
}
_cr_known(){   # $1 = commit: on a released kit state (origin, a USB package, a tag, a kept old history)
  local k
  while IFS= read -r k; do
    [ -n "$k" ] || continue
    _cr_pgit merge-base --is-ancestor "$1" "$k^{commit}" >/dev/null 2>&1 && return 0
  done < <( { find .git/refs/remotes .git/refs/arco-usb .git/refs/tags .git/refs/arco -type f 2>/dev/null \
                | while IFS= read -r f; do _cr_reftext "${f#.git/}"; echo; done
              [ -f .git/packed-refs ] && awk 'length($1) == 40 && $2 ~ /^refs\/(remotes|arco-usb|tags|arco)\// { print $1 }' .git/packed-refs
            } 2>/dev/null )
  return 1
}

# The kit's own leftovers of the interrupted switch, after the clone was put onto $1 ($2 = the marker's other state):
# files of $2 that $1 does not track are removed only where they are byte for byte $2's version (as the bridge's own
# way back does); an owner's file the update had moved aside (<name>.local-<time>) gets its name back where that name
# is free again.
CR_LEFT=0          # how many of those files _cr_leftovers removed
_cr_leftovers(){
  local f g want
  while IFS= read -r -d '' f; do
    if [ -f "$f" ] && [ ! -L "$f" ] && ! git ls-files --error-unmatch -- "$f" >/dev/null 2>&1; then
      want="$(git rev-parse -q --verify "$2:$f" 2>/dev/null)" \
        && [ "$(git hash-object -- "$f" 2>/dev/null)" = "$want" ] && rm -f -- "$f" && CR_LEFT=$((CR_LEFT + 1))
    fi
    { [ -e "$f" ] || [ -L "$f" ]; } && continue
    for g in "$f".local-[0-9]*; do
      { [ -e "$g" ] || [ -L "$g" ]; } || continue
      mv -- "$g" "$f" 2>/dev/null && _cr_say "put back under its own name: $f"
      break
    done
  done < <(git diff --name-only --no-renames -z --diff-filter=A "$1" "$2" 2>/dev/null)
  return 0
}

# Left-over lock files and unreadable refs other than $1 (the branch ref the repair sets itself); each step is added to
# the caller's list `fixed`.
_cr_locks_refs(){
  local v f r
  v="$(_cr_stale_locks)"
  if [ -n "$v" ]; then
    while IFS= read -r f; do rm -f -- "$f"; done <<<"$v"
    fixed+=("left-over lock files removed")
  fi
  while IFS= read -r r; do
    [ -n "$r" ] && [ "$r" != "${1:-}" ] || continue
    v="$(_cr_reflog_last "logs/$r")"
    if _cr_sha "$v" && [ -n "$(_cr_pgit cat-file -t "$v" 2>/dev/null)" ] \
       && rm -f ".git/$r" && git update-ref -m "clone repair" "$r" "$v" >/dev/null 2>&1; then
      fixed+=("$r restored from its reflog")
    else
      case "$r" in
        refs/remotes/*|refs/arco-usb/*) rm -f ".git/$r" && fixed+=("$r removed (the next fetch brings it back)");;
        *) mkdir -p ".git/arco-broken-refs/$(dirname "$r")" && mv -f ".git/$r" ".git/arco-broken-refs/$r" \
             && fixed+=("the unreadable $r moved to .git/arco-broken-refs");;
      esac
    fi
  done < <(_cr_broken_refs)
  return 0
}

# 0: nothing to do, or repaired (said in one sentence); 1: needs a person, CR_WHY says what to do (and whether
# anything was changed); 2: another update is at work, nothing touched.
cr_repair(){
  local i rc
  CR_WHY=""
  cr_needed || return 0
  for i in 1 2 3 4 5 6 7 8 9 10; do _cr_git_busy || break; sleep 1; done
  if _cr_git_busy; then
    CR_WHY="a git process is still at work in $PWD (another update?); nothing changed -- try again when it has finished"
    return 2
  fi
  cr_needed || return 0
  CR_PROBE="$(mktemp -d 2>/dev/null)" || CR_PROBE=""
  if [ -z "$CR_PROBE" ] || ! git init -q --bare "$CR_PROBE" >/dev/null 2>&1 \
     || ! printf '%s\n' "$(pwd -P)/.git/objects" > "$CR_PROBE/objects/info/alternates" 2>/dev/null; then
    [ -n "$CR_PROBE" ] && rm -rf "$CR_PROBE"
    CR_PROBE=""
    CR_WHY="the kit's git clone needs a repair, but no temporary folder could be made (is /tmp full?); nothing changed"
    return 1
  fi
  _cr_repair; rc=$?
  rm -rf "$CR_PROBE"
  CR_PROBE=""
  return $rc
}

_cr_repair(){
  local mark=0 old="" new="" branch="" headref="" ref="" cur="" last="" seen="" v="" r="" f="" h="" target=""
  local what="" note="" refbroken=0 headbad=0 idx=0 tree=0 st="" bak="" joined="" other="" chan=0 chanto="" nd=0
  local -a fixed=() keep=()
  local how="  -- to start afresh, clone the kit anew (your printer_data is not part of it)"
  # ── what is there, read only ──
  if [ -e "$CR_MARK" ]; then
    old="$(_cr_field old)"; new="$(_cr_field new)"; branch="$(_cr_field branch)"
    if _cr_sha "$old" && _cr_sha "$new" && [ -n "$branch" ]; then mark=1; else old=""; new=""; branch=""; fi
  fi
  if _cr_head_ok; then
    headref="$(sed -n 's/^ref: //p' .git/HEAD)"
    # A channel switch (scripts/channel.sh through `selfupdate.sh switch`, 2026-12-14) moves HEAD onto the new branch
    # BEFORE it changes a single file, and its own way back moves HEAD back first. HEAD where the switch started (on
    # the branch it left, or on no branch as the switch found it) at the state before: the switch is undone, not
    # finished -- files it may have written already are put back onto that state below (2026-12-14: this used to
    # clear the marker at once, past the lock files, the refs and any file the switch had written).
    if [ "$mark" = 1 ] && [ "$(_cr_field kind)" = channel ] && [ "$headref" != "refs/heads/$branch" ] \
       && [ "$headref" = "$(v="$(_cr_field from)"; [ -n "$v" ] && printf 'refs/heads/%s' "$v")" ] \
       && [ "$(git rev-parse -q --verify HEAD 2>/dev/null)" = "$old" ]; then
      chan=1; chanto="$branch"
    fi
    if [ -z "$headref" ] && [ "$chan" = 1 ]; then
      # on no branch: nothing to set a branch onto; the lock files and refs are repaired, the files must be clean
      _cr_locks_refs ""
      if ! _cr_index_ok || [ -n "$(git --no-optional-locks status --porcelain --untracked-files=no 2>/dev/null)" ] \
         || ! git --no-optional-locks status --porcelain --untracked-files=no >/dev/null 2>&1; then
        CR_WHY="a channel switch to $chanto was interrupted while the kit was on no branch (detached HEAD), and some kit files differ from ${old:0:7}; nothing more changed. Put them back with  git -C $PWD reset --hard ${old:0:7}  (your own edits to kit files would go), then run it again"
        return 1
      fi
      CR_LEFT=0
      _cr_leftovers "$old" "$new"
      [ "$CR_LEFT" = 0 ] || fixed+=("$CR_LEFT file(s) the switch had added removed")
      cr_mark_clear
      printf -v joined '%s, ' "${fixed[@]}"; joined="${joined%, }"
      if [ "$CR_LEFT" = 0 ]; then
        _cr_say "a channel switch to $chanto was interrupted before it changed any file; the kit stays on no branch at ${old:0:7}${joined:+ ($joined)}"
      else
        _cr_say "a channel switch to $chanto was interrupted half-way; the kit stays on no branch at ${old:0:7} ($joined)"
      fi
      return 0
    fi
    if [ -z "$headref" ]; then
      CR_WHY="the kit's git clone is damaged and on no branch (detached HEAD); nothing changed$how"
      return 1
    fi
    # cut in the middle of the branch name: a branch that has never existed counts as a damaged HEAD
    if [ ! -e ".git/$headref" ] && [ -z "$(_cr_packed "$headref")" ] && [ ! -e ".git/logs/$headref" ]; then
      headref=""; headbad=1
    fi
  else
    headbad=1
  fi
  if [ "$headbad" = 0 ]; then
    if [ "$chan" = 0 ] && [ -n "$branch" ] && [ "$headref" != "refs/heads/$branch" ]; then
      CR_WHY="an update on the branch $branch was interrupted, but the kit is now on ${headref#refs/heads/}; nothing changed"
      return 1
    fi
    branch="${headref#refs/heads/}"
  elif [ -z "$branch" ]; then
    branch="$(_cr_only_branch)"
    if [ -z "$branch" ]; then
      CR_WHY="the kit's .git/HEAD is damaged and the branch it follows cannot be told; nothing changed$how"
      return 1
    fi
  fi
  ref="refs/heads/$branch"
  if [ -e ".git/$ref" ]; then v="$(_cr_reftext "$ref")"; else v="$(_cr_packed "$ref")"; fi
  if _cr_is_commit "$v"; then cur="$v"; else refbroken=1; fi
  last="$(_cr_reflog_last "logs/$ref")"
  # ── which state counts ──
  if [ "$mark" = 1 ]; then
    seen="${cur:-$last}"
    if [ -n "$seen" ] && [ "$seen" != "$old" ] && [ "$seen" != "$new" ]; then
      CR_WHY="an update from ${old:0:7} to ${new:0:7} was interrupted, but the branch $branch now stands at ${seen:0:7} (own commits?); nothing changed. If that is your work, keep it and delete $PWD/$CR_MARK by hand"
      return 1
    fi
    # A forward update only ever heads for a descendant of where it started (2026-12-14): a marker of one that went
    # the other way (an online update of a kit that was further on than origin, before update() checked that)
    # names an OLDER state as "new", and the repair must not move the kit back onto it.
    # A channel switch heads for the other branch's state, which need not descend from the one it left: once HEAD is
    # on the new branch, the repair finishes the switch.
    if [ "$chan" = 1 ]; then
      if ! _cr_complete "$old"; then
        CR_WHY="a channel switch to $chanto was interrupted, and the state before it (${old:0:7}) is not complete in the kit's git store; nothing changed$how"
        return 1
      fi
      target="$old"; other="$new"; what="the branch $branch as it was before the switch to $chanto"
    elif _cr_complete "$new" && { [ "$(_cr_field kind)" = bridge ] || [ "$(_cr_field kind)" = channel ] \
                                || _cr_pgit merge-base --is-ancestor "$old" "$new" >/dev/null 2>&1; }; then
      target="$new"; other="$old"; what="the version the interrupted update was heading for"
    elif _cr_complete "$old"; then
      target="$old"; other="$new"; what="the version from before the interrupted update"
    else
      CR_WHY="an update from ${old:0:7} to ${new:0:7} was interrupted, and neither of the two is complete in the kit's git store; nothing changed. Run the update again from a fresh copy of the package$how"
      return 1
    fi
  else
    if [ -n "$cur" ]; then
      target="$cur"; what="the version it was on"
    else
      target="$last"
      _cr_is_commit "$target" || target="$(_cr_reftext ORIG_HEAD)"
      _cr_is_commit "$target" || target=""
      if [ -z "$target" ]; then
        CR_WHY="the kit's git clone is damaged and its last valid state cannot be told (no update marker, no usable reflog or ORIG_HEAD); nothing changed$how"
        return 1
      fi
      if ! _cr_known "$target"; then
        CR_WHY="the kit's git clone is damaged, and its last state ${target:0:7} is not a released kit state (own commits?); nothing changed. If that is your work, set the branch back to it by hand:  rm -f $PWD/.git/$ref && git -C $PWD update-ref $ref $target"
        return 1
      fi
      what="its last valid state"
    fi
    if ! _cr_complete "$target"; then
      CR_WHY="the kit's git clone is damaged, and its state ${target:0:7} is not complete in the git store; nothing changed$how"
      return 1
    fi
  fi
  # ── the repair; every step is named in the closing sentence ──
  # (HEAD first: with a damaged one git does not take the folder for a repository, and the refs below need git)
  if [ "$headbad" = 1 ]; then
    if ! { printf 'ref: %s\n' "$ref" > .git/HEAD.arco-new && mv -f .git/HEAD.arco-new .git/HEAD; } 2>/dev/null; then
      CR_WHY="could not rewrite $PWD/.git/HEAD (read-only, or the disk is full?)"
      return 1
    fi
    fixed+=("HEAD rewritten")
  fi
  _cr_locks_refs "$ref"
  if [ "$refbroken" = 1 ] || [ "$cur" != "$target" ]; then
    [ -e ".git/$ref" ] && [ "$refbroken" = 1 ] && rm -f ".git/$ref"
    if ! git update-ref -m "clone repair: ${target:0:7}" "$ref" "$target" >/dev/null 2>&1; then
      CR_WHY="could not set the branch $branch to ${target:0:7}; the lock files and refs named above may have been repaired, the kit's files were not touched$how"
      return 1
    fi
    fixed+=("branch $branch set to ${target:0:7}")
  fi
  if ! _cr_index_ok || ! git --no-optional-locks status --porcelain --untracked-files=no >/dev/null 2>&1; then
    [ -e .git/index ] && mv -f .git/index ".git/index.damaged-$(date +%Y%m%d-%H%M%S)"
    idx=1; fixed+=("index rebuilt")
  fi
  if [ "$mark" = 1 ] || [ "$idx" = 1 ] || [ "$refbroken" = 1 ] || [ "$headbad" = 1 ]; then tree=1; fi
  if [ "$tree" = 1 ]; then
    if ! git read-tree "$target" >/dev/null 2>&1; then
      CR_WHY="could not rebuild the index from ${target:0:7}; the kit's files were not touched$how"
      return 1
    fi
    git update-index -q --refresh >/dev/null 2>&1
    # The tracked files that differ from the state now in force. A file that is byte for byte one of the marker's
    # two versions is the interrupted switch's own work; every other one may be the owner's and is kept first.
    while IFS= read -r -d '' f; do
      nd=$((nd + 1))
      { [ -e "$f" ] || [ -L "$f" ]; } || continue
      if [ "$mark" = 1 ] && [ -f "$f" ] && [ ! -L "$f" ]; then
        h="$(git hash-object -- "$f" 2>/dev/null)"
        if [ -n "$h" ] && { [ "$h" = "$(git rev-parse -q --verify "$old:$f" 2>/dev/null)" ] \
                            || [ "$h" = "$(git rev-parse -q --verify "$new:$f" 2>/dev/null)" ]; }; then
          continue
        fi
      fi
      keep+=("$f")
    done < <(git -c core.fileMode=false diff --name-only --no-renames -z 2>/dev/null)
    if [ "${#keep[@]}" -gt 0 ]; then
      st="arco-repair-$(date +%s)"
      if GIT_LITERAL_PATHSPECS=1 git stash push -q -m "$st" -- "${keep[@]}" >/dev/null 2>&1; then
        note="the ${#keep[@]} changed kit file(s) -- your own edits, or damaged by the power loss -- are kept in the stash '$st': see it with  git -C $PWD stash list"
      else
        bak="$(cd .. && pwd -P)/$(basename "$PWD")-repair-$(date +%Y%m%d-%H%M%S)"
        for f in "${keep[@]}"; do
          if ! { mkdir -p -- "$bak/$(dirname -- "$f")" && cp -pP -- "$f" "$bak/$f"; } 2>/dev/null; then
            CR_WHY="could not keep the changed kit files (no stash, no copy in $bak); the kit's files were not touched$how"
            return 1
          fi
        done
        note="the ${#keep[@]} changed kit file(s) -- your own edits, or damaged by the power loss -- are copied to $bak"
      fi
    fi
    if ! git reset -q --hard "$target" >/dev/null 2>&1; then
      CR_WHY="could not put the kit's files onto ${target:0:7}${note:+ ($note)}$how"
      return 1
    fi
    CR_LEFT=0
    [ "$mark" = 1 ] && _cr_leftovers "$target" "$other"
    [ "$chan" = 1 ] && [ "$nd" = 0 ] && [ "$CR_LEFT" = 0 ] || fixed+=("files put onto ${target:0:7}")
  fi
  # ── is it whole now? ──
  v="$(git --no-optional-locks status --porcelain --untracked-files=no 2>/dev/null)"; r=$?
  if [ "$(git rev-parse -q --verify HEAD 2>/dev/null)" != "$target" ] || [ "$r" != 0 ] \
     || { [ "$tree" = 1 ] && [ -n "$v" ]; } \
     || ! git fsck --connectivity-only --no-dangling "$target" >/dev/null 2>&1; then
    CR_WHY="the kit's git clone was repaired as far as possible, but it is still not consistent${note:+ ($note)}$how"
    return 1
  fi
  cr_mark_clear
  sync
  printf -v joined '%s, ' "${fixed[@]}"
  if [ "$chan" = 1 ]; then
    joined="${joined%, }"
    if [ "$nd" = 0 ] && [ "$CR_LEFT" = 0 ]; then
      _cr_say "a channel switch to $chanto was interrupted before it changed any file; the kit stays on $branch at ${target:0:7}${joined:+ ($joined)}"
    else
      _cr_say "a channel switch to $chanto was interrupted half-way; the kit was put back onto $branch at ${target:0:7} ($joined)"
    fi
  elif [ "$mark" = 1 ]; then
    _cr_say "repaired the kit after an interrupted update (${joined%, }); it now stands at ${target:0:7}, $what"
    [ -z "$st" ] && git rev-parse -q --verify refs/stash >/dev/null 2>&1 \
      && _cr_say "edits stashed before the interrupted update are still in the stash: see it with  git -C $PWD stash list"
  else
    _cr_say "repaired the kit's git clone (${joined%, }); it now stands at ${target:0:7}, $what"
  fi
  [ -n "$note" ] && _cr_say "$note"
  return 0
}

# The fast-forward's own way back (2026-12-14). git merge --ff-only can fail before it writes anything (an untracked
# file in the way, a lock: nothing changed) or half-way through (disk full, a write error): HEAD and the index stay,
# but some files are the new ones already, one may be cut short, and new files lie untracked. Both scripts used to
# take every failure for the first kind, removed the marker and said "unchanged". cr_ff_free records, just before the
# merge, the paths the update adds that are free (the owner's files there are moved aside by then); cr_ff_untouched
# says whether the clone is still exactly the state before; cr_ff_undo puts the tracked files back onto it and
# removes what the merge wrote at the recorded paths -- nothing else of the untracked files is touched.
cr_ff_free(){   # $1 = state before, $2 = target, $3 = the record (NUL-separated paths)
  local f
  : > "$3" 2>/dev/null || return 1
  while IFS= read -r -d '' f; do
    { [ -e "$f" ] || [ -L "$f" ]; } || printf '%s\0' "$f" >> "$3"
  done < <(git diff --name-only --no-renames -z --diff-filter=A "$1" "$2" 2>/dev/null)
  return 0
}
cr_ff_untouched(){   # $1 = state before, $2 = the record of cr_ff_free
  local f
  [ "$(git rev-parse -q --verify HEAD 2>/dev/null)" = "$1" ] || return 1
  git update-index -q --refresh >/dev/null 2>&1
  git diff --quiet 2>/dev/null && git diff --cached --quiet 2>/dev/null || return 1
  [ -s "$2" ] || return 0
  while IFS= read -r -d '' f; do
    { [ -e "$f" ] || [ -L "$f" ]; } && return 1
  done < "$2"
  return 0
}
cr_ff_undo(){   # $1 = state before, $2 = the record of cr_ff_free; 1 when the tracked files could not be put back
  local f
  git reset -q --hard "$1" >/dev/null 2>&1 || return 1
  [ "$(git rev-parse -q --verify HEAD 2>/dev/null)" = "$1" ] || return 1
  [ -s "$2" ] || return 0
  while IFS= read -r -d '' f; do
    git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 && continue
    { [ -f "$f" ] || [ -L "$f" ]; } && rm -f -- "$f"
  done < "$2"
  return 0
}

# The display's notice of edits an update set aside (2026-11-27). An update keeps the owner's edits to the kit's own
# files in a stash (selfupdate-*, usb-update-*, the repair's arco-repair-*): after a done update by design, after a
# failed one when they could not be put back. This lists those stashes still in the clone, one name per line, in
# .arco-unbound/kit-edits-stashed beside the kit (where the other kit state lives); arcoscreen says so once. No such
# stash left: the file goes. git unable to list the stashes: the file stays as it is. Never touches a stash.
cr_stash_note(){
  local f names
  f="$(cd "${KIT:-$PWD}/.." 2>/dev/null && pwd)/.arco-unbound/kit-edits-stashed" || return 0
  names="$(git stash list --format=%gs 2>/dev/null \
           | sed -n -E 's/^.*: ((selfupdate|usb-update|arco-repair)-[0-9]+)$/\1/p')" || return 0
  if [ -z "$names" ]; then
    rm -f "$f" "$f.tmp" 2>/dev/null
    return 0
  fi
  { mkdir -p "$(dirname "$f")" && printf '%s\n' "$names" > "$f.tmp" && mv -f "$f.tmp" "$f"; } 2>/dev/null \
    || rm -f "$f.tmp" 2>/dev/null
  return 0
}
# <<< clone-repair <<<

# Not while a print is running or paused (2026-12-14). printer.cfg includes the kit's macro file straight from this
# folder, and the macros run shell commands from it: files switched under a running print can stop it at the next
# Klipper restart. The Mainsail macros and the display already refused in that state; the ssh menu, the question at
# menu start, the daily timer and a direct call did not. Asked here, before the lock, the repair and any git command,
# so a refusal has changed nothing. `check` only reads; `after` runs inside the USB installer, whose caller (the
# display) has already asked; `auto on|off` only switches the timer.
# Moonraker not answering is no "no print" here (2026-12-14): a Moonraker restart during a print looked exactly like
# that, and the daily timer then switched the files under the print. With the klipper service running, that case
# is refused (the timer tries again the next day); on a terminal the owner may say that no print runs.
# The daily timer early in boot (2026-12-14): Persistent=true starts a missed run as soon as the timer is up, when the
# klipper service may already run while Moonraker does not listen yet -- the same "cannot be told", at every boot. From
# the timer's own unit (its cgroup names it, the old unit as well as the new one) the question is asked again for up to
# ARCO_GUARD_WAIT seconds (default 180) before it counts.
from_timer(){
  [ "${ARCO_FROM_TIMER:-}" = 1 ] && return 0
  grep -qs 'arco-kit-update\.service' /proc/self/cgroup
}
case "${1:-check}" in
  update|console|adopt)
    if . "$DIR/_print-guard.sh" 2>/dev/null; then
      _pg=0
      if [ "${1:-}" = update ] && from_timer; then
        _waited=0
        while _pg=0; arco_refuse_if_printing_strict "x" >/dev/null 2>&1 || _pg=$?
              [ "$_pg" = 2 ] && [ "$_waited" -lt "${ARCO_GUARD_WAIT:-180}" ]; do
          [ "$_waited" = 0 ] && echo "Moonraker does not answer yet (start of the printer?); waiting for it ..."
          sleep 10; _waited=$((_waited + 10))
        done
        _pg=0
      fi
      arco_refuse_if_printing_strict "an update switches the kit's files under the running print" || _pg=$?
      if [ "$_pg" = 2 ]; then
        if [ -t 0 ] && [ -t 1 ]; then arco_go_on_unknown && _pg=0
        else echo "   Nothing was changed; run it again once Moonraker answers (the daily update tries again tomorrow)."
        fi
      fi
      if [ "$_pg" != 0 ]; then
        # From the daily timer a refusal is not a failure (no failed unit): the timer tries again the next day.
        # Everyone else gets a non-zero one. A RUN_SHELL_COMMAND from the klipper service looks like the timer here
        # and gets 0 as well, which changes nothing: Klipper's macro layer never sees the exit code.
        if [ -n "${INVOCATION_ID:-}" ] && [ ! -t 1 ]; then exit 0; fi
        exit 1
      fi
    else
      echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
    fi;;
esac

if [ ! -d .git ]; then
  case "${1:-check}" in
    adopt) adopt; exit $?;;
    # `console` is what UNBOUND_UPDATE calls: adopt if needed, then update, in ONE run. Two separate
    # RUN_SHELL_COMMAND calls cannot do this, because Klipper's macro layer never sees the exit
    # code -- a failed adopt was followed by an update that explained the same problem in different
    # words, which reads like two unrelated errors. Failing here stops before that second message.
    console) adopt || exit 1;;
    # The after-update steps need no git (2026-12-14): update-from-usb.sh runs them on the flat copy it has just
    # swapped in, and they used to end here with "nothing to pull from".
    after) ;;
    # Name the CONSOLE route first. UNBOUND_UPDATE_CHECK prints this message verbatim into Mainsail
    # and Fluidd, so it is read at least as often from there as from a shell -- and sending someone
    # to a shell prompt they are not standing at is the exact dead end those commands exist to
    # remove. UNBOUND_UPDATE adopts on its own, so from the console there is nothing else to do.
    *) echo "This kit is a flat copy from the image, so it has nothing to pull from yet."
       echo "Turn it into an updatable clone — keeps your files, downloads no kit:"
       echo "  in the Mainsail/Fluidd console:  UNBOUND_UPDATE     (adopts, then updates)"
       echo "  in a shell:                      bash selfupdate.sh adopt"
       echo "(The setup menu also offers it under 'Check for updates'.)"; exit 1;;
  esac
fi
# Before anything else for the two ways that change the clone: one update at a time, and a clone that an earlier,
# interrupted update left damaged is put back onto a consistent state first (the clone-repair block above). `check`
# only reads, so it only says so; `after` runs inside the USB installer, which has already done both.
case "${1:-check}" in
  update|console)
    # The network part first, outside the lock (2026-12-14): a fetch against a GitHub that does not answer (Wi-Fi up,
    # no internet) used to hold the lock for minutes, and a USB update from the display meanwhile said "busy". It
    # only writes origin's refs and objects, which a concurrent update leaves alone. Only for a healthy clone on a
    # branch: a clone that needs the repair is fetched after it, under the lock, in update().
    FETCHED=0
    if ! cr_needed && BRANCH="$(git symbolic-ref --short -q HEAD 2>/dev/null)"; then
      _to=""; command -v timeout >/dev/null 2>&1 && _to="timeout ${ARCO_FETCH_TIMEOUT:-300}"
      # From the timer early in boot the network may still be coming up: two more tries, 20 seconds apart.
      _tries=1; [ "${1:-}" = update ] && from_timer && _tries=3
      until $_to git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch --quiet origin "$BRANCH"; do
        _tries=$((_tries - 1)); [ "$_tries" -gt 0 ] || break
        sleep 20
      done
      if [ "$_tries" -le 0 ]; then
        echo "Could not fetch the kit from origin (no network, GitHub not reachable, or it took too long)."
        echo "Nothing was changed; the kit stays at ${BRANCH} @ $(git rev-parse --short HEAD 2>/dev/null)."
        exit 1
      fi
      FETCHED=1
    fi
    if ! cr_lock; then
      echo "Another update of the kit is running right now; nothing was changed. Try again when it has finished."
      exit 1
    fi
    # On every way out, done or refused: the display's note of the kit's stashes still kept (2026-11-27)
    trap cr_stash_note EXIT
    cr_repair || { echo "Not updated: $CR_WHY."; exit 1; };;
  switch)
    # channel.sh has fetched already and checked the print; here only the lock and a clone in order (2026-12-14).
    if ! cr_lock; then
      echo "Another update of the kit is running right now; nothing was changed. Try again when it has finished."
      exit 1
    fi
    cr_repair || { echo "Not switched: $CR_WHY."; exit 1; };;
  check)
    if cr_needed; then
      echo "An update of the kit was interrupted, or is running right now."
      echo "'bash selfupdate.sh update' (or the USB update package) finishes or repairs it."
      exit 1
    fi;;
esac
BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"

check(){
  # On no branch there is nothing to compare against (2026-12-14): `git rev-parse --abbrev-ref` says "HEAD" then.
  git symbolic-ref -q HEAD >/dev/null 2>&1 \
    || { echo "The kit is on no branch (detached HEAD), so it cannot be updated. Put it back on its channel:"
         echo "  bash $KIT/scripts/channel.sh stable     (or beta, the channel it follows)"; exit 1; }
  # UNBOUND_UPDATE_CHECK prints this straight into the Mainsail/Fluidd console, which is where a beta
  # user actually lives. The setup menu warns once, at the moment of switching, and after that nothing
  # does -- from then on an unvalidated change arrives through the same button as any other. On beta,
  # "update available" means something different, so say which channel every single time.
  [ "$BRANCH" = main ] || {
    echo "Channel: $BRANCH — changes here are NOT validated yet."
    echo "Back to stable:  bash ~/arco-unbound/scripts/channel.sh stable"; }
  # A time limit (2026-12-14): the setup menu asks this at its start, and against a GitHub that does not answer
  # (Wi-Fi up, no internet) it stood there without a word until git gave up.
  local _to=""; command -v timeout >/dev/null 2>&1 && _to="timeout ${ARCO_CHECK_TIMEOUT:-30}"
  $_to git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=20 fetch --quiet origin "$BRANCH" \
    || { echo "fetch failed or took too long (no network, or GitHub not reachable?)"; exit 1; }
  local l r; l=$(git rev-parse HEAD); r=$(git rev-parse -q --verify "origin/$BRANCH" 2>/dev/null)
  [ -n "$r" ] || { echo "origin has no branch $BRANCH."; return 1; }
  if [ "$l" = "$r" ]; then
    echo "Kit is up to date ($BRANCH @ ${l:0:7})."
    after_pending_for_head \
      && echo "Its after-update did not finish last time: 'bash selfupdate.sh update' repeats it (or: bash selfupdate.sh after)."
    return 1
  fi
  # "Different" is not "newer" (2026-12-14). A kit installed from a USB package of a state not yet on GitHub is
  # AHEAD of origin: that used to read "Update available: 0 new commit(s)" at every menu start, and the update it
  # offered stashed the owner's edits for a merge that did nothing.
  if git merge-base --is-ancestor "$r" "$l" 2>/dev/null; then
    echo "Kit is further on than origin ($BRANCH @ ${l:0:7}, origin @ ${r:0:7}): nothing to update."
    return 1
  fi
  if { git merge-base "$l" "$r" >/dev/null 2>&1; [ $? = 1 ]; }; then
    local why; why="$(bridge_refusal "$l" "$r")"
    if [ -n "$why" ]; then
      echo "No update possible: $why."
      return 1
    fi
    echo "The kit's history was restarted on origin; 'update' moves this copy onto it (the old state is kept)."
  elif ! git merge-base --is-ancestor "$l" "$r" 2>/dev/null; then
    echo "No update possible: this kit has commits origin's $BRANCH does not have (own commits?)."
    return 1
  fi
  echo "Update available: $(git rev-list --count "HEAD..origin/$BRANCH") new commit(s)."
  echo "--- changes ---"; git log --oneline "HEAD..origin/$BRANCH"
  echo "Apply with:  bash selfupdate.sh update"
  return 0
}

update(){
  # On no branch nothing is updated (2026-12-14): without a branch and without origin/HEAD (an adopted copy) this
  # used to end in "Could not note the update in .git (is the disk full?)", a reason that had nothing to do with it.
  if ! git symbolic-ref -q HEAD >/dev/null 2>&1; then
    echo "The kit is on no branch (detached HEAD), so it cannot be updated. Nothing was changed."
    echo "Put it back on its channel first:  bash $KIT/scripts/channel.sh stable     (or beta, the channel it follows)"
    return 1
  fi
  # A failed fetch leaves origin/<branch> where it was, and the fast-forward below would then "succeed"
  # against the old state and report an update that never arrived. Stop before anything is stashed.
  # Normally fetched already, outside the lock (FETCHED=1, see the dispatch below); with a time limit either way.
  if [ "${FETCHED:-0}" != 1 ]; then
    local _to=""; command -v timeout >/dev/null 2>&1 && _to="timeout ${ARCO_FETCH_TIMEOUT:-300}"
    if ! $_to git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch --quiet origin "$BRANCH"; then
      echo "Could not fetch the kit from origin (no network, GitHub not reachable, or it took too long)."
      echo "Nothing was changed; the kit stays at ${BRANCH} @ $(git rev-parse --short HEAD 2>/dev/null)."
      return 1
    fi
  fi
  local _old _new _why
  _old="$(git rev-parse -q --verify HEAD 2>/dev/null)"; _new="$(git rev-parse -q --verify "origin/$BRANCH" 2>/dev/null)"
  if [ -z "$_old" ]; then
    echo "Not updated: the kit's HEAD cannot be read. Nothing was changed."
    return 1
  fi
  if [ -z "$_new" ]; then
    echo "Not updated: origin has no branch $BRANCH. Nothing was changed; the kit stays at ${BRANCH} @ ${_old:0:7}."
    return 1
  fi
  # Only forward, decided before the marker (2026-12-14). "HEAD differs from origin" used to count as an update:
  # a kit installed from a USB package of a state not yet on GitHub is AHEAD of origin, so the menu offered
  # "0 new commit(s)" at every start, the owner's edits went into a stash for a merge that did nothing -- and a
  # run cut off in that window left a marker whose "new" was the OLDER state, onto which the clone repair then put
  # the kit back. Now: the same state or a state further on is nothing to do; own commits are refused unmarked.
  # Nothing to pull, but an after-update that failed last time is repeated (rerun_pending_after, 2026-12-14).
  if [ "$_old" = "$_new" ]; then
    echo "Kit is up to date (${BRANCH} @ ${_old:0:7}); nothing to pull."
    rerun_pending_after
    return $?
  fi
  if git merge-base --is-ancestor "$_new" "$_old" 2>/dev/null; then
    echo "This kit (${BRANCH} @ ${_old:0:7}) is further on than origin (${_new:0:7}), as after a USB package of a newer state; nothing to update."
    rerun_pending_after
    return $?
  fi
  # No common ancestor at all: the history bridge or a refusal, never the fast-forward attempt below (whose
  # advice, git pull --rebase, would replay the whole old history onto the new one).
  if { git merge-base "$_old" "$_new" >/dev/null 2>&1; [ $? = 1 ]; }; then
    _why="$(bridge_refusal "$_old" "$_new")"
    if [ -n "$_why" ]; then
      echo "Not updated: $_why. Nothing was changed; the kit stays at ${BRANCH} @ ${_old:0:7}."
      return 1
    fi
    bridge_update "$_old" "$_new"
    return $?
  fi
  if ! git merge-base --is-ancestor "$_old" "$_new" 2>/dev/null; then
    echo "Not updated: this kit has commits origin's $BRANCH does not have (own commits?), so it cannot move forward."
    echo "Nothing was changed; the kit stays at ${BRANCH} @ ${_old:0:7}. Yours on top of origin's:  git -C $KIT pull --rebase"
    return 1
  fi
  # Edits to the kit's own files go into the stash; files of the owner's that git does not track stay where
  # they are (no -u: a stash nobody pops is where they used to disappear to). The stash is kept, and the
  # message says how to get it back. When the fast-forward fails, nothing changed, so the edits go straight
  # back where they were (as unbound-install.sh does) instead of waiting in a stash nobody pops.
  # The record of moved-aside files comes first: without it a failed fast-forward could not give the owner's
  # files their names back, so no record means no update, before anything is touched. The same for the record of
  # the paths the update adds that are free (cr_ff_free): the way back of a fast-forward cut off half-way.
  local _stashed=0 _moved _ffnew=""
  _moved="$(mktemp 2>/dev/null)" || _moved=""
  [ -n "$_moved" ] && { _ffnew="$(mktemp 2>/dev/null)" || _ffnew=""; }
  if [ -z "$_moved" ] || [ -z "$_ffnew" ]; then
    [ -n "$_moved" ] && rm -f "$_moved"
    echo "Could not create a temporary file (is /tmp full?). Nothing was changed; the kit stays at ${BRANCH} @ $(git rev-parse --short HEAD 2>/dev/null)."
    return 1
  fi
  # From here on the clone changes: the marker the next run repairs from, should this one be cut off (see the
  # clone-repair block). Removed once the kit is updated, or put back cleanly.
  if ! cr_mark_write "$_old" "$_new" "$BRANCH" forward; then
    echo "Could not note the update in $KIT/.git (is the disk full?). Nothing was changed; the kit stays at ${BRANCH} @ $(git rev-parse --short HEAD 2>/dev/null)."
    rm -f "$_moved" "$_ffnew"
    return 1
  fi
  if ! git diff --quiet || ! git diff --cached --quiet; then
    local _st; _st="selfupdate-$(date +%s)"
    echo "Local changes present -> stashing..."
    if git stash push -m "$_st"; then
      _stashed=1
      echo "Your edits are kept in the stash '$_st': see it with  git -C $KIT stash list"
      echo "and get them back with  git -C $KIT stash pop  (after the update)."
    else
      # As the USB installer does (2026-12-14): the fast-forward after a failed stash used to fail on the edits and
      # then blame a "diverged history".
      echo "Could not stash the local changes (git's reason above). Nothing was changed; the kit stays at ${BRANCH} @ ${_old:0:7}."
      rm -f "$_moved" "$_ffnew"
      cr_mark_clear
      return 1
    fi
  fi
  move_untracked_blockers "origin/$BRANCH" "$_moved"
  cr_ff_free "$_old" "$_new" "$_ffnew"
  if git merge --ff-only "origin/$BRANCH"; then
    rm -f "$_moved" "$_ffnew"
    chmod +x scripts/*.sh scripts/wifi-portal/*.sh tools/*.sh selfflash/*.sh 2>/dev/null || true
    # Get the pull onto the eMMC before anything invites a power-cycle. The rootfs is mounted
    # commit=120, so up to TWO MINUTES of writes live only in page cache -- and after_update() below
    # ends by asking for exactly that power-cycle. arco-firstrun.sh has synced around this hazard from
    # the start; this path did not, and on 2026-08-14 a printer in the field came back from an update with
    # a cmds.py of 800422 bytes instead of 800809, the tail of it NUL bytes, which klippy refuses
    # outright. Files written just before a plug-pull do not come back short by accident.
    sync
    after_pending_mark          # before the clone marker goes: the after-update is still to come (2026-12-14)
    cr_mark_clear
    echo "Updated to ${BRANCH} @ $(git rev-parse --short HEAD)."
    # The after-update of the version just pulled, not of this one (2026-12-14). bash has this script in memory
    # when the fast-forward replaces the file, so calling after_update here ran the OLD steps: a change to them
    # arrived one update late (the module copy of 2026-12-14 among them). The USB installer runs the new file too.
    if [ -f "$KIT/scripts/selfupdate.sh" ]; then bash "$KIT/scripts/selfupdate.sh" after; else after_update; fi
  else
    # A fast-forward can fail before it writes anything (an untracked file in the way, a lock) or half-way through
    # (disk full, a write error): HEAD stays, but some files are the new ones already (2026-12-14). Only the first
    # is "unchanged"; the second is put back onto the state before, as the history bridge's way back does.
    if cr_ff_untouched "$_old" "$_ffnew"; then
      echo "Fast-forward failed (git's reason above); nothing was updated."
    else
      echo "The fast-forward stopped half-way (is the disk full?): putting the kit back to ${_old:0:7}."
      if ! cr_ff_undo "$_old" "$_ffnew"; then
        echo "The kit could not be put back by itself. Free some space, then run  bash $KIT/scripts/selfupdate.sh update"
        echo "again (or a USB update package): it repairs the kit first.$([ "$_stashed" = 1 ] && printf ' Your edits are in the stash: git -C %s stash list' "$KIT")"
        rm -f "$_moved" "$_ffnew"
        return 1          # the marker stays: the next run repairs from it
      fi
      echo "The kit is back at ${BRANCH} @ ${_old:0:7}."
    fi
    put_back_untracked_blockers "$_moved"
    rm -f "$_moved" "$_ffnew"
    if [ "$_stashed" = 1 ]; then
      if git stash pop --quiet >/dev/null 2>&1; then
        echo "Nothing was updated, so your edits are back where they were (the stash is applied and gone)."
      else
        echo "Your edits could not be put back by themselves; they stay in the stash: git -C $KIT stash list"
      fi
    fi
    cr_mark_clear
    return 1
  fi
}


# The one case in which an untracked file matters: the new version brings a file under the same name, and the
# fast-forward refuses to overwrite it ("untracked working tree files would be overwritten"). Only those are
# moved aside, under a name that says so -- every other untracked file stays exactly where it is.
move_untracked_blockers(){   # $1 = the commit about to be fast-forwarded to; $2 (optional) = file that records the moves
  local f ts; ts=$(date +%Y%m%d-%H%M%S)
  git diff --name-only --no-renames -z --diff-filter=A HEAD "$1" 2>/dev/null | while IFS= read -r -d '' f; do
    { [ -e "$f" ] || [ -L "$f" ]; } || continue
    git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 && continue
    if mv -- "$f" "$f.local-$ts"; then
      echo "Moved aside (the update brings its own $f): $f.local-$ts"
      [ -n "${2:-}" ] && printf '%s\0%s\0' "$f" "$f.local-$ts" >> "$2"
    fi
  done
  return 0
}

# The way back for the moves above, when the update did not happen: each file gets its own name back, but only
# where that name is still free -- whatever stands there now is never overwritten.
put_back_untracked_blockers(){   # $1 = the file move_untracked_blockers recorded the moves in
  local f to
  [ -n "${1:-}" ] && [ -s "$1" ] || return 0
  while IFS= read -r -d '' f && IFS= read -r -d '' to; do
    { [ -e "$f" ] || [ -L "$f" ]; } && continue
    mv -- "$to" "$f" 2>/dev/null && echo "Put back under its own name: $f"
  done < "$1"
  return 0
}

# ── the history bridge (same rule as scripts/unbound-install.sh) ───────────────────────────────────────────────
# The one exception to "only forward": the kit's history was restarted (one new root commit with the released
# content), so this clone shares no commit with origin any more. The new history lists every commit it replaces
# in scripts/replaced-history.txt (one full 40-hex SHA per line; blank lines and # comments allowed), read from
# origin's commit, never from the working tree. Taken only when HEAD and origin have no common ancestor, the list
# is there and well-formed, the full SHA of HEAD is on it, and HEAD is the branch being updated. Everything else
# is refused with nothing changed.
REPLACED_LIST="scripts/replaced-history.txt"
KEPT_REF="refs/arco/replaced-history"

replaced_shas(){   # $1 = commit; its list's SHAs on stdout, fails on a missing or malformed list (no prefix match)
  local body
  [ "$(git cat-file -t "$1:$REPLACED_LIST" 2>/dev/null)" = blob ] || return 1
  body="$(git cat-file blob "$1:$REPLACED_LIST" 2>/dev/null)" || return 1
  body="$(tr -d '\r' <<<"$body" | sed -e 's/[[:space:]]*$//' -e '/^$/d' -e '/^[[:space:]]*#/d')"
  [ -n "$body" ] || return 1
  grep -qvxE '[0-9a-f]{40}' <<<"$body" && return 1   # here-strings: no pipefail trap with an early grep -q
  printf '%s\n' "$body"
}

bridge_refusal(){   # $1 = HEAD, $2 = origin's commit; why the bridge may not be taken, nothing when it may
  local rc shas
  git merge-base "$1" "$2" >/dev/null 2>&1; rc=$?
  [ "$rc" = 1 ] || { echo "this copy and origin are not two separate histories"; return 0; }
  [ "$(git symbolic-ref -q HEAD 2>/dev/null)" = "refs/heads/$BRANCH" ] \
    || { echo "the kit is not on its branch $BRANCH"; return 0; }
  [ "$(git cat-file -t "$2:$REPLACED_LIST" 2>/dev/null)" = blob ] \
    || { echo "origin shares no history with this copy and names none it replaces"; return 0; }
  shas="$(replaced_shas "$2")" || { echo "origin's list of replaced history ($REPLACED_LIST) is malformed"; return 0; }
  grep -qxF "$1" <<<"$shas" \
    || { echo "this copy (${1:0:7}) is not a released state of the history origin replaces (own commits?)"; return 0; }
  return 0
}

# Moves branch and working tree onto origin's commit; on any failure everything is put back (branch and tracked
# files at the old commit, files the switch wrote removed where they are byte for byte origin's, moved-aside files
# back, the stash popped) and it returns 1. Untracked files are never touched otherwise.
bridge_update(){   # $1 = HEAD, $2 = origin's commit
  local old="$1" new="$2" stashed=0 st moved kept="$KEPT_REF" kept_made=0 why=""
  # The record of moved-aside files before anything is touched: the way back below can only rename what it
  # has a record of, so without one the bridge is not attempted at all.
  moved="$(mktemp 2>/dev/null)" || moved=""
  if [ -z "$moved" ]; then
    echo "Could not create a temporary file (is /tmp full?). Nothing was changed; the kit stays at ${BRANCH} @ ${old:0:7}."
    return 1
  fi
  if ! cr_mark_write "$old" "$new" "$BRANCH" bridge; then
    echo "Could not note the update in $KIT/.git (is the disk full?). Nothing was changed; the kit stays at ${BRANCH} @ ${old:0:7}."
    rm -f "$moved"
    return 1
  fi
  if ! git diff --quiet || ! git diff --cached --quiet; then
    st="selfupdate-$(date +%s)"
    echo "Local changes present -> stashing..."
    git stash push -m "$st" || { echo "Could not stash the local changes; nothing was changed."; rm -f "$moved"; cr_mark_clear; return 1; }
    stashed=1
    echo "Your edits are kept in the stash '$st': see it with  git -C $KIT stash list"
    echo "and get them back with  git -C $KIT stash pop  (after the update)."
  fi
  move_untracked_blockers "$new" "$moved"
  if git rev-parse -q --verify "$kept" >/dev/null 2>&1; then
    [ "$(git rev-parse "$kept")" = "$old" ] || kept="$kept-$(date +%Y%m%d-%H%M%S)"
  fi
  if ! git rev-parse -q --verify "$kept" >/dev/null 2>&1; then
    if git update-ref -m "selfupdate: old history kept" "$kept" "$old" "" >/dev/null 2>&1; then kept_made=1
    else why="could not keep the old state under $kept"; fi
  fi
  if [ -z "$why" ] && ! { git diff --quiet && git diff --cached --quiet; }; then
    why="the kit's own files are not clean after the stash"
  fi
  if [ -z "$why" ]; then
    git update-index -q --refresh >/dev/null 2>&1
    git read-tree -m -u "$old" "$new" >/dev/null || why="could not switch the kit's files over"
  fi
  if [ -z "$why" ]; then
    git update-ref -m "selfupdate: history bridge ${old:0:7} -> ${new:0:7}" "refs/heads/$BRANCH" "$new" "$old" \
      >/dev/null 2>&1 || why="could not move the branch $BRANCH"
  fi
  if [ -z "$why" ] && ! { [ "$(git rev-parse HEAD 2>/dev/null)" = "$new" ] && git diff --quiet && git diff --cached --quiet; }; then
    why="the kit does not match origin after the switch"
  fi
  if [ -n "$why" ]; then
    echo "History bridge failed: $why -- putting the kit back to ${old:0:7}."
    if ! git reset -q --hard "$old" >/dev/null 2>&1 || [ "$(git rev-parse HEAD 2>/dev/null)" != "$old" ]; then
      echo "The kit could not be put back by itself. The old state is kept as $kept; restore it with:"
      echo "  git -C $KIT reset --hard $old   (then  git -C $KIT stash pop  if your edits were stashed)"
      [ -n "$moved" ] && rm -f "$moved"
      return 1          # the marker stays: the next update repairs from it
    fi
    local f want
    git diff --name-only --no-renames -z --diff-filter=A "$old" "$new" 2>/dev/null | while IFS= read -r -d '' f; do
      [ -f "$f" ] && [ ! -L "$f" ] || continue
      git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 && continue
      want="$(git rev-parse -q --verify "$new:$f" 2>/dev/null)" || continue
      [ "$(git hash-object -- "$f" 2>/dev/null)" = "$want" ] && rm -f -- "$f"
    done
    put_back_untracked_blockers "$moved"
    [ -n "$moved" ] && rm -f "$moved"
    [ "$kept_made" = 1 ] && git update-ref -d "$kept" "$old" 2>/dev/null
    if [ "$stashed" = 1 ] && ! git stash pop --quiet >/dev/null 2>&1; then
      echo "Your edits could not be put back by themselves; they stay in the stash: git -C $KIT stash list"
    fi
    cr_mark_clear
    echo "Nothing was updated; the kit stays at ${BRANCH} @ ${old:0:7}."
    return 1
  fi
  [ -n "$moved" ] && rm -f "$moved"
  # A tag of the same name on both histories would keep pointing into the old one; on the bridge only, every
  # tag that is not on the new history is kept under refs/arco/replaced-tags/ before origin's tags are taken.
  local t c
  git for-each-ref --format='%(refname:strip=2)' refs/tags 2>/dev/null | while IFS= read -r t; do
    c="$(git rev-parse -q --verify "refs/tags/$t^{commit}" 2>/dev/null)" || continue
    git merge-base --is-ancestor "$c" "$new" 2>/dev/null && continue
    git rev-parse -q --verify "refs/arco/replaced-tags/$t" >/dev/null 2>&1 \
      || git update-ref "refs/arco/replaced-tags/$t" "refs/tags/$t" 2>/dev/null
  done
  git fetch --quiet --no-tags origin "+refs/tags/*:refs/tags/*" 2>/dev/null || true
  chmod +x scripts/*.sh scripts/wifi-portal/*.sh tools/*.sh selfflash/*.sh 2>/dev/null || true
  sync
  after_pending_mark
  cr_mark_clear
  echo "The kit's history was restarted; this copy was moved onto the new one, the old state is kept as $kept (${old:0:7})."
  echo "Updated to ${BRANCH} @ $(git rev-parse --short HEAD)."
  # the new version's after-update, as in update() (2026-12-14)
  if [ -f "$KIT/scripts/selfupdate.sh" ]; then bash "$KIT/scripts/selfupdate.sh" after; else after_update; fi
}

# Pulling new files is not the same as putting them to work, and this used to stop at the pull.
# Two things do not happen by themselves:
#   * a NEW self-heal guard is a systemd drop-in written by optimize-boot.sh -- an update that adds one
#     leaves it unwired, with no symptom until the day it was meant to save the printer;
#   * config fixes are applied by an ExecStartPre, so they land when the klipper SERVICE starts.
#     Klipper's own RESTART and FIRMWARE_RESTART do not run it -- a distinction nobody should have to
#     know, and the reason a bed-mesh fix once looked as though it had not been delivered.
# Nothing is restarted here unasked: a restart during a print ends the print, and this can run from a
# daily timer. So it checks, reports, and hands over the exact command.
after_update(){
  after_pending_mark
  echo
  # The display host needs no copying: arcoscreen runs straight from this repository
  # (WorkingDirectory=~/arco-unbound), so the pull IS the update -- it only has to be restarted, which
  # is said at the end. The Klipper extras are different: they run as COPIES in ~/klipper/klippy/extras,
  # refreshed below and again by guard 16 at the next klipper service start.
  if [ -x scripts/check-guards.sh ]; then
    if bash scripts/check-guards.sh >"/tmp/.arco-guards.$$" 2>&1; then
      echo "Self-heal: everything this update needs is already wired up."
    else
      # WHY THIS ARMS INSTEAD OF ADVISING. Installing what is missing needs root, and this runs as the
      # klipper user from a macro -- so the line that stood here asked the owner to open an SSH session
      # and run optimize-boot.sh themselves. That asks them to know what optimize-boot.sh is, and it is
      # exactly the step that gets skipped. On 2026-08-09 an owner updated a printer, was told nothing
      # was wrong (this check could not see one-time settings yet), and was left with a machine that
      # would not answer to its own name. Arming and asking for a power-cycle is the shape everything
      # else here already uses -- the backup, the flash -- and it asks the owner to know nothing.
      echo "Self-heal: this update brought something that is not set up on this printer yet:"
      grep -E '^  MISSING|^Missing' "/tmp/.arco-guards.$$" | sed 's/^/  /'
      # Parenthesised on purpose: a failing redirection is reported by the SHELL, before the command
      # runs, so `2>/dev/null` on the command never silences it. Without the subshell an unwritable
      # printer_data prints a raw "No such file or directory" with a line number, directly above the
      # sentence that explains the same thing in words.
      if ( : > "$RECONCILE_MARK" ) 2>/dev/null; then
        # The marker is the whole point of this branch, and it is the one file guaranteed to be seconds
        # old when the plug is pulled. Unsynced, commit=120 loses it and the reconcile silently never
        # happens -- the printer comes back looking updated and is not.
        sync
        echo
        echo "  >> Please POWER-CYCLE the printer once."
        echo "     It is applied automatically on the next start. Nothing else to do, and"
        echo "     nothing is lost if you leave it until later."
      else
        echo "  Could not arm it ($RECONCILE_MARK is not writable)."
        echo "  Run it by hand instead:  sudo bash $(pwd)/scripts/optimize-boot.sh"
      fi
    fi
    rm -f "/tmp/.arco-guards.$$"
  fi
  # The kit's Klipper modules onto disk now (2026-12-14), not only at the next klipper service start. printer.cfg
  # includes config/unbound_macro.cfg straight from this folder, so the new version's config sections are live at
  # once -- and a FIRMWARE_RESTART, RESTART or SAVE_CONFIG before the service has restarted (the owner said "No" to
  # the restart, or updated over the network) then met a section whose module was not there yet: "Section
  # 'unbound_soak' is not a valid config section". The same script the service runs as guard 16, before the
  # AddOn.cfg merge as there. A running Klipper keeps the code it has loaded until its service restarts, so the
  # advice at the end stays. A failure here does not fail the update: guard 16 copies them at the next start anyway.
  if [ -f scripts/apply-arco-extras.sh ]; then
    echo "Klipper modules:"
    local _ex _exrc
    _ex="$(bash scripts/apply-arco-extras.sh 2>&1)"; _exrc=$?
    [ -n "$_ex" ] && printf '%s\n' "$_ex" | sed 's/^/  /'
    if [ "$_exrc" != 0 ]; then
      echo "  !! Could not copy them now (exit code $_exrc); they arrive with the next start of the klipper service."
    fi
  fi
  # New features arrive as new #@FEAT blocks, and AddOn.cfg is never regenerated on a printer that
  # already has one -- it holds the owner's settings. Without this step an update therefore reached
  # fresh flashes only, which is how the startup banner and the welcome dialog shipped to nobody who
  # already had a printer. This adds blocks that are ABSENT and edits a present one only for a #@REVISE
  # or a kit-owned piece (KIT_OWNED in addon_merge.py, beta rule 2026-11-27); it refuses anything that would redefine a section the owner already declares. Safe during a print:
  # it only writes the file, and klipper reads it at the next service start.
  # Its outcome is the after-update's (2026-12-14): the USB installer reports "[half]" on a non-zero one and the display
  # offers the same package again, which repeats this step. Its status used to be lost in the pipe to sed, so a merge
  # that refused a damaged AddOn.cfg still made a done update. The module copy above stays a warning (guard 16).
  local _merge_rc=0
  if [ -f scripts/addon_merge.py ] && command -v python3 >/dev/null 2>&1; then
    echo "Config features:"
    python3 scripts/addon_merge.py apply 2>&1 | sed 's/^/  /'
    _merge_rc="${PIPESTATUS[0]}"
    sync
    if [ "$_merge_rc" != 0 ]; then
      echo "  !! The AddOn.cfg merge failed (exit code $_merge_rc): the new config features are NOT in place yet."
      echo "     Once the cause above is fixed:  bash $KIT/scripts/selfupdate.sh after   (an update run repeats it too)"
    fi
  fi
  state=$(curl -s --max-time 4 http://127.0.0.1:7125/printer/objects/query?print_stats 2>/dev/null \
          | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)
  case "${state:-}" in
    # 🔴 NOT "config fixes". That wording is why an owner on 19.08.2026 updated, saw no change and
    # reasonably concluded the update had not worked: they had pulled a THEME change, which is not
    # "config", so nothing suggested a restart was needed. Every guard this kit installs is an
    # ExecStartPre on klipper.service -- the extras, the AddOn.cfg merge, the Mainsail theme -- so
    # the honest sentence names what actually arrives rather than one part of it.
    printing|paused)
      echo "This lands when the klipper service restarts — config features, Klipper extras and the"
      echo "Mainsail theme all arrive then. The printer is $state right now, so leave it alone and"
      echo "run this once the print has finished:  sudo systemctl restart klipper";;
    *)
      echo "This lands when the klipper SERVICE starts (Klipper's own RESTART does not) — config"
      echo "features, Klipper extras and the Mainsail theme all arrive then:"
      echo "  sudo systemctl restart klipper";;
  esac
  # arcoscreen imported the old code when it started; a pull does not reach a running Python process.
  # Restarting it is harmless during a print (it only drives the panel), but say it rather than do it:
  # this can run from a daily timer, and a panel that goes dark for a few seconds unasked looks broken.
  echo "The display picks the new version up when its service restarts (safe during a print):"
  echo "  systemctl --user restart arcoscreen"
  # A daily-update unit written by an older kit lacks the wait for the network and Moonraker (2026-12-14); the guard
  # waits anyway, but the new unit is said once per after-update until it is there.
  if [ -f "$TMR" ] && [ -f "$SVC" ] && ! grep -qs 'network-online' "$SVC"; then
    echo "The daily auto-update was set up by an older kit; to give it the new start-up wait, run once:"
    echo "  bash $KIT/scripts/selfupdate.sh auto on"
  fi
  [ "$_merge_rc" = 0 ] && after_pending_clear
  return "$_merge_rc"
}

# The after-update's own record (2026-12-14), the same file the USB installer keeps (.arco-unbound/ beside the kit,
# commit=<sha>; the display's update page reads it): written before the steps run, removed once they returned 0. An
# update run that finds the kit up to date while the record names its HEAD repeats the after-update instead of saying
# "nothing to do" -- the AddOn.cfg merge that failed last time is tried again. Nothing on a flat copy (no HEAD).
AFTER_PENDING="$(cd "$KIT/.." && pwd)/.arco-unbound/kit-after-update-pending"
after_pending_mark(){
  local h
  [ -d .git ] || return 0
  h="$(git rev-parse -q --verify HEAD 2>/dev/null)" || return 0
  { mkdir -p "$(dirname "$AFTER_PENDING")" \
      && printf 'commit=%s\ntime=%s\n' "$h" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$AFTER_PENDING.tmp" \
      && mv -f "$AFTER_PENDING.tmp" "$AFTER_PENDING"; } 2>/dev/null || rm -f "$AFTER_PENDING.tmp" 2>/dev/null
  sync
  return 0
}
after_pending_clear(){ [ -e "$AFTER_PENDING" ] || return 0; rm -f "$AFTER_PENDING" 2>/dev/null; sync; return 0; }
after_pending_for_head(){   # the record names the kit's HEAD (a record of another commit is stale and ignored)
  local h c
  [ -f "$AFTER_PENDING" ] && [ -d .git ] || return 1
  h="$(git rev-parse -q --verify HEAD 2>/dev/null)" || return 1
  c="$(sed -n 's/^commit=//p' "$AFTER_PENDING" 2>/dev/null | head -n 1 | tr -dc '0-9a-fA-F' | tr 'A-F' 'a-f')"
  [ "${#c}" -ge 7 ] && [ "${h#"$c"}" != "$h" ]
}
# For the "nothing to update" ways out of update(): the after-update that did not finish last time, once more.
rerun_pending_after(){
  after_pending_for_head || return 0
  echo "The after-update of this version did not finish last time; running it again:"
  bash "$KIT/scripts/selfupdate.sh" after
}

# The unit waits for the network and for Moonraker's start (2026-12-14): a run the timer catches up on early in boot
# otherwise met no network and a Moonraker not yet listening. Moonraker started is not Moonraker listening, so the
# guard above also waits for an answer. A unit written before keeps working: the wait in the guard covers it, and
# `auto on` once more writes this one.
auto_on(){
  sudo tee "$SVC" >/dev/null <<EOF
[Unit]
Description=Arco Unbound - kit auto-update
Wants=network-online.target
After=network-online.target moonraker.service klipper.service
[Service]
Type=oneshot
User=$USER
Environment=ARCO_FROM_TIMER=1
ExecStart=/bin/bash $DIR/selfupdate.sh update
EOF
  sudo tee "$TMR" >/dev/null <<EOF
[Unit]
Description=Arco Unbound - daily kit update
[Timer]
OnCalendar=daily
Persistent=true
[Install]
WantedBy=timers.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now arco-kit-update.timer
  echo "Auto-update ENABLED (daily). Next runs:"; systemctl list-timers arco-kit-update.timer --no-pager 2>/dev/null | head -2
  echo "Note: auto-pulls from YOUR GitHub repo and runs the scripts — only as safe as that repo."
}
auto_off(){
  sudo systemctl disable --now arco-kit-update.timer 2>/dev/null || true
  sudo rm -f "$SVC" "$TMR"; sudo systemctl daemon-reload
  echo "Auto-update DISABLED."
}

# A channel switch (2026-12-14): scripts/channel.sh checks the print, the local changes and fetches; this does the part
# that changes the clone, under the same lock as an update and with the same marker, so a daily update cannot run at
# the same time and a power cut in the middle is repaired at the next run. The order matters for that repair: the
# marker first, then the new branch's ref, then HEAD onto it, and only then the files (read-tree from the old state to
# the new one, which refuses before writing when an untracked file would be overwritten). Cut before HEAD moved, the
# repair puts the kit back where it was; cut after, it finishes the switch. `after` is not run here: channel.sh runs it.
# A kit on no branch (detached HEAD) is switched as well and so put back onto a branch, as `git checkout -B` did in
# channel.sh before (2026-12-14); the way back then puts HEAD back where it was, detached.
# read-tree can stop half-way (disk full, a write error): some files are the new ones already, new files lie untracked.
# Then, as for the fast-forward of an update (cr_ff_free / cr_ff_untouched / cr_ff_undo), the files are put back onto
# the state before, and only a clone that is exactly that state again counts as "nothing was changed".
switch_branch(){   # $1 = branch to switch to; origin/$1 must have been fetched
  local target="${1:-}" from="" old to had="" rec="" was
  case "$target" in ""|-*|*[!A-Za-z0-9._/-]*) echo "Not switched: no valid branch name given."; return 1;; esac
  old="$(git rev-parse -q --verify 'HEAD^{commit}' 2>/dev/null)" || { echo "Not switched: the kit's HEAD cannot be read; nothing was changed."; return 1; }
  from="$(git symbolic-ref --short -q HEAD 2>/dev/null)" || from=""
  [ -n "$from" ] && [ "$from" = "$target" ] && { echo "Already on $target."; return 0; }
  was="${from:-no branch (detached HEAD)}"
  to="$(git rev-parse -q --verify "refs/remotes/origin/$target^{commit}" 2>/dev/null)" \
    || { echo "Not switched: there is no fetched origin/$target; nothing was changed."; return 1; }
  # Checked again under the lock: an edit made since channel.sh looked would be lost by the switch.
  if [ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]; then
    echo "Not switched: the kit has local changes to tracked files (see git status); nothing was changed."
    return 1
  fi
  [ -z "$from" ] && echo "The kit is on no branch (detached HEAD at ${old:0:7}); the switch puts it onto $target."
  # The record of the paths the switch adds that are free now: what the way back may remove after a half-way stop.
  rec="$(mktemp 2>/dev/null)" || rec=""
  if [ -z "$rec" ]; then
    echo "Not switched: could not create a temporary file (is /tmp full?); nothing was changed."
    return 1
  fi
  had="$(git rev-parse -q --verify "refs/heads/$target" 2>/dev/null)" || had=""
  if ! cr_mark_write "$old" "$to" "$target" channel "$from"; then
    rm -f "$rec"
    echo "Not switched: could not write the update marker (disk full or read-only?); nothing was changed."
    return 1
  fi
  _sw_head_back(){   # HEAD and the new branch's ref back as they were
    if [ -n "$from" ]; then git symbolic-ref HEAD "refs/heads/$from" 2>/dev/null
    else git update-ref --no-deref HEAD "$old" 2>/dev/null; fi
    if [ -n "$had" ]; then git update-ref "refs/heads/$target" "$had" 2>/dev/null
    else git update-ref -d "refs/heads/$target" 2>/dev/null; fi
  }
  if ! git update-ref -m "channel switch: $was -> $target" "refs/heads/$target" "$to" \
     || ! git symbolic-ref -m "channel switch: $was -> $target" HEAD "refs/heads/$target"; then
    _sw_head_back
    cr_mark_clear
    rm -f "$rec"
    echo "Not switched: could not move the kit onto $target; nothing was changed."
    return 1
  fi
  sync
  cr_ff_free "$old" "$to" "$rec"
  if ! git read-tree -m -u "$old" "$to"; then
    _sw_head_back
    if cr_ff_untouched "$old" "$rec"; then
      cr_mark_clear
      rm -f "$rec"
      echo "Not switched: git refused to put the files of $target in place (an untracked file in the way? see above); nothing was changed."
      return 1
    fi
    echo "The switch to $target stopped half-way (is the disk full?): putting the kit back onto $was at ${old:0:7}."
    if cr_ff_undo "$old" "$rec"; then
      sync
      cr_mark_clear
      rm -f "$rec"
      echo "Not switched: the kit is back on $was at ${old:0:7}, as it was."
      return 1
    fi
    rm -f "$rec"
    if [ -z "$from" ] && git update-ref "refs/heads/$target" "$to" 2>/dev/null \
       && git symbolic-ref HEAD "refs/heads/$target" 2>/dev/null; then
      # From no branch there is no branch to go back to: the repair finishes the switch instead.
      echo "Not switched: the kit could not be put back by itself. The marker stays: free some space, then run the update"
      echo "or this channel switch again -- it finishes the switch to $target first."
    else
      echo "Not switched: the kit could not be put back by itself. The marker stays: free some space, then run the update"
      echo "or a channel switch again -- it puts the kit back onto $was at ${old:0:7} first."
    fi
    return 1
  fi
  rm -f "$rec"
  git update-index -q --refresh >/dev/null 2>&1
  if [ "$(git rev-parse -q --verify HEAD 2>/dev/null)" != "$to" ] \
     || [ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]; then
    echo "The switch to $target did not finish cleanly; the marker stays, and the next update or channel switch repairs it."
    return 1
  fi
  sync
  cr_mark_clear
  git branch -q --set-upstream-to="origin/$target" "$target" 2>/dev/null || true
  return 0
}

case "${1:-check}" in
  check)  check || true;;
  update) update;;
  adopt)  adopt;;
  console) update;;          # UNBOUND_UPDATE; adoption, if it was needed, already happened above
  after)  after_update;;
  switch) switch_branch "${2:-}";;   # scripts/channel.sh only
  auto)   case "${2:-}" in on) auto_on;; off) auto_off;; *) echo "Usage: selfupdate.sh auto on|off";; esac;;
  *) echo "Usage: bash selfupdate.sh check|update|after|auto on|off";;
esac
