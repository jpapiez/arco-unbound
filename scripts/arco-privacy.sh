#!/bin/bash
# arco-privacy.sh — the root helper behind the display's privacy mode (arcoscreen/ownpages.py).
#
#   sudo -n /usr/local/sbin/arco-privacy on       every network off: Wi-Fi, LAN, any USB LAN adapter plugged
#                                                 in later; stays off across a restart
#   sudo -n /usr/local/sbin/arco-privacy off      back to exactly what was there before
#   sudo -n /usr/local/sbin/arco-privacy status   prints "on" or "off"
#   sudo -n /usr/local/sbin/arco-privacy wifi-reset
#                                                 the factory reset's Wi-Fi half: every stored network out of
#                                                 the Wi-Fi file, country back to 00 (2026-12-14, see below)
#
# Only the display's button switches the mode on. It is never on in a fresh install (no state file), and an
# update from a USB stick keeps working while it is on: only the network links are down. Without a working
# display, a file arco-privacy-off.txt on a USB stick switches it off (system/arco-usb-mount).
#
# Exit codes: 0 done, 1 failed, 2 wrong arguments, 3 refused because an update over the network is running.
# The display only looks at the exit code (0 = switched) and keeps its own on/off setting; the output is for
# the display's log and for a person at a shell.
#
# Klipper and Moonraker are not touched: they talk to each other and to the display over localhost and a
# local socket, so a print from the printer or a USB stick carries on. CAN links are left alone as well
# (Klipper may drive a toolhead over CAN; taking can0 down would stop the print).
#
# How "off" survives a restart -- three files, written by "on", removed by "off", and nothing else:
#   /etc/systemd/network/00-arco-privacy.network
#       sorts before every other .network file, so systemd-networkd takes it for EVERY Ethernet and Wi-Fi
#       link, including one that appears later (a USB adapter), and keeps the link down
#       (ActivationPolicy=always-down). The owner's own .network files are not touched.
#   <unit>.d/50-arco-privacy.conf for wpa_supplicant, NetworkManager, hostapd and wait-online, and for the
#       kit's own units that bring a network up: the first start (which opens the phone setup portal), the
#       portal re-arm and the /boot/arco-wifi.txt helper
#       ConditionPathExists=! on the state file: while privacy is on they are not started, at boot or by
#       anyone else. A skipped unit still counts as done, so nothing ordered after it hangs. Those kit
#       scripts also look at the state file themselves and stop at once (the second line of defence).
#   systemd-networkd.service.d/50-arco-privacy.conf
#       blocks the Wi-Fi radio (rfkill) every time networkd starts, i.e. early in every boot.
# The state file /var/lib/arco-unbound/privacy holds what was running before; "off" restores that and only
# that: the services that were active are started again, the links that were up are brought up again, and
# the radio is unblocked only if it was not blocked before.
#
# wifi-reset (2026-12-14, audit 5 W5-2): the display's factory reset took the stored networks out through wpa_cli
# only. In the privacy mode wpa_supplicant does not run, so nothing was removed, and switching the mode off at the
# end of the reset started wpa_supplicant again with the old file: the printer was back in the old network, its
# password still on the disk. This edits the file itself, whether wpa_supplicant runs or not: the global lines stay
# (ctrl_interface, update_config, ...), country becomes 00, every network block and every comment goes. Written
# beside the old file (0600), synced, renamed over it. It also removes the stamp of a first start that ended
# without a network on purpose (OFFLINE_STAMP), so a reset printer may offer its setup portal again.
#
# Installed by optimize-boot.sh as a root-owned copy (/usr/local/sbin/arco-privacy) with a sudoers rule for
# exactly these four calls. It reads no environment variables and takes no other arguments: the paths
# below are fixed, and PATH is set here, because it runs as root without a password.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -u
set -o pipefail
umask 022
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
IFS=$' \t\n'

STATE=/var/lib/arco-unbound/privacy
NET_FILE=/etc/systemd/network/00-arco-privacy.network
UNIT_DIR=/etc/systemd/system
SYS_NET=/sys/class/net
LOCK=/run/arco-privacy.lock
MOONRAKER=http://127.0.0.1:7125
WPA_CONF=/etc/wpa_supplicant/wpa_supplicant-wlan0.conf
OFFLINE_STAMP=/var/lib/arco-unbound/offline-by-choice
# The phone setup portal (scripts/wifi-portal/wifi-portal.sh) makes a private directory arco-portal.XXXXXX here for
# as long as it runs. It stops wpa_supplicant@wlan0 for its access point, so "on" finds the normal Wi-Fi stopped.
PORTAL_RUN_PARENT=/run

DROPIN=50-arco-privacy.conf
# Units that must not start while privacy is on (drop-in with the condition). The template drop-in covers
# every wpa_supplicant@<iface> instance. arco-firstrun runs the setup portal, which raises its own access point
# (rfkill unblock, a hostapd of its own) past every hold above; arco-wifi-rearm enables and starts
# arco-firstrun; arco-base-firstwifi writes a Wi-Fi config and restarts wpa_supplicant. None of them is
# started again on "off": they run at the next boot, as they would have.
HOLD_UNITS="wpa_supplicant@.service wpa_supplicant.service NetworkManager.service hostapd.service systemd-networkd-wait-online.service"
HOLD_UNITS="$HOLD_UNITS arco-firstrun.service arco-wifi-rearm.service arco-base-firstwifi.service"

usage(){ echo "usage: arco-privacy on|off|status|wifi-reset" >&2; exit 2; }
[ "$#" -eq 1 ] || usage
MODE="$1"
case "$MODE" in on|off|status|wifi-reset) ;; *) usage ;; esac

if [ "$MODE" = status ]; then
  if [ -f "$STATE" ]; then echo on; else echo off; fi
  exit 0
fi

[ "$(id -u)" = 0 ] || { echo "arco-privacy: must run as root" >&2; exit 1; }

# One at a time: the display can be tapped twice, and on/off half-interleaved would record a wrong state.
# Under /run, which only root can write; /run/lock is world-writable and a planted link there would be
# truncated by this redirection.
exec 9>"$LOCK" || { echo "arco-privacy: cannot open $LOCK" >&2; exit 1; }
flock -w 20 9 || { echo "arco-privacy: another switch is still running" >&2; exit 1; }

say(){ echo "arco-privacy: $*"; }
valid_ifname(){ case "$1" in ""|*[!A-Za-z0-9_.:@-]*) return 1 ;; esac; [ "${#1}" -le 15 ]; }
# Only units of this list may ever be started again from the state file.
valid_service(){
  case "$1" in *[!A-Za-z0-9@._-]*) return 1 ;; esac
  case "$1" in wpa_supplicant.service|wpa_supplicant@*.service|NetworkManager.service|hostapd.service) return 0 ;; esac
  return 1
}

# Every network interface except loopback and CAN, by what the kernel says it is (ARPHRD type).
net_ifaces(){
  local d n t
  for d in "$SYS_NET"/*; do
    [ -e "$d" ] || continue
    n=${d##*/}
    [ "$n" = lo ] && continue
    valid_ifname "$n" || continue
    t=$(cat "$d/type" 2>/dev/null) || t=""
    case "$t" in 772|280) continue ;; esac        # 772 loopback, 280 CAN
    printf '%s\n' "$n"
  done
}
if_up(){ local f; f=$(cat "$SYS_NET/$1/flags" 2>/dev/null) || return 1; [ $(( f & 1 )) = 1 ]; }
wlan_soft_blocked(){ rfkill list wlan 2>/dev/null | grep -q 'Soft blocked: yes'; }

# An update that downloads right now would break off half-way. Refuse instead; the display says it did not
# switch, and the owner can try again when the update is done.
busy(){
  if systemctl is-active --quiet arco-kit-update.service 2>/dev/null; then echo "a kit update is running"; return 0; fi
  if pgrep -x 'apt|apt-get|aptitude|dpkg|unattended-upgr' >/dev/null 2>&1; then echo "a package update is running"; return 0; fi
  if pgrep -f 'selfupdate\.sh (update|adopt)' >/dev/null 2>&1; then echo "a kit update is running"; return 0; fi
  if command -v curl >/dev/null 2>&1 \
     && curl -fsS -m 3 "$MOONRAKER/machine/update/status" 2>/dev/null | grep -Eq '"busy": *true'; then
    echo "the update manager is busy"; return 0
  fi
  return 1
}

write_file(){    # $1 = target; contents on stdin. Through a temp file in the same directory, then renamed.
  local dir t
  dir=$(dirname "$1")
  install -d -m 755 "$dir" || return 1
  t=$(mktemp "$dir/.arco-privacy.XXXXXX") || return 1
  if cat > "$t" && chmod 644 "$t" && mv -fT "$t" "$1"; then return 0; fi
  rm -f "$t"; return 1
}

install_holds(){
  local u rf
  for u in $HOLD_UNITS; do
    printf '# arco-privacy: not started while the privacy mode is on (removed again when it is switched off)\n[Unit]\nConditionPathExists=!%s\n' \
      "$STATE" | write_file "$UNIT_DIR/$u.d/$DROPIN" || return 1
  done
  rf=$(command -v rfkill) || rf=/usr/sbin/rfkill
  printf '# arco-privacy: the Wi-Fi radio stays blocked while the privacy mode is on (removed when it is switched off)\n[Service]\nExecStartPre=-%s block wlan\n' \
    "$rf" | write_file "$UNIT_DIR/systemd-networkd.service.d/$DROPIN" || return 1
  cat <<'EOF' | write_file "$NET_FILE" || return 1
# arco-privacy: the display's privacy mode is on. This file sorts before every other .network file, so it
# applies to every Ethernet and Wi-Fi link -- one plugged in later as well -- and keeps it down. It is removed
# again when the privacy mode is switched off on the display; the other .network files are untouched.
[Match]
Type=!loopback can

[Link]
ActivationPolicy=always-down
RequiredForOnline=no

[Network]
DHCP=no
LinkLocalAddressing=no
IPv6AcceptRA=no
EOF
}

remove_holds(){
  local u
  for u in $HOLD_UNITS systemd-networkd.service; do
    rm -f "$UNIT_DIR/$u.d/$DROPIN"
    rmdir "$UNIT_DIR/$u.d" 2>/dev/null || true       # only when it held nothing else
  done
  rm -f "$NET_FILE"
}

networkd_active(){ systemctl is-active --quiet systemd-networkd.service 2>/dev/null; }
# A run directory of the setup portal: a real directory, not a link. Only root can create one in /run.
portal_running(){
  local d
  for d in "$PORTAL_RUN_PARENT"/arco-portal.*; do
    [ -d "$d" ] && [ ! -L "$d" ] && return 0
  done
  return 1
}

# Exit 0 means: the mode is switched, now and for the next boot -- the display then shows it as switched.
# The state file and the files above are what make that true; when they cannot be written, everything is
# taken back and the answer is 1, so the display never shows "on" for a printer that would come back online.
# A runtime step that misbehaves (a service that will not stop or start) is reported, not fatal: networkd
# keeps the links down regardless, and on "off" the next boot starts everything normally.
do_on(){
  local why svcs="" up="" soft=no i u fresh=0
  if [ ! -f "$STATE" ]; then
    fresh=1
    if why=$(busy); then
      echo "arco-privacy: not switched on: $why — try again when it is finished" >&2
      exit 3
    fi
    # What is there now, so "off" can put back exactly this.
    for u in $(systemctl list-units --type=service --state=active --plain --no-legend \
                 'wpa_supplicant*.service' NetworkManager.service hostapd.service 2>/dev/null | awk '{print $1}'); do
      valid_service "$u" && svcs="$svcs $u"
    done
    # The setup portal runs (2026-12-14): it stopped wpa_supplicant@wlan0 for its access point, and the privacy mode
    # takes the portal down. Without this, "off" did not start the normal Wi-Fi again, and it stayed down (the
    # display's Wi-Fi page empty) until the next restart. What the portal itself does on every other way out is to
    # start wpa_supplicant@wlan0 again, so "off" does the same.
    if portal_running; then
      case " $svcs " in *" wpa_supplicant@wlan0.service "*) ;; *) svcs="$svcs wpa_supplicant@wlan0.service" ;; esac
    fi
    for i in $(net_ifaces); do if_up "$i" && up="$up $i"; done
    wlan_soft_blocked && soft=yes
    printf 'version=1\nservices=%s\nup=%s\nwlan_soft_blocked=%s\n' "${svcs# }" "${up# }" "$soft" \
      | write_file "$STATE" || { echo "arco-privacy: cannot write $STATE" >&2; exit 1; }
    chmod 600 "$STATE"
    say "recorded: services [${svcs# }], links up [${up# }], Wi-Fi radio blocked before: $soft"
  else
    say "already on — applying it again"
    svcs=$(sed -n 's/^services=//p' "$STATE" | head -1)
  fi
  if ! install_holds; then
    echo "arco-privacy: could not write the configuration that keeps the network off — nothing switched" >&2
    if [ "$fresh" = 1 ]; then remove_holds; rm -f "$STATE"; fi
    systemctl daemon-reload 2>/dev/null || true
    exit 1
  fi
  systemctl daemon-reload 2>/dev/null || true
  for u in $svcs; do
    valid_service "$u" || continue
    systemctl stop "$u" 2>/dev/null || say "WARN: $u did not stop"
  done
  rfkill block wlan 2>/dev/null || true                 # no Wi-Fi hardware is not a failure
  networkd_active && { networkctl reload 2>/dev/null || true; }
  for i in $(net_ifaces); do
    ip addr flush dev "$i" 2>/dev/null || true
    ip link set dev "$i" down 2>/dev/null || say "WARN: $i did not go down now (networkd keeps it down)"
  done
  echo on
}

do_off(){
  local line svcs="" up="" soft=no i u
  if [ ! -f "$STATE" ]; then
    # Nothing recorded, so nothing to put back; make sure no leftover keeps the network off.
    remove_holds
    systemctl daemon-reload 2>/dev/null || true
    networkd_active && { networkctl reload 2>/dev/null || true; }
    say "was not on"
    echo off
    return 0
  fi
  # Read field by field and check every word: this file is never executed, and its words are not globbed.
  set -f
  while IFS= read -r line; do
    case "$line" in
      services=*) for u in ${line#services=}; do valid_service "$u" && svcs="$svcs $u"; done ;;
      up=*) for i in ${line#up=}; do valid_ifname "$i" && up="$up $i"; done ;;
      wlan_soft_blocked=yes) soft=yes ;;
    esac
  done < "$STATE"
  set +f
  remove_holds
  rm -f "$STATE" || { echo "arco-privacy: cannot remove $STATE" >&2; exit 1; }
  systemctl daemon-reload 2>/dev/null || true
  [ "$soft" = no ] && { rfkill unblock wlan 2>/dev/null || true; }
  networkd_active && { networkctl reload 2>/dev/null || true; }
  for i in $up; do
    [ -e "$SYS_NET/$i" ] || continue                  # a USB adapter unplugged in the meantime
    ip link set dev "$i" up 2>/dev/null || say "WARN: $i did not come up now (it will at the next boot)"
    networkd_active && { networkctl reconfigure "$i" 2>/dev/null || true; }
  done
  for u in $svcs; do systemctl start "$u" 2>/dev/null || say "WARN: $u did not start now (it will at the next boot)"; done
  say "restored: services [${svcs# }], links up [${up# }]"
  echo off
}

# The factory reset's Wi-Fi half (see wifi-reset at the top). Exit 0 only when the file on the disk names no network
# any more; anything else is 1, and the old file stays as it was.
do_wifi_reset(){
  local dir t
  rm -f "$OFFLINE_STAMP" 2>/dev/null || say "WARN: could not remove $OFFLINE_STAMP"
  if [ ! -e "$WPA_CONF" ]; then
    say "no Wi-Fi file $WPA_CONF -- no network stored"
    echo wifi-reset
    return 0
  fi
  dir=$(dirname "$WPA_CONF")
  t=$(mktemp "$dir/.arco-privacy.XXXXXX") || { echo "arco-privacy: cannot write in $dir" >&2; exit 1; }
  chmod 600 "$t" 2>/dev/null
  # Keep the global settings, drop every network block, every comment (a comment may name a network) and anything
  # that carries a name or a key outside a block. ctrl_interface and update_config are added when they are missing:
  # the display needs both to store a network it joins later.
  if awk '
      inb { if ($0 ~ /^[[:space:]]*\}/) inb = 0; next }
      /^[[:space:]]*network[[:space:]]*=[[:space:]]*\{/ { inb = 1; next }
      /^[[:space:]]*(#|$)/ { next }
      /^[[:space:]]*(ssid|psk|password|sae_password|wep_key[0-9]|identity|bssid)[[:space:]]*=/ { next }
      /^[[:space:]]*country[[:space:]]*=/ { if (!cc) print "country=00"; cc = 1; next }
      /^[[:space:]]*[A-Za-z0-9_]+[[:space:]]*=/ {
        if ($0 ~ /^[[:space:]]*ctrl_interface[[:space:]]*=/) ci = 1
        if ($0 ~ /^[[:space:]]*update_config[[:space:]]*=/) uc = 1
        sub(/^[[:space:]]+/, ""); print; next
      }
      END {
        if (!ci) print "ctrl_interface=/run/wpa_supplicant"
        if (!uc) print "update_config=1"
        if (!cc) print "country=00"
      }' "$WPA_CONF" > "$t" \
     && ! grep -qE '^[[:space:]]*(network[[:space:]]*=|ssid=|psk=)' "$t" \
     && sync "$t" 2>/dev/null && mv -fT "$t" "$WPA_CONF"; then
    sync 2>/dev/null || true
  else
    rm -f "$t"
    echo "arco-privacy: could not rewrite $WPA_CONF -- the stored networks are still there" >&2
    exit 1
  fi
  # A running wpa_supplicant (privacy mode off) would keep the old networks in memory and could write them back
  # with its next save_config: it reads the file again. In the privacy mode it does not run, and is not started.
  if systemctl is-active --quiet wpa_supplicant@wlan0.service 2>/dev/null; then
    wpa_cli -i wlan0 reconfigure >/dev/null 2>&1 || say "WARN: wpa_supplicant did not read the file again (it does at the next start)"
  fi
  say "every stored Wi-Fi network removed from $WPA_CONF, country 00"
  echo wifi-reset
}

case "$MODE" in
  on) do_on ;;
  off) do_off ;;
  wifi-reset) do_wifi_reset ;;
esac
exit 0
