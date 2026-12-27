#!/bin/bash
# arco-wifi-rearm.sh — put the Wi-Fi setup portal back within reach when a printer has lost its network.
#
# WHY THIS EXISTS. The captive portal lives inside arco-firstrun.sh and nowhere else, and
# arco-firstrun.service disables itself once it has run. Nothing ever enabled it again. The USB
# wifi-seed.txt recovery hangs off the same script. So a printer that lost its Wi-Fi configuration had
# no way back in from a phone or a stick: no portal, no seed file, no SSH. Found 2026-08-06 with an
# owner in exactly that position. (The display's own Wi-Fi page is a second way in now; this keeps the
# first one working for a printer whose display is not usable.)
#
# WHAT IT DELIBERATELY DOES NOT DO. It only fires when there is NO usable Wi-Fi configuration -- the
# config is missing, or holds no ssid. It does NOT fire merely because the printer failed to associate:
# a router that is slow or briefly down at boot would then raise a setup AP, take wlan0 away from the
# normal connection, and sit there until somebody walks over and submits the form. Being unreachable for
# two minutes is a nuisance; being unreachable until someone notices the AP is worse than the problem.
# A printer carried to a new house therefore needs the display's Wi-Fi page or a wifi-seed.txt, and that
# is a conscious trade, not an oversight.
#
# Runs once at boot from arco-wifi-rearm.service, as root. Idempotent, and silent on a healthy printer.
set -uo pipefail

WPA="${ARCO_WPA_CONF:-/etc/wpa_supplicant/wpa_supplicant-wlan0.conf}"

# A readable log beside Klipper's own, not only the journal. journald is volatile on this image (it
# lives under /run), so anything a first boot logs is gone at the next reboot -- and while it is there,
# only root can read it. This unit runs at exactly the moment that matters and for a printer whose
# owner may have no network at all, so its record has to outlive the boot and be fetchable without a
# shell. Same reasoning as arco-update-refresh.sh.
_KITDIR="$(cd "$(dirname "$0")/.." && pwd)"
_AHOME="$(dirname "$_KITDIR")"
LOGF="${ARCO_REARM_LOG:-$_AHOME/printer_data/logs/arco-wifi-rearm.log}"
# The log is written by the owner of the home it lies in, not by root (2026-12-14, audit 5 S5-5): root's ">>" and
# the "chown --reference" after it both followed a link put at that name, so the folder's owner could have had
# root append to, and then hand over, any file of the system. As the owner, a link leads only where the owner may
# write anyway. Not as root (the tests, a run by hand): as before.
_LOGU="$(stat -c %U "$_AHOME" 2>/dev/null || echo root)"
as_log_owner(){
  if [ "$(id -u)" = 0 ] && [ "$_LOGU" != root ] && command -v runuser >/dev/null 2>&1; then
    runuser -u "$_LOGU" -- "$@"
  else
    "$@"
  fi
}
as_log_owner mkdir -p "$(dirname "$LOGF")" 2>/dev/null || true
say(){
  echo "[wifi-rearm] $*"
  printf '%s  %s\n' "$(date -u +%H:%M:%SZ)" "$*" | as_log_owner tee -a "$LOGF" >/dev/null 2>&1 || true
}

# A resize of the root filesystem that failed at the first start is retried here, at every boot, until it worked
# (2026-11-30). This is the kit's one root oneshot at every boot; it has nothing to do with Wi-Fi, so it comes
# before every check below that may end this script. Without the "resize pending" marker it returns at once and
# says nothing.
bash "$(dirname "$0")/resize-emmc.sh" --if-pending 2>&1 | while IFS= read -r _l; do say "resize: $_l"; done

# While the display's privacy mode is on (scripts/arco-privacy.sh) no network comes up that the owner has not
# switched on, and the setup portal is one. Nothing is armed either: this runs at every boot, so the first
# boot after the privacy mode is switched off arms the portal if it is still needed. The privacy helper also
# holds this unit; this check covers a run by hand. ARCO_PRIVACY_STATE only exists for the tests.
PRIVACY_STATE="${ARCO_PRIVACY_STATE:-/var/lib/arco-unbound/privacy}"
if [ -e "$PRIVACY_STATE" ]; then
  say "privacy mode is on ($PRIVACY_STATE) — the setup portal is not armed; nothing changed"; exit 0
fi

# No wireless interface at all -> nothing this script can help with (and never on a wired-only box).
[ -d /sys/class/net/wlan0 ] || { say "no wlan0 — nothing to do"; exit 0; }

# NetworkManager, if it is the one in charge, keeps its own connections; leave it alone entirely.
if systemctl is-active --quiet NetworkManager 2>/dev/null; then
  say "NetworkManager is in charge — not our stack, nothing to do"; exit 0
fi

# 🔴 UNREADABLE IS NOT THE SAME AS EMPTY, and getting that wrong costs the printer its network.
# wpa_supplicant-wlan0.conf is 0600 root, so any run that is not root cannot read it -- and the old
# test could not tell "the file says there is no network" from "I was not allowed to look". It read the
# second as the first. Caught on hardware 2026-08-07 by running this as the printer user on a machine
# that was online at the time: it announced no network configured and went on to raise the setup AP,
# which would have taken wlan0 away from a perfectly good connection. Only the lack of root privileges
# stopped it. So: when in doubt, do nothing.
if [ ! -r "$WPA" ]; then
  say "cannot read $WPA (needs root) — refusing to guess; nothing changed"; exit 0
fi

# A configuration counts only if it names a network. An empty credential-less file is exactly what the
# image ships and what a reset leaves behind, and that is the case we are here for.
if grep -qE '^[[:space:]]*ssid=' "$WPA" 2>/dev/null; then
  # The USB rescue for a printer that already has a network stored (2026-11-30). Carried to a new place with a
  # display that does not work, its old network kept this script from ever looking at the stick, and the
  # wifi-seed.txt the documentation names was never read. An unused seed on the stick is taken over here
  # through the first start's own safe takeover (written, read back, renamed into place; a bad seed leaves the
  # stored network alone) and consumed, so it does not repeat at every boot. Only wifi-seed.txt: the installer's
  # markers on an old stick are not a request on a printer that is set up. Without a network stored, the first
  # start below reads the stick itself and still has its portal behind it.
  WPA="$WPA" bash "$(dirname "$0")/apply-selfflash-seed.sh" --wifi-seed-only 2>&1 | while IFS= read -r _l; do say "$_l"; done
  _src=${PIPESTATUS[0]}
  [ "$_src" -ne 0 ] && say "WARN: the stick's wifi-seed.txt could not be taken over (exit $_src) — the stored network stays"
  # A network is stored again: an earlier "offline on purpose" no longer holds, so losing this one later arms the
  # portal again (2026-12-14).
  rm -f "${ARCO_OFFLINE_STAMP:-/var/lib/arco-unbound/offline-by-choice}" 2>/dev/null || true
  say "a Wi-Fi network is configured — leaving the portal alone"; exit 0
fi

say "no Wi-Fi network configured in $WPA"

# Nothing to re-arm if the portal was never installed (a kit that predates it, or a partial install).
# ARCO_FIRSTRUN_UNITS only exists for the tests.
_fr_units="${ARCO_FIRSTRUN_UNITS:-/etc/systemd/system/arco-firstrun.service /lib/systemd/system/arco-firstrun.service}"
_fr_found=0
for _u in $_fr_units; do [ -f "$_u" ] && _fr_found=1; done
if [ "$_fr_found" = 0 ]; then
  say "arco-firstrun.service is not installed — cannot open the setup portal"; exit 0
fi

# Asked before anything below touches the stick: an armed first start (every fresh install) reads the stick itself.
if systemctl is-enabled --quiet arco-firstrun.service 2>/dev/null; then
  say "arco-firstrun is already armed — it will open the portal itself"; exit 0
fi

# 2026-12-14 (audit 5 W5-6): "no Wi-Fi stored" alone re-armed the first start at EVERY boot -- on a printer that is
# online by cable, and on one whose owner tapped "Done" on the display without a network on purpose. Each boot then
# ran the whole first start again: optimize-boot, the full stick (an old .arco-display-reflash flashed the display
# again, old installer markers were taken over), three minutes of waiting for the display -- and a slow panel opened
# the open setup access point on a printer meant to stay offline. Now the first start is armed only for a printer
# with no network at all and no such decision on record; the stick's wifi-seed.txt still works in every case.
#   * OFFLINE_STAMP: written by arco-firstrun.sh when the owner ends the open first-run setup on the display without
#     a network in that boot (not when no setup was open, as in a first start armed by this script); removed by
#     the factory reset (arco-privacy.sh wifi-reset) and below, as soon as a Wi-Fi network is stored again.
#   * online: any global IPv4 address -- onboard Ethernet, a USB adapter (eth*, en*, usb*), Wi-Fi alike. Nothing is
#     brought up for this check; a cable with a link gets REARM_NET_WAIT seconds for its address, since this runs
#     early in the boot.
#   * REARM_MARK: tells the first start that it runs because of this script, so it reads only wifi-seed.txt from the
#     stick (apply-selfflash-seed.sh --wifi-seed-only), never the installer's markers (removed when it is done).
# ARCO_* paths only exist for the tests.
OFFLINE_STAMP="${ARCO_OFFLINE_STAMP:-/var/lib/arco-unbound/offline-by-choice}"
REARM_MARK="${ARCO_REARM_MARK:-/var/lib/arco-unbound/firstrun-rearmed}"
SYS_NET="${ARCO_SYS_NET:-/sys/class/net}"
REARM_NET_WAIT="${ARCO_REARM_NET_WAIT:-30}"
seed_only(){
  WPA="$WPA" bash "$(dirname "$0")/apply-selfflash-seed.sh" --wifi-seed-only 2>&1 | while IFS= read -r _l; do say "$_l"; done
  return "${PIPESTATUS[0]}"
}
online(){ ip -4 -o addr show scope global 2>/dev/null | grep -q ' inet '; }
# A wired link with carrier: Ethernet type (1), not a Wi-Fi interface (those have a wireless/ folder).
wired_link(){
  local d
  for d in "$SYS_NET"/*; do
    [ -e "$d" ] || continue
    [ "$(cat "$d/type" 2>/dev/null)" = 1 ] || continue
    [ -e "$d/wireless" ] && continue
    [ "$(cat "$d/carrier" 2>/dev/null)" = 1 ] && return 0
  done
  return 1
}

if [ -e "$OFFLINE_STAMP" ]; then
  say "the setup ended without a network on purpose ($OFFLINE_STAMP) — not arming the first start; only a wifi-seed.txt on the stick is read"
  seed_only || say "WARN: the stick's wifi-seed.txt could not be taken over"
  exit 0
fi
_w=0
while ! online && wired_link && [ "$_w" -lt "$REARM_NET_WAIT" ]; do sleep 1; _w=$((_w+1)); done
if online; then
  say "online without Wi-Fi (cable or adapter) — not arming the first start; only a wifi-seed.txt on the stick is read"
  seed_only || say "WARN: the stick's wifi-seed.txt could not be taken over"
  exit 0
fi

say "re-arming arco-firstrun so the setup portal comes up (the stick: wifi-seed.txt only)"
mkdir -p "$(dirname "$REARM_MARK")" 2>/dev/null || true
printf 'armed by arco-wifi-rearm.sh at %s: the first start reads only wifi-seed.txt from the stick\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$REARM_MARK" 2>/dev/null \
  || say "WARN: could not write $REARM_MARK — the first start reads the whole stick"
systemctl enable arco-firstrun.service 2>/dev/null || true
# start, not restart: a restart would kill a first start that is already running (and with it an open
# portal). arco-firstrun.service is Type=exec, so this returns as soon as the script runs, not when it ends:
# nothing here waits for it, and nothing has to -- the first start runs on in its own unit (and reboots on a
# successful portal submit), this oneshot only arms it. Failing to start must not fail this unit -- a
# printer that cannot open its portal should still finish booting.
systemctl start arco-firstrun.service 2>/dev/null || say "WARN: could not start arco-firstrun.service"
exit 0
