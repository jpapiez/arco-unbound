#!/bin/bash
# arco-firstrun.sh — first-boot orchestrator of the Arco Unbound image. Runs as root (installed as
# arco-firstrun.service) and disables itself once the printer is set up. Order:
#
#   0a SSH host keys          0b grow the rootfs to the eMMC     0c USB automount
#   0d optimize-boot.sh (guards + system settings match the kit in this image)
#   1  the stick: Wi-Fi taken over by the installer or a wifi-seed.txt, and the installer's display choice
#   2  Wi-Fi FIRST when there is one: bring it up and wait until the printer is online, so SSH and Mainsail
#      work while the display is flashed
#   3  release the display (remove display-flash.hold, shipped in the image): arcoscreen flashes the panel now
#      (230400 baud ~10 min, falling back to 115200 ~15 min) when it reports no, another or -- asked in the installer -- the same version;
#      wait for that to finish
#   4  online (asked again after the display step) -> done. Not online -> the first-run setup is on the display
#      (arcoscreen opens it on every fresh install, Wi-Fi page included): wait for the network or for "Done"
#      there. The phone portal
#      when there is no display to set it up on: no proof that the panel answered in this boot (no panel, a
#      flash that failed or never ended, an arcoscreen that says nothing) -- a running service is no such proof
#   5  disable this service
# (2026-11-13: Wi-Fi first when there is one, otherwise flash at once and set up on the display.)
#
# Nothing is downloaded, nothing has to be on the stick, nothing is asked. This script never writes to the
# panel: arcoscreen is its only writer (and the portal never paints on it).
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
AUSER=mks
AHOME=/home/$AUSER
WPA=/etc/wpa_supplicant/wpa_supplicant-wlan0.conf
# Written by arcoscreen: "<state> <attempts>", state = running | done | failed (arcoscreen/ownpanel.py).
FLASH_STATE="$AHOME/.arco-unbound/display-flash.state"
FLASH_WAIT_MAX="${ARCO_FLASH_WAIT_MAX:-1800}"     # 30 min while the flash reports `running`
FLASH_WAIT_START="${ARCO_FLASH_WAIT_START:-180}"  # how long arcoscreen gets to start and decide at all
DISPLAY_SETUP_WINDOW="${ARCO_DISPLAY_SETUP_WINDOW:-3600}"  # waiting for the setup on the display (then: next boot)
# shipped in the image, read by arcoscreen (arcoscreen/ownfirmware.py): the first start says when to flash, and a
# fresh install shows its first-run setup on the display until "Done" there removes first-setup
FLASH_HOLD="$AHOME/.arco-unbound/display-flash.hold"
FIRST_SETUP="$AHOME/.arco-unbound/first-setup"
# Written by arcoscreen (FW_MARKER in arcoscreen/ownfirmware.py) each time the panel reports the kit's display version,
# and after a flash of it: written in this boot, it is the proof that the panel talks.
FW_MARKER="$AHOME/.config/arcoscreen/display.version"
DISPLAY_PROOF_WAIT="${ARCO_DISPLAY_PROOF_WAIT:-60}"  # after the flash wait: how long that proof may still take
# Written by arcoscreen (setup_shown_stamp in arcoscreen/ownpanel.py) each time the setup page shows (2026-12-14).
# An answering panel does not prove that the owner can reach the setup: a loading screen that never ended (Klipper
# never started) kept the panel answering and the setup away, and this script waited an hour and opened no portal.
SETUP_SHOWN="$AHOME/.arco-unbound/first-setup.shown"
SETUP_SHOWN_WAIT="${ARCO_SETUP_SHOWN_WAIT:-600}"     # after the panel answered: how long the setup may take to show
# This boot's start in epoch seconds (a few seconds early, for the rounding): files older than that prove nothing.
BOOT_T=$(( $(date +%s) - $(cut -d. -f1 /proc/uptime 2>/dev/null || echo 0) - 5 ))

# While the display's privacy mode is on (scripts/arco-privacy.sh) no network comes up that the owner has not
# switched on -- and this script brings Wi-Fi up, waits for it and opens the phone portal. So it does not run
# at all: it stays enabled and runs at the first boot after the privacy mode is switched off. The privacy
# helper also holds this unit; this check covers a run by hand. ARCO_PRIVACY_STATE only exists for the tests.
PRIVACY_STATE="${ARCO_PRIVACY_STATE:-/var/lib/arco-unbound/privacy}"
if [ -e "$PRIVACY_STATE" ]; then
  echo "[firstrun] privacy mode is on ($PRIVACY_STATE) -- the first start waits until it is switched off; nothing changed"
  exit 0
fi

# A network is configured when there is an ssid= line in either form: quoted (ssid="name") or the unquoted
# hex the setup portal, the stick seed and wpa_supplicant itself (for names outside plain ASCII) write.
has_wifi_config(){ grep -qE '^[[:space:]]*ssid=("|[0-9A-Fa-f]{2})' "$WPA" 2>/dev/null; }
# The configured SSID the way `wpa_cli scan_results` prints it: bytes outside printable ASCII as \xNN,
# a backslash and a quote with a backslash in front -- so it can be compared with the scan line by line.
wanted_ssid(){
  local v hex
  v=$(sed -n 's/^[[:space:]]*ssid=//p' "$WPA" 2>/dev/null | head -1 | sed 's/[[:space:]]*$//')
  case "$v" in
    \"*\") hex=$(printf '%s' "${v:1:${#v}-2}" | od -An -v -tx1 | tr -d ' \n') ;;
    *) case "$v" in ""|*[!0-9A-Fa-f]*) return 0 ;; esac; hex=$(printf '%s' "$v" | tr 'A-F' 'a-f') ;;
  esac
  printf '%s\n' "$hex" | awk '{
    for (i = 1; i < length($0); i += 2) {
      b = substr($0, i, 2)
      n = index("0123456789abcdef", substr(b, 1, 1)) * 16 + index("0123456789abcdef", substr(b, 2, 1)) - 17
      if (n == 34)      printf "\\\""
      else if (n == 92) printf "\\\\"
      else if (n >= 32 && n < 127) printf "%c", n
      else printf "\\x%s", b
    }
  }'
}
# Does the configured network -- the block wanted_ssid reads, the first one -- carry scan_ssid=1, i.e. may it be
# a network that does not broadcast its name? Every writer of a typed name puts it there (2026-12-14).
wanted_hidden(){
  awk '/^[[:space:]]*network[[:space:]]*=[[:space:]]*\{/ { n++ }
       n == 1 && /^[[:space:]]*scan_ssid[[:space:]]*=[[:space:]]*1[[:space:]]*$/ { f = 1 }
       n == 1 && /^[[:space:]]*\}/ { exit }
       END { exit !f }' "$WPA" 2>/dev/null
}
# wait up to $1 seconds for wlan0 to actually be ONLINE (associated + an IPv4 lease). Returns as soon as
# it is (usually a second or two), so a correctly-configured Wi-Fi costs no real delay.
# A flat timeout was wrong, and hardware showed exactly how. On the first boot after a network is entered
# in the portal, this BCM43430 needs well over 100 s to complete its first association — the kernel logs
# cfg80211 connect/roam warnings the whole way through. With a flat 90 s we gave up at 90 and the radio
# finished at 102.5: the portal came up on a printer that WAS connecting. The user then re-entered the
# same credentials, which is really just a reboot — and it worked, because by then the network was in the
# scan cache. Hence "the portal always needs two attempts with the same data".
#
# So: wait for a lease, but only give up while nothing is happening. Any sign of progress from
# wpa_supplicant (associating, handshaking, associated) pushes the deadline out, up to a hard cap. A
# genuinely wrong network never gets past scanning and still falls through to the portal on the base
# window, which is what keeps a typo'd password from costing minutes.
wait_online(){
  # The cap was 300 s, on the strength of "the first association takes this radio over 100 s". That
  # evidence does not survive: every boot it came from had the seed's WRONG password in the config,
  # because the seed was being re-applied over what the portal had written. Those cfg80211 warnings on a
  # 30 s cycle were associations FAILING, not associations taking their time. With that fixed there is no
  # measurement showing a correct join is slow — and a 300 s cap has a real cost, because the case that
  # reaches it is a wrong PASSWORD (SSID on the air, never joins). Five minutes before the portal appears
  # is worse than what this gate replaced. 150 s leaves generous room for a genuinely slow join without
  # making a typo expensive.
  local base="${1:-45}" cap="${2:-150}" i=0 deadline="${1:-45}" st="" prev="" trail="" nudged=0 want="" seen="" scan=""
  want=$(wanted_ssid)
  while [ "$i" -lt "$deadline" ] && [ "$i" -lt "$cap" ]; do
    ip -4 addr show wlan0 2>/dev/null | grep -q 'inet ' && {
      [ "$i" -gt "$base" ] && echo "[firstrun] online after ${i}s — the flat ${base}s window would have missed this"
      return 0
    }
    st=$(wpa_cli -i wlan0 status 2>/dev/null | sed -n 's/^wpa_state=//p')
    # Record every state CHANGE, not just the last one. "last state = ASSOCIATING" says nothing about
    # whether the radio was cycling through the handshake for three minutes or sat idle and then woke
    # up — and those two need opposite fixes. The trail is what tells them apart.
    [ -n "$st" ] && [ "$st" != "$prev" ] && { trail="$trail ${i}s:$st"; prev="$st"; }
    case "$st" in
      AUTHENTICATING|ASSOCIATING|ASSOCIATED|4WAY_HANDSHAKE|GROUP_HANDSHAKE|COMPLETED)
        # the credentials are being accepted; only the lease is outstanding
        deadline=$((i + 45)); [ "$deadline" -gt "$cap" ] && deadline="$cap" ;;
    esac
    # When the base window is up with no address, decide on EVIDENCE instead of on the clock: is the
    # configured network actually on the air? If the SSID is in a fresh scan, the network exists and we
    # are merely slow — keep waiting to the cap. If it is not, no amount of waiting will help and the
    # portal is the right answer immediately, which is what protects a typo'd SSID from costing minutes.
    # Fires on the LAST iteration of the base window, not one past it: with no progress the deadline is
    # still the base window, so the loop would have ended before an "i == base" check could ever run —
    # and the scan verdict, the whole point, would never happen. (Caught by the offline suite.)
    if [ "$i" = "$((base - 1))" ] && [ "$nudged" = 0 ]; then
      nudged=1
      # nothing configured to look for -> there is no question to answer, go to the portal
      [ -n "$want" ] || break
      wpa_cli -i wlan0 reconfigure >/dev/null 2>&1
      wpa_cli -i wlan0 scan        >/dev/null 2>&1
      sleep 5
      scan=$(wpa_cli -i wlan0 scan_results 2>/dev/null)
      seen=$(printf '%s\n' "$scan" | awk -F'\t' 'NR>1 && $5 != "" {print $5}')
      if printf '%s\n' "$seen" | grep -Fxq "$want"; then
        trail="$trail ${i}s:SSID-ON-AIR"
        echo "[firstrun] \"$want\" is on the air but not joined yet — waiting up to ${cap}s"
        deadline="$cap"
        wpa_cli -i wlan0 reassociate >/dev/null 2>&1
      elif [ -z "$seen" ]; then
        # No results AT ALL is not evidence that the network is gone — it is evidence that we could not
        # look: wpa_supplicant may not be up yet, or its control socket is not there. Concluding
        # "out of range" from a scan that never ran would send a perfectly good printer to the portal.
        trail="$trail ${i}s:SCAN-EMPTY"
        echo "[firstrun] could not scan after ${i}s (no results at all — supplicant not ready?) — waiting up to ${cap}s"
        deadline="$cap"
      elif wanted_hidden && printf '%s\n' "$scan" | awk -F'\t' 'NR>1 && NF>=4 && ($5 == "" || $5 ~ /^(\\x00)+$/) { f = 1 } END { exit !f }'; then
        # A network that does not broadcast its name is not in the scan list by name, so "not in the scan"
        # proves nothing for a block with scan_ssid=1 (2026-12-14): it went to the portal at once, the owner
        # entered the same hidden network again, and the portal came back after every restart. Waited for
        # like an empty scan, up to the cap; a name that is really wrong still ends in the portal after it.
        # But every typed name carries scan_ssid=1 now, so that alone made every typo wait the full cap. Only
        # a hidden network actually in range is waited for: it shows in scan_results as an entry without a
        # name -- an empty ssid field, or (drivers that report the length of the hidden name) zero bytes,
        # which wpa_supplicant prints as \x00\x00... (2026-12-14). No such entry: the portal at once, as before.
        trail="$trail ${i}s:SSID-NOT-SEEN-HIDDEN"
        echo "[firstrun] \"$want\" is not in the scan, but it may be a hidden network (scan_ssid=1) — waiting up to ${cap}s"
        deadline="$cap"
      else
        trail="$trail ${i}s:SSID-NOT-FOUND"
        echo "[firstrun] \"$want\" is not among the $(printf '%s\n' "$seen" | grep -c .) networks in range (scanned after ${i}s) — going to the portal"
        break
      fi
    fi
    i=$((i+1)); sleep 1
  done
  echo "[firstrun] no address after ${i}s (last wpa_state=${st:-unknown}) trail:${trail:- none}"
  return 1
}

# arcoscreen is a systemd USER service of mks (linger on), so root asks mks's user manager about it.
display_active(){
  local uid; uid=$(id -u "$AUSER" 2>/dev/null) || return 1
  runuser -u "$AUSER" -- env XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user is-active --quiet arcoscreen 2>/dev/null
}
flash_state(){ local s; s=$(cat "$FLASH_STATE" 2>/dev/null) || s=""; echo "${s%% *}"; }
written_this_boot(){ local t; t=$(stat -c %Y "$1" 2>/dev/null) || return 1; [ "$t" -ge "$BOOT_T" ]; }
# Did the panel answer arcoscreen in this boot? The marker is rewritten on every start the panel reports the kit's
# version (also when the state already said `done` and is left as it is); `done` written in this boot covers an
# upload or an answer whose marker could not be written. A file from an earlier boot proves nothing: a first start
# that runs again after a power cut, or a panel unplugged since. (2026-11-30)
panel_answered(){
  written_this_boot "$FW_MARKER" && return 0
  [ "$(flash_state)" = done ] && written_this_boot "$FLASH_STATE"
}

# --- Stage 0a: ensure sshd can start even if the host keys were stripped during imaging ---
# The image ships without /etc/ssh/ssh_host_* on purpose (one identity per printer, not one per release).
# arco-ssh-hostkeys.service generates them BEFORE sshd's first start; this stays as the fallback, and it has
# to clean up after sshd's own failed start: with no keys sshd's ExecStartPre (sshd -t) fails,
# Restart=on-failure burns systemd's start limit in under a second, and every later "systemctl restart ssh"
# is then REFUSED ("start request repeated too quickly") until the unit is reset -- which is why this used
# to leave SSH silently dead for the whole first boot. So: reset-failed first, and report what happened
# instead of swallowing it. SSH is the recipient's only way in.
if ! ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1; then
  echo "[firstrun] no SSH host keys present -> regenerating"
  ssh-keygen -A || echo "[firstrun] WARN: ssh-keygen -A failed — SSH will be unreachable!"
  systemctl reset-failed ssh.service sshd.service 2>/dev/null || true
  if systemctl restart ssh 2>/dev/null || systemctl restart sshd 2>/dev/null; then
    echo "[firstrun] sshd (re)started with fresh host keys"
  else
    echo "[firstrun] WARN: sshd would not start — SSH unreachable until the next boot!"
    systemctl status ssh --no-pager -l 2>&1 | head -20 || true
  fi
fi

# --- Stage 0b: grow the rootfs to the full eMMC (idempotent; no-op once at full size) ---
# Logged, not thrown away (2026-11-30): a resize that failed read as done, and the printer ran on the image's small
# partition for good. resize-emmc.sh now measures its result; a failure leaves its "resize pending" marker and
# arco-wifi-rearm.sh retries it at every boot. The first start goes on either way and is not kept enabled for it.
bash "$DIR/resize-emmc.sh" 2>&1 | sed 's/^/  resize: /'
_rs_rc=${PIPESTATUS[0]}
[ "$_rs_rc" -ne 0 ] && echo "[firstrun] WARN: growing the root filesystem failed (exit $_rs_rc) -- it is retried at every boot until it worked"

# --- Stage 0c: install the USB automount (mounts sticks at printer_data/gcodes/USB) if it isn't there yet ---
if [ ! -f /etc/udev/rules.d/99-arco-usb-automount.rules ]; then
  bash "$DIR/../system/install-usb-automount.sh" >/dev/null 2>&1 || true
  # On the self-flash path the stick is ALREADY plugged in on this first boot, so udev's coldplug ran long
  # before the rule existed and nothing would ever mount it. Replay the block 'add' events once.
  udevadm trigger --subsystem-match=block --action=add 2>/dev/null || true
  udevadm settle --timeout=10 2>/dev/null || true
fi

# --- Stage 0d: make the systemd guards and system settings match the kit that is actually in this image ---
# The guards are drop-ins written by optimize-boot.sh, so an image carries whatever guard set existed on the
# day it was built, while the bundled kit can be newer. Re-running it here costs a few seconds once and makes
# the guards a property of the KIT rather than of the build date. It is idempotent by design (every step is
# check-first) and needs no network.
# NOT silent, and TO THE STICK, not just the journal: journald on this image is VOLATILE and this service may
# reboot the machine (the portal does), so the log would be gone before anyone could read it. A missing guard
# changes nothing visible until the day it was meant to save the machine.
# PIPESTATUS, not the pipeline's own status: piping through tee makes `if` test TEE's exit code.
_ob_log=""
for _u in "$AHOME/printer_data/gcodes/USB" /media/usb /mnt/usb; do
    [ -d "$_u" ] && [ -w "$_u" ] && { _ob_log="$_u/arco-firstrun-guards.log"; break; }
done
if [ -n "$_ob_log" ]; then
    { echo "=== optimize-boot.sh @ $(date -Is) (boot $(uptime -s)) ==="; } >> "$_ob_log" 2>/dev/null
    bash "$DIR/optimize-boot.sh" 2>&1 | tee -a "$_ob_log" | sed 's/^/  optimize-boot: /'
    _ob_rc=${PIPESTATUS[0]}
    echo "  optimize-boot: exit $_ob_rc — full output on the USB stick: $(basename "$_ob_log")"
    echo "=== exit $_ob_rc ===" >> "$_ob_log" 2>/dev/null
else
    bash "$DIR/optimize-boot.sh" 2>&1 | sed 's/^/  optimize-boot: /'
    _ob_rc=${PIPESTATUS[0]}
    echo "  optimize-boot: no writable USB stick — this output dies with the journal on reboot."
fi
if [ "$_ob_rc" -ne 0 ]; then
    echo "WARNING: optimize-boot.sh exited $_ob_rc — the self-heal guards may not match this kit."
    echo "         Check with: bash $DIR/check-guards.sh"
fi

# --- Stage 1: the stick: Wi-Fi seeds and the installer's display choice (self-flash path; no-op otherwise) ---
# A failure here does not stop the first start: the display reflash job or the stick's Wi-Fi could not be written
# (2026-11-30). What could not be taken over stays on the stick, the config already on the printer stays as it
# was, and the lines above say which; this one marks it in the journal.
# Armed again by arco-wifi-rearm.sh (it leaves REARM_MARK) instead of a fresh install: the stick is read for a
# wifi-seed.txt only (2026-12-14, audit 5 W5-6). An old stick still holding the installer's markers is no request on
# a printer that was set up before -- an old .arco-display-reflash flashed the display again at every such start.
# OFFLINE_STAMP: the owner ended the setup on the display without a network in this boot; arco-wifi-rearm.sh then
# arms nothing. Written only for that (see stage 4), never because no setup was open to begin with.
# ARCO_* paths only exist for the tests.
REARM_MARK="${ARCO_REARM_MARK:-/var/lib/arco-unbound/firstrun-rearmed}"
OFFLINE_STAMP="${ARCO_OFFLINE_STAMP:-/var/lib/arco-unbound/offline-by-choice}"
# on record, so arco-wifi-rearm.sh does not arm this first start again at every boot (2026-12-14)
mark_offline(){
  mkdir -p "$(dirname "$OFFLINE_STAMP")" 2>/dev/null || true
  printf 'the setup on the display ended without a network at %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > "$OFFLINE_STAMP" 2>/dev/null || echo "[firstrun] WARN: could not write $OFFLINE_STAMP"
}
if [ -e "$REARM_MARK" ]; then
  echo "[firstrun] armed again by arco-wifi-rearm -- reading only wifi-seed.txt from the stick"
  bash "$DIR/apply-selfflash-seed.sh" --wifi-seed-only 2>&1 \
    || echo "arco-firstrun: the stick's wifi-seed.txt could not be taken over (exit $?) -- see the [selfflash-seed] lines above"
else
  bash "$DIR/apply-selfflash-seed.sh" 2>&1 \
    || echo "arco-firstrun: not everything on the stick could be carried over (exit $?) -- see the [selfflash-seed] lines above; the display reflash: unbound -> d"
fi
# Online on ANY interface with a global IPv4 address, not only wlan0: a printer on an Ethernet cable is just as
# reachable, and sending it to the display setup or the Wi-Fi portal would be wrong. (Link-local and loopback
# addresses are not scope global, so they do not count.)
online(){ ip -4 -o addr show scope global 2>/dev/null | grep -q ' inet '; }

# --- Stage 2: Wi-Fi first, when there is one ------------------------------------------------------------
# Taken over by the installer, written into wifi-seed.txt, or entered on an earlier boot: bring it up and wait
# until the printer is online BEFORE the display is flashed. Then the 20 minutes of the flash already have SSH,
# Mainsail and the logs. A network that does not connect does not hold anything up: the display is flashed
# anyway, and its setup (Wi-Fi page included) is where it gets fixed.
ONLINE=0
if has_wifi_config; then
  echo "[firstrun] Wi-Fi configured -- bringing it up before the display is flashed"
  wait_online 90 && ONLINE=1
fi
[ "$ONLINE" = 1 ] && echo "[firstrun] online -- now the display" || echo "[firstrun] not online -- flashing the display at once"

# --- Stage 3: the display firmware -------------------------------------------------------------------
# arcoscreen started long ago and waits for this marker to go (never longer than 20 minutes). After that it
# decides by itself: it asks the panel for its HMI version and flashes the kit's firmware when there is no answer
# (the factory HMI, or a panel left in update mode), another Unbound version (a fresh install asks nothing), or --
# asked in the installer -- the same version again. All firstrun does is wait for it.
#
# First give arcoscreen time to decide (a few seconds normally; it waits for the panel to initialise). Its word
# is a state or the version marker written in this boot, or a `running` left by a flash that was cut off (it
# resumes that one); a state file from an earlier boot -- a first start that runs again -- is not its answer yet.
# No word after that = no firmware to flash in this kit, or no display service: nothing to wait for here, and
# stage 4 sees no proof of a working panel. Then wait while it reports `running`, up to 30 minutes. An
# interrupted flash restarts at the next boot by itself, so giving up here never breaks anything.
rm -f "$FLASH_HOLD"
FLASH_WAITED=0
wait_flash(){
  local i=0 idle=0
  FLASH_WAITED=1
  echo "[firstrun] the display firmware is being flashed (about 10 minutes) — waiting for it"
  while [ "$(flash_state)" = running ] && [ "$i" -lt "$FLASH_WAIT_MAX" ]; do
    # The flash runs inside arcoscreen. If the service is not running, nothing is flashing, whatever the
    # file says (a crash mid-flash leaves `running` behind); do not sit out 30 minutes for that.
    if display_active; then idle=0; else idle=$((idle+10)); fi
    [ "$idle" -ge 60 ] && { echo "[firstrun] the display service is not running — not waiting for the flash"; break; }
    sleep 10; i=$((i+10))
  done
  echo "[firstrun] display firmware: $(flash_state) (after ${i}s)"
}
display_decided(){ [ "$(flash_state)" = running ] || written_this_boot "$FLASH_STATE" || written_this_boot "$FW_MARKER"; }
i=0
until display_decided || [ "$i" -ge "$FLASH_WAIT_START" ]; do sleep 5; i=$((i+5)); done
if [ "$(flash_state)" = running ]; then
  wait_flash
else
  _fs="$(flash_state)"
  echo "[firstrun] display firmware: ${_fs:-nothing reported — no flash to wait for}"
fi

# Is there a display to set it up on? Only on proof that the panel answered in this boot (panel_answered) while
# arcoscreen runs. An active service alone used to count (2026-11-30): it is active with no panel attached, with a
# panel that never answers and through a flash that never ends -- and an offline first start then waited an hour
# for input on a dead display, at every boot, and never opened the phone portal. The proof gets DISPLAY_PROOF_WAIT
# beyond the waits above; a flash arcoscreen only starts now (it decided late) is waited for like the one above,
# within its own time limit. A `failed` from an earlier boot is not this boot's verdict: arcoscreen tries again.
display_ready(){
  local i=0 idle=0 s
  while :; do
    s=$(flash_state)
    if [ "$s" = running ] && [ "$FLASH_WAITED" = 0 ]; then wait_flash; continue; fi
    if [ "$s" = failed ] && written_this_boot "$FLASH_STATE"; then
      echo "[firstrun] the display flash failed -- no display to set it up on"; return 1
    fi
    if [ "$s" = running ]; then
      echo "[firstrun] the display flash did not finish in its time (or its service stopped) -- no display to set it up on"
      return 1
    fi
    if display_active; then
      idle=0
      panel_answered && return 0
    else
      idle=$((idle+5))
      [ "$idle" -ge 30 ] && { echo "[firstrun] the display service is not running -- no display to set it up on"; return 1; }
    fi
    if [ "$i" -ge "$DISPLAY_PROOF_WAIT" ]; then
      echo "[firstrun] the panel gave no sign in this boot (${i}s after the flash wait) -- no display to set it up on"
      return 1
    fi
    sleep 5; i=$((i+5))
  done
}

# Does the setup really stand on the display? The panel's answer comes early, the setup only once the loading screen
# is done (arcoscreen leaves it at the latest a few minutes after its start, also without Klipper). The setup page
# in this boot, a setup already done (first-setup gone) or a network that came up meanwhile end the wait; nothing
# of that within SETUP_SHOWN_WAIT means the owner cannot set it up there: the phone portal then.
setup_on_display(){
  local i=0
  while [ "$i" -lt "$SETUP_SHOWN_WAIT" ]; do
    written_this_boot "$SETUP_SHOWN" && return 0
    [ -e "$FIRST_SETUP" ] || return 0
    online && return 0
    sleep 5; i=$((i+5))
  done
  echo "[firstrun] the panel answered, but the setup did not show on it within ${i}s -- no display to set it up on"
  return 1
}

# --- Stage 4: online, or the setup on the display, or the phone portal ---------------------------------
# Real connectivity is the test, NOT just a present config: a typo'd Wi-Fi that never connects must not end
# the first start. With a display that works, the owner sets it up THERE: arcoscreen opens the first-run setup
# on every fresh install (language, country, time zone, theme, Wi-Fi). "Done" on its Wi-Fi page removes
# first-setup; without a network that is a deliberate offline printer, and the first start is over too. The
# phone portal is for a printer with no display to set it up on (display_ready: none connected, its flash failed
# or never ended, no answer from the panel): it takes wlan0 for its access point, which the display's Wi-Fi page
# cannot share.
# Online is asked again HERE, not taken from stage 2 (2026-11-30): a network that was up before the display step
# can be gone after it, and with the flash failed as well the first start reported done and switched itself off
# on a printer nobody could reach. This unit is disabled only when the printer is reachable now (network) or the
# panel answered in this boot (the display branch); everything else ends at the portal or stays enabled.
#
# "Offline by choice" (OFFLINE_STAMP) only when the owner really ended the setup in this boot (2026-12-14): the
# first-run setup was open when this stage began (first-setup there), it stood on the display in this boot
# (SETUP_SHOWN written now) and first-setup is gone. A first start armed again by arco-wifi-rearm.sh (the network
# lost, e.g. after the display's Wi-Fi reset) has no first-setup at all: it used to take that for a "Done" without a
# network, wrote the stamp, and the portal was never armed again -- with a display that failed later, no way in was
# left. Without a setup to end, the display's Wi-Fi page is the way in now, and the next boot without a network
# arms this first start again. Likewise a first-setup that arcoscreen removed on its own (settings restored).
SETUP_PENDING=0
[ -e "$FIRST_SETUP" ] && SETUP_PENDING=1
if online; then
  echo "[firstrun] Wi-Fi online"
elif display_ready && setup_on_display; then
  echo "[firstrun] not online -- the first-run setup is on the display (waiting up to ${DISPLAY_SETUP_WINDOW}s)"
  i=0
  while [ "$i" -lt "$DISPLAY_SETUP_WINDOW" ]; do
    online && { echo "[firstrun] online via the display after ${i}s"; break; }
    if [ ! -e "$FIRST_SETUP" ]; then
      if [ "$SETUP_PENDING" = 1 ] && written_this_boot "$SETUP_SHOWN"; then
        echo "[firstrun] setup done on the display, without a network -- an offline printer"
        mark_offline
      else
        echo "[firstrun] no first-run setup open on the display (armed again, or set up before) -- its Wi-Fi page is the way in; not recorded as offline by choice"
      fi
      break
    fi
    sleep 5; i=$((i+5))
  done
  if [ "$i" -ge "$DISPLAY_SETUP_WINDOW" ]; then
    echo "[firstrun] nobody set it up yet -- asking again at the next start"
    sync; exit 0
  fi
else
  if has_wifi_config; then WIFI_TMO=90; else WIFI_TMO=1; fi
  if ! wait_online "$WIFI_TMO"; then
    echo "[firstrun] not online and no display to set it up on -> launching the setup portal"
    sync
    bash "$DIR/wifi-portal/wifi-portal.sh"     # blocks; reboots on user submit
    # Back without a reboot: 0 when the privacy mode took it down, non-zero when the access point, its DHCP or the
    # portal page could not be brought up (wifi-portal.sh has put the normal Wi-Fi and nginx back). That is a
    # failed first start, not a finished one (2026-11-30): it stays enabled for the next start, and the unit fails.
    _prc=$?
    if [ "$_prc" -ne 0 ]; then
      echo "[firstrun] the setup portal failed (exit $_prc) -- the first start stays enabled and runs again at the next start"
      echo "[firstrun] other ways in: the display's Wi-Fi page, or wifi-seed.txt (SSID=/PSK=/COUNTRY=) on the USB stick"
      sync; exit 1
    fi
    exit 0
  fi
  echo "[firstrun] Wi-Fi online"
fi

# --- Stage 5: done ---
# The rootfs is mounted commit=120: get everything above onto the eMMC before the unit is switched off, or a
# plug-pull in the next two minutes brings back a printer that runs its first boot again (harmless, but
# confusing) -- or worse, half of optimize-boot's files.
sync
systemctl disable arco-firstrun.service 2>/dev/null || true
rm -f "$REARM_MARK" 2>/dev/null || true       # done: the next arming is a new decision of arco-wifi-rearm.sh
sync
echo "[firstrun] first boot complete"
exit 0
