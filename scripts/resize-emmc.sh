#!/bin/bash
# resize-emmc.sh — grow the root filesystem to fill the whole eMMC.
# Needed after writing a SHRUNK image to a larger/different card (the rootfs stays small
# otherwise). Safe to run anytime: if it's already at full size, it just reports "nothing to do".
#
# The result is measured, not assumed (2026-11-30). Every failure of growpart used to read as "already at max",
# and the first start threw the output away, so a printer on a large module could run on the image's small
# partition for good without a word. Now:
#   * growpart's NOCHANGE (exit 1 with that word) is "already at its full size"; any other failure is a failure
#   * afterwards the partition must end near the end of the disk, and the filesystem must fill the partition
#     (RESIZE_TOL each); a mismatch is a failure
#   * a failure leaves the marker RESIZE_PENDING and ends non-zero; a verified result removes it
#   * --if-pending runs only while that marker is there: arco-wifi-rearm.sh calls it at every boot, so a failed
#     resize is retried on its own, without keeping the first start (Wi-Fi, display setup) waiting for it
set -e

# ARCO_RESIZE_PENDING and ARCO_SYS_BLOCK only exist for the tests.
RESIZE_PENDING="${ARCO_RESIZE_PENDING:-/var/lib/arco-unbound/resize-pending}"
SYSBLOCK="${ARCO_SYS_BLOCK:-/sys/class/block}"
RESIZE_TOL=32768                                  # 512-byte sectors = 16 MiB (GPT backup, alignment, last group)

if [ "${1:-}" = --if-pending ] && [ ! -e "$RESIZE_PENDING" ]; then
  exit 0
fi

# detect root device + partition automatically
ROOTPART=$(findmnt -no SOURCE /)               # e.g. /dev/mmcblk1p2
DISK="/dev/$(lsblk -no PKNAME "$ROOTPART")"    # e.g. /dev/mmcblk1
PARTNUM=$(echo "$ROOTPART" | grep -oE '[0-9]+$')

echo "root fs:   $ROOTPART"
echo "disk:      $DISK   (partition $PARTNUM)"
echo "before:"; df -h / | tail -1
echo

# growpart comes from cloud-guest-utils. It is NOT installed from here: this runs at the first start
# (arco-firstrun.sh), which downloads nothing -- often there is no network yet, and an apt run there would
# hang or half-install. Without growpart the step is skipped and says so; the printer works on the smaller
# filesystem, and running this again after installing the package grows it.
if ! command -v growpart >/dev/null 2>&1; then
  msg="growpart is missing (package cloud-guest-utils) -- the filesystem was NOT grown; nothing was downloaded. To grow it: sudo apt install cloud-guest-utils, then run this again."
  echo "$msg" >&2
  logger -t arco-resize-emmc "$msg" 2>/dev/null || true
  exit 0
fi

# From here on every way out that is not a verified result leaves the marker (set -e included).
RESIZE_OK=0
fail(){
  echo "!! $*" >&2
  logger -t arco-resize-emmc "resize failed: $*" 2>/dev/null || true
  exit 1
}
on_exit(){
  if [ "$RESIZE_OK" = 1 ]; then
    sudo rm -f "$RESIZE_PENDING" 2>/dev/null || true
  else
    sudo install -D -m644 /dev/null "$RESIZE_PENDING" 2>/dev/null || true
    echo "!! the root filesystem is not at its full size -- tried again at the next boot ($RESIZE_PENDING)" >&2
  fi
}
trap on_exit EXIT

echo ">> growing partition..."
if gp=$(sudo growpart "$DISK" "$PARTNUM" 2>&1); then
  echo "$gp"
else
  gprc=$?
  echo "$gp"
  if [ "$gprc" = 1 ] && printf '%s\n' "$gp" | grep -q '^NOCHANGE'; then
    echo "  (growpart: the partition is already at its full size)"
  else
    fail "growpart failed (exit $gprc)"
  fi
fi
echo ">> resizing filesystem..."
sudo resize2fs "$ROOTPART" || fail "resize2fs failed"

# --- the result, measured ---------------------------------------------------------------------------------------
num(){ case "$1" in ''|*[!0-9]*) return 1 ;; esac; }
pname=$(basename "$ROOTPART"); dname=$(basename "$DISK")
disk_sz=$(cat "$SYSBLOCK/$dname/size" 2>/dev/null || true)
p_start=$(cat "$SYSBLOCK/$pname/start" 2>/dev/null || true)
p_sz=$(cat "$SYSBLOCK/$pname/size" 2>/dev/null || true)
fs_sz=$(sudo dumpe2fs -h "$ROOTPART" 2>/dev/null \
        | awk -F: '/^Block count/ {c = $2 + 0} /^Block size/ {s = $2 + 0} END {if (c && s) printf "%d", c * s / 512}' \
        || true)
num "$disk_sz" && num "$p_start" && num "$p_sz" && num "$fs_sz" \
  || fail "could not read the sizes to check the result (disk '$disk_sz', partition '$p_start'+'$p_sz', filesystem '$fs_sz')"
gap=$((disk_sz - p_start - p_sz))
[ "$gap" -le "$RESIZE_TOL" ] || fail "the partition ends $((gap / 2048)) MiB before the end of the disk"
short=$((p_sz - fs_sz))
[ "$short" -le "$RESIZE_TOL" ] || fail "the filesystem is $((short / 2048)) MiB smaller than its partition"
RESIZE_OK=1

echo
echo "after:"; df -h / | tail -1
echo "Done."
