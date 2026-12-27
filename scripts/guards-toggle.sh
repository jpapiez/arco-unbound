#!/bin/bash
# guards-toggle.sh — switch individual self-heal guards on and off.
#
#   bash guards-toggle.sh status     # what is wired, and what each one does
#   bash guards-toggle.sh detail     # the long version, including what breaks without it
#   bash guards-toggle.sh checkbox   # whiptail checklist (this is what the menu calls)
#   bash guards-toggle.sh list       # machine-readable: id <TAB> ON|OFF <TAB> short
#   bash guards-toggle.sh apply "id1 id2 ..."   # exactly these on, every other one off
#
# WHY THIS EXISTS. check-guards.sh answers "are they all wired?" and installs missing ones. That is
# the right default and most owners never need more. But the guards are not only repair -- they are
# ENFORCEMENT: each one puts a file back the way this project wants it, before every single klippy
# start. For anyone modifying the printer themselves that is not protection, it is their edit being
# reverted on every boot with no message. apply-arco-extras.sh writes the kit's copies of the Klipper
# extras over whatever is installed; apply-theme-variants.sh refreshes the Mainsail theme. Someone
# maintaining their own versions of those needs to be able to say so.
#
# HOW A GUARD IS DISABLED. Each guard is one drop-in file in its unit's .service.d directory --
# klipper.service.d for all but one; the update-manager entry rides on moonraker. systemd only reads
# files ending in `.conf`, so renaming to `.conf.disabled` removes the guard and keeps the file --
# nothing is edited, nothing is deleted, and turning it back on is a rename. The same reversible
# philosophy as the sentinel comments in the config files.
#
# THE DROP-IN DIRECTORY IS NOT ALL GUARDS. It also holds CPU affinity, BLAS thread limits and the
# nice level -- performance tuning, not self-heal. Those are deliberately invisible here: offering
# "CPU affinity" in a list of guards invites someone to switch it off looking for a guard they can
# live without, and get a printer with timing problems instead. Only drop-ins carrying an
# ExecStartPre are guards, and that is the test used below.
#
# THE TABLE IS HAND-WRITTEN AND THAT IS WHY IT CAN DRIFT. check-guards.sh READS optimize-boot.sh to
# learn which guards to expect, so it cannot fall behind. The table below cannot be derived the same
# way, because the two things that make it worth showing -- what breaks without a guard, and why
# someone would legitimately want it off -- exist nowhere but in a person's head. It once fell four
# guards behind, each of them installed on every printer with no way to switch it off, in a file
# whose own argument is that such a guard is "a decision made for the owner". 🔴 Every drop-in
# optimize-boot.sh installs with an ExecStartPre must have a row here: 16, 19, 22, 24, 25, 26, plus
# the guard_repair unit.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
# Guards stopped being klipper-only when the Moonraker update-manager entry arrived, so the drop-in
# directory is derived per guard instead of fixed. A guard on a unit this screen does not know about
# would have no off switch at all -- and one that cannot be switched off is not a guard, it is a
# decision made for the owner.
# Overridable for the same reason optimize-boot.sh makes its own drop-in directory overridable, and
# with the same variable: this function renames files under /etc, and "it looked right when I read it"
# is not how this project has been finding its bugs. It found this one -- cmd_apply referenced a
# variable it never set, so no guard could actually be switched -- only once the rename path could be
# exercised against a throwaway tree. Nothing but a test ever sets it.
DD_ROOT="${ARCO_SYSTEMD_DIR:-/etc/systemd/system}"
dd_of(){ printf '%s/%s.service.d' "$DD_ROOT" "${1:-klipper}"; }

# id | drop-in prefix | short (fits a whiptail row) | risk | service
GUARDS=(
  "extras|16-arco-extras|Installs this project's own Klipper modules (arco_ams ...)|HIGH|klipper"
  "root_hook|19-arco-root-hook|Applies root-side setup a kit update needs (runs as root)|MED|klipper"
  "update_manager|22-arco-update-manager|Lists the kit in Mainsail/Fluidd's update manager|LOW|moonraker"
  "addon_merge|24-arco-addon-merge|Delivers new AddOn.cfg features after any update|MED|klipper"
  "reconcile_check|25-arco-reconcile-check|Arms root-side setup a kit update still needs|MED|klipper"
  "theme|26-arco-theme|Refreshes the Mainsail theme from the kit|LOW|klipper"
  "guard_repair|arco-guard-repair|Puts the guards back if a power-cycle emptied their files|MED|unit"
)

# The long form. Every entry answers the two questions a checkbox cannot: what goes wrong without it,
# and why someone would legitimately want it off. The second question is the whole point of this
# screen -- a guard nobody has a reason to disable does not need a checkbox.
detail_of(){
  case "$1" in
    extras) cat <<'T'
  Installs this project's own Klipper modules (the arco_ams AMS driver,
  arco_mcu_timing, arco_virtual_pins, arco_presence_sensor, unbound_soak, unbound_zsave,
  unbound_filecheck, unbound_switches, unbound_filament_temp, gcode_shell_command) into klippy/extras, and keeps them in step with the kit after an update.
  WITHOUT IT: after a Klipper re-clone or Moonraker's "hard recover", printer.cfg
    declares sections whose modules are gone and klippy refuses the config --
    no AMS, no printing. A kit update also stops reaching the AMS driver.
  TURN IT OFF IF: you maintain those modules yourself and do not want the kit's
    versions written over yours.
T
;;
    root_hook) cat <<'T'
  The one guard that runs as root. When a kit update needs something only root
  can install -- a systemd unit, a drop-in, a setting under /etc -- the update
  leaves a marker and asks for a power-cycle; this picks the marker up before
  the next Klipper start and runs the root-side setup in the background.
  WITHOUT IT: updates from the web interface or UNBOUND_UPDATE arrive on disk but
    their root-side part never gets applied, until somebody runs
    `sudo bash scripts/optimize-boot.sh` by hand.
  TURN IT OFF IF: you do not want anything running as root at Klipper start
    and will run optimize-boot.sh yourself after every update.
T
;;
    update_manager) cat <<'T'
  Lists Arco Unbound in Mainsail's and Fluidd's update manager, next to
  Klipper and Moonraker, so the kit updates with a button instead of a command.
  It adds that entry ONLY once the kit is a real git clone -- the copy in the
    image is not one, and the entry stays away until UNBOUND_UPDATE adopts it.
  WITHOUT IT: nothing breaks. The kit still updates with UNBOUND_UPDATE in the
    console, or from a USB tarball with update-from-usb.sh.
  TURN IT OFF IF: you do not want the kit offering itself for update in the
    web interface, or you keep your own entry for it and want yours left alone.
    This is the only guard on moonraker.service rather than klipper.
T
;;
    addon_merge) cat <<'T'
  Merges new feature blocks from the kit into your AddOn.cfg after an
  update, whichever way that update arrived. During the beta it also
  brings the update console and the support_bundle block back to the
  kit's version at every start, edits inside them included.
  WITHOUT IT: an update from the web interface delivers the scripts and
    silently skips the config, because that route is a plain git pull and
    never runs the setup menu. The update reports success and the new
    feature is simply not there -- which is how an owner lost a night's
    work with no startup banner and nothing to indicate why.
  TURN IT OFF IF: you maintain AddOn.cfg by hand and want ours kept out of
    it. Either way the merge only ever touches the blocks it marks as its
    own; anything you wrote yourself outside them is left alone.
T
;;
    reconcile_check) cat <<'T'
  Notices that the kit has moved since the last root-side setup, arms that
  setup for the next start, and asks you to power-cycle once.
  WITHOUT IT: an update that needs root -- a systemd unit, a drop-in, a
    line in /etc -- never gets installed when you update from the web
    interface, because nothing on that path has root. The printer comes
    back looking updated and is not, with nothing on screen to say so.
  TURN IT OFF IF: you run `sudo bash scripts/optimize-boot.sh` yourself
    after every update and would rather not be asked for a power-cycle.
T
;;
    theme) cat <<'T'
  Carries theme changes from the kit into the installed Mainsail theme in
  printer_data/config/.theme/.
  WITHOUT IT: the theme is copied once at install and never refreshed, so
    an update changes it in the clone while the printer goes on serving
    its old copy -- and the update still reports success.
  TURN IT OFF IF: you have customised .theme/ yourself and want your
    version left exactly as it is.
T
;;
    guard_repair) cat <<'T'
    Checks at boot whether any guard file this kit installs came back empty,
    and reinstalls them if so.
    WITHOUT IT: a power-cycle can truncate a drop-in that was written seconds
      earlier -- the name survives, the contents do not -- and every guard in
      it stops running silently. One of them is the only root-privileged step,
      so the printer then asks for a power-cycle for ever and applies nothing.
      Only an SSH session gets it back.
    TURN IT OFF IF: you maintain the drop-ins in /etc yourself and do not want
      a script rewriting them, or you are debugging something that depends on
      one of them being absent. Note this leaves you with no automatic way out
      of the state above.
T
      ;;
  esac
}

field(){ printf '%s' "$1" | cut -d'|' -f"$2"; }

# A guard is present-and-on if its .conf exists; present-but-off if only .conf.disabled does.
# The guard_repair entry is not a drop-in: it is a standalone unit plus a marker, because a drop-in
# cannot survive the very failure it exists to repair. Its ON/OFF therefore reads that marker rather
# than a filename. Every screen that renders a state goes through state_of, so one branch covers them
# all -- adding a second kind of guard to five call sites is how the switching logic broke last time.
OFFMARK="${ARCO_GUARD_REPAIR_OFF:-/etc/arco-guard-repair.disabled}"
state_of(){
  local pre="$1" dd
  if [ "${2:-}" = unit ]; then
    # ABSENT, not ON, when the image does not carry it. Reading only the marker asserted this guard was
    # armed on a printer that has neither the script nor the unit -- measured on the test printer, which
    # follows stable while the guard lives on alpha. That is the same "present is not working" claim the
    # 🔴 note further down is about, and cmd_list's ABSENT rule exists precisely so a screen cannot offer
    # a guard the image does not have. The script, not the unit, is the test: the unit only decides
    # WHETHER the repair lands in this boot or the next, while apply-web-seeds.sh (arco-web-seeds.service)
    # runs the script either way -- so a printer with the script and no unit is still guarded, just a
    # boot later.
    if [ ! -f "$DIR/repair-guards.sh" ]; then echo ABSENT
    elif [ -e "$OFFMARK" ];             then echo OFF
    else                                     echo ON
    fi
    return
  fi
  dd="$(dd_of "${2:-klipper}")"
  if [ -f "$dd/$pre.conf" ];          then echo ON
  elif [ -f "$dd/$pre.conf.disabled" ]; then echo OFF
  else                                     echo ABSENT
  fi
}
# 🔴 PRESENT IS NOT THE SAME AS WORKING. A drop-in whose file exists but carries no ExecStartPre is
# worse than a missing one: every check that asks the DIRECTORY calls it installed, and it does
# nothing. Not hypothetical -- on 02.09.2026 the test printer came back from a power-cycle with six
# guard drop-ins present and 0 bytes long (commit=120 had not flushed them yet), and this very
# command reported all twelve as [x] while check-guards.sh, which asks systemd instead of the
# directory, correctly listed six as MISSING. Two tools, one machine, opposite answers.
broken_of(){
  local pre="$1" dd; dd="$(dd_of "${2:-klipper}")"
  [ -f "$dd/$pre.conf" ] || return 1
  grep -q "ExecStartPre" "$dd/$pre.conf" 2>/dev/null && return 1
  return 0
}

cmd_list(){
  for g in "${GUARDS[@]}"; do
    local id pre svc; id=$(field "$g" 1); pre=$(field "$g" 2); svc=$(field "$g" 5)
    local st; st=$(state_of "$pre" "$svc")
    [ "$st" = ABSENT ] && continue          # never offer a guard this image does not carry
    printf '%s\t%s\t%s\n' "$id" "$st" "$(field "$g" 3)"
  done
}

cmd_status(){
  echo "Self-heal guards — individually switchable"
  echo "------------------------------------------"
  local any=0 broke=0
  for g in "${GUARDS[@]}"; do
    local id pre st risk svc; id=$(field "$g" 1); pre=$(field "$g" 2); risk=$(field "$g" 4); svc=$(field "$g" 5)
    st=$(state_of "$pre" "$svc")
    case "$st" in
      ON)
        if broken_of "$pre" "$svc"; then
          printf "  [!] %-16s %s  (FILE IS EMPTY — this guard is NOT running)\n" "$id" "$(field "$g" 3)"
          broke=1
        else
          printf "  [x] %-16s %s\n" "$id" "$(field "$g" 3)"
        fi;;
      OFF)     printf "  [ ] %-16s %s  (OFF)\n" "$id" "$(field "$g" 3)"; any=1;;
      ABSENT)  continue;;
    esac
    [ "$risk" = HIGH ] && [ "$st" = OFF ] && \
      printf "      ^ this one is load-bearing — see 'detail'\n"
  done
  [ "$any" = 1 ] && echo && echo "  Something is switched off. That is allowed, but it is not the"
  [ "$any" = 1 ] && echo "  shipped state — 'detail' explains what each one covers."
  if [ "$any" = 1 ]; then
    echo
    echo "  A switched-off guard is kept as a .conf.disabled file next to the others."
    echo "  That file IS the off switch -- it is what keeps an update from turning the"
    echo "  guard back on. Do not delete it; switch the guard on again here instead."
  fi
  if [ "$broke" = 1 ]; then
    echo
    echo "  One or more guard files are EMPTY. They look installed and do nothing."
    echo "  A power-cycle can truncate a file written seconds earlier. Repair with:"
    echo "    sudo bash $DIR/optimize-boot.sh && sync"
    echo "  and reboot. check-guards.sh reports the same set as MISSING."
  fi
  return 0
}

cmd_detail(){
  for g in "${GUARDS[@]}"; do
    local id pre svc dd st
    id=$(field "$g" 1); pre=$(field "$g" 2); svc=$(field "$g" 5)
    dd="$(dd_of "$svc")"; st=$(state_of "$pre" "$svc")
    [ "$st" = ABSENT ] && continue
    printf "\n%s  [%s]  risk if off: %s\n" "$id" "$st" "$(field "$g" 4)"
    detail_of "$id"
  done
  echo
}

# Enable exactly the ids given, disable every other KNOWN guard. Unknown drop-ins are never touched.
cmd_apply(){
  local want=" ${1:-} "
  local changed=0 failed=0
  # Every rename is reported as done OR as failed. Renaming under /etc needs root, and if sudo is
  # refused the plain `cmd && report` form leaves the counter at zero and prints "(no change)" --
  # which reads as "nothing needed doing" when it actually means "nothing could be done". A guard
  # the owner believes they switched off, and which is still running, is worse than either state.
  for g in "${GUARDS[@]}"; do
    # svc and dd BOTH matter here, and both were missing. $dd was never assigned in this function --
    # it is a `local` belonging to state_of, which does not survive that function returning, so under
    # `set -u` the first rename died with "dd: unbound variable" before sudo was ever reached. Every
    # guard was therefore switchable in the display and none of them in fact. And state_of was called
    # without the service, so the one guard on moonraker was measured against klipper.service.d, came
    # back ABSENT, and was skipped in silence.
    local id pre svc dd st
    id=$(field "$g" 1); pre=$(field "$g" 2); svc=$(field "$g" 5)
    dd="$(dd_of "$svc")"; st=$(state_of "$pre" "$svc")
    [ "$st" = ABSENT ] && continue
    # The unit-type guard is switched by a marker, not by renaming a drop-in. Same reporting shape as
    # the branch below, deliberately: an owner who is told "OFF" and is still being repaired every
    # boot is worse off than one who is told the switch failed.
    if [ "$svc" = unit ]; then
      if printf '%s' "$want" | grep -q " $id "; then
        [ "$st" = OFF ] || continue
        if sudo rm -f "$OFFMARK" 2>/dev/null; then echo "  $id: OFF -> ON"; changed=1
        else echo "  $id: FAILED to switch ON — still OFF"; failed=1; fi
      else
        [ "$st" = ON ] || continue
        if sudo touch "$OFFMARK" 2>/dev/null; then echo "  $id: ON -> OFF"; changed=1
        else echo "  $id: FAILED to switch OFF — STILL ACTIVE"; failed=1; fi
      fi
      continue
    fi
    if printf '%s' "$want" | grep -q " $id "; then
      [ "$st" = OFF ] || continue
      if sudo mv -f "$dd/$pre.conf.disabled" "$dd/$pre.conf" 2>/dev/null; then
        echo "  $id: OFF -> ON"; changed=1
      else
        echo "  $id: FAILED to switch ON — still OFF"; failed=1
      fi
    else
      [ "$st" = ON ] || continue
      if sudo mv -f "$dd/$pre.conf" "$dd/$pre.conf.disabled" 2>/dev/null; then
        echo "  $id: ON -> OFF"; changed=1
      else
        echo "  $id: FAILED to switch OFF — STILL ACTIVE"; failed=1
      fi
    fi
  done
  if [ "$failed" = 1 ]; then
    echo
    echo "  Some guards could not be changed. Editing $DD_ROOT"
    echo "  needs root, and sudo was refused. Run this from the setup menu, where it"
    echo "  can ask for your password. Nothing was left half-applied — every guard is"
    echo "  either in its old state or its new one, and the lines above say which."
  fi
  if [ "$changed" = 0 ]; then
    [ "$failed" = 0 ] && echo "  (no change)"
    return 0
  fi
  # 🔴 SYNC. This is the decision the owner just made, and / is mounted commit=120: a rename or a new
  # marker can sit unflushed for two minutes. The power cut that erases it is the very event the
  # guard_repair entry above exists to survive, and it would take the owner's choice with it -- worse,
  # it would come back looking switched ON, because both readers test .conf before .conf.disabled.
  # Every other writer in this kit already syncs here (optimize-boot.sh, repair-guards.sh,
  # apply-reconcile-check.sh, channel.sh); this one did not.
  sync 2>/dev/null || true
  sudo systemctl daemon-reload
  echo "  systemd reloaded. Each guard runs just before its own service starts, so this"
  echo "  takes effect on the next restart of that service (klipper for all but the"
  echo "  update-manager entry, which follows moonraker)."
  return 0
}

cmd_checkbox(){
  command -v whiptail >/dev/null 2>&1 || { echo "whiptail missing"; exit 1; }
  mapfile -t ROWS < <(cmd_list)
  [ "${#ROWS[@]}" -gt 0 ] || { echo "No guards found under $DD_ROOT."; exit 1; }

  # The long descriptions go to the TERMINAL before the dialog, because a whiptail row is one short
  # line and the request was for more detail, not less. The reader sees the full picture, then ticks.
  cmd_detail
  echo "Press ENTER for the checklist..."; read -r _

  local args=() maxs=0
  for r in "${ROWS[@]}"; do
    local id st short; id="${r%%$'\t'*}"; local rest="${r#*$'\t'}"
    st="${rest%%$'\t'*}"; short="${rest#*$'\t'}"
    args+=( "$id" "$short" "$( [ "$st" = ON ] && echo ON || echo OFF )" )
    [ "${#short}" -gt "$maxs" ] && maxs=${#short}
  done
  local cols rows width listh height
  cols=$(tput cols 2>/dev/null || echo 80); rows=$(tput lines 2>/dev/null || echo 24)
  width=$(( maxs + 26 )); [ "$width" -gt $(( cols - 2 )) ] && width=$(( cols - 2 ))
  [ "$width" -lt 60 ] && width=60
  listh=${#ROWS[@]}; height=$(( listh + 8 ))
  if [ "$height" -gt $(( rows - 2 )) ]; then
    height=$(( rows - 2 )); listh=$(( height - 8 )); [ "$listh" -lt 3 ] && listh=3
  fi

  local SEL
  SEL=$(whiptail --title "Arco Unbound - Self-heal guards" \
    --checklist "Space = toggle, Tab -> <Ok>. Ticked = guard active:" \
    "$height" "$width" "$listh" "${args[@]}" 3>&1 1>&2 2>&3) \
    || { echo "(cancelled - nothing changed)"; exit 0; }
  SEL=$(echo "$SEL" | tr -d '"')

  # Confirm the load-bearing ones separately. Not a veto -- the owner asked for individual control --
  # but "your printer will not start after the next Klipper hard recover" is worth one deliberate
  # keypress.
  for g in "${GUARDS[@]}"; do
    local id risk pre svc; id=$(field "$g" 1); risk=$(field "$g" 4); pre=$(field "$g" 2); svc=$(field "$g" 5)
    [ "$risk" = HIGH ] || continue
    [ "$(state_of "$pre" "$svc")" = ABSENT ] && continue
    if ! printf ' %s ' $SEL | grep -q " $id "; then
      if ! whiptail --title "Turning off: $id" --yesno \
        "$(detail_of "$id")\n\nThis one is load-bearing. Really switch it off?" 18 76; then
        SEL="$SEL $id"
      fi
    fi
  done
  cmd_apply "$SEL"
}

case "${1:-status}" in
  status)   cmd_status;;
  detail)   cmd_detail;;
  list)     cmd_list;;
  checkbox) cmd_checkbox;;
  apply)    cmd_apply "${2:-}";;
  *) echo "Usage: bash guards-toggle.sh status|detail|list|checkbox|apply \"<ids>\"";;
esac
