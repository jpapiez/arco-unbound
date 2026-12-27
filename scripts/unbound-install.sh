#!/bin/bash
# unbound-install.sh — the host step of an Unbound update package from a USB stick, with no network.
#
#   bash unbound-install.sh <arco-unbound-X.Y.Z.bundle>
#
# The panel's update page runs it (arcoscreen/update.py -> updatepkg.install_unbound) from the package folder
# UNBOUND-UPDATE/ on the stick; the release tooling copies it there from the release it belongs to,
# so it is always the NEW kit's installer that runs. By hand it works the same way.
#
# The package carries the kit as a git bundle, not as a tarball, so the printer's kit stays what the image made
# it: a git clone on its channel's branch. Moonraker's update manager and scripts/selfupdate.sh keep working
# afterwards, and the next online update simply continues from here. (A flat copy without .git is the old
# tarball case: scripts/update-from-usb.sh.)
#
# What it refuses, without changing anything: a damaged bundle, a package for another channel, a package older
# than the installed kit (no downgrade), and a kit whose history went its own way. Only a fast-forward is ever
# done, with one narrowly checked exception: the history bridge further down, for a kit whose history was
# restarted. Local edits are stashed first, as selfupdate.sh does. Afterwards the new kit's own after-update runs
# (selfupdate.sh after: guards, AddOn.cfg features); the restart the panel then asks for puts it all to work.
# A clone that an earlier update left damaged (power loss half-way) is repaired first, onto the state that update
# came from or was heading for and nothing else (the clone-repair block below).
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0.
set -uo pipefail
BUNDLE="${1:-}"
KIT="${ARCO_KIT:-$HOME/arco-unbound}"
say(){ echo "[unbound-install] $*"; }
# Every refusal and failure names a keyword first (2026-11-27): the display maps it to a sentence in the owner's
# language that says what to do from there (arcoscreen/update.py HOST_WHY; tests/test_update_host_errors.py keeps the
# two in step); the English reason after it stays for the console and the log.
#   [damaged]    the package is unreadable or incomplete          -> copy the package again
#   [branch]     the package is for another channel               -> use the package that matches
#   [older]      the package is older than the kit (no downgrade) -> use a newer package
#   [busy]       another update or git process is at work         -> restart, try again
#   [retry]      it failed, and the kit is unchanged              -> restart, try again
#   [unrelated]  the kit's history went its own way               -> SSH only
#   [clone]      the kit's clone itself is not usable             -> SSH only
#   [half]       stopped half-way, the kit could not be put back  -> the next run repairs it, else SSH
#                (also: the kit's files are new, its after-update failed -> the same package again repeats it)
#   [space]      not enough free space on the printer (2026-12-14) -> delete old print files, try again
#   [printing]   a print is running or paused (2026-12-14)        -> wait until it has finished
die(){ local kw="$1"; shift; echo "[unbound-install] ERROR: $kw $*" >&2; exit 1; }
# The same line with a step's own exit code (2026-11-30): a failed after-update passes on what it returned.
die_rc(){ local rc="$1" kw="$2"; shift 2; echo "[unbound-install] ERROR: $kw $*" >&2; exit "$rc"; }
_cr_say(){ say "$*"; }   # for the clone-repair block below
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


[ -n "$BUNDLE" ] || die "[damaged]" "usage: unbound-install.sh <kit.bundle>"
[ -f "$BUNDLE" ] || die "[damaged]" "no such file: $BUNDLE"
BUNDLE="$(cd "$(dirname "$BUNDLE")" && pwd)/$(basename "$BUNDLE")"
command -v git >/dev/null 2>&1 || die "[clone]" "git is not installed"
[ -d "$KIT/.git" ] || die "[clone]" "$KIT is not a git clone -- an old flat copy updates with scripts/update-from-usb.sh"
cd "$KIT" || die "[clone]" "cannot enter $KIT"
# Not while a print is running or paused (2026-12-14), as selfupdate.sh and channel.sh refuse: printer.cfg includes
# the kit's macro file straight from this folder, and files switched under a running print can stop it at the next
# Klipper restart. The troubleshooting page names this script for a run over SSH, where nothing asked. The lines of
# scripts/_print-guard.sh are written out here: this runs from the stick and does not lean on the printer's copy.
# The display asks before it starts the installer and may say so with ARCO_PRINT_CHECKED=1. No answer from
# Moonraker while the klipper service runs: on a terminal the owner is asked, otherwise it goes on as before.
print_guard(){
  local out rc st a
  [ "${ARCO_PRINT_CHECKED:-0}" = 1 ] && return 0
  command -v curl >/dev/null 2>&1 || return 0
  out="$(curl -s --max-time 4 "${ARCO_MOONRAKER:-http://127.0.0.1:7125}/printer/objects/query?print_stats" 2>/dev/null)"
  rc=$?
  if [ "$rc" = 0 ]; then
    st="$(printf '%s\n' "$out" | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)"
    case "$st" in
      printing|paused)
        die "[printing]" "this printer is $st right now, and an update switches the kit's files under the running print; nothing changed -- run it again once the print has finished";;
    esac
    return 0
  fi
  [ -t 0 ] && [ -t 1 ] || return 0
  command -v systemctl >/dev/null 2>&1 && [ "$(systemctl is-active klipper 2>/dev/null)" = active ] || return 0
  say "Moonraker does not answer, but Klipper is running: whether a print is running cannot be told."
  printf "[unbound-install] Go on anyway? Only if you are sure no print is running. [y/N]: "
  read -r a || a=""
  case "$a" in y|Y) return 0;; esac
  die "[printing]" "not confirmed that no print is running; nothing changed"
}
print_guard
# Before anything else: one update at a time, and a clone that an earlier, interrupted update left damaged is put
# back onto a consistent state first (the clone-repair block above).
cr_lock || die "[busy]" "another update of the kit is running right now; nothing changed -- try again when it has finished"
# the repair's reasons come from the shared block above (byte for byte as in selfupdate.sh): sorted here
if ! cr_repair; then
  case "$CR_WHY" in
    "a git process is still at work"*) die "[busy]" "$CR_WHY" ;;
    *"no temporary folder"*)           die "[retry]" "$CR_WHY" ;;
    *)                                 die "[clone]" "$CR_WHY" ;;
  esac
fi

git bundle verify "$BUNDLE" >/dev/null 2>&1 || die "[damaged]" "the bundle is damaged or incomplete -- copy the package again"
BRANCH="$(git symbolic-ref --short -q HEAD)" || die "[clone]" "the kit is on no branch (detached HEAD); nothing changed"
HEADS="$(git bundle list-heads "$BUNDLE" | awk '$2 ~ /^refs\/heads\// { sub(/^refs\/heads\//, "", $2); print $2 }')"
printf '%s\n' "$HEADS" | grep -qxF "$BRANCH" \
  || die "[branch]" "the package is for '$(printf '%s ' $HEADS)', this printer follows '$BRANCH' -- switch the channel first (scripts/channel.sh)"

# Only into a temporary ref of our own, removed on every way out: until the checks below have passed, nothing the
# owner or Moonraker can see (branch, tags, files) has changed.
TMPREF="refs/arco-usb/$BRANCH"
MOVED=""      # NUL-separated list of the untracked files moved aside below (the bridge puts them back on failure)
# On every way out, done or refused, also the display's note of the kit's stashes still kept (2026-11-27).
FFNEW=""     # NUL-separated list of the paths the package adds that were free before the fast-forward (cr_ff_free)
cleanup(){ git update-ref -d "$TMPREF" 2>/dev/null || true; [ -n "$MOVED" ] && rm -f "$MOVED"; [ -n "$FFNEW" ] && rm -f "$FFNEW"; cr_stash_note; return 0; }
trap cleanup EXIT
# Room for the package first (2026-12-14). A fetch that ran out of space used to say "[damaged] ... copy the package
# again", and the display sent the owner back to the PC for a package that was fine. The fetch keeps the bundle's
# pack in the clone, and the switch writes the changed files: twice the bundle plus a margin, checked before anything.
free_kb(){ df -Pk . 2>/dev/null | awk 'NR == 2 && $4 ~ /^[0-9]+$/ { print $4 }'; }
free_mb(){ local f; f="$(free_kb)"; if [ -n "$f" ]; then echo "$(( f / 1024 ))"; else echo "?"; fi; }
NEED_KB=$(( 2 * ( ($(stat -c %s "$BUNDLE" 2>/dev/null || echo 0) + 1023) / 1024 ) + 32768 ))
FREE_KB="$(free_kb)"
if [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$NEED_KB" ]; then
  die "[space]" "not enough free space on the printer for the update ($(( FREE_KB / 1024 )) MB free, about $(( NEED_KB / 1024 )) MB needed) -- delete old print files or timelapses, then try again; nothing changed"
fi
git fetch --quiet --no-tags "$BUNDLE" "+refs/heads/$BRANCH:$TMPREF" || die "[damaged]" "could not read the kit from the bundle"
NEW="$(git rev-parse "$TMPREF")"
OLD="$(git rev-parse HEAD)"

# The remote-tracking ref (origin/<branch>) is what git status and Moonraker's update manager compare the
# kit against. A bundle install moves the branch without a network, so without this the kit reads as
# "ahead of origin" with the old version until the next online fetch. Only ever moved forward, and only
# when it exists: a newer state fetched online is left alone, and no remote ref is invented.
sync_remote_ref(){
  local rr="refs/remotes/origin/$BRANCH" cur
  cur="$(git rev-parse -q --verify "$rr" 2>/dev/null)" || return 0
  [ "$cur" = "$1" ] && return 0
  git merge-base --is-ancestor "$cur" "$1" 2>/dev/null && git update-ref "$rr" "$1" "$cur" 2>/dev/null
  return 0
}

# The new kit's after-update and its outcome (2026-11-30). It used to run through a pipe whose status nobody read,
# followed by `exit 0`: an after-update that stopped half-way (exit 73 in the audit's test) still made a done update,
# and the panel's check after it passed as well -- branch, HEAD and VERSION were already the package's. Now its exit
# code is the installer's, with a [half] line, and a marker beside the kit (.arco-unbound/, where the other kit state
# lives) records the commit whose after-update has not finished yet. It is written as soon as the kit's files are
# the package's, while the clone-repair marker still stands (a run cut off at any point stays on record), and removed
# only once an after-update returned 0. A refused package leaves it as it is: nothing changed. The same package run
# again takes the "already installed" way below, which repeats the after-update.
AFTER_PENDING="$(cd "$KIT/.." 2>/dev/null && pwd)/.arco-unbound/kit-after-update-pending"
after_pending_write(){   # $1 = the commit whose after-update is still to finish
  { mkdir -p "$(dirname "$AFTER_PENDING")" \
      && printf 'commit=%s\ntime=%s\n' "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$AFTER_PENDING.tmp" \
      && mv -f "$AFTER_PENDING.tmp" "$AFTER_PENDING"; } 2>/dev/null \
    || { rm -f "$AFTER_PENDING.tmp" 2>/dev/null; say "WARNING: could not note the pending after-update in $AFTER_PENDING"; }
  sync
}
run_after(){
  local rc
  bash "$KIT/scripts/selfupdate.sh" after 2>&1 | sed 's/^/  /'
  rc="${PIPESTATUS[0]}"
  sync
  if [ "$rc" != 0 ]; then
    die_rc "$rc" "[half]" "the kit's files are at ${NEW:0:7} (version $(cat VERSION 2>/dev/null || echo '?')), but its after-update failed (exit code $rc) -- run the same package again, it repeats the after-update (by hand:  bash $KIT/scripts/selfupdate.sh after)"
  fi
  rm -f "$AFTER_PENDING"
  sync
}

if [ "$NEW" = "$OLD" ]; then
  say "this kit is already installed ($(cat VERSION 2>/dev/null || echo "${OLD:0:7}")) -- the branch stays as it is"
  # Nothing to fast-forward, but what an earlier install of this same package may not have finished (cut off
  # by a power loss or a closed panel) is safe to repeat: the release tags, the remote-tracking ref and the
  # after-update, which only adds what is missing and arms the reconcile.
  git fetch --quiet --no-tags "$BUNDLE" "refs/tags/*:refs/tags/*" 2>/dev/null || true
  sync_remote_ref "$NEW"
  # What this cannot repair by itself, said out loud: a power loss during the earlier install can leave files
  # of the kit short or full of NUL bytes, and from here those look exactly like the owner's own edits -- so
  # they are named, not overwritten. A store with missing objects is named as well (the fetch above already
  # took everything the bundle holds).
  if ! git fsck --connectivity-only --no-dangling >/dev/null 2>&1; then
    say "WARNING: the kit's git store is incomplete (git fsck). Copy the package again and re-run it;"
    say "         if this stays, the kit has to be cloned anew."
  fi
  # core.fileMode=false: the chmod +x below is ours, not a change of content.
  CHANGED="$(git -c core.fileMode=false diff --name-only HEAD -- 2>/dev/null | head -20)"
  if [ -n "$CHANGED" ]; then
    say "these kit files differ from version $(cat VERSION 2>/dev/null || echo "${OLD:0:7}") -- your own edits, or damaged by a power loss:"
    printf '%s\n' "$CHANGED" | sed 's/^/    /'
    say "to put one back as released:  git -C $KIT checkout HEAD -- <file>"
  fi
  after_pending_write "$NEW"
  run_after
  exit 0
fi
if git merge-base --is-ancestor "$NEW" "$OLD"; then
  die "[older]" "the package (${NEW:0:7}) is older than the installed kit (${OLD:0:7}) -- no downgrade; nothing changed"
fi
# ── the history bridge ──────────────────────────────────────────────────────────────────────────────────────
# The one exception to "only forward". When the kit's history is restarted (one new root commit carrying the
# released content, normal commits after it), every clone made before shares no commit with any later package,
# and a fast-forward can never happen again. The new history names every commit it replaces in
# scripts/replaced-history.txt (one full 40-hex SHA per line; blank lines and # comments allowed). It is read
# from the package's commit only, never from the working tree, and the bridge is taken only when ALL hold:
#   (a) HEAD and the package have no common ancestor at all,
#   (b) the package's commit carries that list, and every line of it is well-formed,
#   (c) the full SHA of HEAD is on the list -- so HEAD is a released state, not a commit of the owner's,
#   (d) the checked-out branch is the one the package brings (checked above, as for every package).
# Anything else without an ancestry relation is refused as before, with nothing changed.
REPLACED_LIST="scripts/replaced-history.txt"
KEPT_REF="refs/arco/replaced-history"   # where the old tip is kept: nothing is lost, and a way back stays open

# The list's SHAs on stdout; fails when the file is missing, is not a plain file, holds no SHA, or has any line
# that is neither blank, a # comment nor exactly 40 lower-case hex digits (a shortened SHA is refused, not
# matched as a prefix). Here-strings instead of pipes: under pipefail an early-exiting grep -q would turn a
# found bad line into a pipeline failure, and a failure here must never read as "no bad line".
replaced_shas(){   # $1 = the commit whose list is read
  local body
  [ "$(git cat-file -t "$1:$REPLACED_LIST" 2>/dev/null)" = blob ] || return 1
  body="$(git cat-file blob "$1:$REPLACED_LIST" 2>/dev/null)" || return 1
  body="$(tr -d '\r' <<<"$body" | sed -e 's/[[:space:]]*$//' -e '/^$/d' -e '/^[[:space:]]*#/d')"
  [ -n "$body" ] || return 1
  grep -qvxE '[0-9a-f]{40}' <<<"$body" && return 1
  printf '%s\n' "$body"
}

# Why the bridge may NOT be taken, in WHY with its keyword in WHY_KW; WHY stays empty when it may.
bridge_refusal(){
  local rc
  WHY_KW="[unrelated]"; WHY=""
  git merge-base "$OLD" "$NEW" >/dev/null 2>&1; rc=$?
  if [ "$rc" != 1 ]; then   # 0: a common ancestor exists; anything but 1: git could not tell, so no bridge
    WHY="the installed kit has commits the package does not know (its history went its own way); nothing changed"
    return 0
  fi
  if [ "$(git cat-file -t "$NEW:$REPLACED_LIST" 2>/dev/null)" != blob ]; then
    WHY="the installed kit and the package share no history, and the package names none it replaces; nothing changed"
    return 0
  fi
  local shas
  if ! shas="$(replaced_shas "$NEW")"; then
    WHY_KW="[damaged]"
    WHY="the package's list of replaced history ($REPLACED_LIST) is malformed; nothing changed"
    return 0
  fi
  if ! grep -qxF "$OLD" <<<"$shas"; then
    WHY="the installed kit (${OLD:0:7}) is not a released state of the history the package replaces (own commits?); nothing changed"
    return 0
  fi
  return 0
}

BRIDGE=0
if ! git merge-base --is-ancestor "$OLD" "$NEW"; then
  bridge_refusal
  [ -z "$WHY" ] || die "$WHY_KW" "$WHY"
  SHAS="$(replaced_shas "$NEW")" || die "[damaged]" "the package's list of replaced history ($REPLACED_LIST) is malformed; nothing changed"
  BRIDGE=1
fi

STASHED=0
# The record of the untracked files moved aside below, before anything is touched: a failed bridge or
# fast-forward gives them their names back from it, so without one nothing is attempted.
MOVED="$(mktemp 2>/dev/null)" || MOVED=""
[ -n "$MOVED" ] || die "[retry]" "could not create a temporary file (is /tmp full?); nothing changed"
# The same for the record of the paths the fast-forward adds (cr_ff_free): its way back after a half-way failure.
FFNEW="$(mktemp 2>/dev/null)" || FFNEW=""
[ -n "$FFNEW" ] || die "[retry]" "could not create a temporary file (is /tmp full?); nothing changed"
# From here on the clone changes: the marker the next run repairs from, should this one be cut off. It is removed
# once the kit is updated, or put back cleanly; a way back that fails leaves it for the next run.
KIND=forward; [ "$BRIDGE" = 1 ] && KIND=bridge
cr_mark_write "$OLD" "$NEW" "$BRANCH" "$KIND" \
  || die "[retry]" "could not note the update in $KIT/.git (is the disk full?); nothing changed"
# Edits to the kit's own files go into the stash; files git does not track stay where they are (no -u: a
# stash nobody pops is where they used to disappear to). The stash is kept, and the message says how to get
# it back.
if ! git diff --quiet || ! git diff --cached --quiet; then
  STASH_MSG="usb-update-$(date +%s)"
  say "local changes present -> stashing them"
  git stash push -m "$STASH_MSG" >/dev/null || { cr_mark_clear; die "[retry]" "could not stash the local changes; nothing changed"; }
  STASHED=1
  say "your edits are kept in the stash '$STASH_MSG': see it with  git -C $KIT stash list"
  say "and get them back with  git -C $KIT stash pop  (after the update)"
fi
# The one case in which an untracked file matters: the package brings a file under the same name, and the
# fast-forward refuses to overwrite it. Only those are moved aside, under a name that says so.
TS="$(date +%Y%m%d-%H%M%S)"
git diff --name-only --no-renames -z --diff-filter=A HEAD "$TMPREF" 2>/dev/null | while IFS= read -r -d '' f; do
  { [ -e "$f" ] || [ -L "$f" ]; } || continue
  git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 && continue
  if mv -- "$f" "$f.local-$TS"; then
    say "moved aside (the package brings its own $f): $f.local-$TS"
    [ -n "$MOVED" ] && printf '%s\0' "$f" >> "$MOVED"
  fi
done

# A failed bridge puts back exactly what was there: branch and tracked files at the old commit (the owner's edits
# are in the stash at this point, so resetting the tracked files loses nothing of theirs), files the switch wrote
# removed only where they are byte for byte the package's own, moved-aside files back under their names, the
# stash popped. Untracked files are never touched otherwise. Exits non-zero in every case.
# The moved-aside files get their own names back only where that name is still free (bridge and fast-forward).
put_back_moved(){
  local f
  [ -n "$MOVED" ] && [ -s "$MOVED" ] || return 0
  while IFS= read -r -d '' f; do
    { [ -e "$f" ] || [ -L "$f" ]; } && continue
    mv -- "$f.local-$TS" "$f" 2>/dev/null && say "put back under its own name: $f"
  done < "$MOVED"
  return 0
}
bridge_back(){   # $1 = what failed
  echo "[unbound-install] $1 -- putting the kit back to ${OLD:0:7}" >&2
  if ! git reset -q --hard "$OLD" >/dev/null 2>&1 || [ "$(git rev-parse HEAD 2>/dev/null)" != "$OLD" ]; then
    # the marker stays: the next run of a package repairs from it
    die "[half]" "$1, and the kit could not be put back by itself. The old state is kept as $KEPT_REF; restore it with:  git -C $KIT reset --hard $OLD  (then  git -C $KIT stash pop  if your edits were stashed)"
  fi
  local f want
  git diff --name-only --no-renames -z --diff-filter=A "$OLD" "$NEW" 2>/dev/null | while IFS= read -r -d '' f; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 && continue
    want="$(git rev-parse -q --verify "$NEW:$f" 2>/dev/null)" || continue
    [ "$(git hash-object -- "$f" 2>/dev/null)" = "$want" ] && rm -f -- "$f"
  done
  put_back_moved
  [ "$KEPT_MADE" = 1 ] && git update-ref -d "$KEPT_REF" "$OLD" 2>/dev/null
  if [ "$STASHED" = 1 ] && ! git stash pop --quiet >/dev/null 2>&1; then
    echo "[unbound-install] your edits could not be put back by themselves; they stay in the stash: git -C $KIT stash list" >&2
  fi
  cr_mark_clear
  die "[retry]" "$1; the kit is unchanged at ${OLD:0:7}"
}

# Branch and working tree onto the package's commit: a two-tree read-tree is the same switch a fast-forward
# does (it refuses to overwrite an untracked file, and the tracked ones are clean after the stash), only
# without asking for a common ancestor. The branch moves after the files, compare-and-swap on the old tip.
bridge_switch(){
  KEPT_MADE=0
  if git rev-parse -q --verify "$KEPT_REF" >/dev/null 2>&1; then
    [ "$(git rev-parse "$KEPT_REF")" = "$OLD" ] || KEPT_REF="$KEPT_REF-$TS"   # an earlier bridge's ref stays
  fi
  if ! git rev-parse -q --verify "$KEPT_REF" >/dev/null 2>&1; then
    git update-ref -m "unbound-install: old history kept" "$KEPT_REF" "$OLD" "" >/dev/null 2>&1 \
      || bridge_back "could not keep the old state under $KEPT_REF"
    KEPT_MADE=1
  fi
  { git diff --quiet && git diff --cached --quiet; } || bridge_back "the kit's own files are not clean after the stash"
  git update-index -q --refresh >/dev/null 2>&1
  git read-tree -m -u "$OLD" "$NEW" >/dev/null || bridge_back "could not switch the kit's files over"
  git update-ref -m "unbound-install: history bridge ${OLD:0:7} -> ${NEW:0:7}" "refs/heads/$BRANCH" "$NEW" "$OLD" \
    >/dev/null 2>&1 || bridge_back "could not move the branch $BRANCH"
  { [ "$(git rev-parse HEAD 2>/dev/null)" = "$NEW" ] && git diff --quiet && git diff --cached --quiet; } \
    || bridge_back "the kit does not match the package after the switch"
}

# origin/<branch> after the bridge: a ref still on the replaced history follows onto the new one (forward makes
# no sense across a restart); a ref already on the new history keeps the forward-only rule.
sync_remote_ref_bridge(){
  local rr="refs/remotes/origin/$BRANCH" cur
  cur="$(git rev-parse -q --verify "$rr" 2>/dev/null)" || return 0
  if [ "$cur" = "$OLD" ] || grep -qxF "$cur" <<<"$SHAS"; then
    git update-ref "$rr" "$NEW" "$cur" 2>/dev/null
    return 0
  fi
  sync_remote_ref "$NEW"
}

# A tag of the same name on both histories would keep pointing into the old one (tags are never clobbered by a
# plain fetch), and git describe -- Moonraker's version -- would then not see the new release. On the bridge
# only, such a tag is kept under refs/arco/replaced-tags/ and then taken from the package.
bridge_tags(){
  local sha ref name cur
  while read -r sha ref; do
    case "$ref" in refs/tags/*) ;; *) continue;; esac
    case "$ref" in *'^{}') continue;; esac
    name="${ref#refs/tags/}"
    cur="$(git rev-parse -q --verify "refs/tags/$name" 2>/dev/null)" || continue
    [ "$cur" = "$sha" ] && continue
    git rev-parse -q --verify "refs/arco/replaced-tags/$name" >/dev/null 2>&1 \
      || git update-ref "refs/arco/replaced-tags/$name" "$cur" 2>/dev/null
  done < <(git bundle list-heads "$BUNDLE" 2>/dev/null)
  git fetch --quiet --no-tags "$BUNDLE" "+refs/tags/*:refs/tags/*" 2>/dev/null || true
}

if [ "$BRIDGE" = 1 ]; then
  bridge_switch
  bridge_tags
  sync_remote_ref_bridge
  say "the kit's history was restarted; this copy was moved onto the new one, the old state is kept as $KEPT_REF (${OLD:0:7})"
else
  cr_ff_free "$OLD" "$NEW" "$FFNEW"
  if ! MERGE_ERR="$(git merge --ff-only --quiet "$TMPREF" 2>&1)"; then
    [ -n "$MERGE_ERR" ] && printf '%s\n' "$MERGE_ERR" >&2
    # Refused before it wrote anything, or stopped half-way (disk full, a write error: some files are the package's
    # already). The second is put back onto the state before first (2026-12-14); one that cannot be put back keeps
    # the marker, and the next run repairs from it.
    HALFWAY=0
    if ! cr_ff_untouched "$OLD" "$FFNEW"; then
      HALFWAY=1
      echo "[unbound-install] the fast-forward stopped half-way -- putting the kit back to ${OLD:0:7}" >&2
      cr_ff_undo "$OLD" "$FFNEW" \
        || die "[half]" "the fast-forward stopped half-way (is the disk full? $(free_mb) MB free), and the kit could not be put back by itself; free some space, then run the package again: it repairs the kit first"
    fi
    put_back_moved                                                  # the owner's untracked files under their names
    [ "$STASHED" = 1 ] && git stash pop --quiet >/dev/null 2>&1   # the owner's edits back where they were
    cr_mark_clear
    if [ "$HALFWAY" = 1 ]; then
      FREE_KB="$(free_kb)"
      if grep -qi 'no space left' <<<"$MERGE_ERR" || { [ -n "$FREE_KB" ] && [ "$FREE_KB" -lt "$NEED_KB" ]; }; then
        die "[space]" "the fast-forward ran out of space ($(free_mb) MB free, about $(( NEED_KB / 1024 )) MB needed); the kit was put back unchanged at ${OLD:0:7} -- delete old print files or timelapses, then try again"
      fi
      die "[retry]" "the fast-forward stopped half-way (a write error?); the kit was put back unchanged at ${OLD:0:7}"
    fi
    die "[retry]" "fast-forward failed; the kit is unchanged at ${OLD:0:7}"
  fi
  [ -n "$MERGE_ERR" ] && printf '%s\n' "$MERGE_ERR"     # whatever git said (nothing, with --quiet), as before
  # The release tags only now (Moonraker shows the version from git describe): a refused package leaves none behind.
  git fetch --quiet --no-tags "$BUNDLE" "refs/tags/*:refs/tags/*" 2>/dev/null || true
  sync_remote_ref "$NEW"
fi
chmod +x scripts/*.sh scripts/wifi-portal/*.sh tools/*.sh selfflash/*.sh 2>/dev/null || true
# Onto the eMMC before the restart the panel asks for next (rootfs commit=120, see selfupdate.sh).
sync
after_pending_write "$NEW"     # before the clone-repair marker goes: the after-update is still to come
cr_mark_clear
say "kit updated: ${OLD:0:7} -> ${NEW:0:7} (version $(cat VERSION 2>/dev/null || echo '?'), branch $BRANCH)"

# The NEW kit's after-update: wires what the update needs, merges new AddOn.cfg features. It only reports and
# arms; nothing is restarted here. A failure of it is the installer's failure (run_after above).
run_after
exit 0
