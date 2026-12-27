#!/bin/sh
# root-hook.sh — the one self-heal guard that runs as ROOT (klipper drop-in 19, ExecStartPre with '+').
#
# A kit update can bring something that needs root to install -- a new self-heal guard, a system setting
# like the hostname or mDNS, a unit file. UNBOUND_UPDATE and Moonraker's update manager run as the printer
# user and cannot do it, and asking the owner to SSH in and run optimize-boot.sh is the step that gets
# skipped. So the update leaves a marker (printer_data/.arco-reconcile-pending) and asks for a
# power-cycle, and this hook picks it up before the next klipper start.
#
# It does three things and nothing else:
#   1. run apply-reconcile-check.sh, which arms the marker when the kit is not the one root last saw --
#      the path for an update that arrived as a plain `git pull` from Mainsail or Fluidd;
#   2. when the marker is set, start optimize-boot.sh detached (systemd-run) and consume the marker;
#   3. put /etc/timezone in step with the zone the display's setup chose (sync-timezone.sh).
#
# systemd-run, not a direct call: this guard is wrapped in `timeout 30`, and optimize-boot.sh may take
# longer than that. A transient unit is detached from the timeout and from the ExecStartPre cleanup,
# runs as root, and does not hold up the klipper start behind it.
#
# Usage: installed by optimize-boot.sh; by hand:  sudo sh scripts/root-hook.sh
_kit="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"
_mark="$(cd "$_kit/.." 2>/dev/null && pwd)/printer_data/.arco-reconcile-pending"

# 1. ARM IT FROM HERE TOO. Drop-in 25 runs the same check as the printer user, but the root hook is the
# guard that must reach every printer: if drop-in 25 is missing (an older install, a truncated file),
# a web update would otherwise never get its root-side work done. Calling the check here, then acting on
# it in the same pass, costs one string compare on the steady path.
#
# The owner can switch this check off (guards-toggle.sh: reconcile_check, drop-in 25). Calling it by
# path here is deliberate, but a path call that ignores the switch makes the switch a lie. So: honour
# the .disabled the owner left behind.
_rc_off="${ARCO_SYSTEMD_DIR:-/etc/systemd/system}/klipper.service.d/25-arco-reconcile-check.conf.disabled"
if [ -n "$_kit" ] && [ ! -f "$_mark" ] && [ -f "$_kit/scripts/apply-reconcile-check.sh" ] && [ ! -e "$_rc_off" ]; then
  # bash, not sh: it declares bash and is not dash-clean -- the same trap as optimize-boot.sh below.
  # Its output is dropped on purpose. It ends by asking for a power-cycle, which is untrue here: the
  # block below does the work in this very pass.
  /bin/bash "$_kit/scripts/apply-reconcile-check.sh" >/dev/null 2>&1 || true
  # Armed as root here, but as the owner from selfupdate.sh. A root-owned marker the owner cannot
  # rewrite would break that other path silently, so hand ownership straight back.
  if [ -f "$_mark" ]; then
    chown --reference="$_kit" "$_mark" 2>/dev/null || true
  fi
fi

# 2. Act on an armed marker.
if [ -n "$_kit" ] && [ -f "$_mark" ] && [ -f "$_kit/scripts/optimize-boot.sh" ]; then
  # Consumed FIRST. If optimize-boot.sh fails or the power goes out mid-run it must not re-arm itself
  # into a loop that runs on every single boot -- the next update will notice and ask again.
  rm -f "$_mark" 2>/dev/null
  if command -v systemd-run >/dev/null 2>&1; then
    # /bin/bash, not /bin/sh. optimize-boot.sh declares bash and is not dash-clean; started with sh it
    # died on a syntax error with exit 2, and the marker had already been consumed -- so the repair
    # silently did not happen and nothing said so. Found on the first real reboot test.
    #
    # Its output goes to a file the OWNER can read, not only to the journal: journald here is volatile
    # and root-only, so a failed run would otherwise be invisible to the one person who needs to know.
    # It is the same place klipper keeps its logs, so it travels with every log bundle.
    _log="$(cd "$_kit/.." 2>/dev/null && pwd)/printer_data/logs/arco-reconcile.log"
    # --nice=19 and idle I/O: this is a long run with many daemon-reloads, on the same two cores the
    # boot path shares (Moonraker, nginx, the display host). At default priority it stretched a
    # Moonraker cold start noticeably (measured 2026-09-05). Nothing waits on this run -- it takes
    # effect on the next boot -- so it can yield to everything that does.
    systemd-run --unit=arco-reconcile --description="Arco Unbound: apply what the last kit update needs" \
                --nice=19 -p IOSchedulingClass=idle \
                -p "StandardOutput=append:$_log" -p "StandardError=append:$_log" \
                /bin/bash "$_kit/scripts/optimize-boot.sh" >/dev/null 2>&1 \
      && echo "root-hook: kit update needed setup — running optimize-boot.sh (log: $_log)" \
      || echo "root-hook: could not start the post-update setup (systemd-run refused)"
  else
    echo "root-hook: post-update setup pending, but systemd-run is missing — run: sudo bash $_kit/scripts/optimize-boot.sh"
  fi
fi

# 3. /etc/timezone. The setup changes the zone as the printer user (only /etc/localtime moves); the old
# file needs root, and this is the root pass that comes next. One readlink and one compare on the steady path.
if [ -n "$_kit" ] && [ -f "$_kit/scripts/sync-timezone.sh" ]; then
  /bin/sh "$_kit/scripts/sync-timezone.sh" 2>/dev/null || true
fi

# The ExecStartPre that runs this is prefixed '+' but NOT '-', so a non-zero exit here does not
# merely get logged -- it stops klipper from starting at all. Every job in this file is a
# best-effort self-heal, and none of them is worth trading a printer that boots for one that does
# not. The block above deliberately ends in commands that are allowed to fail.
exit 0
