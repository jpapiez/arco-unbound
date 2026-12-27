#!/bin/bash
# arco-mdns.sh — .local names for Arco Unbound through avahi (2026-11-09).
#
#   sudo bash tools/arco-mdns.sh install     install avahi (avahi-daemon, avahi-utils, libnss-mdns), switch the mDNS
#                                            of systemd-resolved off (one mDNS responder only), announce Mainsail
#                                            as a web service (_http._tcp, port 80)
#   bash tools/arco-mdns.sh status           what runs, which names answer
#   sudo bash tools/arco-mdns.sh uninstall   back to systemd-resolved's mDNS (host name only)
#
# Names: the host name (unleashed.local) comes from avahi itself. arcoscreen adds unbound.local and the printer's
# name (Mainsail's printer name, as an ASCII name: "Mein Arco" -> mein-arco.local) with `avahi-publish -a -R`
# and renews them when the address or the name changes. Without avahi arcoscreen answers those names with its
# own small responder (arcoscreen/mdns.py), next to systemd-resolved.
#
# Why avahi: full mDNS (IPv6, conflict handling, service announcements: Mainsail shows up in Bonjour / network
# browsers), the names work even while arcoscreen is stopped, and it is what most Linux printers and tools expect.
# Needs the internet once for the packages (Debian bookworm).
set -u

DROPIN=/etc/systemd/resolved.conf.d/arco-no-mdns.conf
SERVICE=/etc/avahi/services/arco-mainsail.service

say() { echo "[arco-mdns] $*"; }
need_root() { [ "$(id -u)" -eq 0 ] || { say "needs root (sudo)"; exit 1; }; }

do_install() {
  need_root
  say "installing avahi-daemon avahi-utils libnss-mdns ..."
  apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq avahi-daemon avahi-utils libnss-mdns \
    || { say "ERROR: apt-get failed (internet?) - nothing changed"; exit 1; }
  mkdir -p "$(dirname "$DROPIN")"
  printf '[Resolve]\n# avahi answers mDNS on this printer (tools/arco-mdns.sh)\nMulticastDNS=no\n' > "$DROPIN"
  mkdir -p "$(dirname "$SERVICE")"
  cat > "$SERVICE" <<'EOF'
<?xml version="1.0" standalone='no'?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">Arco Unbound (%h)</name>
  <service>
    <type>_http._tcp</type>
    <port>80</port>
  </service>
</service-group>
EOF
  systemctl restart systemd-resolved
  systemctl enable --now avahi-daemon
  say "done. arcoscreen notices avahi within a minute and hands its extra names over"
  do_status
}

do_uninstall() {
  need_root
  systemctl disable --now avahi-daemon avahi-daemon.socket 2>/dev/null
  rm -f "$DROPIN" "$SERVICE"
  systemctl restart systemd-resolved
  say "avahi stopped (packages kept: apt-get remove avahi-daemon avahi-utils libnss-mdns removes them)"
}

do_status() {
  if systemctl is-active --quiet avahi-daemon 2>/dev/null; then echo "avahi-daemon: running"; else echo "avahi-daemon: not running"; fi
  if [ -f "$DROPIN" ]; then echo "systemd-resolved mDNS: off (avahi answers)"; else echo "systemd-resolved mDNS: on"; fi
  echo "host name: $(hostname).local"
  if command -v avahi-browse >/dev/null && systemctl is-active --quiet avahi-daemon; then
    echo "published addresses (this host):"
    pgrep -a avahi-publish | sed 's/^/  /' || echo "  (none from arcoscreen)"
  fi
}

case "${1:-status}" in
  install) do_install ;;
  uninstall) do_uninstall ;;
  status) do_status ;;
  *) sed -n 3,9p "$0"; exit 1 ;;
esac
