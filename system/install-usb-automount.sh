#!/bin/bash
# install-usb-automount.sh — install the Arco Unbound USB automount.
#
# Drops a udev rule + systemd template unit + mount helper so an inserted USB stick is
# mounted at ~mks/printer_data/gcodes/USB: its print files then show up in Mainsail, Fluidd
# and the display's file list, and backups and setup seeds (Wi-Fi) can be read from and
# written to it. armbian-mkspi has no automount of its own, so without this an inserted
# stick is never seen.
#
# Run as root. Idempotent — safe to re-run.
set -e
src=$(cd "$(dirname "$0")" && pwd)

install -Dm755 "$src/arco-usb-mount"              /usr/local/bin/arco-usb-mount
install -Dm644 "$src/arco-usb-mount@.service"     /etc/systemd/system/arco-usb-mount@.service
install -Dm644 "$src/99-arco-usb-automount.rules" /etc/udev/rules.d/99-arco-usb-automount.rules

systemctl daemon-reload
udevadm control --reload-rules
echo "arco-usb-automount installed."

# Pick up a stick that is already inserted, so the user need not re-plug after install.
dev=$(lsblk -lno NAME,TYPE 2>/dev/null | awk '$2=="part"{print $1}' | grep -vE 'mmcblk|zram' | head -1)
if [ -n "$dev" ]; then
  umount /home/mks/printer_data/gcodes/USB 2>/dev/null || true
  udevadm trigger --action=add --sysname-match="$dev"
  udevadm settle
  echo "triggered already-inserted /dev/$dev"
fi
