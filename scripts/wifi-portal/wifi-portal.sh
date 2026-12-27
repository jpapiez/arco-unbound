#!/bin/bash
# wifi-portal.sh — bring up the "Arco-Unbound-Setup" AP + captive portal (the phone route).
# Pre-scans WiFi, runs hostapd + dnsmasq on wlan0 (192.168.4.1), then portal.py.
# Must run as root. Started by arco-firstrun.sh when the printer did not come online.
#
# NOTE: needs hostapd + dnsmasq (pre-install them in the image). brcmfmac/AP6212 supports AP mode.
#
# This script deliberately does NOT use `set -e`. It used to, and that made the worst failure mode
# possible: `hostapd`/`dnsmasq` were called unchecked, so if the AP did not come up the shell died
# right there — no access point, no log line, and arco-firstrun then exited 0 as if all was well. A
# recipient saw a printer that simply sat there. Now every critical step is checked, failures are
# written to the journal and to the USB stick, and the AP gets a second attempt before we give up.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
IFACE=wlan0
IP=192.168.4.1
AP_SSID="Arco-Unbound-Setup"

log(){ echo "[wifi-portal] $*"; }

# --- the privacy mode wins -----------------------------------------------------------------------
# While the display's privacy mode is on (scripts/arco-privacy.sh, state file below) no network comes up
# that the owner has not switched on. This portal unblocks the radio and runs a hostapd of its own, past
# every hold the privacy helper puts on the system units, so it checks for itself: before anything is
# touched, and again for as long as the access point is up. ARCO_PRIVACY_STATE only exists for the tests.
PRIVACY_STATE="${ARCO_PRIVACY_STATE:-/var/lib/arco-unbound/privacy}"
privacy_on(){ [ -e "$PRIVACY_STATE" ]; }
if privacy_on; then
  log "privacy mode is on ($PRIVACY_STATE) -- the setup access point stays off; nothing changed"
  exit 0
fi

# --- a private directory for this run's files (2026-12-14) ---------------------------------------
# The access point's settings, the pre-scan list and hostapd's output used to be written as root under fixed
# names in /tmp. A file of that name created first by any other user stays that user's: with
# fs.protected_regular=1 root's write into it fails without a word, and `dnsmasq -C` then reads the other
# user's file, whose dhcp-script= would run as root. So everything goes into a directory made fresh for this
# run, owned by root and readable by nobody else, and goes away with it. Never /tmp as a fall-back: without
# that directory this run cannot be safe, so it says so and stops (arco-firstrun.sh sees the failure and
# tries again at the next start). portal.py finds the pre-scan list through ARCO_PORTAL_RUN_DIR.
# ARCO_PORTAL_RUN_PARENT only exists for the tests.
RUN_PARENT="${ARCO_PORTAL_RUN_PARENT:-/run}"
RUN_DIR=""
if ! RUN_DIR=$(mktemp -d "$RUN_PARENT/arco-portal.XXXXXX" 2>/dev/null) || ! chmod 700 "$RUN_DIR" 2>/dev/null; then
  log "ERROR: cannot create a private directory in $RUN_PARENT for the access point's settings --"
  log "ERROR: the setup access point stays off; nothing changed. Firstrun tries again on the next boot."
  log "Other ways in: the display's own Wi-Fi page, or wifi-seed.txt (SSID=/PSK=/COUNTRY=) on the USB"
  log "stick + a power-cycle."
  [ -n "$RUN_DIR" ] && rm -rf "$RUN_DIR"
  exit 1
fi
export ARCO_PORTAL_RUN_DIR="$RUN_DIR"
HOSTAPD_CONF="$RUN_DIR/arco-hostapd.conf"
DNSMASQ_CONF="$RUN_DIR/arco-dnsmasq.conf"
NETWORKS_JSON="$RUN_DIR/arco-wifi-networks.json"
HOSTAPD_LOG="$RUN_DIR/arco-hostapd.log"
# One clean-up for every way out: the privacy watcher (started once the access point is up) and this run's
# directory. hostapd and dnsmasq have read their settings by then; a final failure has printed hostapd's
# output into the journal and appended the diagnosis to the stick before it gets here.
PRIVACY_WATCH=""
cleanup(){
  [ -n "$PRIVACY_WATCH" ] && kill "$PRIVACY_WATCH" 2>/dev/null
  rm -rf "$RUN_DIR"
}
trap cleanup EXIT

systemctl stop hostapd dnsmasq 2>/dev/null || true

# Where the readiness check asks for the portal page. ARCO_PORTAL_URL only exists for the tests.
PORTAL_URL="${ARCO_PORTAL_URL:-http://$IP/}"
PORTAL_READY_TRIES=15                     # x 2 s: how long a started portal.py gets to answer over HTTP
NGINX_STOPPED=0

# A final failure must not leave the printer worse off than before (2026-11-30): with the portal given up, nginx
# and the normal Wi-Fi stayed stopped and the access point's address stayed on wlan0, so the printer could not
# join its network even when that came back. The way out puts them back; the caller (arco-firstrun.sh) sees the
# non-zero exit, says so and stays enabled for the next start.
restore_services(){
  pkill -x hostapd 2>/dev/null || true
  pkill -x dnsmasq 2>/dev/null || true
  ip addr del "$IP/24" dev "$IFACE" 2>/dev/null || true
  if [ "$NGINX_STOPPED" = 1 ]; then
    systemctl start nginx 2>/dev/null || log "WARN: nginx would not start again"
  fi
  systemctl reset-failed wpa_supplicant@wlan0 2>/dev/null || true
  systemctl restart wpa_supplicant@wlan0 2>/dev/null || log "WARN: wpa_supplicant@wlan0 would not start again"
  log "the setup access point is down again; the normal Wi-Fi service and nginx are back"
}
# The way out when the privacy mode is switched on while this runs (2026-12-14, audit 5 W5-10). It used to end with
# exit 0 and nothing else: nginx stayed stopped and 192.168.4.1/24 stayed on wlan0, so after the privacy mode was
# switched off again (without a restart) the Wi-Fi came back but Mainsail did not, until the next restart. Puts
# back what this script took -- nginx, a local service, and the interface without the access point's address --
# and leaves wpa_supplicant alone: the privacy mode keeps it stopped, and its own "off" starts it again. That works
# although this script had stopped it already: "on" sees this run's directory (RUN_DIR, still there at that moment)
# and records wpa_supplicant@wlan0 among the services to start again (arco-privacy.sh, portal_running; 2026-12-14).
# So RUN_DIR has to stay under /run and keep its arco-portal. prefix.
restore_for_privacy(){
  pkill -x hostapd 2>/dev/null || true
  pkill -x dnsmasq 2>/dev/null || true
  ip addr del "$IP/24" dev "$IFACE" 2>/dev/null || true
  if [ "$NGINX_STOPPED" = 1 ]; then
    systemctl start nginx 2>/dev/null || log "WARN: nginx would not start again"
  fi
}

# --- the display is NOT touched ------------------------------------------------------------------
# The panel belongs to arcoscreen (one writer on /dev/ttyS1), and its own Wi-Fi
# page is the other way to set up a network. This portal is the route for a phone and says everything it
# has to say on the phone and in the log -- it never paints on the panel and never stops the display host.

# 1) pre-scan -> SSID list for the portal (can't scan once the AP is up).
# On a sanitized image wlan0 is NOT associated, so the regulatory domain defaults to "world" (00)
# and the brcmfmac/AP6212 only does a limited passive scan that often returns nothing. Set the
# regdomain explicitly (from the wpa config's country=, else DE) so scanning works like on a
# configured printer — this is the key difference vs. before sanitizing.
WPA_CONF_PATH=/etc/wpa_supplicant/wpa_supplicant-wlan0.conf
# NOTE: this cfg80211 regdomain is essentially cosmetic for the AP. The AP6212/brcmfmac is *self-managed*
# and takes its channel + beacon rules from the firmware NVRAM `ccode` (shipped `ccode=ALL` = all channels
# permitted), NOT from `iw reg`/`country=` (verified: `iw reg get` shows global <CC> but phy stays `99`).
# So `country=00` does NOT stop the setup AP beaconing, and setting DE here does not "fix" it — kept only so
# the pre-scan below reports sane channels. If the AP genuinely fails to show, debug hostapd/brcmfmac AP mode
# on the unit; it is not a regdomain problem. The AP itself runs on 2.4 GHz channel 6, which is permitted in
# every regulatory domain worldwide, and hostapd is given NO country_code on purpose: a country_code (with
# ieee80211d) makes hostapd validate the channel against the regdomain and REFUSE to start on a mismatch,
# i.e. it can only add failure modes here, never remove one.
CC=$(sed -n 's/^[[:space:]]*country=//p' "$WPA_CONF_PATH" 2>/dev/null | head -1); CC=${CC:-00}
rfkill unblock wifi 2>/dev/null || true
iw reg set "$CC" 2>/dev/null || true
ip link set "$IFACE" up 2>/dev/null || true
sleep 2                                   # let the radio settle after boot before scanning
SSIDS=""
# wpa_supplicant owns wlan0 (ctrl socket present) -> ask IT to scan; a raw `iw scan` would fail "busy".
# The AP6212/brcmfmac scan can take >5 s, so trigger then poll the results a few times.
if wpa_cli -i "$IFACE" scan >/dev/null 2>&1; then
  for _ in 1 2 3 4 5; do
    sleep 3
    SSIDS=$(wpa_cli -i "$IFACE" scan_results 2>/dev/null | awk -F'\t' 'NR>1{print $5}' | sed '/^$/d' | sort -u)
    [ -n "$SSIDS" ] && break
  done
fi
# fallback: free the interface and scan with iw (retry a couple of times)
if [ -z "$SSIDS" ]; then
  systemctl stop wpa_supplicant@wlan0 2>/dev/null || true
  pkill -x wpa_supplicant 2>/dev/null || true
  sleep 1; ip link set "$IFACE" up 2>/dev/null || true
  for _ in 1 2 3; do
    SSIDS=$(iw dev "$IFACE" scan 2>/dev/null | sed -n 's/^[[:space:]]*SSID: //p' | sed '/^$/d' | sort -u)
    [ -n "$SSIDS" ] && break
    sleep 2
  done
fi
log "pre-scan found $(printf '%s\n' "$SSIDS" | grep -c . ) network(s)"
# The names above are as wpa_cli / iw print them: escaped (Caf\xc3\xa9, Home\"Net). portal.py decodes them into
# their real bytes and writes the page's list (name to show + hex of the bytes); the page sends the hex back, so
# the Wi-Fi file gets the real name (2026-12-14, audit 5 W5-1). The escaped text used to go into the file as the
# name: a network with an umlaut, a CJK character, a quote or a backslash never connected, and the first start
# opened this portal again after every restart. No list on a failure: the page then offers a typed name.
if ! printf '%s\n' "$SSIDS" | python3 -I -B "$DIR/portal.py" --networks-json > "$NETWORKS_JSON" 2>/dev/null; then
  echo "[]" > "$NETWORKS_JSON"
fi

# 2) config files for the AP + the captive DHCP/DNS catch-all
# ctrl_interface is not optional here: without it hostapd opens no control socket, hostapd_cli can never
# reach it ("wpa_ctrl_open: No such file or directory"), and the state check below can never succeed —
# no matter how healthy the AP is. That is exactly what happened on hardware: hostapd logged
# "AP-ENABLED", the phone saw the network, and the check still reported failure and killed it on retry.
cat > "$HOSTAPD_CONF" <<EOF
interface=$IFACE
driver=nl80211
ctrl_interface=/var/run/hostapd
ctrl_interface_group=0
ssid=$AP_SSID
hw_mode=g
channel=6
auth_algs=1
wmm_enabled=0
EOF
cat > "$DNSMASQ_CONF" <<EOF
interface=$IFACE
bind-interfaces
dhcp-range=192.168.4.10,192.168.4.100,255.255.255.0,12h
dhcp-option=3,$IP
dhcp-option=6,$IP
address=/#/$IP
EOF

# 3) raise the AP — every step checked, two attempts.
#
# The diagnosis goes on the USB STICK, not into a file on the printer. A printer in this state has no network
# and no way to read a log, so anything written to the printer or the journal (which is volatile
# here) is unreachable by the one person who needs it. That is exactly why an AP failure reported by an
# owner stayed unexplained for two days: hostapd's own output existed, on a machine nobody could log
# into. The stick is plugged in — it is the only channel out.
find_usb(){
  for d in /home/mks/printer_data/gcodes/USB /media/* /mnt/* /run/media/*/*; do
    [ -d "$d" ] || continue
    [ -w "$d" ] || continue
    # the flash stick is the one carrying our own files, not some random mount
    [ -e "$d/wifi-seed.txt" ] || [ -e "$d/wifi-seed.txt.applied" ] || ls "$d"/Arco-Unbound*.img.gz >/dev/null 2>&1 \
      || [ -e "$d/install-unbound.sh" ] || continue
    echo "$d"; return 0
  done
  return 1
}
USB_DIR="$(find_usb || true)"
DIAG="${USB_DIR:+$USB_DIR/arco-wifi-portal.log}"

# Everything worth knowing about why a radio does or does not beacon, in one place. Written on failure
# AND on success: a working run is the reference you compare a broken one against, and without it the
# first failure report is just as unreadable as before.
dump_diag(){ # $1 = headline
  [ -n "$DIAG" ] || { log "no USB stick found — diagnosis stays in $HOSTAPD_LOG while this runs, and in the journal (unreachable without network)"; return 0; }
  {
    echo "==== $1  ($(date 2>/dev/null))"
    echo "--- hostapd.conf";           cat "$HOSTAPD_CONF" 2>/dev/null
    echo "--- hostapd output";         cat "$HOSTAPD_LOG" 2>/dev/null
    echo "--- hostapd_cli status";     hostapd_cli status 2>&1 | head -25
    echo "--- iw dev";                 iw dev 2>&1 | head -20
    echo "--- iw reg get";             iw reg get 2>&1 | head -10
    echo "--- rfkill";                 rfkill list 2>&1 | head -10
    echo "--- ip addr wlan0";          ip addr show "$IFACE" 2>&1 | head -10
    echo "--- processes";              pgrep -a -x hostapd; pgrep -a -x wpa_supplicant; pgrep -a -x dnsmasq
    # WHY the station never got a lease is the question the AP dump could not answer: the portal only
    # proves the hotspot is fine. wpa_supplicant's own log is the one place that says whether the
    # association failed on the key, the channel, or never started — and journald is volatile here, so
    # after the next reboot it is gone. It has to leave with the stick or it does not exist.
    # firstrun decided we are here; its own log says WHY — whether a seed was found, applied, skipped as
    # already-used, or never seen because the stick was not mounted yet. Without it the portal's presence
    # is a symptom with no cause attached, and the cause dies with the boot (journald is volatile here).
    echo "--- arco-firstrun (this boot)"; journalctl -b -u arco-firstrun --no-pager 2>/dev/null | tail -40
    echo "--- wpa_supplicant (this boot)"; journalctl -b -u wpa_supplicant@wlan0 --no-pager 2>/dev/null | tail -60
    # The key itself never goes in a log the user may hand to someone. Its SHAPE is what diagnoses a
    # failing association: a backslash or quote inside an unescaped psk="..." silently changes the key
    # wpa_supplicant computes, and the symptom is exactly "correct password, never associates".
    # Every key that holds a secret is described, not printed: psk=, the "#psk=" comment wpa_passphrase
    # leaves beside the hash (it holds the plain password), sae_password= and password= (WPA3 and
    # enterprise blocks), each also behind a "#". The psk= line reads exactly as before.
    echo "--- wifi config (key described, never printed)"
    awk '
      /^[[:space:]]*#?[[:space:]]*(psk|sae_password|password)[[:space:]]*=/ {
        k = $0; sub(/^[[:space:]]*/, "", k); sub(/[[:space:]]*=.*$/, "", k)
        v = $0; sub(/^[^=]*=/, "", v); gsub(/^"|"$/, "", v)
        f = ""
        if (v ~ /\\/)  f = f " backslash"
        if (v ~ /"/)   f = f " quote"
        if (v ~ / /)   f = f " space"
        if (v ~ /\$/)  f = f " dollar"
        if (v ~ /^[0-9a-fA-F]{64}$/) f = f " looks-like-raw-hash"
        printf "    %s: %d chars,%s\n", k, length(v), (f == "" ? " no characters needing escaping" : f)
        next
      }
      { print "    " $0 }
    ' /etc/wpa_supplicant/wpa_supplicant-wlan0.conf 2>/dev/null
    echo "--- dmesg (brcmfmac)";       dmesg 2>/dev/null | grep -iE 'brcmfmac|ieee80211|cfg80211|wlan0' | tail -60
    echo
  } >> "$DIAG" 2>/dev/null
  sync 2>/dev/null
  log "diagnosis appended to $DIAG"
}

# "Is it beaconing?" — not "did the process start?". hostapd sets the interface to AP mode within
# milliseconds and only then brings the BSS up, so pgrep+`type AP` reports success while the radio is
# still silent. That is the state an owner actually hit: hostapd was running, wlan0 said AP — and no
# phone could see the network. hostapd_cli is the only thing that
# distinguishes the two, so give it a few seconds to reach ENABLED before believing anything.
ap_enabled(){
  local i=0
  while [ "$i" -lt 10 ]; do
    pgrep -x hostapd >/dev/null 2>&1 || return 1
    hostapd_cli status 2>/dev/null | grep -qE '^state=(ENABLED|ACS|HT_SCAN)' && {
      hostapd_cli status 2>/dev/null | grep -q '^state=ENABLED' && return 0
    }
    i=$((i+1)); sleep 1
  done
  # hostapd_cli may be absent on a slimmed image — fall back to the old, weaker test rather than
  # failing a working AP, but say so, because the weaker test is what hid this for two days.
  command -v hostapd_cli >/dev/null 2>&1 || {
    log "NOTE: hostapd_cli missing — falling back to the weaker 'process alive + type AP' test"
    pgrep -x hostapd >/dev/null 2>&1 && iw dev "$IFACE" info 2>/dev/null | grep -qi 'type AP' && return 0
  }
  return 1
}
# A beaconing AP is not yet a usable one (2026-11-30): without the DHCP server a phone joins and gets no address,
# so it never reaches the portal. A dnsmasq that failed to start used to be a warning, and the script went on to
# report the hotspot. Ready needs dnsmasq running and the hotspot address on the interface it binds to
# (bind-interfaces); dnsmasq exits at once when it cannot bind, so a process still there after that is serving.
dhcp_ready(){
  local i=0
  while [ "$i" -lt 5 ]; do
    pgrep -x dnsmasq >/dev/null 2>&1 && ip -4 addr show "$IFACE" 2>/dev/null | grep -q "inet $IP/" && return 0
    i=$((i+1)); sleep 1
  done
  return 1
}
ap_up=0
for attempt in 1 2; do
  # the pre-scan and a failed first attempt take a while; the privacy mode may have been switched on since
  if privacy_on; then
    log "privacy mode switched on -- not raising the setup access point"
    [ "$attempt" = 1 ] || restore_for_privacy           # the first attempt left its address on wlan0
    exit 0
  fi
  log "bringing up AP (attempt $attempt/2)"
  # free wlan0 from station managers and give it the AP IP
  systemctl stop wpa_supplicant@wlan0 2>/dev/null || true
  pkill -x wpa_supplicant 2>/dev/null || true
  pkill -x hostapd 2>/dev/null || true
  pkill -x dnsmasq 2>/dev/null || true
  rfkill unblock wifi 2>/dev/null || true
  ip addr flush dev "$IFACE" 2>/dev/null || true
  if ! ip addr add "$IP/24" dev "$IFACE" 2>/dev/null; then
    log "WARN: could not add $IP to $IFACE (already present?) — continuing"
  fi
  if ! ip link set "$IFACE" up 2>/dev/null; then
    log "WARN: could not bring $IFACE up"
  fi

  dhcp_ok=1
  if ! dnsmasq -C "$DNSMASQ_CONF" 2>>"$HOSTAPD_LOG"; then
    log "dnsmasq failed to start on attempt $attempt — phones would get no address"
    dhcp_ok=0
  fi
  if ! hostapd -B "$HOSTAPD_CONF" >>"$HOSTAPD_LOG" 2>&1; then
    log "WARN: hostapd exited non-zero on attempt $attempt"
  fi

  if ! ap_enabled; then
    log "AP did not reach state=ENABLED on attempt $attempt"
    dump_diag "AP attempt $attempt FAILED to reach ENABLED"
  elif [ "$dhcp_ok" != 1 ] || ! dhcp_ready; then
    log "the DHCP server is not running with $IP on $IFACE on attempt $attempt"
    dump_diag "AP attempt $attempt: no DHCP server"
  else
    ap_up=1; break
  fi
  [ "$attempt" = 1 ] && sleep 3
done

if [ "$ap_up" != 1 ]; then
  log "ERROR: could not raise the setup access point '$AP_SSID'."
  # into the journal: $HOSTAPD_LOG goes with this run's directory when the script ends (2026-12-14)
  log "ERROR: hostapd output follows:"
  sed 's/^/[wifi-portal]   /' "$HOSTAPD_LOG" 2>/dev/null | tail -30
  log "ERROR: interface state:"
  iw dev "$IFACE" info 2>&1 | sed 's/^/[wifi-portal]   /'
  rfkill list 2>&1 | sed 's/^/[wifi-portal]   /'
  dump_diag "AP FAILED — final state"
  log "Other ways in: the display's own Wi-Fi page, or wifi-seed.txt (SSID=/PSK=/COUNTRY=) on the USB"
  log "stick + a power-cycle. Firstrun re-runs on the next boot."
  restore_services
  exit 1
fi

# 4) AP is confirmed up.
dump_diag "AP UP — reference state for comparing a failure against"

# The privacy mode can be switched on while the access point is up (on the display, if it came back). The
# helper blocks the radio and takes the links down, but this hostapd and dnsmasq are not system units it
# knows of, so a watcher takes them and the portal down as soon as the state file appears; the loop below
# then ends without a retry.
(
  while sleep 3; do
    privacy_on || continue
    log "privacy mode switched on -- taking the setup access point down"
    pkill -x hostapd 2>/dev/null
    pkill -x dnsmasq 2>/dev/null
    pkill -f "python3 -Iu $DIR/portal[.]py" 2>/dev/null
    exit 0
  done
) &
PRIVACY_WATCH=$!                          # taken down by cleanup (trap EXIT, near the top)

# The portal needs :80 — captive-portal detection on every phone probes plain HTTP, and our own
# setup-nginx-ports.sh hands that port to Mainsail (the factory Arco URL). So on a real printer nginx
# holds it and portal.py cannot bind. Free it BEFORE starting the portal: nothing reaches Mainsail
# during setup anyway (there is no network yet), and a successful submit reboots, which brings it back.
#
# KNOWN EDGE, accepted deliberately: "there is no network yet" stopped being universally true once a
# USB Ethernet adapter could get an address (25-wired.network). A printer that is online by CABLE and
# has no WiFi configured still lands here, because arco-firstrun decides on wlan0 alone — and then
# this stops the very Mainsail that was reachable over the cable, to ask for credentials nobody needs.
# Left as is: it costs one first boot on a wired-only machine, and firstrun self-disables afterwards.
# If that case ever matters, fix it in arco-firstrun's wait_online (accept ANY routable interface),
# not here — by the time this runs, the decision to portal has already been made.
if systemctl is-active --quiet nginx 2>/dev/null; then
  log "stopping nginx so the portal can use :80 (it returns on the reboot after setup)"
  NGINX_STOPPED=1
  systemctl stop nginx 2>/dev/null || log "WARN: could not stop nginx — portal.py will retry the bind"
fi

log "AP '$AP_SSID' up on $IP with its DHCP server — starting the portal"

# Ready for a phone only once the portal page answers over HTTP (2026-11-30): a portal.py that runs but serves
# nothing (no bind, hung) looked like a working hotspot, and the phone saw a network that led nowhere. Any HTTP
# status counts as an answer; no redirect is followed and no proxy used.
http_answers(){
  python3 -I -c 'import http.client, sys, urllib.parse
u = urllib.parse.urlsplit(sys.argv[1])
c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=3)
c.request("GET", u.path or "/")
c.getresponse()' "$PORTAL_URL" >/dev/null 2>&1
}

# portal.py blocks until the user submits, then writes the wpa config and reboots. If it RETURNS, the
# portal is dead — and a silent return is the worst outcome available here: this script would exit, the
# oneshot unit would finish, and systemd would reap hostapd out of the cgroup. The access point would
# disappear while the user was still trying to connect to it. That is not theory; it is what an owner
# saw. So: retry, and if it will not stay up, leave the reason on the stick instead of vanishing.
# The portal's own output — including every HTTP request the phone makes — goes to the STICK too, not
# just this run's directory. A submit that fails and then succeeds on an identical retry (reported on hardware)
# leaves no trace otherwise: the portal's log lives in that directory, and a successful submit reboots, which wipes it. The
# one exchange worth seeing is therefore the one that is guaranteed to be gone. -u keeps python from
# block-buffering its output into a pipe, which would lose the tail on reboot.
# The session runs in the background so that its HTTP answer can be checked; one that runs and does not answer
# within PORTAL_READY_TRIES is taken down and counts as a failed attempt (2026-11-30).
for try in 1 2 3; do
  [ -n "$DIAG" ] && printf '\n==== portal session %s/3  (%s)\n' "$try" "$(date 2>/dev/null)" >> "$DIAG" 2>/dev/null
  (
    if [ -n "$DIAG" ]; then
      python3 -Iu "$DIR/portal.py" 2>&1 | tee -a "$HOSTAPD_LOG" "$DIAG" | sed 's/^/[portal] /'
    else
      python3 -Iu "$DIR/portal.py" 2>&1 | tee -a "$HOSTAPD_LOG" | sed 's/^/[portal] /'
    fi
  ) &
  SESSION=$!
  ready=0; n=0
  while kill -0 "$SESSION" 2>/dev/null && ! privacy_on; do
    if http_answers; then ready=1; break; fi
    n=$((n+1)); [ "$n" -ge "$PORTAL_READY_TRIES" ] && break
    sleep 2
  done
  if [ "$ready" = 1 ]; then
    log "AP '$AP_SSID' up on $IP, phones get an address and the portal answers — connect a phone and open the portal."
  elif kill -0 "$SESSION" 2>/dev/null && ! privacy_on; then
    log "the portal does not answer on $PORTAL_URL after $n tries (attempt $try/3) — taking it down"
    pkill -f "python3 -Iu $DIR/portal[.]py" 2>/dev/null
  fi
  wait "$SESSION"
  if privacy_on; then
    restore_for_privacy
    log "privacy mode is on -- the setup portal stays down; nginx and the interface are as before it"
    exit 0
  fi
  log "portal.py exited (attempt $try/3) — it should only ever exit by rebooting"
  sleep 2
done
dump_diag "PORTAL DIED — AP was up, but portal.py would not stay running or answer"
log "ERROR: the AP came up but the portal could not serve. Most likely :80 is held by another service."
restore_services
exit 1
