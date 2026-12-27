#!/bin/bash
# check-guards.sh — are the self-heal guards actually wired into the services that run them?
#
# What this kit maintains heals itself, but only because a service carries an ExecStartPre for each
# guard — klipper.service for nearly all of them, moonraker.service for the update-manager entry.
# Those drop-ins are written by optimize-boot.sh when the image is built or the kit is set up, and
# again by the root hook after a kit update. A printer whose root-side setup has not run since the kit
# gained a guard can be missing it, and nothing says so: the printer looks fine until the exact failure
# that guard exists to catch.
#
# That is not hypothetical. On the test printer a guard was absent for weeks after the kit gained it,
# and the damage it exists to repair still had to be repaired by hand.
#
# This compares what each service actually runs against what the kit's own optimize-boot.sh installs —
# so the expected list has one source of truth and cannot drift from it.
#
# Usage:  bash check-guards.sh [--fix]
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
AHOME="$(dirname "$(cd "$DIR/.." && pwd)")"
FIX=0
[ "${1:-}" = "--fix" ] && FIX=1

OB="$DIR/optimize-boot.sh"
[ -f "$OB" ] || { echo "ERROR: optimize-boot.sh not found next to this script."; exit 1; }

# The guard scripts: apply-*.sh, plus the root hook. One pattern, used for the kit's text below.
GUARD_RE='(apply-[a-z-]+|root-hook)[.]sh'

# The kit's own installer is the reference, and it is read PER SERVICE. Most guards live on
# klipper.service, the update-manager entry on moonraker.service, and checking that one against klipper
# would report it missing on every printer, forever -- the precise kind of false alarm that teaches
# people to ignore this output. In optimize-boot.sh the drop-in path names the service and always
# precedes the ExecStartPre lines belonging to it, so one pass yields "<service> <script>" pairs.
expected=$(awk -v re="$GUARD_RE" '
  /service\.d\// { s = $0; sub(/.*\$SD\//, "", s); sub(/\.service\.d\/.*/, "", s); svc = s }
  /ExecStartPre=/ && svc != "" {
      if (match($0, re)) print svc " " substr($0, RSTART, RLENGTH)
  }' "$OB" | sort -u)
[ -n "$expected" ] || { echo "ERROR: could not read the expected guards from optimize-boot.sh."; exit 1; }

# What a unit actually runs: every script named on an ExecStartPre line that lives in a scripts/
# directory -- the kit's own shape. Read from the live units, so a guard left behind by an older
# install (one this kit no longer ships) shows up as STALE below instead of passing unseen.
pre_scripts(){ grep -E '^ExecStartPre=' | grep -oE '/scripts/[A-Za-z0-9_-]+\.sh' | sed 's#^/scripts/##' | sort -u; }

# A guard the owner switched off with guards-toggle.sh is NOT missing, and must not be reinstalled by
# --fix: that would silently undo a deliberate decision, which is the exact behaviour guards-toggle
# exists to make controllable. Those drop-ins are kept as *.conf.disabled, so they are still on disk
# and distinguishable from one that was never installed at all.
turned_off=$(cat /etc/systemd/system/*.service.d/*.conf.disabled 2>/dev/null | pre_scripts)

missing=""
for svc in $(printf '%s\n' "$expected" | awk '{print $1}' | sort -u); do
  hdr="Self-heal guards on $svc.service"
  echo "$hdr"
  printf '%*s\n' "${#hdr}" '' | tr ' ' '-'
  installed=$(systemctl cat "$svc" 2>/dev/null | pre_scripts)
  want=$(printf '%s\n' "$expected" | awk -v s="$svc" '$1 == s { print $2 }')

  while read -r g; do
    [ -n "$g" ] || continue
    if printf '%s\n' "$installed" | grep -qx "$g"; then
      printf "  ok       %s\n" "$g"
    elif printf '%s\n' "$turned_off" | grep -qx "$g"; then
      printf "  off      %s  (switched off on purpose — setup menu > guards)\n" "$g"
    else
      printf "  MISSING  %s\n" "$g"
      missing="$missing $g"
    fi
  done <<EOF
$want
EOF

  # Anything wired that the kit no longer ships is stale — it points at a script that may be gone.
  # optimize-boot.sh removes the known leftovers of older installs, so --fix clears these too.
  while read -r g; do
    [ -n "$g" ] || continue
    printf '%s\n' "$want" | grep -qx "$g" && continue
    printf "  STALE    %s  (wired, but this kit no longer installs it)\n" "$g"
    [ -f "$DIR/$g" ] || printf "           and the script is not in the kit either — that guard fails on every start\n"
  done <<EOF
$installed
EOF
  echo
done

# ------------------------------------------------- one-time system state that optimize-boot.sh sets
# Everything above compares ExecStartPre drop-ins. But optimize-boot.sh does more than wire guards: it
# renames the host, turns on mDNS, gives systemd-resolved a fallback nameserver, puts the wpa control
# interface in the netdev group, and enables the display host. None of those is a drop-in, so none of
# them would be visible here -- and on 2026-08-09 an owner updated a printer, was told "Self-heal
# guards: all present", and then found the printer's .local name did not resolve. It was not present
# at all; the check simply could not see that far.
#
# 🔴 THESE DO NOT DERIVE THEMSELVES. The drop-in list above is read out of optimize-boot.sh, so it cannot
# drift. These cannot be, and must be kept in step with optimize-boot.sh by hand. If you add a one-time
# system change there, add a line here, or the next person gets "all present" while it is not.
state_missing=""
sm(){ printf "  MISSING  %s\n" "$1"; state_missing="$state_missing $2"; }
echo "One-time system settings"
echo "------------------------"
_hn="$(cat /etc/hostname 2>/dev/null)"
case "$_hn" in
  mkspi|unleashed) sm "hostname is still '$_hn' — unbound.local cannot resolve" hostname ;;
  *)               printf "  ok       hostname: %s\n" "$_hn" ;;
esac
# PER-LINK, not global. systemd-resolved takes MulticastDNS from networkd's setting for the interface,
# so this lives in a .network drop-in and NOT in resolved.conf -- which is where the first version of
# this check looked. It then reported mDNS missing on a printer that answered to its .local name
# perfectly well, which is the worst kind of check: one that is wrong in the direction of alarm.
# avahi, when installed (tools/arco-mdns.sh), answers instead of resolved -- that counts as on.
if systemctl is-active --quiet avahi-daemon 2>/dev/null; then
  printf "  ok       mDNS is answered by avahi (that is what answers <name>.local)\n"
elif grep -rqs '^[[:space:]]*MulticastDNS=[Yy]' /etc/systemd/network/ 2>/dev/null; then
  printf "  ok       mDNS is on for the network link (that is what answers <name>.local)\n"
else
  sm "mDNS is off — nothing answers unbound.local" mdns
fi
if grep -rqs '^[[:space:]]*FallbackDNS=' /etc/systemd/resolved.conf /etc/systemd/resolved.conf.d/ 2>/dev/null; then
  printf "  ok       FallbackDNS is set\n"
else
  sm "no FallbackDNS — DHCP without a nameserver takes the network down" dns
fi
if [ -f /etc/systemd/system/wpa_supplicant@wlan0.service.d/10-arco-netdev.conf ]; then
  printf "  ok       wpa control interface is group netdev (display can list networks)\n"
else
  sm "wpa control interface not in netdev — the display's network list stays empty" netdev
fi
# The display host: a user service of the printer user, enabled by symlink, started at boot by linger.
_auser="$(stat -c%U "$AHOME" 2>/dev/null || echo mks)"
if [ -L "$AHOME/.config/systemd/user/default.target.wants/arcoscreen.service" ] \
   && [ -f "$AHOME/.config/systemd/user/arcoscreen.service" ]; then
  if [ -e "/var/lib/systemd/linger/$_auser" ]; then
    printf "  ok       display host (arcoscreen user service) enabled, starts at boot\n"
  else
    sm "linger is off for $_auser — the display only starts after somebody logs in" linger
  fi
else
  sm "display host (arcoscreen user service) is not installed/enabled — the panel stays dark" arcoscreen
fi
echo

# --------------------------------------------------------- single-axis home guard (printer.cfg)
# Reported from a printer on 2026-08-08: toolhead at the back, firmware restart, `G28 X`, crash.
# A [homing_override] that carries `axes: z` never sees a single-axis home, and a restart does not
# leave the machine unhomed when the config marks every axis homed at an invented position.
#
# Arco Unbound brings its own homing (unbound-homing.cfg): axis-aware, Y clear before X, and honest --
# no axis counts as homed after a restart, so Klipper itself refuses moves until G28. printer.cfg is
# never regenerated on an existing printer, and this is the one piece whose absence ends in a
# mechanical crash rather than an error message, so it is worth checking.
PCFG_H="$AHOME/printer_data/config/printer.cfg"
home_trouble=""
if [ -f "$PCFG_H" ]; then
  echo "Single-axis home guard (G28 X / G28 Y)"
  echo "--------------------------------------"
  if grep -qE '^[[:space:]]*\[include [^]]*unbound-homing\.cfg\]' "$PCFG_H"; then
    echo "  ok       Arco Unbound homing (unbound-homing.cfg) — axis-aware, nothing counts as homed"
    echo "           after a restart, so Klipper itself refuses moves until G28"
  else
    echo "  MISSING  printer.cfg does not include unbound-homing.cfg — G28 X may home X wherever"
    echo "           Y happens to be: crash risk with the toolhead at the back after a restart"
    echo "           repair:  add  [include $(cd "$DIR/.." && pwd)/config/unbound-homing.cfg]"
    echo "                    to printer.cfg (above the SAVE_CONFIG block), then restart klipper"
    home_trouble=1
  fi
  echo
fi

echo
# The one-time settings count as "missing" for the caller, because the fix is the same script and the
# consequence is just as real -- a printer nobody can reach by name is not a working printer.
# The home guard above is reported, not counted: its repair is an edit to the owner's printer.cfg,
# which neither this script nor optimize-boot.sh makes.
if [ -z "$missing" ] && [ -z "$state_missing" ]; then
  if [ -n "$home_trouble" ]; then
    echo "All guards this kit expects are in place (but see the single-axis home guard above)."
  else
    echo "All guards this kit expects are in place."
  fi
  exit 0
fi

[ -n "$state_missing" ] && echo "Missing system settings:$state_missing"
[ -n "$missing" ] && echo "Missing:$missing"
echo "These are installed by optimize-boot.sh, which is idempotent and safe to re-run."
if [ "$FIX" = 0 ]; then
  echo "Re-run this with --fix, or run it yourself:  sudo bash $OB"
  exit 1
fi

echo
echo ">> running optimize-boot.sh to install them"
if sudo -n bash "$OB" 2>/dev/null || sudo bash "$OB"; then
  echo
  echo ">> re-checking"
  # Across every service the installer writes to, not just klipper — a moonraker guard reinstalled
  # here would otherwise still be reported as missing.
  installed=$(for s in $(printf '%s\n' "$expected" | awk '{print $1}' | sort -u); do
                systemctl cat "$s" 2>/dev/null
              done | pre_scripts)
  still=""
  for g in $missing; do
    printf '%s\n' "$installed" | grep -qx "$g" || still="$still $g"
  done
  if [ -z "$still" ]; then
    echo "  all guards present now."
  else
    echo "  STILL MISSING:$still — check the output above."
    exit 1
  fi
else
  echo "  could not run optimize-boot.sh (needs root). Run:  sudo bash $OB"
  exit 1
fi
