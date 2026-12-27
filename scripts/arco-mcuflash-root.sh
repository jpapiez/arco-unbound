#!/bin/bash
# arco-mcuflash-root.sh — the root half of flashing the MCUs from the display.
#
# The display host (arcoscreen) runs as the printer user, and that user needs a password for sudo, which a
# touch panel cannot type. So optimize-boot.sh installs a ROOT-OWNED COPY of this file as
# /usr/local/sbin/arco-mcuflash, plus a sudoers rule that lets the printer user run exactly that copy
# without a password (decided 2026-11-13). Everything else of the flash -- building the
# firmware, the F407's DFU write (a udev rule gives the dialout group the DFU device), Katapult and the
# toolhead over /dev/ttyS0 -- runs as the printer user and needs no root.
#
# Only fixed operations, no arguments passed through: what the copy can do is what is written here.
#   klipper-stop        stop klipper.service (frees the MCU serial ports)
#   klipper-start       start klipper.service
#   host-mcu-install    install <home>/klipper/out/klipper.elf as /usr/local/bin/klipper_mcu, write the
#                       klipper-mcu unit (without -r: realtime scheduling fails on this kernel), restart it
#
# The host MCU runs as root by Klipper's design, so this hands a binary the printer user built to root --
# the same trust Klipper's own `make flash` asks for with sudo, and the reason the rule names this file only.
set -u
op="${1:-}"
# the printer user: whoever called us through sudo (the kit's user), never root's own home
user="${SUDO_USER:-mks}"
[ "$user" = root ] && user=mks
home="$(getent passwd "$user" | cut -d: -f6)"
[ -n "$home" ] || { echo "arco-mcuflash: no home for $user" >&2; exit 2; }
UNIT=/etc/systemd/system/klipper-mcu.service

host_unit(){
  cat <<'EOF'
# written by arco-mcuflash (Arco Unbound): Klipper's own unit without -r (realtime scheduling fails here)
[Unit]
Description=Starts the MCU Linux firmware for klipper on startup
Documentation=https://www.klipper3d.org/RPi_microcontroller.html
Before=klipper.service
ConditionFileIsExecutable=/usr/local/bin/klipper_mcu

[Install]
WantedBy=multi-user.target

[Service]
Type=simple
Environment=KLIPPER_HOST_MCU_SERIAL=/tmp/klipper_host_mcu
RemainAfterExit=yes
ExecStart=/usr/local/bin/klipper_mcu -I ${KLIPPER_HOST_MCU_SERIAL}
ExecStop=sh -c 'echo "FORCE_SHUTDOWN" > ${KLIPPER_HOST_MCU_SERIAL}'
ExecStop=sleep 1
TimeoutStopSec=2
Restart=always
RestartSec=5
EOF
}

case "$op" in
  klipper-stop)
    systemctl stop klipper ;;
  klipper-start)
    systemctl start klipper ;;
  host-mcu-install)
    elf="$home/klipper/out/klipper.elf"
    # a regular file the user built, and an ELF -- not a symlink pointing somewhere else
    if [ -L "$elf" ] || [ ! -f "$elf" ] || [ "$(head -c 4 "$elf" | od -An -c | tr -d ' ')" != '177ELF' ]; then
      echo "arco-mcuflash: $elf is missing or not an ELF binary" >&2; exit 1
    fi
    if ! install -m 755 "$elf" /usr/local/bin/klipper_mcu.new \
       || ! mv -f /usr/local/bin/klipper_mcu.new /usr/local/bin/klipper_mcu; then
      echo "arco-mcuflash: could not install klipper_mcu" >&2; exit 1
    fi
    # Every step counts (2026-11-30): a failed restart used to end in `sync` and exit 0, and the display then
    # judged the flash by the version of the host MCU that was still running from before.
    if ! host_unit | cmp -s - "$UNIT"; then
      if ! { host_unit > "$UNIT" && chmod 644 "$UNIT"; } || ! systemctl daemon-reload; then
        echo "arco-mcuflash: could not write $UNIT" >&2; exit 1
      fi
    fi
    if ! systemctl enable klipper-mcu >/dev/null 2>&1; then
      echo "arco-mcuflash: could not enable klipper-mcu" >&2; exit 1
    fi
    if ! systemctl restart klipper-mcu; then
      echo "arco-mcuflash: klipper-mcu did not restart (systemctl status klipper-mcu)" >&2; exit 1
    fi
    sync ;;
  *)
    echo "usage: arco-mcuflash klipper-stop|klipper-start|host-mcu-install" >&2; exit 2 ;;
esac
