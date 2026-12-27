#!/bin/bash
# install-unbound.sh — write the Arco Unbound image onto the internal eMMC from the RUNNING system (factory
# Buster, Arco Unleashed or Arco Unbound), image streamed from the external USB stick. No teardown.
# Two-phase: this driver ARMS the flash (verify + detect + confirm + embed params into a fresh initramfs +
# reboot); the actual write happens in the initramfs (arco-emmc-flash init-premount hook) where the eMMC is
# not yet the root filesystem. The same machinery backs the eMMC up to the stick and restores such a backup.
#
#   *** Proven end-to-end on real hardware (2026-07-10), but still ONE SHOT, NO NET: once the write has
#       begun, a failure needs a recovery that opens the printer: pull the eMMC + re-flash it on a PC (path B).
#       Before the write starts, pulling the USB stick + a power-cycle makes the flasher stand down. ***
#
# An arming holds for ONE boot. When that boot does not write (stick missing, checksum wrong, image too
# large) the system that was there starts again and a one-shot unit takes the arming back
# (install_autodisarm) -- a stick plugged in weeks later cannot overwrite the printer unasked. Since 2026-12-14 a
# marker on the stick (.arco-flash-<token>, stick_arm_token) binds the arming to that stick and that run as well.
#
# Usage:
#   sudo bash install-unbound.sh                  # menu: check / back up / install / cancel a pending one
#   sudo bash install-unbound.sh --arm            # verify + confirm + arm the initramfs flash + reboot
#   sudo bash install-unbound.sh --backup         # back THIS printer's eMMC up to the stick (read-only)
#   sudo bash install-unbound.sh --disarm         # remove a pending flash or backup + rebuild initramfs
#   sudo bash install-unbound.sh --check --image PATH   # is PATH restorable here? asks and writes nothing;
#                                                 # last line on success: CHECK OK image=.. target=.. raw=..
#   options: --image PATH  --usb DIR  --yes(skip the typed yes; discouraged)  --no-reboot
#
# The bare command used to mean "inspect, change nothing". It still does whenever there is nobody to
# ask -- no terminal, a pipe, --yes -- so nothing scripted changed. With a terminal it offers the menu
# instead, because the flags were the part people got wrong: --backup and --arm differ by one word and
# one of them cannot be undone. Picking from a list is NOT a confirmation: --arm shows ONE summary (disclaimer,
# target, image, Wi-Fi, "reboots at once") and asks for `yes` typed out in full -- that one answer is the consent
# and the start. The target is not typed: detect_emmc accepts nothing but the eMMC the running system boots from.
#
# --backup is the way back that is immediately in the owner's hands. Without a backup, going back to
# factory means asking the manufacturer's support and settling for a generic image instead of this
# printer's own state.
# Run --backup BEFORE flashing and the owner keeps their own restore image; restoring it later is the
# ordinary flash with --image.
# A backup of a factory printer is a copy of the factory system, licensed to that one owner: it stays on
# their stick and is never shared or redistributed.
#
# Standalone by design (a first migration runs on factory Buster with no kit) — no kit paths assumed.
set -uo pipefail

# ---- self-locating (the initramfs bits live next to this script) --------------------------------
SELFDIR="$(cd "$(dirname "$0")" && pwd)"
STATE_DIR="${ARCO_STATE_DIR:-/etc/arco-selfflash}"        # persistent arm params (also embedded into initramfs)
ITOOLS="${ARCO_INITRAMFS_DIR:-/etc/initramfs-tools}"      # initramfs-tools root (overridable for offline tests)
BOOTDIR="${ARCO_BOOT_DIR:-/boot}"                         # where the bootloader finds its ramdisk (same reason)
HOOK_SRC="$SELFDIR/initramfs/arco-emmc-flash.hook"
PREMOUNT_SRC="$SELFDIR/initramfs/arco-emmc-flash"
ART_SRC="$SELFDIR/initramfs/arco-tft-art.txt"            # the logo for the progress screen (optional)
TEST="${ARCO_SELFFLASH_TEST:-0}"              # 1 = relax HW gates so a loop device can stand in (offline test)
# Deliberately NOT matching Arco-Unbound*.img.gz: the flasher picks its image by that pattern and takes
# the first match, so a backup named like a release could be flashed instead of the release.
#
# The name carries WHICH SYSTEM was imaged, and that is not cosmetic. With one fixed name and a single
# .previous, an image of the original factory system -- which no download provides, and which support can
# only replace with a generic factory image -- was rotated out by the second routine backup taken
# afterwards and deleted by the third. Two ordinary backups destroyed the only way back. Rotation is per
# name, so a backup of this project can no longer displace a factory one; and the revert menu can label its
# candidates instead of asking the owner to remember.
# In the NAME, not a sidecar: a sidecar can be left behind when the file is copied to another stick,
# and then the image is anonymous again. The name travels with it.
# Both still begin with arco-emmc-backup, which is what the restore-detection tests match on, and the
# old plain name keeps working for sticks that already exist.
# Decided by the kit folder in the home of the person who runs it (sudo: SUDO_USER's). A root login shell (su -, a
# console login as root) has neither SUDO_USER nor the owner's HOME, and used to name the factory system on Arco Unbound
# (review 2026-12-14): the factory refusal was skipped and the backup got the factory name. With root's own home, every home
# under /home is looked at. ARCO_ROOT_HOME and ARCO_HOMES_DIR only exist for the tests.
kind_in_home(){                          # $1 = a home; prints the kind and returns 0 when it holds a kit
  [ -d "$1/arco-unbound/scripts" ]       && { echo unbound; return 0; }
  [ -f "$1/arco-unleashed/.kit-commit" ] && { echo unleashed; return 0; }
  [ -d "$1/arco-unleashed/scripts" ]     && { echo unleashed; return 0; }
  return 1
}
arco_system_kind(){                      # "stock" (factory Buster), "unbound" (this project) or "unleashed" (its predecessor)
  local home="" h
  [ -n "${SUDO_USER:-}" ] && home=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$home" ] || home="${HOME:-}"
  [ -n "$home" ] && kind_in_home "$home" && return
  if [ -z "$home" ] || [ "$home" = "${ARCO_ROOT_HOME:-/root}" ]; then
    for h in "${ARCO_HOMES_DIR:-/home}"/*/; do kind_in_home "${h%/}" && return; done
  fi
  echo stock
}
BACKUP_NAME="${ARCO_BACKUP_NAME:-arco-emmc-backup-$(arco_system_kind).img.gz}"

# ---- args ----------------------------------------------------------------------------------------
# Backups are split into parts of at most SPLITSZ so they fit FAT32, whose per-file ceiling is 4 GiB
# minus one byte. 3.7 GiB leaves 308 MiB of headroom for filesystem slack and for anyone who later
# moves the parts around. Overridable mainly so the split path can be exercised without first filling
# an eMMC with several gigabytes of junk: ARCO_BACKUP_SPLIT=400000000 turns any backup into a set.
SPLITSZ="${ARCO_BACKUP_SPLIT:-3972005888}"
# -1 is the default because this runs on a printer the owner must not switch off, and time is the cost
# that hurts. --small trades that: measured on an Arco, level 6 packs runs of zeros 4.5x tighter than
# level 1 (0.097% vs 0.436%) and costs about 40% more wall clock. Levels 2 and 3 are NOT worth offering
# -- they use the same fast deflate strategy as 1 and measured byte-identical on zeros.
GZLEVEL="${ARCO_BACKUP_GZIP:-1}"

MODE=inspect; MODE_EXPLICIT=0; IMG=""; USBDIR=""; ASSUME_YES=0; DO_REBOOT=1
while [ $# -gt 0 ]; do case "$1" in
  --arm)       MODE=arm;    MODE_EXPLICIT=1 ;;
  --backup)    MODE=backup; MODE_EXPLICIT=1 ;;
  --disarm)    MODE=disarm; MODE_EXPLICIT=1 ;;
  --check)     MODE=check;  MODE_EXPLICIT=1 ;;
  --image)     IMG="${2:?}"; shift ;;
  --usb)       USBDIR="${2:?}"; shift ;;
  --fast)      GZLEVEL=1 ;;
  --small)     GZLEVEL=6 ;;
  --yes)       ASSUME_YES=1 ;;
  --no-reboot) DO_REBOOT=0 ;;
  -h|--help)   grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "unknown arg: $1"; exit 2 ;;
esac; shift; done
[ "$MODE" = check ] && [ -z "$IMG" ] && { echo "--check needs --image PATH"; exit 2; }
case "$GZLEVEL" in [1-9]) : ;; *) GZLEVEL=1 ;; esac
case "$SPLITSZ" in ''|*[!0-9]*) SPLITSZ=3972005888 ;; esac
[ "$SPLITSZ" -lt 1048576 ] && SPLITSZ=1048576

die(){ echo "  ✗ $*" >&2; exit 1; }
note(){ echo "  · $*"; }
# Non-fatal, but must be seen: this script's failures are diagnosed from what the user reports back,
# so anything that explains a refusal has to reach the screen instead of being swallowed.
warn(){ echo "  ! $*" >&2; }
hr(){ printf '%s\n' "----------------------------------------------------------------------"; }
ask_yn(){ local a; read -rp "  $1 [y/n] " a; [ "$a" = y ] || [ "$a" = Y ] || [ "$a" = yes ]; }
# flash.conf and backup.conf are SOURCED by the initramfs, and the image and backup names go into them
# unquoted. A space, `$`, `;` or a backquote in a name would be run there as shell, so only names of
# letters, digits and . _ + - are armed; anything else is refused before something is written.
conf_name_ok(){ case "$1" in ''|*[!A-Za-z0-9._+-]*) return 1 ;; esac; return 0; }

# ---- which filesystems the INITRAMFS flasher can mount -------------------------------------------
# This shell can mount far more than the initramfs can, so "the stick mounted fine" proves nothing about
# what happens after the reboot. These two answer the only question that matters at arm time.
# Keep in step with initramfs/arco-emmc-flash{,.hook}: vfat and exfat are added there by name; ext* rides
# along because initramfs-tools always carries the root filesystem's driver.
fs_available(){   # can THIS kernel mount <fstype> at all — built-in, already loaded, or a module on disk?
  grep -qE "[[:space:]]$1\$" /proc/filesystems 2>/dev/null && return 0
  modinfo "$1" >/dev/null 2>&1
}
fs_flashable(){
  case "$1" in
    vfat|exfat|ext2|ext3|ext4) fs_available "$1" ;;
    *)                         return 1 ;;
  esac
}
fs_flashable_list(){
  local out='' f
  for f in vfat exfat ext4; do fs_flashable "$f" && out="${out:+$out, }$f"; done
  echo "${out:-vfat}"
}
# Empty/declined Wi-Fi -> confirm we fall through to the first-start setup (on the printer's display; the phone
# portal only when there is no working display), or abort
# BEFORE anything is armed. Never silently flash with no Wi-Fi: from Buster that would strand the printer
# (MCUs unflashed -> Klipper error blocks the display; no Wi-Fi -> no SSH).
# ---- keep the decision, not just say it -----------------------------------------------------------
# Every branch below narrates itself with note(), and all of it scrolls past during a flash and is gone
# at the reboot. Two owners in a row reported "no WiFi after flashing", and by then nothing on the
# machine or on the stick said WHICH of the four routes ran (no_wifi / wifi-seed / live capture / NM
# fallback) or why -- so the honest answer was that it could not be reconstructed. Saying it is not the
# same as keeping it.
#
# Appended to the stick, which the owner still has, and copied into printer_data/logs by
# apply-selfflash-seed.sh so UNBOUND_SUPPORT carries it. Never fatal: a stick that cannot be written must
# not stop a flash, so every failure here is swallowed.
WIFI_DECISION_LOG="${WIFI_DECISION_LOG:-/dev/null}"
# The group + outer 2>/dev/null is not decoration: a bare `>>` to an unwritable path makes BASH ITSELF
# print "No such file or directory", and a stray error on screen in the middle of writing an eMMC is
# what makes an owner pull the plug. The inner redirect cannot suppress its own failure.
wifi_log(){ { printf '%s  %s\n' "$(date -u '+%Y-%m-%d %H:%M:%SZ' 2>/dev/null)" "$*" >>"$WIFI_DECISION_LOG"; } 2>/dev/null || true; }

use_portal_or_die(){
  wifi_log "PORTAL: $1"
  note "wifi: $1"
  # 2026-11-27: the question used to name only the phone. The setup runs on the display; someone who did not
  # want a phone answered "n" and aborted an install that would have worked.
  local q="No Wi-Fi captured — set it up on the printer's display at the first start instead?"
  q="$q (a phone is needed only if the display does not work)"
  if [ "$ASSUME_YES" = 1 ] || ask_yn "$q"; then
    note "wifi: empty -> set it up at the first start on the printer's display; only if the"
    note "      display does not work, from a phone (join the Arco-Unbound-Setup network and pick yours)"
  else
    die "aborted before arming — nothing changed. Re-run with a correct
         wifi-seed.txt, or connect the printer to Wi-Fi first."
  fi
}
disclaimer(){ cat <<'EOF'

  Arco Unbound is an INDEPENDENT, community project — NOT developed,
  supported, sponsored, endorsed by, or affiliated with Phrozen Tech Co.,
  Ltd. or ThroughTek Co., Ltd. It contains no software of theirs and
  installs none. 'Phrozen' and 'Arco' are trademarks of their owners,
  used only to name the printer this runs on.

  Replacing the factory OS may VOID YOUR WARRANTY, and this overwrites
  the eMMC. A backup is OPTIONAL, BUT RECOMMENDED: if you may ever want
  the printer back as it is now, make an image of it before flashing:
      install-unbound.sh --backup
  Only that image brings back your installation with its settings and
  files, and it cannot be made once this flash has run. Without it you
  can only ask Phrozen's support for a plain factory image.

  Do NOT install KAOS on Arco Unbound: it is no longer supported and
  incompatible with the new scripts and the new software.
EOF
}
[ "$(id -u)" = 0 ] || die "run as root (sudo)."

# ---- 1) find the image on the external USB -------------------------------------------------------
find_image() {
  # A split backup has no file under the plain name, only PREFIX.001 and its siblings -- and the owner
  # will quite reasonably pass the plain name, because that is what the .sha256 is called and what every
  # message about it says. Accept either, and also accept being handed one of the parts, since tab
  # completion makes that the easiest thing to type.
  if [ -n "$IMG" ]; then
    case "$IMG" in
      *.[0-9][0-9][0-9]) [ -f "$IMG" ] && IMG="${IMG%.*}" ;;
    esac
    [ -f "$IMG" ] || [ -f "$IMG.001" ] || die "image not found: $IMG  (a split backup needs its .001 part beside the name)"
    note "image: as named with --image" >&2
    echo "$IMG"; return
  fi
  # WHICH stick first (2026-11-30). The search used to take the first directory in the list below that held
  # an image. With two sticks in, both carrying a valid set under the same name, the image came from
  # whichever was mounted first -- not from the stick the installer had been started from, and its own
  # checksum agreed, so nothing said so. Now the installer's own stick is searched first: --usb when given,
  # else the directory of the file the owner ran (ARCO_STICK_NAME, passed on by the stick edition, which
  # itself runs from a copy under ~/selfflash), else this script's directory. Another stick is taken only
  # when the own one holds no image, and only when it is the ONLY other one; two or more are listed and
  # refused, because picking one of them is exactly the guess that went wrong.
  local own="" d all n
  if [ -n "$USBDIR" ]; then own="$USBDIR"
  elif [ -n "${ARCO_STICK_NAME:-}" ]; then own="$(cd "$(dirname "$ARCO_STICK_NAME")" 2>/dev/null && pwd)"
  else own="$SELFDIR"
  fi
  if [ -n "$own" ] && all=$(images_in "$own") && [ -n "$all" ]; then
    note "image: from the installer's own stick ($own)" >&2
    pick_one_of "$all"; return
  fi
  local dirs=() others="" seen=" " key ownkey=""
  [ -n "$own" ] && ownkey=$(stat -Lc '%d:%i' "$own" 2>/dev/null)
  dirs+=(/root/printer_data/gcodes/USB /home/*/printer_data/gcodes/USB /media/* /mnt/* /run/media/*/*)
  for d in "${dirs[@]}"; do
    [ -d "$d" ] || continue
    all=$(images_in "$d") && [ -n "$all" ] || continue
    # one stick mounted twice (a bind mount, the Arco's USB folder) is one candidate, not two
    key=$(stat -Lc '%d:%i' "$d" 2>/dev/null)
    [ -n "$key" ] && [ "$key" = "$ownkey" ] && continue
    case "$seen" in *" ${key:-$d} "*) continue ;; esac
    seen="$seen${key:-$d} "
    others="$others$d
"
  done
  n=$(printf '%s' "$others" | grep -c .)
  if [ "$n" = 0 ]; then
    # (no apostrophe inside ${own:+...}: bash reads it as a quote there)
    die "no Arco-Unbound*.img.gz on the USB. Looked in: ${own:+$own (beside the installer) }${dirs[*]}
         Pass --image PATH to name one explicitly."
  fi
  if [ "$n" -gt 1 ]; then
    warn "no image beside the installer${own:+ ($own)}, and $n other sticks carry one:"
    printf '%s' "$others" | sed 's/^/        /' >&2
    die "refusing to guess which one is meant. Pass --image PATH (or --usb DIR), or run the
         installer from the stick that carries the image."
  fi
  d=$(printf '%s' "$others" | head -1)
  note "image: none beside the installer${own:+ ($own)}; taken from the only other stick with one ($d)" >&2
  pick_one_of "$(images_in "$d")"
}
images_in() {                    # the release images in one directory, one per line (nothing when none)
  # ls fails when one of the two patterns matches nothing; under pipefail that must not hide the other
  { ls -1 "$1"/Arco-Unbound*bookworm*.img.gz "$1"/Arco-Unbound*.img.gz 2>/dev/null || true; } | awk '!seen[$0]++'
}
pick_one_of() {
  # More than one candidate is how a stale leftover wins silently: the glob picks the first,
  # while the .sha256 beside it may describe a different file -- which then surfaces only as an
  # unexplained "sha256 MISMATCH" much later. Say it here, while the names are still on screen.
  local n; n=$(printf '%s\n' "$1" | wc -l)
  if [ "$n" -gt 1 ]; then
    warn "$n Arco-Unbound images on the USB — it should hold exactly ONE:"
    printf '%s\n' "$1" | sed 's/^/        /' >&2
    warn "using the first; delete the others and re-run if that is wrong."
  fi
  printf '%s\n' "$1" | head -1
}

# ---- one file, or a numbered set? -----------------------------------------------------------------
# A backup too large for FAT32 is written as PREFIX.001, .002, ... -- the same single gzip stream cut
# into pieces, so concatenating them reproduces the original file exactly. Everything from here on asks
# these four helpers instead of touching the path, which is what lets one code path verify, arm and
# restore both shapes. The glob is three digits so the shell sorts the parts and the .sha256/.rawsize
# sidecars cannot be swept in with them.
img_nparts_of(){ set -- "$1".[0-9][0-9][0-9]; if [ -f "$1" ]; then echo $#; else echo 0; fi; }
img_cat_of(){ if [ -f "$1" ]; then cat "$1"; else cat "$1".[0-9][0-9][0-9]; fi; }
img_size_of(){
  if [ -f "$1" ]; then wc -c < "$1" 2>/dev/null | tr -dc '0-9'; return; fi
  local p t=0 s
  for p in "$1".[0-9][0-9][0-9]; do
    [ -f "$p" ] || continue
    s=$(wc -c < "$p" 2>/dev/null | tr -dc '0-9'); t=$(( t + ${s:-0} ))
  done
  echo "$t"
}
# The gzip trailer lives at the very end of the STREAM, which for a set is the end of its last part.
img_tail4_of(){
  if [ -f "$1" ]; then tail -c 4 "$1" 2>/dev/null; return; fi
  set -- "$1".[0-9][0-9][0-9]
  [ -f "$1" ] || return 0
  shift $(( $# - 1 ))
  tail -c 4 "$1" 2>/dev/null
}

# ---- 2) verify checksum against the sidecar ------------------------------------------------------
# An owner hit this and all we got back was the words "sha256 MISMATCH". That was our own fault:
# `sha256sum -c` was run with its output thrown away, and it checks the filename written INSIDE the
# sidecar -- so a missing file, a renamed file and a genuinely corrupt file all failed identically,
# with nothing to tell them apart. Compare the hashes ourselves and name what is actually wrong.
verify_image() {
  local img="$1" sha="$1.sha256"
  [ -f "$sha" ] || die "missing checksum sidecar: $sha  (refusing to flash unverified image)"

  # First field of the sidecar = expected hash, rest = the name it was written for. Tolerate both
  # sha256sum spellings: "<hash>  <name>" (text) and "<hash> *<name>" (binary).
  #
  # TWO SHAPES, one reader. A single-file sidecar is the ordinary "<hash>  <name>" line. A split set's
  # sidecar carries one line per PART -- so that `sha256sum -c` works on it and names the bad part -- and
  # the hash of the whole stream in a marked comment, because that hash describes a file that does not
  # exist on disk. Read the marker when it is there, the first real line when it is not.
  #
  # The comment-skipping is not cosmetic: the first attempt at this took line 1 unconditionally, read
  # "#", stripped it to nothing and refused a healthy backup as "not a sha256 line". Found by the first
  # real restore against a split set.
  local want name
  want=$(awk '/^[ 	]*#[ 	]*arco-stream-sha256:/ {print $3; exit}
              /^[ 	]*#/ {next}
              NF {print $1; exit}' "$sha" | tr -dc '0-9a-fA-F')
  # Only meaningful for a single file; for a set the first real line names a part, not the image, and
  # warning about that would be noise on every split restore.
  name=$(awk '/^[ 	]*#[ 	]*arco-stream-sha256:/ {exit}
              /^[ 	]*#/ {next}
              NF {sub(/^[^ ]+[ ]+[*]?/, ""); print; exit}' "$sha")
  [ ${#want} -eq 64 ] || die "checksum sidecar is not a sha256 line: $sha"

  if [ -n "$name" ] && [ "$name" != "$(basename "$img")" ]; then
    warn "the sidecar was written for '$name', but the image found is '$(basename "$img")'."
    warn "comparing by content anyway — a name mismatch is not corruption."
  fi

  # Cheap structural check FIRST. Hashing 1.5 GB off a USB stick takes minutes, and the overwhelmingly
  # common failure -- an incomplete copy -- can be caught in milliseconds instead: a gzip file ends in a
  # 4-byte little-endian ISIZE (uncompressed size mod 2^32), and we ship that size in the .rawsize
  # sidecar. If the tail does not agree, the file is truncated or damaged at the end and there is no
  # point reading all of it. This also tells the two failure classes apart, which the hash alone cannot:
  # a short file is a copy problem, a full-length file with a wrong hash is flipped bits or a different
  # image. Skipped silently when .rawsize is absent -- it is an optimisation, never a new requirement.
  local size; size=$(img_size_of "$img")
  local raw=""; [ -f "$img.rawsize" ] && raw=$(tr -dc '0-9' < "$img.rawsize")
  local trailer_checked=0          # only then may the mismatch message claim the file is whole
  if [ -n "$raw" ]; then
    local b0 b1 b2 b3 isize
    read -r b0 b1 b2 b3 <<EOF
$(img_tail4_of "$img" | od -An -tu1)
EOF
    if [ -n "$b3" ]; then
      isize=$(( b0 + b1 * 256 + b2 * 65536 + b3 * 16777216 ))
      trailer_checked=1
      if [ "$isize" -ne $(( raw % 4294967296 )) ]; then
        printf '\n' >&2
        warn "the image file is INCOMPLETE or damaged — refusing to flash."
        warn "  It does not end the way a complete copy ends: that carries a"
        warn "  final marker for $(( raw % 4294967296 )) bytes of content, this one carries $isize."
        warn "  size on the stick: ${size:-unknown} bytes"
        printf '\n' >&2
        warn "This is almost always an interrupted copy: the stick was pulled,"
        warn "or Windows was still flushing its cache. Copy it again and eject"
        warn "properly (\"Safely Remove Hardware\") before unplugging it — then re-run."
        die "aborting before touching the eMMC."
      fi
    fi
  fi

  note "verifying sha256 of ${img##*/} — reads all of it, a few minutes ..."
  local have; have=$(img_cat_of "$img" 2>/dev/null | sha256sum 2>/dev/null | awk '{print $1}')
  [ -n "$have" ] || die "could not read $img to hash it — bad USB stick or unreadable file."

  if [ "$have" != "$want" ]; then
    printf '\n' >&2
    warn "sha256 MISMATCH — refusing to flash."
    warn "  expected (sidecar): $want"
    warn "  actual   (on USB) : $have"
    warn "  size on the stick : ${size:-unknown} bytes"
    printf '\n' >&2
    if [ "$trailer_checked" = 1 ]; then
      warn "The file is NOT truncated: its gzip trailer matches the expected"
      warn "size, so the bytes themselves differ. Most likely one of:"
    else
      warn "There was no .rawsize sidecar to check the length against, so a"
      warn "truncated copy cannot be ruled out. Most likely one of:"
    fi
    warn "  * image and .sha256 are from different releases (copy BOTH);"
    warn "  * the stick still holds an older image (see the warning above);"
    warn "  * the download was damaged — check the .zip on your PC first:"
    warn "      Windows:  certutil -hashfile <image> SHA256"
    warn "      Linux:    sha256sum -c <image>.sha256"
    warn "    if the PC copy is wrong, download again; if it is correct but"
    warn "    the stick's is not, the stick or port is faulty — try another."
    warn "  * the stick is on a USB HUB. Plug it straight into the printer."
    warn "    A hub is the most common cause of a file that copies fine and"
    warn "    then reads back different."
    warn "If the log also shows CRC or I/O errors, stop swapping settings: that"
    warn "is the stick itself failing, or one this printer cannot drive. Use a"
    warn "different one — preferably USB 2.0 and plainly branded."
    warn "Fix: delete the image and .sha256 from the stick, copy both, re-run."
    die "aborting before touching the eMMC."
  fi
  note "checksum OK ✓"
}

# ---- 3) detect the internal eMMC + refuse anything else ------------------------------------------
# eMMC = the block device backing '/', which must be a non-removable mmcblk with boot0/boot1 siblings.
parent_disk() {  # partition -> its parent whole-disk device (mmcblk1p2 -> /dev/mmcblk1, sda1 -> /dev/sda)
  local src="$1" base
  [ -n "$src" ] || return 1
  base=$(lsblk -no pkname "$src" 2>/dev/null | head -1)
  [ -n "$base" ] || base=$(basename "$src" | sed -E 's/p?[0-9]+$//')   # fallback if lsblk lacks pkname
  [ -n "$base" ] && echo "/dev/$base"
}
usb_device_of() {  # underlying whole-disk device holding a path (image or directory)
  # Called with BOTH shapes: an image path, and the USB directory itself. So resolve the nearest path
  # that actually exists, rather than always reaching for the parent.
  #
  # A split backup has no file under its base name, and `findmnt --target` on a path that does not exist
  # returns nothing. An empty answer is not harmless here: the same-device guard is written as
  # `[ -n "$imgdev" ] && ...`, so it would quietly skip itself -- switching off the check that stops
  # someone flashing from an image sitting on the eMMC, for exactly the backups that need it.
  #
  # Reaching for the parent unconditionally fixed that and broke the other caller: find_usb_dir passes a
  # DIRECTORY, whose parent is on the eMMC, so every stick was rejected as "that is the eMMC itself" and
  # --backup reported no writable USB at all. One helper, two kinds of argument -- test both.
  local p="$1"
  [ -e "$p" ] || p="$(dirname "$p")"
  parent_disk "$(findmnt -no SOURCE --target "$p" 2>/dev/null)"
}
detect_emmc() {
  local rootsrc dev base
  rootsrc=$(findmnt -no SOURCE / 2>/dev/null) || die "cannot resolve root device"
  dev="$(parent_disk "$rootsrc")"; base="$(basename "$dev")"
  [ -b "$dev" ] || die "root device '$dev' is not a block device"
  if [ "$TEST" = 1 ]; then echo "$dev"; return; fi        # offline test: skip HW hallmarks
  case "$base" in mmcblk*) : ;; *) die "root '$dev' is not an mmc device — refusing (unexpected layout)";; esac
  [ -e "/dev/${base}boot0" ] || die "'$dev' has no boot0 partition — not an eMMC. Refusing."
  [ "$(cat "/sys/block/$base/removable" 2>/dev/null)" = 0 ] || die "'$dev' is removable — that's SD/USB, not the eMMC. Refusing."
  echo "$dev"
}

# ---- the package manifest, when there is one -----------------------------------------------------
# <image>.manifest beside the image (2026-11-30), written by the package build. Plain KEY=value lines, read as
# text and never sourced; unknown keys and # comments are skipped, every key is optional:
#   BUILD_COMMIT=<7-40 hex digits, optionally -dirty>   shown, nothing else
#   IMAGE_SHA256=<64 hex>        must equal the hash in <image>.sha256 (for a split set: its stream hash)
#   RAW_SIZE=<bytes>             must equal <image>.rawsize; stands in for it when that is missing
#   DISPLAY_VERSION=<version>    the display firmware in the image; wins over a .display-version that disagrees
#   DISPLAY_TFT_SHA256=<64 hex>  that firmware file's hash, compared with the kit's file on this printer
# It sits on the same stick as what it describes, so it proves consistency, not origin: image, sidecars and
# manifest from different builds, or a damaged copy, are refused before anything is decided from them. A field
# that is present but malformed is a damaged manifest and refused as well. Without a manifest nothing changes.
MF_COMMIT="" MF_SHA="" MF_RAW="" MF_DV="" MF_TFT=""
mf_field() { sed -n "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*//p" "$1" 2>/dev/null | head -1 | tr -d '\r' | sed 's/[[:space:]]*$//'; }
read_manifest() {
  local img="$1" mf="$1.manifest" want raw
  MF_COMMIT="" MF_SHA="" MF_RAW="" MF_DV="" MF_TFT=""
  [ -f "$mf" ] || return 0
  MF_COMMIT=$(mf_field "$mf" BUILD_COMMIT); MF_SHA=$(mf_field "$mf" IMAGE_SHA256); MF_RAW=$(mf_field "$mf" RAW_SIZE)
  MF_DV=$(mf_field "$mf" DISPLAY_VERSION); MF_TFT=$(mf_field "$mf" DISPLAY_TFT_SHA256)
  local bad=""
  [ -z "$MF_COMMIT" ] || printf '%s' "$MF_COMMIT" | grep -qxE '[0-9a-f]{7,40}(-dirty)?' || bad="$bad BUILD_COMMIT"
  [ -z "$MF_SHA" ]    || printf '%s' "$MF_SHA" | grep -qxE '[0-9a-fA-F]{64}' || bad="$bad IMAGE_SHA256"
  [ -z "$MF_RAW" ]    || printf '%s' "$MF_RAW" | grep -qxE '[1-9][0-9]{0,18}' || bad="$bad RAW_SIZE"
  [ -z "$MF_DV" ]     || version_ok "$MF_DV" || bad="$bad DISPLAY_VERSION"
  [ -z "$MF_TFT" ]    || printf '%s' "$MF_TFT" | grep -qxE '[0-9a-fA-F]{64}' || bad="$bad DISPLAY_TFT_SHA256"
  [ -z "$bad" ] || die "the manifest ${mf##*/} is damaged (malformed:$bad) — copy the package to the stick again."
  MF_SHA=$(printf '%s' "$MF_SHA" | tr 'A-F' 'a-f'); MF_TFT=$(printf '%s' "$MF_TFT" | tr 'A-F' 'a-f')
  if [ -n "$MF_SHA" ] && [ -f "$img.sha256" ]; then
    want=$(awk '/^[ 	]*#[ 	]*arco-stream-sha256:/ {print $3; exit}
                /^[ 	]*#/ {next}
                NF {print $1; exit}' "$img.sha256" | tr -dc '0-9a-fA-F' | tr 'A-F' 'a-f')
    [ "$want" = "$MF_SHA" ] || die "${img##*/}.sha256 and the manifest name different images — image and
         sidecars are not from the same package. Copy the whole package again."
  fi
  if [ -n "$MF_RAW" ]; then
    raw=$(tr -dc '0-9' 2>/dev/null < "$img.rawsize")
    [ -z "$raw" ] || [ "$raw" = "$MF_RAW" ] || die "${img##*/}.rawsize ($raw) and the manifest ($MF_RAW) disagree —
         image and sidecars are not from the same package. Copy the whole package again."
    IMG_RAW="$MF_RAW"; IMG_RAW_SRC="manifest"
  fi
  note "manifest: ${mf##*/}${MF_COMMIT:+, build $MF_COMMIT} — consistent with the image's sidecars"
}

# ---- shared: assemble + show the plan ------------------------------------------------------------
plan() {
  plan_source_target
  # Twice on purpose (2026-11-30): with a .rawsize the answer costs a millisecond and comes before the
  # minutes of hashing; without one it has to unpack the whole image, and a truncated copy is better
  # explained by the checksum's message than by a decompressor giving up.
  fits_target "$IMG" "$EMMC" quick
  verify_image "$IMG"
  fits_target "$IMG" "$EMMC"
}
# The image, the stick it is on and the eMMC it would go to -- everything plan() and --check share.
# `|| exit 1`: a die inside $(find_image) ends only that subshell, and the run used to go on with an empty
# image name (2026-11-30); the reason is already on stderr.
plan_source_target() {
  IMG="$(find_image)" || exit 1; note "image : $IMG"
  conf_name_ok "$(basename "$IMG")" || die "the image name '$(basename "$IMG")' has characters the flasher cannot take.
         Rename the file (and its .sha256 / .rawsize beside it) to letters, digits and . _ + - only."
  read_manifest "$IMG"
  local imgdev; imgdev="$(usb_device_of "$IMG")"; note "source USB device: ${imgdev:-?}"
  # The initramfs must be able to mount the stick this image sits on, and it can mount far less than this
  # shell can. Buster in particular mounts exFAT through FUSE in userspace, which does not exist in an
  # initramfs at all -- so the stick reads perfectly here and is simply absent after the reboot. Refuse
  # now, where it is a sentence, rather than after a reboot into a flasher that finds nothing.
  local imgfs; imgfs=$(findmnt -no FSTYPE --target "$(dirname "$IMG")" 2>/dev/null)
  if [ -n "$imgfs" ] && ! fs_flashable "$imgfs"; then
    warn "the image is on a $imgfs filesystem, which the initramfs flasher cannot mount"
    warn "(it can do: $(fs_flashable_list))."
    die "move the image to a stick it can read, then re-run — nothing was changed."
  fi
  EMMC="$(detect_emmc)" || die "could not identify the internal eMMC (see the message above)."
  note "target eMMC     : $EMMC  ($(cat "/sys/block/$(basename "$EMMC")/size" 2>/dev/null | awk '{printf "%.1f GB", $1*512/1e9}'))"
  [ -n "$imgdev" ] && [ "$imgdev" = "$EMMC" ] && die "source and target are the SAME device — the image must live on the external USB, not the eMMC."
  return 0
}

# ---- --check: is this image restorable here? Asks nothing, writes nothing (2026-11-30) -----------------
# For the way back to the original system (scripts/_arco-lib.sh), which wants the answer before it offers
# anything: the same checks as an arming, plus the one an arming leaves to the initramfs -- the whole
# stream unpacked once, which proves it decompresses to its end and gives the real size in the same read.
# No disclaimer, no question, nothing in STATE_DIR, the initramfs tools, the unit directory or on the stick.
# Exit 0 restorable, 1 refused (the reason on stderr), 2 usage. The last line on stdout, on success only:
#   CHECK OK image=<basename> target=<device> raw=<bytes>
check_image() {
  local raw side
  plan_source_target
  fits_target "$IMG" "$EMMC" quick
  verify_image "$IMG"
  note "unpacking the whole image once: does it decompress to its end, and to how many bytes ..."
  raw=$(img_unpacked_size_of "$IMG") || die "${IMG##*/} does not unpack as a complete gzip stream — not restorable as it is."
  side=$(tr -dc '0-9' 2>/dev/null < "$IMG.rawsize")
  [ -z "$side" ] || [ "$side" = "$raw" ] || die "${IMG##*/} unpacks to $raw bytes, its .rawsize says $side — not restorable as it is."
  [ -z "$MF_RAW" ] || [ "$MF_RAW" = "$raw" ] || die "${IMG##*/} unpacks to $raw bytes, its manifest says $MF_RAW — not restorable as it is."
  IMG_RAW="$raw"; IMG_RAW_SRC=measured
  fits_target "$IMG" "$EMMC"
  echo "CHECK OK image=$(basename "$IMG") target=$EMMC raw=$raw"
}

# Does the image even fit? Nothing used to ask. It never bit, because the released image is 5.5 GB and
# the smallest eMMC an Arco ships with is 8 GB -- but the margin is luck, not a check, and the failure
# mode is the worst one this tool has: dd fills the device, hits ENOSPC and stops, and what is left is a
# half-written eMMC. That happens AFTER the point of no return, so the printer needs path B (open it up,
# pull the eMMC) to come back. The one thing worth spending a millisecond on is making sure we never
# start a write that cannot finish.
# It matters more now that images can also be BACKED UP from a printer: an image taken from a machine
# with a retrofitted 32 GB eMMC can never be written to a factory 8 GB one, and nothing about the file
# says so.
# .rawsize is the uncompressed length. It used to be the ONLY source, and without it the check was skipped
# here and -- ARCO_IMG_RAW=0 -- again in the initramfs: an image too large for this eMMC was refused with
# its sidecar and armed without it (audit 2026-11-30). Without the sidecar the image is now unpacked once
# and counted. Not the gzip trailer: it holds the size modulo 4 GiB, and every image of ours is larger.
# An image whose size cannot be established is refused, never written. The answer goes into IMG_RAW, which
# arm() hands to the initramfs, so the check after the restart has a number too.
# $3 = quick: the sidecar only; plan() asks again, without it, once the checksum has been verified.
#
# WHAT THIS CHECK IS WORTH (2026-11-30). A size from .rawsize or from the manifest is a number written beside
# the image, and the gzip trailer that verify_image compares it with holds the size only modulo 4 GiB: an image
# that unpacks to 9 GiB, with a correct .sha256 and 5 GiB in .rawsize, passed here for an 8 GB eMMC. So with a
# sidecar this is an early refusal of what is plainly too large, nothing more, and the output says so
# (IMG_RAW_SRC). The binding check is the initramfs's: before it writes anything it unpacks the whole image,
# and refuses when the real size differs from ARCO_IMG_RAW or exceeds the eMMC. Only a size measured here
# (no sidecar) is called verified. Measuring every time would add minutes on a 5.5 GB image and a quarter of
# an hour on a 31 GB backup -- for a check the initramfs makes anyway, at the one moment it is binding.
IMG_RAW="" IMG_RAW_SRC=""
size_claim() {                    # what is known about the size, and how -- never more than that
  local gb="$(( IMG_RAW / 1000000000 )).$(( IMG_RAW / 100000000 % 10 )) GB"
  if [ "$IMG_RAW_SRC" = measured ]; then
    echo "$gb unpacked, measured by unpacking the whole image"
  else
    echo "$gb unpacked according to the $IMG_RAW_SRC (not verified yet: the flasher unpacks the whole image after the restart and refuses before writing if the real size differs or does not fit)"
  fi
}
img_unpacked_size_of() {          # bytes the gzip stream unpacks to; fails when it does not unpack to its end
  local n rc
  n=$(img_cat_of "$1" 2>/dev/null | gzip -dc 2>/dev/null | wc -c
      rc="${PIPESTATUS[0]} ${PIPESTATUS[1]}"; case "$rc" in "0 0"|"0 2") exit 0 ;; *) exit 1 ;; esac) || return 1
  n=$(printf '%s' "$n" | tr -dc '0-9')
  [ -n "$n" ] && [ "$n" -gt 0 ] || return 1
  echo "$n"
}
fits_target() {
  local img="$1" dev="$2" raw="" devsz
  [ -n "$IMG_RAW" ] && raw="$IMG_RAW"
  if [ -z "$raw" ] && [ -f "$img.rawsize" ]; then
    raw=$(tr -dc '0-9' < "$img.rawsize"); [ -n "$raw" ] && IMG_RAW_SRC=".rawsize"
  fi
  if [ -z "$raw" ]; then
    [ "${3:-}" = quick ] && return 0
    note "no .rawsize beside the image — unpacking it once to measure its size (a few minutes) ..."
    raw=$(img_unpacked_size_of "$img") || die "the unpacked size of ${img##*/} cannot be established: it does not
         unpack as a complete gzip image. Refusing to flash an image of unknown size —
         copy it again (with its .rawsize, if it came with one) and re-run."
    IMG_RAW_SRC=measured
    note "unpacked size: $raw bytes"
  fi
  IMG_RAW="$raw"
  devsz=$(cat "/sys/block/$(basename "$dev")/size" 2>/dev/null | tr -dc '0-9')
  [ -n "$devsz" ] && [ "$devsz" -gt 0 ] || die "cannot read the size of $dev, so whether the image fits is unknown — refusing to flash."
  devsz=$(( devsz * 512 ))
  if [ "$raw" -le "$devsz" ]; then
    [ "${3:-}" = quick ] || note "size: $(size_claim) — fits the $(( devsz / 1000000000 )).$(( devsz / 100000000 % 10 )) GB of $dev"
    return 0
  fi
  printf '\n' >&2
  warn "this image does NOT fit the eMMC in this printer — refusing to flash."
  warn "  image needs : $raw bytes ($(( raw / 1000000000 )).$(( raw / 100000000 % 10 )) GB uncompressed)"
  warn "  $dev holds  : $devsz bytes ($(( devsz / 1000000000 )).$(( devsz / 100000000 % 10 )) GB)"
  printf '\n' >&2
  warn "Writing it anyway would fill the eMMC and stop part-way, leaving a"
  warn "printer that only opening it and pulling the eMMC can recover."
  warn "If this backup came from another printer, that one has a larger eMMC."
  die "aborting before touching the eMMC."
}

# ---- resolve WiFi + always suppress our captive portal (written to the USB for firstrun) -----------
# Precedence: no_wifi.txt > wifi-seed.txt > live capture > empty. Live capture scans BOTH wpa configs
# (wpa_supplicant-wlan0.conf AND the generic wpa_supplicant.conf) — factory Buster and some Bookworm setups
# point the wpa service at the generic file, others at the per-iface one. NM = defensive fallback.
# Consistent header (matches the new image: short ctrl_interface + country) + a network block. Live
# capture EXTRACTS the verbatim network={...} block(s) — preserving quoted-plaintext OR unquoted-hash
# psk exactly — and grafts them under our header, so only ssid/psk come from the old system.
ARCO_WIFI_CC="${ARCO_WIFI_CC:-00}"   # regulatory country for the seeded WiFi (00 = world roaming). A WRONG country
                                     # stops the printer joining a network abroad — set from wifi-seed COUNTRY= or
                                     # (live capture) the source config's own country=.
# country=00 (world) here is DELIBERATE: brcmfmac/AP6212 is self-managed, so 00 lets the STA roam and
# associate to the user's AP in any country (a former hardcoded DE blocked association abroad). Keep it.
# 00 only breaks the *setup AP's* ability to beacon — that is fixed where the AP is raised (wifi-portal.sh),
# NOT by weakening the roaming seed here.
ARCO_WIFI_LIVE_SSID=""               # SSID this printer is associated with right now (filled during live capture)
wpa_header()   { printf 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=%s\n' "$ARCO_WIFI_CC"; }
# A country code is exactly two letters, written in upper case: the rule of the seed on the printer
# (apply-selfflash-seed.sh, country_of) and of the setup portal (2026-12-14). Here the value was only stripped to
# letters, so COUNTRY=de went out as country=de, and D or Germany as written; whether wpa_supplicant takes a lower
# case code is not certain, and the others are dropped at the first start. Now an unusable value becomes 00
# (world roaming), with a warning that names it. 00 itself stays 00, without a warning.
cc_norm(){       # $1 = the value, $2 = where it came from -> two upper-case letters (or 00) on stdout
  local raw v
  raw=$(printf '%s' "$1" | tr -d '[:space:]')
  [ "$raw" = 00 ] && { printf '00'; return 0; }
  v=$(printf '%s' "$raw" | tr -cd 'A-Za-z' | tr 'a-z' 'A-Z')
  case "$v" in [A-Z][A-Z]) printf '%s' "$v"; return 0 ;; esac
  warn "wifi: $2 COUNTRY=$(printf '%s' "$raw" | tr -cd '[:print:]' | cut -c1-20) is not a country code (two letters, e.g. DE) -- 00 (world roaming) is written"
  printf '00'
}
# Writes ONE network block from a typed-in SSID/password. Three things here are not cosmetic, because
# wpa_supplicant validates the WHOLE file: any one of them makes it exit 255, systemd's start limit then
# keeps the service down for the rest of the boot, and the printer has no WiFi at all with nothing
# saying why. All three were reachable from this function:
#   * an EMPTY password wrote psk="" — a zero-length passphrase, rejected. An open network needs
#     key_mgmt=NONE instead.
#   * a password outside 8..63 bytes (or an SSID over 32) — rejected. Seen on hardware with 5 characters.
#   * a quote or backslash written raw — the closing quote gets escaped and the block falls apart.
# wpa_supplicant processes NO escapes inside "..." either: wpa_esc's backslashes end up IN the name or the
# key, so a password with a quote or a backslash never connected. Such a value now goes out in hex
# (ssid=<hex>, psk=<64 hex>), which needs no quoting. Every value without a quote, a backslash or a control
# character is written byte for byte as before (wpa_esc changes nothing on it) -- the carry-over of a
# network that works today must not change. wpa_esc stays only for the last resort: no python3 on the old
# system to compute the key, where the old behaviour is kept and a warning says what to do instead.
wpa_esc()      { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
wpa_plain_ok() { case "$1" in *\"*|*\\*|*[[:cntrl:]]*) return 1 ;; esac; return 0; }
wpa_hex()      { printf '%s' "$1" | od -An -v -tx1 | tr -d ' \n'; }
# PBKDF2-HMAC-SHA1(passphrase, SSID, 4096 rounds, 32 bytes): the key wpa_supplicant derives from psk="...".
# The passphrase goes in on stdin, never on a command line (which every user can read in ps).
wpa_psk_hex()  {
  local k
  k=$(printf '%s' "$2" | python3 -I -c 'import hashlib, sys
print(hashlib.pbkdf2_hmac("sha1", sys.stdin.buffer.read(), bytes.fromhex(sys.argv[1]), 4096, 32).hex())' \
      "$(wpa_hex "$1")" 2>/dev/null)
  case "$k" in *[!0-9a-f]*|"") return 1 ;; esac
  [ "${#k}" = 64 ] || return 1
  printf '%s' "$k"
}
wpa_len_ok()   { n=$(printf '%s' "$1" | wc -c); [ "$n" -ge "$2" ] && [ "$n" -le "$3" ]; }
wpa_net()      {
  local s="$1" p="$2"
  wpa_len_ok "$s" 1 32 || { echo "  ✗ wifi: the network name must be 1-32 characters — not written" >&2; return 1; }
  if [ -n "$p" ] && ! wpa_len_ok "$p" 8 63; then
    case "$p" in
      *[!0-9A-Fa-f]*|"") echo "  ✗ wifi: a WiFi password must be 8-63 characters — not written" >&2; return 1 ;;
      *) [ "$(printf '%s' "$p" | wc -c)" = 64 ] || { echo "  ✗ wifi: a WiFi password must be 8-63 characters — not written" >&2; return 1; } ;;
    esac
  fi
  local k
  if wpa_plain_ok "$s"; then
    printf 'network={\n\tssid="%s"\n' "$(wpa_esc "$s")"
  else
    # The comment keeps the name readable, and keeps the installer's own ssid="..." checks finding a
    # network in the block. Left out for control characters, which a comment line cannot carry.
    printf 'network={\n'
    case "$s" in *[[:cntrl:]]*) : ;; *) printf '\t# ssid="%s"\n' "$s" ;; esac
    printf '\tssid=%s\n' "$(wpa_hex "$s")"
  fi
  # Exactly 64 hex digits are a finished key, which wpa_supplicant takes only WITHOUT quotes (psk="<64 hex>"
  # is a passphrase over 63 characters, and the whole file is refused); lower case, as portal.py writes it.
  local raw=0
  case "$p" in *[!0-9A-Fa-f]*|"") : ;; *) [ "${#p}" = 64 ] && raw=1 ;; esac
  if [ -z "$p" ]; then
    printf '\tkey_mgmt=NONE\n'
  elif [ "$raw" = 1 ]; then
    printf '\tpsk=%s\n' "$(printf '%s' "$p" | tr 'A-F' 'a-f')"
  elif wpa_plain_ok "$p"; then
    printf '\tpsk="%s"\n' "$(wpa_esc "$p")"
  elif k=$(wpa_psk_hex "$s" "$p"); then
    printf '\tpsk=%s\n' "$k"
  else
    echo "  ! wifi: could not compute the Wi-Fi key here (no python3?) — a password with a quote or a backslash" >&2
    echo "  ! wifi: will not work from this copy; enter it on the printer's display after the first boot." >&2
    printf '\tpsk="%s"\n' "$(wpa_esc "$p")"
  fi
  # The name was typed (wifi-seed.txt) or read from a NetworkManager profile, so it may belong to a network
  # that does not broadcast it; without scan_ssid=1 wpa_supplicant never finds such a network. A visible
  # network joins with it as well (2026-12-14). Blocks copied from the running system (wpa_networks) are
  # left as they are.
  printf '\tscan_ssid=1\n'
  printf '}\n'
}
# Extract the network={...} blocks from a wpa_supplicant config, VERBATIM — byte for byte. That is a
# deliberate design decision, verified against two independent real factory Arco images (both carried a
# single plain block, quoted plaintext psk, no extras): a psk may legally contain quotes/backslashes
# which are ALREADY escaped correctly in the source, and re-parsing + re-quoting them is precisely how
# such passwords get destroyed. So we never rewrite a block's content — we only ever drop WHOLE blocks
# that provably cannot work on the fresh system:
#   * key_mgmt=...EAP...   -> dropped. WPA-Enterprise references identities/certificates that do not
#                             exist after flashing, so it could never associate; carrying it along
#                             just strands the recipient silently.
#   * disabled=1           -> dropped. wpa_supplicant would never select it anyway.
#   * ARCO_WIFI_LIVE_SSID  -> if set and it matches a block, ONLY that block is emitted: it is the
#                             network the donor printer is associated with at this moment, i.e. the one
#                             set of credentials proven to work.
# Kept blocks go to stdout (that is the config); one human-readable line per decision goes to stderr.
# [ \t] rather than [[:space:]] -- and this is not style. The awk on a FACTORY Arco is mawk 1.3.3
# (November 1996), which does not implement POSIX character classes at all: [[:space:]] simply never
# matches. Proven on the printer after the revert -- the factory wpa config, one network={ } block with
# ssid="..." indented by a tab, produced NOTHING, while [ \t] matched it. This function runs during
# path A, which is started FROM factory Buster, so the case it silently failed in was the main one: the
# seeded config would carry our header and no network, the flashed printer would have no Wi-Fi, and
# the run would have already printed "captured live -> portal skipped". It only ever worked in
# testing because the tests ran from an already-migrated printer, where mawk is 1.3.4.
wpa_networks() {
  awk -v live="${ARCO_WIFI_LIVE_SSID:-}" '
    /^[ \t]*network[ \t]*=[ \t]*\{/ { inb=1; buf=""; ssid=""; eap=0; dis=0 }
    inb {
      buf = buf $0 "\n"
      if ($0 ~ /^[ \t]*ssid[ \t]*=/) {
        s = $0; sub(/^[ \t]*ssid[ \t]*=[ \t]*/, "", s)
        sub(/[ \t]*$/, "", s); gsub(/^"|"$/, "", s); ssid = s
      }
      if ($0 ~ /key_mgmt[ \t]*=[^#]*EAP/)             eap = 1
      if ($0 ~ /^[ \t]*disabled[ \t]*=[ \t]*1/)       dis = 1
      if ($0 ~ /^[ \t]*\}/) {
        inb = 0
        if (eap)      printf("  · wifi: skipping network \"%s\" — WPA-Enterprise cannot be carried to a fresh system\n", ssid) > "/dev/stderr"
        else if (dis) printf("  · wifi: skipping network \"%s\" — disabled=1\n", ssid) > "/dev/stderr"
        else { n++; blk[n] = buf; nm[n] = ssid }
      }
      next
    }
    END {
      if (inb) print "  · wifi: ignoring an unterminated network={ block at end of file" > "/dev/stderr"
      if (live != "") {
        for (i = 1; i <= n; i++) if (nm[i] == live) {
          printf("%s", blk[i])
          printf("  · wifi: seeding the network it is associated with: \"%s\"\n", live) > "/dev/stderr"
          exit
        }
      }
      for (i = 1; i <= n; i++) printf("%s", blk[i])
    }
  ' "$1"
}
# Wi-Fi profiles that units ship from the factory. Verified on a real donor image, where
# /etc/NetworkManager/system-connections/ held MAKERBASE3D, MENSON-WIFI and 创客基地 — all dated to the
# manufacturing run, none of them the owner's network. Seeding one hands the recipient a printer
# hunting for a network on another continent, so the NetworkManager fallback below de-prioritises them.
is_factory_ssid(){ case "$1" in MAKERBASE3D|MENSON-WIFI|创客基地|[Mm][Aa][Kk][Ee][Rr][Bb][Aa][Ss][Ee]*) return 0 ;; *) return 1 ;; esac; }

# Everything it decides goes into STICK_STAGE, not onto the stick: the stick is written only after the
# final `yes` (stick_commit). A declined install used to leave the copied credentials and the skip-portal
# marker behind while saying "nothing changed" (audit 2026-11-30).
STICK_STAGE=""
# The owner's wifi-seed.txt stays on the stick when no Wi-Fi is seeded (no_wifi.txt beside it, or the seed
# declined), and the first start used to apply exactly that file all the same: the printer joined the network the
# owner had said no to (audit 2026-12-14). The installer does not touch the owner's file; it leaves its digest in
# .arco-seed-declined (written after the `yes` with the rest, stick_commit), and apply-selfflash-seed.sh does not
# apply a wifi-seed.txt with that digest. A seed edited later has another digest and applies as before. The digest
# lies beside the file it was taken from, which holds the password in plain text anyway, and the first start
# removes it once that file is gone or changed.
seed_declined() {                # $1 = the stick
  local dg
  [ -f "$1/wifi-seed.txt" ] && [ ! -L "$1/wifi-seed.txt" ] || return 0
  dg=$(sha256sum < "$1/wifi-seed.txt" 2>/dev/null | cut -d' ' -f1)
  if [ "${#dg}" != 64 ] || ! printf '%s' "$dg" | grep -qx '[0-9a-f]*'; then
    warn "wifi: wifi-seed.txt on the stick cannot be marked as declined (no sha256sum here): the first start"
    warn "      would use it all the same. Delete it from the stick if that network is not wanted."
    return 0
  fi
  printf '%s\n' "$dg" > "$STICK_STAGE/.arco-seed-declined"
  wifi_log "SEED: wifi-seed.txt on the stick not used -> .arco-seed-declined, the first start leaves it alone"
  note "wifi: wifi-seed.txt stays on the stick, and the first start does not use it either"
}
resolve_wifi() {
  [ -n "$STICK_STAGE" ] && [ -d "$STICK_STAGE" ] || die "no staging directory for the Wi-Fi — nothing changed."
  local usb; usb="$(dirname "$IMG")"
  local out="$STICK_STAGE/.arco-wifi.conf" flag="$STICK_STAGE/.arco-skip-portal"
  WIFI_DECISION_LOG="$STICK_STAGE/.arco-wifi-decision.log"
  wifi_log "==== resolve_wifi on $(uname -n), stick $usb"
  rm -f "$out" "$flag" "$STICK_STAGE/.arco-seed-declined"   # start clean — only skip our portal if WiFi is ACTUALLY seeded
  # IMPORTANT: the .arco-skip-portal flag must ONLY be dropped when a WiFi config is written. If we skip
  # the portal WITHOUT seeding WiFi, first boot has no WiFi AND no portal — and from Buster the display is
  # blocked by an MCU error (MCUs not yet flashed), so there is no way in. Leaving the flag off makes the
  # first-boot setup portal come up so WiFi can be set from a phone (independent of the display).
  # no_wifi.txt: explicit "portal" choice — still confirm so it's a deliberate decision, not a surprise.
  # Accept the hyphen spelling too. The documented name uses an underscore, but "no-wifi.txt" is what
  # people actually type — and getting it wrong used to be silent: the file was ignored, the live-capture
  # branch ran instead, and the printer was seeded with the very network the user was trying NOT to seed.
  for _nw in no_wifi.txt no-wifi.txt; do
    [ -f "$usb/$_nw" ] || continue
    seed_declined "$usb"
    use_portal_or_die "$_nw selected — no Wi-Fi will be seeded"; return
  done

  # wifi-seed.txt: show the SSID and confirm it; decline -> portal fallback.
  if [ -f "$usb/wifi-seed.txt" ]; then
    # wifi-seed.txt is almost always made on Windows, so normalise the Windows text quirks that otherwise
    # make SSID=/PSK=/COUNTRY= silently NOT parse (then we fall through to the less-reliable live-capture /
    # portal): strip a UTF-8 BOM off line 1 (Notepad "UTF-8"), drop every CR (CRLF), and allow leading
    # whitespace before the key. Do it once into $seed, then read the fields from that.
    local s p c seed; seed=$(sed '1s/^\xEF\xBB\xBF//' "$usb/wifi-seed.txt" 2>/dev/null | tr -d '\r')
    s=$(printf '%s\n' "$seed" | sed -n 's/^[[:space:]]*SSID=//p'    | head -1)
    p=$(printf '%s\n' "$seed" | sed -n 's/^[[:space:]]*PSK=//p'     | head -1)
    c=$(printf '%s\n' "$seed" | sed -n 's/^[[:space:]]*COUNTRY=//p' | head -1)
    [ -n "$(printf '%s' "$c" | tr -d '[:space:]')" ] && ARCO_WIFI_CC=$(cc_norm "$c" "wifi-seed.txt")
    if [ -n "$s" ]; then
      if [ "$ASSUME_YES" = 1 ] || ask_yn "Wi-Fi from wifi-seed.txt: SSID \"$s\" — flash with this network?"; then
        if { wpa_header; wpa_net "$s" "$p"; } > "$out"; then chmod 600 "$out"; : > "$flag"; else rm -f "$out"; use_portal_or_die "the captured Wi-Fi is not usable as written (see the message above)"; return; fi
        wifi_log "SEED: wifi-seed.txt accepted, ssid=\"$s\" country=$ARCO_WIFI_CC -> wrote $out, portal skipped"
    note "wifi: from wifi-seed.txt (SSID \"$s\") -> portal skipped"; return
      fi
      seed_declined "$usb"
      use_portal_or_die "wifi-seed.txt SSID \"$s\" declined"; return
    fi
    wifi_log "SEED: wifi-seed.txt present but no SSID= parsed -> falling through to live capture"
    note "wifi: wifi-seed.txt unparseable -> trying live capture"
  fi

  # live capture from the running system: show the SSID(s) and confirm; decline -> portal fallback.
  # Creds may live in the per-iface wpa_supplicant-wlan0.conf OR the generic wpa_supplicant.conf (factory
  # Buster + some Bookworm point the wpa service at the latter) — pick the first that holds a network.
  local live=""
  for _cand in ${ARCO_WPA_SRC:+"$ARCO_WPA_SRC"} /etc/wpa_supplicant/wpa_supplicant-wlan0.conf /etc/wpa_supplicant/wpa_supplicant.conf; do
    if [ -f "$_cand" ] && grep -qi 'ssid=' "$_cand" 2>/dev/null; then live="$_cand"; break; fi
  done
  wifi_log "LIVE: candidate=${live:-none} blocks=$(grep -c 'ssid="' "${live:-/dev/null}" 2>/dev/null || echo 0)"
  if [ -n "$live" ]; then
    # two letters, upper case (2026-12-14, see cc_norm): country=de there goes out as DE; anything else counts as
    # no country, and the associated AP's is asked for below
    local srcc; srcc=$(sed -n 's/^[[:space:]]*country=//p' "$live" | head -1 | tr -cd 'A-Za-z' | tr 'a-z' 'A-Z')
    case "$srcc" in [A-Z][A-Z]) : ;; *) srcc="" ;; esac
    # factory Buster's wpa config carries NO country=, so this alone would default to world/00. But the running
    # printer is ASSOCIATED, so it has already learned the AP's regulatory country from its 802.11d beacon —
    # `iw reg get` reports it (e.g. "country DE:"). Prefer that: the seed then carries the AP's real country
    # instead of 00, matching the network the fresh system will re-join (correct channels/TX power).
    [ -z "$srcc" ] && srcc=$(iw reg get 2>/dev/null | sed -n 's/^country \([A-Z][A-Z]\):.*/\1/p' | grep -vx 00 | head -1)
    [ -n "$srcc" ] && ARCO_WIFI_CC="$srcc"   # source wpa country=, else the connected AP's learned 802.11d country
    local caps; caps=$(grep -oE 'ssid="[^"]*"' "$live" | sed 's/^ssid="//; s/"$//' | paste -sd, -); [ -n "$caps" ] || caps="(SSID not shown)"
    # Cross-check against the network this printer is ACTUALLY associated with. That live association is
    # the only *proof* we have that a set of credentials works — a config file can be stale (edited but
    # never re-connected, or several saved nets of which only one is in range). When we can read it we
    # seed exactly that block; when it contradicts the file we say so. Until now a stale file was seeded
    # in silence, and the recipient got a printer hunting for a network that does not exist here.
    ARCO_WIFI_LIVE_SSID=$(wpa_cli -i wlan0 status 2>/dev/null | sed -n 's/^ssid=//p' | head -1)
    if [ -n "$ARCO_WIFI_LIVE_SSID" ]; then
      if printf '%s\n' "$caps" | tr ',' '\n' | grep -qxF -- "$ARCO_WIFI_LIVE_SSID"; then
        note "wifi: seeding the network it is associated with: \"$ARCO_WIFI_LIVE_SSID\""
      else
        note "wifi: WARNING — associated with \"$ARCO_WIFI_LIVE_SSID\", but $live lists \"$caps\"."
        note "wifi:          That file looks stale; the network may not work here."
      fi
    else
      note "wifi: live association unreadable — going by the config file"
    fi
    if [ "$ASSUME_YES" = 1 ] || ask_yn "Captured this printer's Wi-Fi \"$caps\" — flash with it?"; then
      { wpa_header; wpa_networks "$live"; } > "$out"; chmod 600 "$out"   # verbatim network block(s) + our header
      # Self-check BEFORE dropping the skip-portal flag. The block filter can legitimately reject every
      # network (an enterprise-only or all-disabled donor), and a header-only config would then skip the
      # portal while providing no network at all — exactly the combination that leaves a printer with no
      # Wi-Fi, no portal and, from Buster, no display (MCUs unflashed). Fall back to the portal instead.
      if grep -q 'ssid="' "$out" 2>/dev/null; then
        : > "$flag"
        wifi_log "LIVE: accepted from $live, associated=\"${ARCO_WIFI_LIVE_SSID:-unknown}\" file_lists=\"$caps\" country=$ARCO_WIFI_CC -> wrote $out, portal skipped"
        note "wifi: captured live (SSID \"${ARCO_WIFI_LIVE_SSID:-$caps}\") -> portal skipped"; return
      fi
      rm -f "$out"
      use_portal_or_die "no usable network survived from $live (enterprise-only/disabled)"; return
    fi
    use_portal_or_die "captured SSID \"$caps\" declined"; return
  fi

  # NetworkManager fallback: same show-and-confirm, but choose sensibly instead of taking the first hit.
  # A factory unit typically has BOTH: the wpa file the running system actually uses (handled above, and
  # authoritative) and leftover factory NM profiles. Picking blindly can therefore land on a factory
  # network. Prefer any non-factory profile; only fall back to a factory one, and then say so loudly.
  local nm="" nm_factory="" nmf nms
  for nmf in "${ARCO_NM_DIR:-/etc/NetworkManager/system-connections}"/*.nmconnection; do
    [ -f "$nmf" ] || continue
    grep -q '^psk=' "$nmf" 2>/dev/null || continue
    nms=$(sed -n 's/^ssid=//p' "$nmf" | head -1); [ -n "$nms" ] || continue
    if is_factory_ssid "$nms"; then [ -n "$nm_factory" ] || nm_factory="$nmf"
    else nm="$nmf"; break; fi
  done
  [ -n "$nm" ] || nm="$nm_factory"
  if [ -n "$nm" ]; then
    local s p; s=$(sed -n 's/^ssid=//p' "$nm" | head -1); p=$(sed -n 's/^psk=//p' "$nm" | head -1)
    # Same country reasoning as the wpa branch: an associated printer has already learned the AP's
    # regulatory country from its 802.11d beacon, so prefer that over plain world/00.
    local nmc; nmc=$(iw reg get 2>/dev/null | sed -n 's/^country \([A-Z][A-Z]\):.*/\1/p' | grep -vx 00 | head -1)
    [ -n "$nmc" ] && ARCO_WIFI_CC="$nmc"
    if [ -n "$s" ]; then
      if is_factory_ssid "$s"; then
        note "wifi: WARNING — the only NetworkManager profile found is \"$s\", which is a FACTORY network"
        note "wifi:          from the factory line, not yours. It would never join."
        note "wifi:          Prefer a wifi-seed.txt on the stick (SSID=/PSK=/COUNTRY=)."
        # Under --yes nobody is watching, so do NOT silently seed a network we know is wrong.
        [ "$ASSUME_YES" = 1 ] && { use_portal_or_die "only a factory NetworkManager profile (\"$s\") — refusing to seed it"; return; }
      fi
      if [ "$ASSUME_YES" = 1 ] || ask_yn "Captured Wi-Fi (NetworkManager): SSID \"$s\" — flash with this network?"; then
        if { wpa_header; wpa_net "$s" "$p"; } > "$out"; then chmod 600 "$out"; : > "$flag"; else rm -f "$out"; use_portal_or_die "the captured Wi-Fi is not usable as written (see the message above)"; return; fi
        wifi_log "NM: accepted $nm, ssid=\"$s\" country=$ARCO_WIFI_CC -> wrote $out, portal skipped"
        note "wifi: captured from NetworkManager (SSID \"$s\") -> portal skipped"; return
      fi
      use_portal_or_die "NetworkManager SSID \"$s\" declined"; return
    fi
  fi

  # nothing found: confirm the portal path.
  use_portal_or_die "no Wi-Fi found on this system"
}

# ---- hand the panel over before the reboot ---------------------------------------------------------
# Whatever drives the display now must let go of /dev/ttyS1, so the panel holds its last frame instead of
# showing a host that is going away, and the initramfs flasher meets a quiet port. Best-effort, NEVER fatal,
# and it must work on all three systems this runs on: Arco Unbound stops its display host (arcoscreen, a
# systemd USER service of the invoking user); on the older systems the display host is whatever process
# holds the port, so it is asked to end by the port it holds rather than by a name that differs per system.
stop_display_owner() {
  local u="${SUDO_USER:-}" uid
  if [ -n "$u" ] && uid=$(id -u "$u" 2>/dev/null); then
    sudo -u "$u" XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user stop arcoscreen 2>/dev/null || true
  fi
  if command -v fuser >/dev/null 2>&1 && fuser /dev/ttyS1 >/dev/null 2>&1; then
    fuser -k -TERM /dev/ttyS1 >/dev/null 2>&1 || true
  fi
  note "display host stopped — the panel holds its last frame through this"
}

# ---- ARM: embed params into a fresh initramfs, then reboot ---------------------------------------
# The display, decided before the summary like the Wi-Fi. The first start of the image flashes the panel by itself
# whenever it does not carry the image's display firmware, so the only question left is the case where it already
# does: then it is asked whether to flash it anyway (for a clean test of the flash, or a panel that misbehaves),
# default no. The image's version comes from its .display-version sidecar (written by the bake); the panel's from
# the marker the display host keeps (~/.config/arcoscreen/display.version), or -- on an Unbound 0.1.0, which did not
# write that marker -- from the kit's own record: display-flash.state "done" means the panel carries the kit's
# firmware/display/VERSION. Image version unknown -> nothing is asked; panel version unknown -> said so.
# A yes is one file on the stick, read only by an armed flash: .arco-display-reflash (apply-selfflash-seed.sh).
# Like the Wi-Fi it is only noted here (DISPLAY_REFLASH) and written by stick_commit after the final `yes`.
#
# Both versions are CHECKED, not just looked for (2026-11-30): any text in .display-version used to become the
# version in the summary and in the question, so a made-up value decided what the owner was asked. A value that
# is not a version string is ignored with a warning (and the question is then not asked); a manifest beside the
# image (see read_manifest) wins over a .display-version that disagrees with it, and its DISPLAY_TFT_SHA256 is
# compared with the firmware file of the kit on this printer when that is what the panel's version came from.
display_line=""
DISPLAY_REFLASH=0
version_ok() {                    # 0.6.11, 1.2, 1.0.9-rc1, 2.0+build3: digits and dots, an optional tag
  [ "${#1}" -le 32 ] && printf '%s' "$1" | grep -qxE '[0-9]+(\.[0-9]+){1,3}([-+][0-9A-Za-z.]+)?'
}
resolve_display() {
  local img_dv have_dv home="" from_kit=0 tft_differs=0 kit_tft
  DISPLAY_REFLASH=0
  img_dv=$(tr -d '[:space:]' 2>/dev/null < "$IMG.display-version")
  if [ -n "$img_dv" ] && ! version_ok "$img_dv"; then
    warn "${IMG##*/}.display-version does not hold a version (\"$(printf '%.40s' "$img_dv")\") — ignored."
    img_dv=""
  fi
  if [ -n "$MF_DV" ]; then
    if [ -z "$img_dv" ]; then
      img_dv="$MF_DV"
    elif [ "$img_dv" != "$MF_DV" ]; then
      warn "${IMG##*/}.display-version says $img_dv, the manifest $MF_DV — going by the manifest."
      img_dv="$MF_DV"
    fi
  fi
  [ -n "${SUDO_USER:-}" ] && home=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$home" ] || home="$HOME"
  have_dv=$(tr -d '[:space:]' 2>/dev/null < "$home/.config/arcoscreen/display.version")
  if [ -z "$have_dv" ] && [ "$(cut -d' ' -f1 "$home/.arco-unbound/display-flash.state" 2>/dev/null)" = "done" ]; then
    have_dv=$(tr -d '[:space:]' 2>/dev/null < "$home/arco-unbound/firmware/display/VERSION")
  fi
  if [ -n "$have_dv" ] && ! version_ok "$have_dv"; then
    warn "the panel's recorded display version is not a version (\"$(printf '%.40s' "$have_dv")\") — taken as unknown."
    have_dv=""
  fi
  # The same version number with a different firmware file is not "matching". Only checkable where the kit on
  # this printer carries the file that version names.
  kit_tft="$home/arco-unbound/firmware/display/arco-unbound.tft"
  if [ -n "$MF_TFT" ] && [ -n "$have_dv" ] && [ "$have_dv" = "$img_dv" ] && [ -f "$kit_tft" ] \
     && [ "$(tr -d '[:space:]' 2>/dev/null < "$home/arco-unbound/firmware/display/VERSION")" = "$have_dv" ]; then
    from_kit=1
    [ "$(sha256sum "$kit_tft" 2>/dev/null | cut -d' ' -f1)" = "$MF_TFT" ] || tft_differs=1
  fi
  if [ -z "$img_dv" ]; then
    display_line="Display: updated at the first start when it needs it (about 10 minutes)"
  elif [ -z "$have_dv" ]; then
    display_line="Display: firmware $img_dv at the first start unless the panel already has it (about 10 minutes)"
  elif [ "$img_dv" != "$have_dv" ]; then
    display_line="Display: firmware $img_dv flashed at the first start (about 10 minutes)"
  elif [ "$tft_differs" = 1 ]; then
    # the first start goes by the version and would keep the panel as it is, so this one is a question too
    warn "the panel reports display firmware $have_dv, but the kit's firmware file for it differs from the image's."
    if [ "$ASSUME_YES" != 1 ] && ask_yn "Install the image's display firmware $img_dv on the panel?"; then
      DISPLAY_REFLASH=1
      display_line="Display: firmware $img_dv flashed at the first start, as asked (about 10 minutes)"
    else
      display_line="Display: kept as it is (reports $have_dv; its firmware file differs from the image's)"
    fi
  elif [ "$ASSUME_YES" != 1 ] && ask_yn "Detected matching display firmware $have_dv$([ "$from_kit" = 1 ] && echo " (same file)") already installed. Install the display firmware anyway?"; then
    DISPLAY_REFLASH=1
    display_line="Display: firmware $img_dv flashed again at the first start, as asked (about 10 minutes)"
  else
    display_line="Display: firmware $img_dv already installed -- kept"
  fi
}

# After the final `yes`, and only then: what resolve_wifi and resolve_display decided goes onto the stick.
# Leftovers of an earlier run are replaced too, so the stick says exactly what this run decided. The config
# goes before the skip-portal marker -- a marker without a config is a printer with no Wi-Fi and no portal.
# Runs before anything is armed, so a stick that cannot be written stops the run with nothing changed
# on the printer.
#
# What it wrote is remembered (STICK_WROTE), so that an arming that fails after it takes those files off the
# stick again (stick_uncommit, 2026-12-14). The message then says nothing was armed, and the Wi-Fi password
# in .arco-wifi.conf used to stay on the stick all the same. Only the files written here, by name: an
# owner's own wifi-seed.txt or no_wifi.txt is never touched. The decision log is appended to, not written,
# and holds no password, so it stays.
STICK_DIR=""; STICK_WROTE=""
stick_uncommit() {
  [ -n "$STICK_DIR" ] && [ -n "$STICK_WROTE" ] || return 0
  local f
  for f in $STICK_WROTE; do rm -f "$STICK_DIR/$f" 2>/dev/null; done
  note "removed from the stick again: $STICK_WROTE"
  STICK_WROTE=""
  # Only this run's own record (review 2026-12-14): before stick_arm_token the file at that name is still the record
  # of an earlier run whose stick was not plugged in, and deleting it lost the reminder about its .arco-wifi.conf.
  [ -n "${FLASH_TOKEN:-}" ] && [ "$(stick_record_token "$STICK_RECORD")" = "$FLASH_TOKEN" ] \
    && rm -f "$STICK_RECORD" 2>/dev/null
  return 0
}
stick_commit() {
  local usb; usb="$(dirname "$IMG")"
  STICK_DIR="$usb"; STICK_WROTE=""
  rm -f "$usb/.arco-wifi.conf" "$usb/.arco-skip-portal" "$usb/.arco-display-reflash" "$usb/.arco-seed-declined" 2>/dev/null
  if [ -s "$STICK_STAGE/.arco-seed-declined" ]; then
    STICK_WROTE=".arco-seed-declined"
    cp "$STICK_STAGE/.arco-seed-declined" "$usb/.arco-seed-declined" 2>/dev/null \
      || { rm -f "$usb/.arco-seed-declined"; die "cannot write to the stick ($usb) — nothing was armed."; }
  fi
  if [ -s "$STICK_STAGE/.arco-wifi.conf" ]; then
    STICK_WROTE="${STICK_WROTE:+$STICK_WROTE }.arco-wifi.conf"
    cp "$STICK_STAGE/.arco-wifi.conf" "$usb/.arco-wifi.conf" 2>/dev/null \
      || { rm -f "$usb/.arco-wifi.conf"; stick_uncommit; die "cannot write the Wi-Fi to the stick ($usb) — nothing was armed."; }
    chmod 600 "$usb/.arco-wifi.conf" 2>/dev/null
    if [ -f "$STICK_STAGE/.arco-skip-portal" ]; then
      STICK_WROTE="${STICK_WROTE:+$STICK_WROTE }.arco-skip-portal"
      : > "$usb/.arco-skip-portal" || { stick_uncommit; die "cannot write to the stick ($usb) — nothing was armed."; }
    fi
  fi
  if [ "$DISPLAY_REFLASH" = 1 ]; then
    STICK_WROTE="${STICK_WROTE:+$STICK_WROTE }.arco-display-reflash"
    : > "$usb/.arco-display-reflash" || { stick_uncommit; die "cannot write to the stick ($usb) — nothing was armed."; }
  fi
  # the decision log is never fatal (see wifi_log)
  [ -f "$STICK_STAGE/.arco-wifi-decision.log" ] \
    && { cat "$STICK_STAGE/.arco-wifi-decision.log" >> "$usb/.arco-wifi-decision.log"; } 2>/dev/null
  rm -rf "$STICK_STAGE"; STICK_STAGE=""
  return 0
}

# ---- this run's marker on the stick, and what the run put there (2026-12-14) -----------------------------
# A flash is bound to the stick and to the run that armed it, as the backup has been since 2026-11-30: arming writes
# .arco-flash-<token> beside the image and puts the token into flash.conf, and the flasher writes only from a stick
# that carries it. When it stands down with the stick in (checksum, size, decompressor), it renames the marker to
# .used; after a write it deletes it. Before, the arming in the startup image was all there was, and the one-shot
# unit that takes it back runs only AFTER the next start's flasher: when that unit failed (update-initramfs on a
# full /boot, say), the old startup image stayed armed, and the same stick plugged in weeks later was written
# without a question. Now the marker is spent at the first stand-down, and --disarm (the unit) takes it off the
# stick before it rebuilds anything, so a rebuild that fails leaves an arming that finds no marker.
# What the run put on the stick is noted in STICK_RECORD (directory, token, file names; read with sed, never
# sourced). --disarm, the unit among them, takes exactly those files off the stick again: after a flash that stood
# down, the Wi-Fi password in .arco-wifi.conf used to stay on the stick with "nothing was written" on the screen
# (audit 2026-12-14, I5-4). The stick is found by its marker, in either form, so a different stick at the same
# mount point is never touched. Not plugged in: said, the note stays, and every later run says it again.
# A list, not one note (review 2026-12-14): the record of a run whose stick was not plugged in used to be overwritten
# by the next arming (or deleted when that arming failed), and the reminder about its .arco-wifi.conf was gone. Now
# the next arming moves it aside to STICK_RECORD.<its token>; every cleanup and every note goes through all of them.
# .arco-seed-declined is left on the stick (review 2026-12-14): the owner's wifi-seed.txt stays there too, and
# without the marker the system still running would take over the very network that was declined. It holds only a
# digest, and the first start removes it once the seed is gone or changed.
FLASH_TOKEN=""
STICK_RECORD="$STATE_DIR/stick-files"
stick_record_token() { sed -n 's/^TOKEN=//p' "$1" 2>/dev/null | head -1 | tr -cd '0-9a-f'; }
stick_records() {                 # this run's (or the last run's) record first, then the older ones; one per line
  local r
  [ -f "$STICK_RECORD" ] && printf '%s\n' "$STICK_RECORD"
  for r in "$STICK_RECORD".*; do
    [ -f "$r" ] && [ ! -L "$r" ] && printf '%s\n' "$r"
  done
  return 0
}
stick_arm_token() {
  local usb old; usb="$(dirname "$IMG")"
  [ -n "$STICK_DIR" ] || STICK_DIR="$usb"           # stick_commit set it for an install; a restore starts here
  FLASH_TOKEN=$(head -c 8 /dev/urandom 2>/dev/null | od -An -tx1 | tr -dc '0-9a-f')
  [ "${#FLASH_TOKEN}" = 16 ] || { stick_uncommit; die "no random number for this run's marker on the stick — nothing was armed."; }
  rm -f "$usb"/.arco-flash-* 2>/dev/null           # an earlier run's marker: that arming is replaced by this one
  { : > "$usb/.arco-flash-$FLASH_TOKEN"; } 2>/dev/null \
    || { stick_uncommit; die "cannot write to the stick ($usb) — nothing was armed."; }
  STICK_WROTE="${STICK_WROTE:+$STICK_WROTE }.arco-flash-$FLASH_TOKEN"
  # the record of an earlier run that stick_cleanup could not finish stays on the list (see above)
  if [ -f "$STICK_RECORD" ]; then
    old=$(stick_record_token "$STICK_RECORD")
    if [ -n "$old" ]; then
      mv -f "$STICK_RECORD" "$STICK_RECORD.$old" 2>/dev/null \
        || warn "could not keep the note about an earlier run's stick ($STICK_RECORD); it is replaced by this run's."
    fi
  fi
  { printf 'DIR=%s\nTOKEN=%s\nFILES=%s\n' "$usb" "$FLASH_TOKEN" "$STICK_WROTE" > "$STICK_RECORD"; } 2>/dev/null \
    || warn "could not note in $STATE_DIR what went onto the stick; if this flash does not run, delete $STICK_WROTE there yourself."
  return 0
}
stick_dirs() {                    # where a stick may be mounted, one directory per line
  local home="" d
  [ -n "${SUDO_USER:-}" ] && home=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  for d in ${home:+"$home/printer_data/gcodes/USB"} /home/*/printer_data/gcodes/USB /root/printer_data/gcodes/USB \
           /media/* /media/*/* /mnt/* /run/media/*/*; do
    [ -d "$d" ] && printf '%s\n' "$d"
  done
  return 0
}
# 0 = nothing (left) to do; 1 = files stay where they are, and the notes with them
stick_cleanup() {
  local r rc=0
  while IFS= read -r r; do
    [ -n "$r" ] || continue
    stick_cleanup_one "$r" || rc=1
  done <<RECORDS
$(stick_records)
RECORDS
  return "$rc"
}
stick_cleanup_one() {             # $1 = a record
  local rec="$1" tok files dir d f hit="" left="" gone="" which="the last installation run"
  [ "$rec" = "$STICK_RECORD" ] || which="an earlier installation run"
  tok=$(stick_record_token "$rec")
  files=$(sed -n 's/^FILES=//p' "$rec" | head -1)
  dir=$(sed -n 's/^DIR=//p' "$rec" | head -1)
  [ -n "$tok" ] || { rm -f "$rec"; return 0; }
  while IFS= read -r d; do
    [ -n "$d" ] && [ -d "$d" ] || continue
    if [ -e "$d/.arco-flash-$tok" ] || [ -e "$d/.arco-flash-$tok.used" ]; then hit="$d"; break; fi
  done <<DIRS
$dir
$(stick_dirs)
DIRS
  if [ -z "$hit" ]; then
    case " $files " in
      *" .arco-wifi.conf "*)
        warn "the stick of $which is not plugged in (or not mounted). Its .arco-wifi.conf"
        warn "holds your Wi-Fi password: delete .arco-wifi.conf, .arco-skip-portal and .arco-flash-* on that"
        warn "stick, or plug it in and run 'sudo bash $0 --disarm'. This is said again at the next run." ;;
      *)
        warn "the stick of $which is not plugged in (or not mounted); what that run put on"
        warn "it stays there ($files). Plug it in and run 'sudo bash $0 --disarm', or delete them there." ;;
    esac
    return 1
  fi
  for f in $files; do
    case "$f" in .arco-wifi.conf|.arco-skip-portal|.arco-display-reflash|".arco-flash-$tok")
      rm -f "$hit/$f" 2>/dev/null; gone="${gone:+$gone }$f" ;;
    esac
  done
  rm -f "$hit/.arco-flash-$tok" "$hit/.arco-flash-$tok.used" 2>/dev/null
  for f in $gone ".arco-flash-$tok.used"; do [ -e "$hit/$f" ] && left="$left $f"; done
  if [ -n "$left" ]; then
    warn "could not take these off the stick ($hit):$left — delete them there yourself (is the stick read-only?)."
    return 1
  fi
  [ -n "$gone" ] && note "taken off the stick again ($hit): $gone"
  case " $files " in
    *" .arco-seed-declined "*) note "left on the stick: .arco-seed-declined (the wifi-seed.txt there stays unused)" ;;
  esac
  rm -f "$rec"
  return 0
}
# Read-only, for the start of a run: a note that is still there while nothing is armed means the files could not be
# taken off at the time. Taking them off now would change the stick in the mode that promises to change nothing,
# so the install, the backup and --disarm do it, after their own confirmation. The record at STICK_RECORD belongs to
# the pending arming while there is one; the older ones on the list never do.
stick_leftover_note() {
  local r files
  while IFS= read -r r; do
    [ -n "$r" ] || continue
    if [ "$r" = "$STICK_RECORD" ]; then
      { [ -f "$STATE_DIR/flash.conf" ] || [ -f "$STATE_DIR/backup.conf" ]; } && continue
    fi
    files=$(sed -n 's/^FILES=//p' "$r" | head -1)
    case " $files " in
      *" .arco-wifi.conf "*) warn "an earlier installation run left .arco-wifi.conf (your Wi-Fi password) on its stick:"
                             warn "  $(sed -n 's/^DIR=//p' "$r" | head -1). It is taken off at the next install,"
                             warn "  backup or cancel with that stick plugged in -- or delete it there yourself." ;;
      *)                     warn "an earlier installation run left files on its stick ($files); they are taken off at"
                             warn "  the next install, backup or cancel with that stick plugged in." ;;
    esac
  done <<RECORDS
$(stick_records)
RECORDS
  return 0
}

# A backup of the factory system is not written back from Arco Unbound on its own (2026-12-14). Only the eMMC
# would go back: the two MCUs and the display keep Arco Unbound firmware, which the factory system cannot
# drive, and the tools that flash them back are gone with this system. The menu's restore refused it already
# and sent the owner the guided way (scripts/_arco-lib.sh, a_revert_to_buster: MCUs, display, then the eMMC);
# --image took it without a word. Recognised by name, as the menu does: a backup carries the system it holds
# in its name (see BACKUP_NAME), and nothing beside the image says it. ARCO_GUIDED_REVERT=1 comes from the
# guided way only, on its sudo line, once it has put the MCUs and the display back. The factory system
# writing its own backup back, and the predecessor project, are not concerned.
# The kernel an image boots, as major.minor (5.16, 6.18), read from the version string of the kernel in its FAT
# boot partition: sector 32768, 256 MiB long, the same place in the factory image, the kit image and every
# backup of the eMMC. Prints nothing when it cannot tell (damaged image, another layout, a test image).
# 2026-12-14: lets the factory refusal below see what a backup holds when its name does not say it.
# The zero bytes become line breaks before grep (review 2026-12-14): a partition is mostly zero runs without a line
# break, grep held such a "line" whole -- up to ~380 MB on a printer that runs Klipper -- and a grep killed for its
# memory let the image through without a word. Cut at the zeros, the longest line is a few MB.
image_kernel_of() {
  { img_cat_of "$1" 2>/dev/null | gzip -dc 2>/dev/null | head -c $(( (32768 + 524288) * 512 )) \
      | tail -c +$(( 32768 * 512 + 1 )) | tr '\000' '\n' | LC_ALL=C grep -a -o -m1 'Linux version [0-9]*\.[0-9]*' \
      | head -n1 | sed 's/^Linux version //'; } 2>/dev/null || true
}
PEEKED_IMG="" PEEKED_KV=""      # the image already looked into, and the kernel it held
refuse_factory_backup_alone() {
  [ "$(arco_system_kind)" = unbound ] || return 0
  [ "${ARCO_GUIDED_REVERT:-0}" = 1 ] && return 0
  # 2026-12-14: the name alone missed backups from before the system name was part of it
  # (arco-emmc-backup.img.gz, most often the factory system under the old advice) and any factory image passed
  # with --image under another name. Those are looked into: a kernel older than 6 is the factory's (5.16), the
  # kit's is 6.x. A name that says the system is believed; an image that tells nothing goes on as before.
  local kv="" what
  case "$(basename "$1")" in
    *-stock*) what="is a backup of the factory system" ;;
    *-unbound*|*-unleashed*) return 0 ;;
    *)
      if [ "$PEEKED_IMG" = "$1" ]; then
        kv="$PEEKED_KV"
      else
        echo "  Looking into $(basename "$1") to see which system it holds ..."
        kv=$(image_kernel_of "$1"); PEEKED_IMG="$1"; PEEKED_KV="$kv"
      fi
      case "$kv" in [0-5].*) : ;; *) return 0 ;; esac
      what="holds the factory system (kernel $kv), so it is a backup of the factory system"
      ;;
  esac
  die "$(basename "$1") $what. Written back on its own
         from Arco Unbound, it would leave the two MCUs and the display on Arco Unbound
         firmware, which the factory system cannot drive, and the tools to change that
         are gone with this system. Go back the guided way: menu unbound -> i -> b
         (MCUs, display, then the eMMC, under one confirmation). Nothing changed."
}

arm() {
  local restoring=0
  stick_leftover_note                               # files an earlier run could not take off its stick (I5-4)
  # --image is always given for a restore, so this is knowable before anything is printed. plan() can
  # still change IMG (it resolves the pattern when --image was not used), so it is re-checked after.
  # The filename test only recognises OUR backups. Going back to the factory system is just as much a
  # restore -- the image already carries its own Wi-Fi and its own everything -- but the owner's factory
  # image can be called anything, so the name cannot tell us. Seen on hardware during the first revert:
  # it asked to capture the Wi-Fi and print the "replacing the factory OS" disclaimer while putting the
  # factory OS back. Harmless, and exactly backwards. The menu that knows what it is doing says so.
  [ "${ARCO_RESTORING:-0}" = 1 ] && restoring=1
  [ -n "$IMG" ] && case "$(basename "$IMG")" in arco-emmc-backup*) restoring=1;; esac
  # before the checksum takes its minutes; again after plan(), which can still change IMG
  [ -n "$IMG" ] && refuse_factory_backup_alone "$IMG"
  if [ "$restoring" = 1 ]; then
    hr; echo "  RESTORE this printer from your own image"; hr
  else
    hr; echo "  ARM eMMC self-flash"; hr
  fi
  refuse_if_printing "the flash"
  # The disclaimer is about replacing the factory system with this project's. Writing back the owner's own
  # image is neither of those things, so it would just be noise in front of the one screen that matters.
  [ "$restoring" = 1 ] || disclaimer
  plan
  conf_name_ok "$(basename "$IMG")" || die "the image name '$(basename "$IMG")' has characters the flasher cannot take.
         Rename the file (and its .sha256 / .rawsize beside it) to letters, digits and . _ + - only."
  refuse_factory_backup_alone "$IMG"
  [ "${ARCO_RESTORING:-0}" = 1 ] && restoring=1
  case "$(basename "$IMG")" in arco-emmc-backup*) restoring=1;; esac
  # Same rule as verify_image, and it has to be: the initramfs compares this against the hash of the
  # parts concatenated, so for a split set it must be the STREAM hash from the marked comment, not the
  # first part's. `cut -d' ' -f1` -- what stood here -- takes the first field of EVERY line, so it would
  # have handed over a multi-line string starting with "#", and the flash would have failed after the
  # reboot with an unexplained mismatch.
  local sha; sha=$(awk '/^[ 	]*#[ 	]*arco-stream-sha256:/ {print $3; exit}
                        /^[ 	]*#/ {next}
                        NF {print $1; exit}' "$IMG.sha256")
  # Restoring one of our own backups is not an install, and the install-only steps are wrong for it.
  # The image IS this printer, byte for byte: it already carries the Wi-Fi configuration, so asking for
  # a network and seeding one onto the stick decides nothing.
  # Worked out before anything is printed (top of this function), because the text differs too.
  # requires the initramfs pieces present
  [ -f "$HOOK_SRC" ] && [ -f "$PREMOUNT_SRC" ] || die "initramfs pieces missing next to the script ($HOOK_SRC / $PREMOUNT_SRC)"
  # The Wi-Fi is decided BEFORE the question, without questions of its own, and shown in the summary: one
  # answer covers it. What it writes is two files on the stick, read only by a flash that was armed. They are
  # kept in a private directory until the `yes` (stick_commit) -- "nothing changed" after a "no" has to be
  # true of the stick as well, which holds a copy of the owner's Wi-Fi password (audit 2026-11-30).
  # A stick with no_wifi.txt / wifi-seed.txt still decides it.
  local wifi_line=""
  if [ "$restoring" != 1 ]; then
    STICK_STAGE=$(mktemp -d 2>/dev/null) || die "cannot create a temporary directory — nothing changed."
    trap '[ -n "$STICK_STAGE" ] && rm -rf "$STICK_STAGE"' EXIT
    local _ay="$ASSUME_YES"; ASSUME_YES=1
    resolve_wifi                                  # capture/seed WiFi; skips the portal ONLY if WiFi was seeded
    ASSUME_YES="$_ay"
    local _wc; _wc="$STICK_STAGE/.arco-wifi.conf"
    if [ -s "$_wc" ]; then
      # "# ssid=" too: wpa_net writes a name with a quote or a backslash in hex, under that comment line.
      wifi_line="Wi-Fi:   $(sed -n 's/^[[:space:]]*\(# \)\{0,1\}ssid="\(.*\)"[[:space:]]*$/\2/p' "$_wc" | head -3 | paste -sd, -)"
    else
      wifi_line="Wi-Fi:   none -- set it at first boot on the display, or by phone (Arco-Unbound-Setup)"
    fi
    resolve_display
  fi
  # Which file the bootloader loads is settled BEFORE the question (2026-11-30): when the boot configuration
  # does not say it unambiguously, the arming could not be read back, so it is not offered at all.
  local bootfile=""
  if [ "$TEST" != 1 ]; then
    bootfile=$(boot_ramdisk) || die "which startup image the bootloader loads cannot be told unambiguously from
         $BOOTDIR/extlinux/extlinux.conf or $BOOTDIR/boot.scr, so an arming could not be
         checked — refusing to arm. Nothing changed."
  fi
  local size model
  size=$(lsblk -dno SIZE "$EMMC" 2>/dev/null | tr -d ' ')
  model=$(cat "/sys/block/$(basename "$EMMC")/device/name" 2>/dev/null)
  hr
  if [ "$restoring" = 1 ]; then
    echo "  RESTORE this printer from your own image"
  else
    echo "  INSTALL Arco Unbound -- at your own risk, without any warranty"
  fi
  hr
  echo "  Target:  $EMMC  ${size:+$size }${model:+($model) }-- the internal eMMC this printer runs from."
  echo "           EVERYTHING on it is overwritten."
  echo "  Image:   $(basename "$IMG")"
  [ -n "$bootfile" ] && echo "  Boot:    $bootfile (armed there, and read back before the restart)"
  # Says how the size is known, and no more (2026-11-30): only a measured size is verified here.
  [ -n "$IMG_RAW" ] && echo "  Size:    $(size_claim)" | fold -s -w 76 | sed '2,$s/^/           /'
  [ -n "$wifi_line" ] && echo "  $wifi_line"
  [ -n "$display_line" ] && echo "  $display_line"
  # How long, from what the flasher does since 2026-11-30: it unpacks the whole image once before writing,
  # writes all of it (a restore too -- no more skipping of zero runs), and reads all of it back. Measured:
  # 31 GB written in about 17 minutes; the check before and the read-back after take about as long again
  # between them, plus the checksum over USB. A 31 GB restore is therefore most of an hour.
  if [ -n "$IMG_RAW" ] && [ "$IMG_RAW" -gt 0 ] 2>/dev/null; then
    local wmin tmin
    wmin=$(( (IMG_RAW / 1000000 * 17 + 30999) / 31000 )); [ "$wmin" -ge 1 ] || wmin=1
    tmin=$(( wmin * 5 / 2 + 3 ))
    echo "  Time:    about $wmin min of writing; about $tmin min in all with the full check"
    echo "           before it and the full read-back after it"
  fi
  echo
  if [ "$restoring" = 1 ]; then
    echo "  Your own backup replaces the whole printer; anything done since it was"
    echo "  taken is gone. The checksum was checked above; the image is unpacked in"
    echo "  full after the restart, and nothing is written unless that succeeds."
  else
    echo "  Use is at your own risk and comes WITHOUT ANY WARRANTY (see LICENSE);"
    echo "  replacing the factory system may void the manufacturer's warranty."
    echo "  Arco Unbound is an independent project (see above). Back up first if"
    echo "  you may want this printer back as it is (menu: back up)."
  fi
  # The image is written in one pass, so power or the stick lost while it writes leaves nothing that starts
  # (2026-12-14). Said here, before the `yes`, with how long to wait: the Time line when the size is known,
  # else the figures of docs/TROUBLESHOOTING.md (install) and of the comment above (a full restore).
  local howlong power
  if [ -n "${tmin:-}" ]; then
    howlong="about $tmin min, see Time above"
  elif [ "$restoring" = 1 ]; then
    howlong="for a full eMMC most of an hour"
  else
    howlong="a few minutes for the checksum, then about 5 to 10 for the write and its check"
  fi
  if [ "$DO_REBOOT" = 1 ]; then
    power="After 'yes' the printer restarts AT ONCE and writes the image in one pass."
  else
    power="At the next restart the printer writes the image in one pass."
  fi
  power="$power Keep it powered and the stick in until it has restarted by itself ($howlong). If the power fails or the stick comes out while it writes, the printer starts no more until the eMMC is taken out and written on a PC."
  printf '%s\n' "$power" | fold -s -w 72 | sed 's/[[:space:]]*$//; s/^/  /'
  if [ "$DO_REBOOT" = 1 ]; then
    # A restore boots the system that was saved, with ITS start-up -- an original Buster image knows
    # nothing of our Wi-Fi/display/setup order, and promising it there was wrong (seen 2026-11-15).
    if [ "$restoring" = 1 ]; then
      echo "  It then starts the system in the image, exactly as it was when the"
      echo "  image was taken."
    else
      echo "  The first start brings up the Wi-Fi when there is one, then the"
      echo "  display (see above), then the setup on the display."
    fi
  fi
  echo
  if [ "$ASSUME_YES" != 1 ]; then
    if [ "$restoring" = 1 ]; then
      read -rp "  Type 'yes' to restore this printer now: " c
    else
      read -rp "  Type 'yes' to accept the above and install now: " c
    fi
    [ "$c" = yes ] || die "not confirmed -- aborted, nothing changed."
  fi
  # asked again: the summary may have been read for minutes (I5-3, see printing_now)
  [ "$DO_REBOOT" = 1 ] && refuse_if_printing "the flash"
  arming_traps_on                                   # I5-2: from here an interrupt takes everything back
  install -d "$STATE_DIR"
  # The one-shot unit first (2026-11-30): it is what takes an arming back when the write does not happen,
  # and an arming without it holds for every later boot. It used to be set up after the params and the
  # hooks, and a unit that could not be enabled was a warning. Now nothing is armed -- and nothing is
  # written to the stick -- unless it is in place and enabled.
  install_autodisarm flash || die "the automatic disarm could not be set up (see above) — nothing was armed."
  stick_cleanup || true                             # what an earlier run, now replaced, left on its stick
  [ "$restoring" = 1 ] || stick_commit
  stick_arm_token                                   # binds this arming to this stick and this run (I5-7)
  # params the initramfs hook reads (image is matched by basename on the USB at flash time).
  # ARCO_IMG_RAW = uncompressed byte size -> drives the progress % and the initramfs's own does-it-fit check.
  # From fits_target (the .rawsize sidecar, or measured when there is none); 0 = unknown.
  local raw="$IMG_RAW"; [ -n "$raw" ] || raw=$(cat "$IMG.rawsize" 2>/dev/null | tr -dc '0-9'); [ -n "$raw" ] || raw=0
  # The mirror of what --backup does to a pending flash. The initramfs prefers backup.conf when both
  # exist, so arming a flash on top of a pending backup would quietly take a backup instead -- the user
  # would watch the wrong job run and the flash would still be waiting afterwards.
  rm -f "$STATE_DIR/backup.conf"
  # How many parts the set had WHEN IT WAS CHECKED. The initramfs counts them again on the stick and
  # refuses if the number changed: a part deleted to make room, or a copy that stopped early, would
  # otherwise be discovered as a stream ending mid-sentence -- after the eMMC had been partly
  # overwritten. 0 means an ordinary single file.
  local nparts; nparts=$(img_nparts_of "$IMG")
  # ARCO_RESTORE: hand the ANSWER over instead of the evidence. This side already knows -- the menu the
  # owner picked from says restore or install, and $restoring carries it -- while the initramfs was left
  # to guess from the filename, which only ever recognised our own default name. A backup renamed through
  # ARCO_BACKUP_NAME, or a factory image, therefore arrived there as an INSTALL. That was not only
  # wording while a restore skipped the zero runs of the image (on 2026-08-11 a 31 GB restore of
  # arco-buster-split.img.gz was written in full under the wrong answer). Since 2026-11-30 a restore writes
  # the whole image like an install and reads all of it back -- nothing can vouch for blocks that were
  # skipped -- so the answer decides the flasher's wording and checks, no longer how much is written.
  # Kept in ARM_CONF as well: the read-back compares the params inside the startup image with exactly
  # these lines -- kind, image name, hash and target as confirmed above (2026-11-30).
  ARM_CONF="ARCO_FLASH_ARMED=1
ARCO_RESTORE=$restoring
ARCO_IMG_NAME=$(basename "$IMG")
ARCO_IMG_PARTS=$nparts
ARCO_IMG_SHA=$sha
ARCO_IMG_RAW=$raw
ARCO_TARGET=$EMMC
ARCO_FLASH_TOKEN=$FLASH_TOKEN"
  printf '%s\n' "$ARM_CONF" > "$STATE_DIR/flash.conf"
  # install the initramfs-tools hooks (embed params + busybox) + the premount flasher
  install -D -m0755 "$HOOK_SRC"     "$ITOOLS/hooks/arco-emmc-flash"
  install -D -m0755 "$PREMOUNT_SRC" "$ITOOLS/scripts/init-premount/arco-emmc-flash"
  [ -f "$ART_SRC" ] && install -D -m0644 "$ART_SRC" "$STATE_DIR/tft-art.txt"
  note "rebuilding initramfs (embeds flash params) ..."
  if [ "$TEST" = 1 ]; then arming_traps_off; note "[TEST] skipping update-initramfs + reboot"; return; fi
  # If the rebuild fails we must ACTUALLY disarm, not just say so: flash.conf + the hooks are already on
  # disk, so the next unrelated `update-initramfs` (a kernel upgrade, say) would arm the flash behind the
  # user's back. Remove them before bailing out.
  # The one-shot unit goes only once the startup image has been read back without the job; until then it
  # stays, so a startup image that still carries the arming is taken back after the next start (2026-11-30).
  # The stick files of this run go too (2026-12-14): stick_commit wrote them after the `yes`, and "nothing
  # was armed" left the Wi-Fi password on the stick.
  run_update_initramfs strict || {
    trap '' INT HUP TERM; ARMING_LIVE=0            # the way back is not to be cut off half-way (I5-2)
    rm -f "$STATE_DIR/flash.conf" "$ITOOLS/hooks/arco-emmc-flash" "$ITOOLS/scripts/init-premount/arco-emmc-flash"
    unarm_startup_image && remove_autodisarm
    stick_uncommit
    die "arming the flash failed — params and hooks removed again, so a
         later kernel update cannot arm the flash unnoticed."
  }
  echo
  echo "  ARMED for the next boot: the initramfs verifies the image and"
  echo "  writes it to $EMMC."
  echo "  Leave the USB stick in. To cancel: sudo bash $0 --disarm"
  echo "  The arming holds for that ONE boot. If the system you have now starts"
  echo "  again instead, nothing was written and the arming is removed — start"
  echo "  the installation again."
  if [ "$DO_REBOOT" = 1 ]; then
    note "restarting now to write the image ..."
    sleep 3                                        # Ctrl-C here still takes it all back (I5-2)
    arming_traps_off
    if printing_now; then                          # I5-3: started while the startup image was rebuilt
      warn "not restarting: the flash is ARMED for the next restart. Restart once the print has finished,"
      warn "or take it back with: sudo bash $0 --disarm"
      return 0
    fi
    stop_display_owner; reboot
  else
    arming_traps_off
    note "not rebooting (--no-reboot); run 'reboot' when ready."
  fi
}

# Rewrap the uInitrd ourselves after every initramfs rebuild — do NOT rely on Armbian's
# /etc/initramfs/post-update.d/99-uboot hook existing.
# WHY: extlinux boots `initrd /uInitrd` (a mkimage-wrapped copy of /boot/initrd.img-<ver>). On a full
# Armbian the 99-uboot post-update hook rewraps uInitrd after `update-initramfs`. But some factory Arco
# units SHIP WITHOUT that hook (`/etc/initramfs/post-update.d/` doesn't even exist) — so update-initramfs
# rebuilds initrd.img (now carrying our flasher) while uInitrd stays the FACTORY image, and the bootloader
# keeps loading the old ramdisk: the flash never arms and the old system just boots. Confirmed on a real
# V199 unit (fresh initrd.img, Mar-2023 uInitrd, no post-update.d). Rewrapping here is idempotent — a
# no-op where the bootloader loads the plain initrd, and harmless where 99-uboot already did it.
# Returns 1 when a uInitrd IS the boot file and could not be rewrapped (no mkimage, or mkimage failed):
# the arming then never reaches the bootloader, and the arming steps must not report "ARMED".
#
# $1 $2 = what the new uInitrd must carry (armed flash|backup, or clean; see ramdisk_is). It is written
# beside the old one, read back -- header and contents -- and only then renamed over it, so a wrap that
# failed, or one that does not carry what was just built, leaves the previous uInitrd in place, and a rename
# that failed is no longer reported as "rewrapped" (audit 2026-11-30). Whether the result is what the
# bootloader needs is decided afterwards by startup_image_is, on the file actually in place. The uInitrd is
# the one the boot configuration names (boot_ramdisk), not whichever happens to lie in /boot.
regen_bootloader_ramdisk() {
  [ "$TEST" = 1 ] && return 0
  local kver initrd uinitrd arch
  kver="$(uname -r)"; initrd="$BOOTDIR/initrd.img-$kver"
  uinitrd=$(boot_ramdisk) || return 0                   # startup_image_is says why, and fails
  case "${uinitrd##*/}" in *uInitrd*) : ;; *) return 0 ;; esac
  [ -f "$initrd" ] || { note "uInitrd rewrap skipped ($initrd not present)"; return 0; }
  if ! command -v mkimage >/dev/null 2>&1; then
    echo "  ⚠ mkimage (u-boot-tools) is missing — cannot rewrap $uinitrd."
    echo "    The flash will NOT arm until uInitrd carries the new initramfs."
    echo "    Run: sudo apt-get install u-boot-tools, then arm again."
    return 1
  fi
  case "$(uname -m)" in aarch64) arch=arm64;; armv7l|armhf|arm*) arch=arm;; *) arch=arm64;; esac
  rm -f "$uinitrd.new"
  if ! mkimage -A "$arch" -O linux -T ramdisk -C none -n uInitrd -d "$initrd" "$uinitrd.new" >/dev/null 2>&1; then
    rm -f "$uinitrd.new"; echo "  ⚠ mkimage failed to rewrap $uinitrd — it was left as it was; check /boot."
    return 1
  fi
  if ! ramdisk_is "$uinitrd.new" "$@"; then
    rm -f "$uinitrd.new"
    echo "  ⚠ the rewrapped uInitrd does not read back as expected ($*) — $uinitrd was left as it was."
    return 1
  fi
  if ! mv -f "$uinitrd.new" "$uinitrd"; then
    rm -f "$uinitrd.new"; echo "  ⚠ could not put the new uInitrd in place — $uinitrd was left as it was."
    return 1
  fi
  sync
  note "rewrapped $uinitrd (arch=$arch)"
}

# ---- what the startup image really carries ------------------------------------------------------------
# "update-initramfs went through" and "mkimage went through" were taken as "armed" and "disarmed". Neither
# says what the bootloader will load: with a uInitrd that could not be replaced, --disarm reported success
# and removed its retry unit while the old uInitrd still held the flash job, and the arming steps could
# report "rewrapped" over a rename that had failed (audit 2026-11-30). So the file the bootloader loads is
# read back, and what is inside it decides.

# WHICH file (2026-11-30). "uInitrd exists, so that is it" was a guess: with an extlinux entry naming another
# initramfs and a uInitrd lying beside it, the uInitrd was checked, reported clean, and the initramfs that
# actually boots still held the arming. So the boot configuration is read the way U-Boot's distro boot reads
# it: extlinux/extlinux.conf first, and only without it boot.scr (boot.cmd when only the source is there).
#   extlinux: DEFAULT names the entry, else the one marked MENU DEFAULT, else the only LABEL there is; that
#             entry's INITRD is the file. Anything else -- no entry found, two entries of that name, several
#             initrd files, a relative path -- is not guessed at.
#   script:   the one ramdisk file its commands name, ${prefix} taken as /boot. Armbian's boot.cmd, and the
#             one installed on the printers this was written for, load ${prefix}uInitrd.
# Fails (prints nothing) when the answer is not unambiguous; the callers then refuse to arm, and --disarm
# keeps its one-shot unit.
extlinux_initrd() {
  # [ \t], not [[:space:]]: a factory Arco's awk is mawk 1.3.3 (see wpa_networks)
  awk '
    { l = $0; sub(/\r$/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l); k = tolower(l) }
    k ~ /^#/ { next }
    k ~ /^default[ \t]/ { d = l; sub(/^[^ \t]+[ \t]+/, "", d) }
    k ~ /^label[ \t]/   { n++; v = l; sub(/^[^ \t]+[ \t]+/, "", v); lab[n] = v; cnt[n] = 0 }
    k ~ /^menu[ \t]+default$/ && n { md = lab[n]; nmd++ }
    k ~ /^initrd[ \t]/ && n { v = l; sub(/^[^ \t]+[ \t]+/, "", v); ird[n] = v; cnt[n]++ }
    END {
      if (d != "") pick = d; else if (nmd == 1) pick = md; else if (n == 1) pick = lab[1]; else exit 1
      hit = 0
      for (i = 1; i <= n; i++) if (lab[i] == pick) { hit++; at = i }
      if (hit != 1 || cnt[at] != 1) exit 1
      if (ird[at] ~ /[, \t]/ || ird[at] !~ /^\//) exit 1
      print ird[at]
    }' "$1"
}
bootscript_initrd() {
  local s="$BOOTDIR/boot.scr" t
  [ -f "$s" ] || s="$BOOTDIR/boot.cmd"
  [ -f "$s" ] || return 1
  # boot.scr is boot.cmd behind a 72-byte header: the commands are plain text in it
  t=$(grep -av '^[[:space:]]*#' "$s" 2>/dev/null | grep -aoE '[A-Za-z0-9_./${}-]*(uInitrd|initrd\.img)[A-Za-z0-9_.${}-]*' \
      | sed -e 's/^\${prefix}//' -e 's/^\$prefix//' | sort -u)
  [ -n "$t" ] && [ "$(printf '%s\n' "$t" | wc -l)" = 1 ] || return 1
  case "$t" in *'$'*) return 1 ;; esac
  case "$t" in /*) echo "$t" ;; *) echo "/boot/$t" ;; esac
}
boot_ramdisk() {                  # the file the bootloader loads its ramdisk from, or failure
  local p
  if [ -f "$BOOTDIR/extlinux/extlinux.conf" ]; then
    p=$(extlinux_initrd "$BOOTDIR/extlinux/extlinux.conf") || return 1
  else
    p=$(bootscript_initrd) || return 1
  fi
  [ -n "$p" ] || return 1
  # /boot is its own partition on these printers (vfat), so "/uInitrd" there is $BOOTDIR/uInitrd; a path
  # that names /boot/ is the same file seen from the root filesystem
  case "$p" in /boot/*) p="${p#/boot/}" ;; *) p="${p#/}" ;; esac
  echo "$BOOTDIR/$p"
}

# THE HEADER (2026-11-30). U-Boot checks a legacy image's header before it loads the ramdisk behind it: magic
# 27 05 19 56, the header CRC32 (over the 64 bytes with that field zeroed), the data size and the data CRC32.
# Reading only the archive behind the header passed a uInitrd whose header U-Boot would refuse -- and a
# refused ramdisk boots nothing, or the old system. Checked here with what every printer has: CRC32 is the
# checksum in a gzip trailer (little-endian, the four bytes before the length), the header fields are
# big-endian. Type must be 3 (ramdisk).
be32() { od -An -tu1 | awk '{for (i = 1; i <= NF; i++) b[n++] = $i} END {printf "%.0f\n", ((b[0]*256 + b[1])*256 + b[2])*256 + b[3]}'; }
crc32_of() { gzip -1 -c 2>/dev/null | tail -c 8 | head -c 4 | od -An -tu1 | awk '{for (i = 1; i <= NF; i++) b[n++] = $i} END {printf "%.0f\n", ((b[3]*256 + b[2])*256 + b[1])*256 + b[0]}'; }
uimage_magic() { [ "$(head -c 4 "$1" 2>/dev/null | od -An -tx1 | tr -dc '0-9a-f')" = 27051956 ]; }
uimage_ok() {
  local f="$1" size hcrc dcrc dsize typ
  uimage_magic "$f" || return 1
  size=$(wc -c < "$f" 2>/dev/null | tr -dc '0-9'); [ -n "$size" ] && [ "$size" -gt 64 ] || return 1
  hcrc=$(head -c 8 "$f" | tail -c 4 | be32)
  dsize=$(head -c 16 "$f" | tail -c 4 | be32)
  dcrc=$(head -c 28 "$f" | tail -c 4 | be32)
  typ=$(head -c 31 "$f" | tail -c 1 | od -An -tu1 | tr -dc '0-9')
  [ "$typ" = 3 ] || return 1
  [ "$dsize" = $(( size - 64 )) ] || return 1
  [ "$(  { head -c 4 "$f"; printf '\0\0\0\0'; head -c 64 "$f" | tail -c 56; } | crc32_of)" = "$hcrc" ] || return 1
  [ "$(tail -c +65 "$f" | crc32_of)" = "$dcrc" ] || return 1
}

# The archive inside a startup image, unpacked into DIR; prints the root of it (DIR/main where the image has
# an early part). A file whose name or first bytes say uInitrd must carry a header that checks out first.
# unmkinitramfs comes with update-initramfs and knows every compression and the early/main split. Fails
# when the file cannot be read as one: that is "unknown", never "clean".
ramdisk_unpack() {
  local f="$1" d="$2" body="$1"
  [ -s "$f" ] || return 1
  command -v unmkinitramfs >/dev/null 2>&1 || { warn "unmkinitramfs is missing — the startup image cannot be read back."; return 1; }
  case "${f##*/}" in
    *uInitrd*) uimage_ok "$f" || { warn "$f: its U-Boot header does not check out (magic, CRCs, size or type)."; return 1; } ;;
    *)         if uimage_magic "$f" && ! uimage_ok "$f"; then warn "$f: its U-Boot header does not check out."; return 1; fi ;;
  esac
  if uimage_magic "$f"; then
    body="$d/payload"
    tail -c +65 "$f" > "$body" 2>/dev/null || return 1
  fi
  mkdir -p "$d/x" && unmkinitramfs "$body" "$d/x" >/dev/null 2>&1 || return 1
  if [ -d "$d/x/main" ]; then echo "$d/x/main"; else echo "$d/x"; fi
}
# ramdisk_is FILE armed flash|backup -- EXACTLY one job in it, that one, its params byte for byte the ones
#                                       written from the confirmed action (ARM_CONF, see arm/backup_emmc:
#                                       kind, install or restore, image name, sha256, target), and the flasher
# ramdisk_is FILE clean              -- neither params of either job nor the flasher are inside
# An initramfs-tools image always has /init; one without it was not read, and proves nothing.
# Names alone were not enough (2026-11-30): an image still carrying an earlier arming -- another image name
# and hash -- passed as "armed", and so did one carrying both jobs, of which the flasher runs the backup.
ARM_CONF=""
ramdisk_is() {
  local tmp root rc=1 want
  tmp=$(mktemp -d 2>/dev/null) || return 1
  if root=$(ramdisk_unpack "$1" "$tmp") && [ -e "$root/init" ]; then
    case "$2" in
      armed)
        want="$ARM_CONF"; [ -n "$want" ] || want=$(cat "$STATE_DIR/${3:-flash}.conf" 2>/dev/null)
        if [ -n "$want" ] && [ -f "$root/conf/arco-${3:-flash}.conf" ] \
           && [ "$( [ -e "$root/conf/arco-flash.conf" ] && echo 1)$( [ -e "$root/conf/arco-backup.conf" ] && echo 1)" = 1 ] \
           && [ -f "$root/scripts/init-premount/arco-emmc-flash" ] \
           && [ "$(cat "$root/conf/arco-${3:-flash}.conf")" = "$want" ]; then
          rc=0
        fi ;;
      clean)
        [ -e "$root/conf/arco-flash.conf" ] || [ -e "$root/conf/arco-backup.conf" ] \
          || [ -e "$root/scripts/init-premount/arco-emmc-flash" ] || rc=0 ;;
    esac
  fi
  rm -rf "$tmp"
  return "$rc"
}
# The verdict, on the file in place. For "clean" the plain initrd is checked as well where the bootloader
# loads a uInitrd: a later kernel update rewraps uInitrd from it, and would bring an arming back.
startup_image_is() {
  local f initrd; initrd="$BOOTDIR/initrd.img-$(uname -r)"
  if ! f=$(boot_ramdisk); then
    echo "  ✗ which startup image the bootloader loads cannot be told from $BOOTDIR/extlinux/extlinux.conf"
    echo "    or $BOOTDIR/boot.scr -- so it cannot be read back."
    return 1
  fi
  if ! ramdisk_is "$f" "$@"; then
    if [ "$1" = armed ]; then
      echo "  ✗ read back $f: it does not hold exactly the $2 job just confirmed — the bootloader"
      echo "    would not run what was asked for."
    else
      echo "  ✗ read back $f: it still carries a flash or backup job, or it could not be read."
    fi
    return 1
  fi
  if [ "$1" = clean ] && [ "$f" != "$initrd" ] && [ -f "$initrd" ] && ! ramdisk_is "$initrd" clean; then
    echo "  ✗ read back $initrd: it still carries a flash or backup job, or it could not be read."
    return 1
  fi
  note "read back $f: $( [ "$1" = armed ] && echo "exactly the $2 job confirmed above" || echo "no flash or backup job in it")"
}

# update-initramfs, minus the alarming noise it can't help producing here.
# /boot is vfat: its hard-link backup of the old initrd, and Armbian's uInitrd symlink, are both impossible
# on FAT and fail with "Operation not permitted" — after which both fall back to a plain copy/move and the
# result is perfectly correct. Those two lines read like a crash to anyone flashing their printer, so drop
# exactly them and pass everything else through. On a real failure nothing is filtered: the whole output is
# printed and the caller decides what to do.
# $1 = strict: arming. A uInitrd that could not be rewrapped counts as a failure too, and the startup image
# must read back WITH the job whose params are in $STATE_DIR. Without it: disarming. A uInitrd that could
# not be rewrapped stays a warning there (a missing mkimage means it was never armed either), and the
# startup image must read back WITHOUT any job. Either way the exit status is that read-back, not the
# exit status of the tools that wrote it (2026-11-30).
run_update_initramfs() {
  local log rc=0 want
  if [ "${1:-}" = strict ]; then
    want="armed flash"; [ -f "$STATE_DIR/backup.conf" ] && want="armed backup"
  else
    want=clean
  fi
  log="$(mktemp)" || return 1
  update-initramfs -u >"$log" 2>&1 || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "  update-initramfs FAILED (exit $rc) — full, unfiltered output:"
    sed 's/^/    /' "$log"
  else
    grep -vE "ln: failed to create (hard|symbolic) link.*Operation not permitted|Symlink failed, moving|^renamed " \
      "$log" | sed 's/^/  /'
    # rewrap uInitrd ourselves; factory units may lack the 99-uboot post-update hook
    # $want is two words on purpose (unquoted below)
    if ! regen_bootloader_ramdisk $want && [ "${1:-}" = strict ]; then
      echo "  $BOOTDIR/uInitrd was not rewrapped — the bootloader would still load the old startup image."
      rc=1
    fi
    if [ "$rc" -eq 0 ] && ! startup_image_is $want; then
      rc=1
    fi
  fi
  rm -f "$log"
  return "$rc"
}

# After a failed arming the params and hooks are gone, but when update-initramfs itself went through
# (and only the uInitrd rewrap or the read-back failed) a startup image on /boot may still carry them. One
# more rebuild without them, read back like --disarm does. Returns that verdict: only a startup image that
# reads back clean lets the caller remove the one-shot unit -- otherwise the unit stays and runs --disarm
# at the next start (2026-11-30).
unarm_startup_image() {
  run_update_initramfs >/dev/null 2>&1 && return 0
  warn "the startup image could not be confirmed free of the arming. Pull the USB stick before the"
  warn "next restart (without it nothing is written), then run 'sudo bash $0 --disarm'. The one-shot"
  warn "unit stays and tries that by itself at the next start."
  return 1
}

# ---- backup: copy the eMMC to the stick, before anything is overwritten -------------------------
# Same machinery as the flash, pointed the other way: the initramfs is the only moment the filesystem is
# unmounted, which is what makes the image consistent. Nothing on the printer is written.
# Both jobs end in a reboot, and both are now reachable from the setup menu on a printer that is
# otherwise perfectly usable. The first version guarded only the backup, on the reasoning that nobody
# runs --arm mid-print because it is part of an install -- which stopped being true the moment restoring
# a backup became a menu entry. A backup can wait; a print cannot resume from where the power went.
print_state() {                   # printing / paused / something else / nothing when Moonraker does not answer
  curl -s --max-time 4 http://127.0.0.1:7125/printer/objects/query?print_stats 2>/dev/null \
    | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1
}
refuse_if_printing() {
  local pstate; pstate=$(print_state)
  case "${pstate:-}" in
    printing|paused)
      warn "this printer is $pstate right now, and $1 reboots it."
      die "wait until the print has finished, then run it again — nothing
           was changed.";;
  esac
}
# The first check runs before the checksum and the summary, minutes before the restart: a print started in that
# time -- on the display, in Mainsail, from a slicer -- was ended by the restart without a question (audit
# 2026-12-14, I5-3). So the state is asked again right after the `yes` (refuse_if_printing: nothing armed yet) and
# once more just before the restart, after the arming: then the restart is left out, and the job stays armed for
# the restart the owner makes once the print is done (or takes back with --disarm).
printing_now() {
  local pstate; pstate=$(print_state)
  case "${pstate:-}" in printing|paused) warn "this printer is $pstate right now."; return 0 ;; esac
  return 1
}

# ---- Ctrl-C, a lost SSH connection or a TERM between the `yes` and the restart (2026-12-14, I5-2) ------------------
# The rebuild of the startup image takes up to a minute with no output. Interrupted after the new uInitrd was in
# place and before the restart, the run used to end there in silence: an armed startup image on /boot, the params
# and hooks beside it, and an owner who believed to have cancelled -- with the stick still in, the next start wrote.
# Now the same way back as a failed arming is gone (params and hooks removed, the startup image rebuilt and read back
# clean, the one-shot unit removed only then, the stick files taken off again), and it is said. A lost connection
# (HUP) counts as a cancel: nobody is there to see the restart, and refusing is the safe reading. The handler
# ignores further signals, and so do the tools it runs, so the way back is not cut off half-way in turn. Set right
# after the `yes`, cleared before the restart (shutdown's TERM must not take back what was just armed).
ARMING_LIVE=0; BACKUP_MARK=""
arming_traps_on()  { ARMING_LIVE=1; trap 'arming_interrupted INT' INT; trap 'arming_interrupted HUP' HUP; trap 'arming_interrupted TERM' TERM; }
arming_traps_off() { ARMING_LIVE=0; trap - INT HUP TERM; }
arming_interrupted() {
  trap '' INT HUP TERM
  [ "$ARMING_LIVE" = 1 ] || exit 130
  ARMING_LIVE=0
  echo >&2
  warn "interrupted ($1) -- taking the arming back. Up to a minute; please wait, do not interrupt again."
  rm -f "$STATE_DIR/flash.conf" "$STATE_DIR/backup.conf" "$STATE_DIR/tft-art.txt" \
        "$ITOOLS/hooks/arco-emmc-flash" "$ITOOLS/scripts/init-premount/arco-emmc-flash"
  local clean=1
  if [ "$TEST" = 1 ] || unarm_startup_image; then remove_autodisarm; else clean=0; fi
  stick_uncommit
  [ -n "$BACKUP_MARK" ] && rm -f "$BACKUP_MARK" 2>/dev/null
  [ "$clean" = 1 ] && die "cancelled — nothing is armed for the next start."
  die "cancelled — but the startup image could not be confirmed free of the arming (see above)."
}

backup_emmc() {
  hr; echo "  BACKUP — copy this printer's eMMC to a USB stick"; hr
  stick_leftover_note                               # files an earlier run could not take off its stick (I5-4)
  refuse_if_printing "the backup"
  conf_name_ok "$BACKUP_NAME" || die "ARCO_BACKUP_NAME '$BACKUP_NAME' has characters the backup cannot take:
         letters, digits and . _ + - only."
  EMMC="$(detect_emmc)" || die "could not identify the internal eMMC (see the message above)."
  local devsz; devsz=$(( $(cat "/sys/block/$(basename "$EMMC")/size") * 512 ))
  note "source eMMC : $EMMC ($(( devsz / 1000000000 )).$(( devsz / 100000000 % 10 )) GB)"

  local usb; usb="$(find_usb_dir)" || die "no writable USB stick found. Plug one in (FAT32) and re-run."
  note "USB stick   : $usb"
  # ---- one-shot token ----------------------------------------------------------------------------
  # The arming lives inside the initramfs, and an image taken while it is armed contains it. So a
  # restored backup comes back armed, and on its next boot the initramfs would look for a stick and, on
  # any stick without the old run's stamp, take a second 25-minute backup nobody asked for. The initramfs
  # cannot rebuild itself, so it cannot disarm itself either.
  # A token settles it without touching the eMMC: arming writes a random name onto the stick and puts it
  # in the conf. The job runs only if that exact file is there, and deletes it before starting -- so it
  # can fire once, for the stick it was armed with, and never again. A restored image carries a token
  # whose file was consumed months ago and is therefore inert, whatever stick is plugged in.
  # Only the name is made here; the file goes onto the stick after the `yes` (2026-11-30), like the
  # install's Wi-Fi: a "no" used to say "nothing changed" with the old tokens gone and a new one written.
  local token; token=$(head -c 8 /dev/urandom 2>/dev/null | od -An -tx1 | tr -dc '0-9a-f')
  [ -n "$token" ] || token="$$$(date +%s 2>/dev/null)"

  # How big will it be? Measured on real hardware rather than guessed: a full factory 8 GB eMMC gzips to
  # about 2.0 GiB (27.6%), and a migrated 32 GB one to about 1.5 GB, because everything past the
  # installed system is untouched flash and compresses away. Budget 35% and check BEFORE rebooting --
  # discovering a full stick after a 5-minute read, from an initramfs, helps nobody.
  local need free
  echo
  echo "  Measuring how big the backup will be. This samples the eMMC and takes"
  echo "  about a minute, with no output until it is done. Nothing is written."
  echo "  A quiet screen here is normal — please wait."
  local est exp
  est=$(estimate_backup_size "$EMMC" "$devsz" "$GZLEVEL")
  exp=${est%% *}; need=${est##* }
  free=$(df -B1 --output=avail "$usb" 2>/dev/null | tail -1 | tr -dc '0-9')
  # Both figures, because they answer different questions: the expected size is what the owner will
  # actually see, the worst case is what the stick has to be able to hold. Checking against the worst
  # case keeps the old asymmetry -- running out of room after half an hour of reading is expensive, a
  # cautious sentence on screen is not -- without the flat 35% that used to refuse good sticks.
  note "backup size: ~$(( exp / 1000000000 )).$(( exp / 100000000 % 10 )) GB expected, up to $(( need / 1000000000 )).$(( need / 100000000 % 10 )) GB worst case (gzip -$GZLEVEL)"
  note "free on the stick: $(( ${free:-0} / 1000000000 )).$(( ${free:-0} / 100000000 % 10 )) GB"
  # WHERE the new backup goes (2026-11-30): the flasher writes it as a new set, $BACKUP_NAME.new, beside the
  # backup already on the stick and its .previous, and renames it into place only once it has been checked.
  # The .previous goes first only when the current backup matches its .sha256 -- which is not known before
  # the restart -- and a bad current backup deletes nothing. So the room that is certain is the free space
  # plus a .new left over by an interrupted run (always deleted first): that is the worst case, new beside
  # current and previous, and it is what has to hold the new set. Running out part-way fails the new set and
  # keeps the old ones, but only after the whole eMMC has been read.
  local leftover prev_sz sure
  leftover=$(img_size_of "$usb/$BACKUP_NAME.new"); prev_sz=$(img_size_of "$usb/$BACKUP_NAME.previous")
  if [ -z "$free" ]; then
    warn "the free space on the stick cannot be read — the backup may run out of room part-way"
    warn "(it then fails and leaves the backups already on the stick as they are)."
  fi
  sure=$(( ${free:-0} + ${leftover:-0} ))
  [ "${leftover:-0}" -gt 0 ] && note "a $BACKUP_NAME.new left by an interrupted run is deleted first: $(( leftover / 1000000000 )).$(( leftover / 100000000 % 10 )) GB more room"
  if [ -n "$free" ] && [ "$sure" -lt "$need" ]; then
    warn "the stick does not have room for the backup (needs roughly $(( need / 1000000000 + 1 )) GB free)."
    if [ "${prev_sz:-0}" -gt 0 ] && [ $(( sure + prev_sz )) -ge "$need" ]; then
      warn "It would fit only if $BACKUP_NAME on the stick checks good during the backup -- then"
      warn "its .previous is removed first. If it does not, the backup runs out of room after"
      warn "reading the whole eMMC. Delete $BACKUP_NAME.previous yourself if you no longer need it."
    fi
    # Naming backups per system multiplied how many can pile up here: stock, unbound and unleashed, each
    # with a .previous. On a small stick that is the difference between fitting and not. So say what is
    # using the room and which of it is safe to remove -- and, above all, which is NOT: an image of the
    # original factory system cannot be remade once the printer has been migrated. Sets, not files: a
    # backup may be numbered parts.
    local b n seen=" " sz
    for b in "$usb"/arco-emmc-backup*.img.gz*; do
      case "$b" in *.sha256|*.rawsize) continue ;; *.[0-9][0-9][0-9]) b="${b%.*}" ;; esac
      case "$seen" in *" $b "*) continue ;; esac
      seen="$seen$b "
      [ -f "$b" ] || [ -f "$b.001" ] || continue
      n=$(basename "$b"); sz=$(img_size_of "$b"); sz="$(( ${sz:-0} / 1000000000 )).$(( ${sz:-0} / 100000000 % 10 )) GB"
      case "$n" in
        *.previous)   warn "  $n  ($sz) — older copy of the same kind, safe to delete";;
        *.new)        warn "  $n  ($sz) — left by an interrupted backup, never checked; deleted by the next one";;
        *.unverified) warn "  $n  ($sz) — did NOT match its checksum; not restorable as it is";;
        *-stock*)     warn "  $n  ($sz) — the original factory system: KEEP, it cannot be remade";;
        *-unbound*)   warn "  $n  ($sz) — Arco Unbound; you can make another any time";;
        *-unleashed*) warn "  $n  ($sz) — Arco Unleashed (the predecessor); old, rarely needed";;
        *)            warn "  $n  ($sz)";;
      esac
    done
    die "delete what you no longer need, or use a bigger stick, then re-run."
  fi
  # FAT32 cannot hold a file of 4 GiB or more. It is the limit that bites first -- long before capacity --
  # and it would surface as a write error minutes in, so say it here where it is still just a sentence.
  #
  # WHICH filesystem to send the owner to is not a free choice: whatever they format, the INITRAMFS has to
  # mount it, and that is a much smaller world than this shell. exFAT is a kernel module (mainline since
  # 5.7), so on an older factory kernel it may not exist at all -- and then "just use exFAT" produces a stick
  # that arms perfectly here and cannot be mounted after the reboot. That failure is invisible: the flasher
  # falls through to a normal boot, and the log it would have complained in lives on the stick it could not
  # mount. So test for the driver before naming it, and never arm onto a filesystem we cannot mount.
  local fstype; fstype=$(findmnt -no FSTYPE --target "$usb" 2>/dev/null)
  if [ -n "$fstype" ] && ! fs_flashable "$fstype"; then
    warn "this stick is formatted $fstype, which the initramfs flasher cannot mount"
    warn "(it can do: $(fs_flashable_list)). It would arm here and then do nothing after the reboot."
    die "aborting — nothing was changed. Reformat the stick, or image the eMMC on a PC instead."
  fi
  # FAT32 cannot hold a file of 4 GiB or more. That used to end the run here, with advice to zero the
  # free space and compress harder -- and refusing was the wrong answer twice over: the zeroing step was
  # never something the printer could actually do (see the initramfs hook), and a backup that does not
  # fit in ONE file fits perfectly well in several. So it is written as a numbered set now, and the only
  # question left is whether the stick has room in TOTAL, which was already asked above.
  if [ "$need" -ge "$SPLITSZ" ]; then
    local parts=$(( (need + SPLITSZ - 1) / SPLITSZ ))
    note "too large for one file on FAT32 — it will be written as about $parts parts"
    echo
    echo "  The parts are named ${BACKUP_NAME}.001, .002 and so on. They are one"
    echo "  stream cut into pieces, so ALL OF THEM ARE NEEDED: keep them together,"
    echo "  copy them together, and never delete one to make room."
    echo
    echo "  Restoring from this printer handles the set for you. On a PC it is:"
    echo "      cat ${BACKUP_NAME}.??? | gunzip | dd of=/dev/<your-emmc> bs=4M"
    echo
  fi

  echo
  echo "  What happens: the printer reboots, reads $EMMC into"
  echo "    $usb/$BACKUP_NAME"
  echo "  and boots back into what you have now. NOTHING on the printer is"
  echo "  written to or changed, and pulling the stick cancels it at any point."
  echo
  echo "  Keep the result, and keep it to yourself. It is a byte-for-byte copy,"
  echo "  so it holds your WiFi password, SSH keys and any API tokens — and,"
  echo "  on a factory printer, the factory software. Never post or share it."
  # the same rule as arm(): no question for an arming that could not be read back (2026-11-30)
  if [ "$TEST" != 1 ]; then
    boot_ramdisk >/dev/null || die "which startup image the bootloader loads cannot be told unambiguously from
         $BOOTDIR/extlinux/extlinux.conf or $BOOTDIR/boot.scr, so an arming could not be
         checked — refusing to arm. Nothing changed."
  fi
  echo
  if [ "$ASSUME_YES" != 1 ]; then
    read -rp "  Type 'yes' to back up this printer to the stick: " c
    [ "$c" = yes ] || die "not confirmed — aborted, nothing changed."
  fi

  [ -f "$HOOK_SRC" ] && [ -f "$PREMOUNT_SRC" ] || die "initramfs pieces missing next to the script ($HOOK_SRC / $PREMOUNT_SRC)"
  arming_traps_on                                   # as in arm() (I5-2)
  install -d "$STATE_DIR"
  # the one-shot unit before anything is armed, as in arm() (2026-11-30)
  install_autodisarm backup || die "the automatic disarm could not be set up (see above) — nothing was armed."
  stick_cleanup || true                             # a pending flash is replaced below: its stick files go too
  rm -f "$usb"/.arco-armed-* "$usb/.arco-backup-done" 2>/dev/null || true
  : > "$usb/.arco-armed-$token" || die "cannot write to $usb — is the stick read-only? Nothing was armed."
  BACKUP_MARK="$usb/.arco-armed-$token"
  # A pending flash and a pending backup must never coexist: whichever the initramfs picked, the other
  # would still be sitting there armed for the boot after.
  rm -f "$STATE_DIR/flash.conf"
  # GZIP and SPLIT are carried into the initramfs here rather than decided there, so what the owner saw
  # on screen -- the size estimate, the part count -- is measured with exactly the settings that will
  # run. ARCO_BACKUP_ZEROFREE used to sit here too; it is gone, along with the feature it switched.
  # ARM_CONF: what the read-back expects inside the startup image, line for line (2026-11-30).
  ARM_CONF="ARCO_BACKUP_ARMED=1
ARCO_BACKUP_NAME=$BACKUP_NAME
ARCO_BACKUP_TOKEN=$token
ARCO_BACKUP_GZIP=$GZLEVEL
ARCO_BACKUP_SPLIT=$SPLITSZ
ARCO_TARGET=$EMMC"
  printf '%s\n' "$ARM_CONF" > "$STATE_DIR/backup.conf"
  install -D -m0755 "$HOOK_SRC"     "$ITOOLS/hooks/arco-emmc-flash"
  install -D -m0755 "$PREMOUNT_SRC" "$ITOOLS/scripts/init-premount/arco-emmc-flash"
  [ -f "$ART_SRC" ] && install -D -m0644 "$ART_SRC" "$STATE_DIR/tft-art.txt"
  echo
  echo "  Rebuilding the startup image, so the backup can run before the system"
  echo "  boots. Up to a minute, also silent. Do not interrupt it — please wait."
  if [ "$TEST" = 1 ]; then arming_traps_off; note "[TEST] skipping update-initramfs + reboot"; return; fi
  run_update_initramfs strict || {
    trap '' INT HUP TERM; ARMING_LIVE=0            # the way back is not to be cut off half-way (I5-2)
    rm -f "$STATE_DIR/backup.conf" "$ITOOLS/hooks/arco-emmc-flash" "$ITOOLS/scripts/init-premount/arco-emmc-flash"
    unarm_startup_image && remove_autodisarm
    die "arming the backup failed — backup params + hooks removed again."
  }
  # Armed and read back: from here a Ctrl-C at the question below is an answer, not a cancel (the backup only reads
  # the eMMC, and the one-shot unit takes it back after the start that ran it).
  arming_traps_off
  echo
  echo "  ARMED FOR BACKUP. Reboot and it runs; the printer comes back"
  echo "  exactly as it is now."
  echo "  To cancel: sudo bash $0 --disarm"
  if [ "$DO_REBOOT" = 1 ]; then
    # Said before the question: a lost session looked like a failed backup, and nobody knew how far it was (2026-12-26)
    echo
    echo "  Your SSH connection ends with the restart. That is normal. The display"
    echo "  shows the backup, it takes about half an hour. Once the printer is up"
    echo "  again, log in and start the installer again: it tells you whether the"
    echo "  backup on the stick is complete."
    echo
    read -rp "  Reboot now to start the backup? [y/N] " r
    if [ "$r" = y ] && printing_now; then         # I5-3: the print may have started while this was read
      warn "not rebooting: the backup stays armed and runs at the next restart, once the print has finished."
    elif [ "$r" = y ]; then stop_display_owner; reboot
    else note "not rebooting; run 'reboot' when ready."; fi
  fi
}

# ---- one boot, one attempt -----------------------------------------------------------------------
# The arming is embedded in the initramfs, which cannot rebuild itself, so neither job can take its own
# arming back. For the backup that was plain from the start: it changes nothing, its conf survives, and
# the printer would back itself up on EVERY boot, forever.
#
# For the flash this comment used to say "disarms itself by construction -- it overwrites the eMMC, so
# its conf is gone with the old system". That holds only when the write happens. When it does not --
# the stick not found within 30 s or pulled, a part missing, the checksum wrong, the image too large, no
# decompressor -- the old system starts again and the arming stayed in its initramfs for every later
# boot: the same stick, plugged in weeks afterwards for something else, overwrote the printer without a
# question (audit 2026-11-26; the flasher's own log line read "still armed").
#
# So both jobs get the same one-shot unit. It runs the ordinary --disarm once the system that was armed
# has come up again -- for a flash that is exactly the proof that nothing was written -- and --disarm
# removes the unit. An arming therefore holds for ONE boot; whoever plugs the stick in too late starts
# the installation again. The unit is only ENABLED here, never started: --no-reboot keeps the arming
# until the next boot.
#
# The unit runs a COPY of this script kept beside the arm params. The script itself may sit on the stick
# (started from there by hand), and at the next boot the stick is not mounted yet when the unit runs, or
# is gone: ExecStart would fail and the arming would stay. --disarm needs nothing but this one file.
# When --disarm fails (update-initramfs) the unit is left enabled and tries again on the boot after.
SYSTEMD_DIR="${ARCO_SYSTEMD_DIR:-/etc/systemd/system}"    # overridable for offline tests, like ITOOLS
AUTODISARM_UNIT=arco-selfflash-disarm.service
AUTODISARM_OLD=arco-backup-disarm.service                 # its name while only the backup had one
AUTODISARM_COPY="$STATE_DIR/install-unbound.sh"
# systemctl only for the real unit directory: an offline test must not enable anything on the machine
systemd_real(){ [ "$SYSTEMD_DIR" = /etc/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

remove_autodisarm_units() {
  local u
  for u in "$AUTODISARM_UNIT" "$AUTODISARM_OLD"; do
    [ -e "$SYSTEMD_DIR/$u" ] || [ -L "$SYSTEMD_DIR/multi-user.target.wants/$u" ] || continue
    systemd_real && systemctl disable "$u" >/dev/null 2>&1
    rm -f "$SYSTEMD_DIR/$u" "$SYSTEMD_DIR/multi-user.target.wants/$u"
  done
  return 0
}

# the units and the script copy they ran. Safe when THIS run is that copy: bash keeps the file open.
remove_autodisarm() {
  remove_autodisarm_units
  rm -f "$AUTODISARM_COPY"
  return 0
}

# REQUIRED, not best effort (2026-11-30): a unit that could not be enabled used to be a warning, and the
# arming went ahead -- holding for every later boot, the very thing the unit exists to prevent. Now it
# returns 1 when the copy of the script cannot be kept, the unit cannot be written, or `systemctl
# is-enabled` does not answer "enabled" afterwards; the callers then arm nothing. What it did write is
# taken away again on that path.
install_autodisarm() {            # $1: flash | backup -- for the wording only
  local what="${1:-flash}" self runner="$AUTODISARM_COPY" state
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  remove_autodisarm_units         # an earlier arming's unit, under either name
  # The copy, not the script itself: that may sit on the stick, which is not mounted yet -- or gone --
  # when the unit runs. Without the copy the unit would fail at the one boot it is for.
  if [ "$self" != "$runner" ] && ! install -D -T -m0755 "$self" "$runner" 2>/dev/null; then
    warn "could not keep a copy of this script in $STATE_DIR, which the automatic disarm runs."
    return 1
  fi
  mkdir -p "$SYSTEMD_DIR" 2>/dev/null
  if ! { cat > "$SYSTEMD_DIR/$AUTODISARM_UNIT" <<EOF
[Unit]
Description=Arco Unbound - take back a pending eMMC $what arming once the system has started again
After=multi-user.target

[Service]
Type=oneshot
# it may wait for another run of the installer to finish (take_lock, 2026-12-14); the script bounds that wait
Environment=ARCO_SELFFLASH_AUTODISARM=1
TimeoutStartSec=infinity
ExecStart=/bin/bash "$runner" --disarm

[Install]
WantedBy=multi-user.target
EOF
       } 2>/dev/null || ! grep -qF "ExecStart=/bin/bash \"$runner\" --disarm" "$SYSTEMD_DIR/$AUTODISARM_UNIT" 2>/dev/null; then
    warn "could not write the automatic disarm unit to $SYSTEMD_DIR."
    remove_autodisarm
    return 1
  fi
  if ! systemd_real; then
    note "one-shot unit written to $SYSTEMD_DIR (not enabled: not the system's unit directory)"
    return 0
  fi
  systemctl daemon-reload 2>/dev/null || true
  systemctl enable "$AUTODISARM_UNIT" >/dev/null 2>&1
  state=$(systemctl is-enabled "$AUTODISARM_UNIT" 2>/dev/null)
  if [ "$state" != enabled ]; then
    warn "could not enable the automatic disarm ($AUTODISARM_UNIT is '${state:-unknown}')."
    remove_autodisarm
    return 1
  fi
  if [ "$what" = backup ]; then
    note "one-shot: it disarms itself after the backup (no backup loop on later boots)"
  else
    note "one-shot: the arming holds for the next boot only (it is removed if this system starts again)"
  fi
}

# A writable directory on a mounted USB stick. Deliberately not the same as find_image's search: this one
# has to be writable and must never be the eMMC we are about to read.
# How big will the .img.gz be? A flat percentage cannot answer this, because the two real cases are far
# apart: a full factory 8 GB eMMC gzips to about 28% (measured: 7652311552 -> 2108875153 bytes), while a
# printer whose filesystem was expanded over a 32 GB eMMC is mostly untouched flash and lands nearer 5%.
# A worst-case budget would refuse a perfectly adequate stick on the second kind of machine; an optimistic
# one would run out of space minutes into the read. So sample the device and measure, which costs about a
# minute of reading and nothing else. Read-only.
estimate_backup_size() {
  # Prints two byte counts: "<expected> <worst-case>".
  #
  # THE OLD VERSION ESTIMATED SOMETHING IT DID NOT HAVE TO. It sampled 64 chunks spread evenly over the
  # whole device and extrapolated, which means it was measuring two quantities at once: how much of the
  # device carries data, and how well that data compresses. Only the second needs sampling -- df knows
  # the first exactly -- and the noise in the first dominated the error. Measured on a 31 GB Arco: the
  # sample hit data in 20.3% of chunks where the true figure was 15.8%, a factor of 1.28, and the
  # estimate came out 1.26x above the model. The entire discrepancy was that one avoidable guess, and it
  # then had 35% added on top. An owner was told 5.3 GB where the honest figure was nearer 3.
  #
  # So: take the size from df, and spend the sampling budget where the answer actually varies.
  local dev="$1" devsz="$2" lvl="${3:-1}"
  local freeb=0 a s

  # 1. How much of the device is USED, from df -- a floor, not the answer.
  #
  # This used to be the answer: data = device - (free space df reports), on the reasoning that anything
  # unaccounted for should count as data because that errs high. On a migrated printer, where the
  # partition fills the eMMC, it was roughly right. On a FACTORY printer it is catastrophic, and the
  # factory layout is the common one: the factory ships a 6.8 GB root partition on a 31 GB eMMC and never
  # grows it (resize-emmc.sh does, later). The ~24 GB of unpartitioned space then counted as data, and
  # the estimate came out at 11.9 GB against a real 2.7 GB -- refusing a stick with plenty of room.
  # Measured on factory Buster on 2026-08-10.
  local dfused=0
  while read -r u s; do
    case "$s" in "$dev"*) dfused=$(( dfused + ${u:-0} )) ;; esac
  done <<EOF
$(df -B1 --output=used,source 2>/dev/null | tail -n +2)
EOF
  # datab/freeb are settled after the coarse pass below, which measures what actually reads as zeros --
  # partitioned or not. df cannot see past the filesystems, and the compressor does not care about them.
  local datab=0

  # 2. What free space costs once it is gzipped. Measured, not assumed, and measured at the level that
  #    will actually run: gzip -1 and -6 differ by 4.5x on runs of zeros (0.436% vs 0.097% on an Arco),
  #    so assuming either would be wrong for the other. It is not negligible at -1: 26 GB of free space
  #    is still ~115 MB in the finished file.
  local zden=$(( 16 * 1024 * 1024 )) znum
  znum=$(dd if=/dev/zero bs=1M count=16 2>/dev/null | gzip -"$lvl" | wc -c)
  [ "${znum:-0}" -gt 0 ] || znum=$(( zden / 200 ))

  # 3. WHERE the data is. A cheap coarse pass -- 256 reads of 64 KiB, 16 MiB in total -- just to find the
  #    regions worth sampling properly. Filesystems fill from the front, so an even spread wastes most of
  #    its budget on empty space: on the test printer 51 of 64 full-size samples landed in zeros.
  local ncoarse=256 csz=65536 i=0 boff out
  local hits="" nhit=0
  while [ "$i" -lt "$ncoarse" ]; do
    boff=$(( devsz / ncoarse * i ))
    out=$(dd if="$dev" bs=$csz count=1 skip=$(( boff / csz )) 2>/dev/null | gzip -1 | wc -c)
    if [ "${out:-0}" -gt $(( csz / 50 )) ]; then hits="$hits $boff"; nhit=$(( nhit + 1 )); fi
    i=$(( i + 1 ))
  done

  # 3b. NOW size the two halves, from what the device actually reads as -- not from the partition table.
  #     The coarse pass sampled the whole device evenly, so the share of points carrying data is the
  #     share of the DEVICE carrying data, whether it is filesystem free space, an unpartitioned tail,
  #     or a wiped region. That is the only thing the compressor responds to.
  #     df's used figure is kept as a floor: the sampling could under-count a small, dense filesystem
  #     between sample points, and a floor cannot make the estimate too low.
  datab=$(( devsz / ncoarse * nhit ))
  [ "$datab" -lt "$dfused" ] && datab="$dfused"
  [ "$datab" -gt "$devsz" ] && datab="$devsz"
  freeb=$(( devsz - datab ))
  [ "$freeb" -lt 0 ] && freeb=0

  # 4. Sample the data properly: up to 64 reads of 2 MiB, all of them inside regions the coarse pass
  #    found something in. Same reading time as before, five times the coverage of the part that matters.
  #    If the coarse pass found nothing at all -- a device that is genuinely empty, or unreadable -- fall
  #    back to an even spread rather than reporting a fantasy.
  local chunk=$(( 2 * 1024 * 1024 )) nsamp=0 samples=""
  local step=1; [ "$nhit" -gt 64 ] && step=$(( (nhit + 63) / 64 ))
  if [ "$nhit" -gt 0 ]; then
    i=0
    for boff in $hits; do
      i=$(( i + 1 )); [ $(( i % step )) -eq 0 ] || continue
      out=$(dd if="$dev" bs=$chunk count=1 skip=$(( boff / chunk )) 2>/dev/null | gzip -"$lvl" | wc -c)
      [ "${out:-0}" -gt 0 ] || continue
      samples="$samples$out
"; nsamp=$(( nsamp + 1 ))
    done
  fi
  if [ "$nsamp" -le 0 ]; then
    i=0
    while [ "$i" -lt 32 ]; do
      out=$(dd if="$dev" bs=$chunk count=1 skip=$(( devsz / 32 * i / chunk )) 2>/dev/null | gzip -"$lvl" | wc -c)
      [ "${out:-0}" -gt 0 ] && { samples="$samples$out
"; nsamp=$(( nsamp + 1 )); }
      i=$(( i + 1 ))
    done
  fi
  [ "$nsamp" -gt 0 ] || { echo "$(( devsz / 100 * 35 )) $(( devsz / 100 * 50 ))"; return; }

  # 5. Put it together -- in awk, which has floating point. Doing this in shell integers meant scaling
  #    everything down first to dodge a silent 64-bit overflow, and that scaling is where the upper bound
  #    was lost: it divided by 1000 one time too many, came out a thousandfold too small, and the guard
  #    below it quietly raised it back to the expected value. Both numbers then printed the same, which
  #    is the only reason it was noticed at all.
  #
  # THE UPPER BOUND IS THE ONE THAT DECIDES, so it has to be honest in the expensive direction: too high
  # costs a sentence on screen, too low costs half an hour of reading and a failed backup. Measured here:
  # expected came out 2.1 GB where the truth was 2.30 GB, a 9% miss -- normal sampling error, and exactly
  # what the bound exists to absorb.
  #
  # Mean plus two standard errors of the sampled ratio, not a flat percentage and not "the worst chunk we
  # saw". The worst chunk was the first attempt and it was useless: one incompressible 2 MiB region would
  # have predicted 5 GB here and refused a stick with 4.2 GB free that fits the real 2.3 GB easily. A
  # confidence bound tightens by itself on a uniform device and widens only where the device really is
  # uneven. The 10% floor covers the case where too few samples make the spread look artificially small.
  printf '%s' "$samples" | awk -v datab="$datab" -v freeb="$freeb" \
                               -v znum="$znum" -v zden="$zden" -v chunk="$chunk" '
    # %.0f, never %d. mawk (1.3.4, what the printer has) converts %d through a 32-bit int and SATURATES
    # at 2147483647 -- so any figure past 2.1 GB came out as exactly 2147483647, which the GB formatting
    # then rendered as "2.1 GB". Expected happened to sit just under the ceiling and looked right;
    # the upper bound sat just over it and printed the same number, which is how it was noticed. It also
    # fed that truncated value into the does-it-fit check, so on a tighter stick it would have waved
    # through a backup that does not fit. gawk has no such limit, which is why an offline test passed.
    NF { r = $1 / chunk; n++; s += r; s2 += r*r }
    END {
      if (n == 0) { printf "%.0f %.0f\n", datab*0.35, datab*0.50; exit }
      mean = s / n
      var  = s2/n - mean*mean; if (var < 0) var = 0
      se   = sqrt(var / n)
      zfree = freeb * znum / zden
      # NOT named exp: that is awk s built-in exponential, and using it as a variable is a syntax error
      # -- one that would have taken the whole estimate down on the printer rather than skewing it.
      expd = datab * mean + zfree
      hi   = datab * (mean + 2*se) + zfree
      if (hi < expd * 1.10) hi = expd * 1.10
      printf "%.0f %.0f\n", expd, hi
    }'
}

find_usb_dir() {
  local d home
  # $HOME under sudo is root's, so "$HOME/printer_data/gcodes/USB" would miss the very mount point the
  # Arco actually uses. Take the invoking user's home when there is one.
  home="$HOME"
  [ -n "${SUDO_USER:-}" ] && home=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
  [ -n "$home" ] || home="$HOME"
  for d in "$USBDIR" /media/usb* /media/*/* /mnt/usb* "$home/printer_data/gcodes/USB" \
           /home/mks/printer_data/gcodes/USB; do
    [ -n "$d" ] && [ -d "$d" ] || continue
    [ "$(usb_device_of "$d")" = "$EMMC" ] && continue      # that is the eMMC itself, not a stick
    touch "$d/.arco-write-probe" 2>/dev/null || continue
    rm -f "$d/.arco-write-probe" 2>/dev/null
    echo "$d"; return 0
  done
  return 1
}

disarm() {
  hr; echo "  DISARM"; hr
  # The stick first (2026-12-14, I5-4/I5-7): the run's Wi-Fi file goes, and with it the marker the flasher needs.
  # Taken off BEFORE the rebuild, so a rebuild that fails below leaves an armed startup image that finds no marker
  # on this stick. Never fatal: a stick that is not plugged in is said, and noted for the next run.
  stick_cleanup || true
  rm -f "$STATE_DIR/flash.conf" \
        "$STATE_DIR/backup.conf" \
        "$STATE_DIR/tft-art.txt" \
        "$ITOOLS/hooks/arco-emmc-flash" \
        "$ITOOLS/scripts/init-premount/arco-emmc-flash"
  note "params + hooks removed"
  if [ "$TEST" = 1 ]; then
    note "[TEST] skipping update-initramfs"
  else
    # the one-shot unit stays when this fails: the next boot tries again (its conf and hooks are gone
    # already, so the rebuild is all that is left to do). "Fails" includes a startup image that does not
    # read back clean: the uInitrd the bootloader loads is what decides, not update-initramfs's exit
    # status (2026-11-30).
    run_update_initramfs || die "the startup image could not be confirmed free of the arming (see above) —
         it may still carry it. Pull the USB stick before the next restart (without it
         nothing is written) and run 'sudo bash $0 --disarm' again."
    note "initramfs rebuilt and read back — flash / backup disarmed."
  fi
  remove_autodisarm
}

# ---- one writing run at a time (2026-12-14) -------------------------------------------------------------
# --arm, --backup, --disarm and the automatic disarm at boot all rebuild the startup image. Nothing kept two of
# them apart, and two rebuilds at the same time can leave a damaged /boot/uInitrd. So every writing mode holds
# a flock on a file in STATE_DIR for its whole run: from before the checksum to the reboot. The lock lives on
# the open file descriptor 9 of this shell, so it ends with the process -- on every way out, an error or
# Ctrl-C included, and at the reboot. The file itself stays and means nothing without a holder, so a run cut
# off by a power cut never blocks the next start. Read-only modes (--check, the inspection, --help) take none.
# The holder writes its mode into the file. A run started right after a backup meets the automatic disarm, which
# rebuilds the startup image for up to a minute or two; it then waits for that and goes on by itself (2026-12-26:
# the first one to back up and install in one go was told "another run is at work"). TIDY_WAIT bounds that wait.
# Any other second run does not wait: it says so and changes nothing. The automatic disarm (ARCO_SELFFLASH_AUTODISARM,
# set by its unit) is the one that waits, for up to LOCK_WAIT: failing would leave the old arming in place for
# one more start, and whoever holds the lock may only be reading the summary before their `yes`. A run it waited
# for may have armed a new job for the next start; that one is not taken back. flock is part of util-linux on
# the factory system and on this image; where it is missing, the run goes on without the lock and says so.
# ARCO_SELFFLASH_LOCK_WAIT only exists for the tests.
INSTALL_LOCK="$STATE_DIR/install.lock"
LOCK_WAIT="${ARCO_SELFFLASH_LOCK_WAIT:-1800}"
case "$LOCK_WAIT" in ''|*[!0-9]*) LOCK_WAIT=1800 ;; esac
TIDY_WAIT="${ARCO_SELFFLASH_TIDY_WAIT:-300}"
case "$TIDY_WAIT" in ''|*[!0-9]*) TIDY_WAIT=300 ;; esac
lock_name(){ if [ "$MODE" = disarm ] && [ "${ARCO_SELFFLASH_AUTODISARM:-0}" = 1 ]; then echo autodisarm; else echo "$MODE"; fi; }
lock_mine(){ lock_name > "$INSTALL_LOCK" 2>/dev/null || true; }      # who holds it, for take_lock of another run
arming_stamp(){ ls -li --full-time "$STATE_DIR/flash.conf" "$STATE_DIR/backup.conf" 2>/dev/null; }
take_lock() {
  local before
  if ! command -v flock >/dev/null 2>&1; then
    warn "flock is missing here, so a second run of the installer at the same time is not held off -- going on."
    return 0
  fi
  if ! install -d "$STATE_DIR" 2>/dev/null || ! { : >> "$INSTALL_LOCK"; } 2>/dev/null; then
    warn "cannot open $INSTALL_LOCK, so a second run of the installer at the same time is not held off -- going on."
    return 0
  fi
  exec 9>>"$INSTALL_LOCK"
  if flock -n 9; then lock_mine; return 0; fi
  if [ "$MODE" = disarm ] && [ "${ARCO_SELFFLASH_AUTODISARM:-0}" = 1 ]; then
    before=$(arming_stamp)
    note "another run of the installer is at work -- waiting up to $(( LOCK_WAIT / 60 )) min for it to finish ..."
    flock -w "$LOCK_WAIT" 9 || die "another run of the installer was still at work after $(( LOCK_WAIT / 60 )) min — nothing
         was changed. The automatic disarm tries again at the next start."
    if [ -n "$(arming_stamp)" ] && [ "$(arming_stamp)" != "$before" ]; then
      note "the run it waited for armed a new flash or backup for the next start — left in place."
      exit 0
    fi
    lock_mine
    return 0
  fi
  if [ "$(cat "$INSTALL_LOCK" 2>/dev/null)" = autodisarm ]; then
    note "The printer has just restarted and is still tidying up after the last backup or install."
    note "This takes up to two minutes. Please wait, it goes on by itself ..."
    if flock -w "$TIDY_WAIT" 9; then lock_mine; note "done, going on."; return 0; fi
  fi
  die "another run of the installer is at work right now (install, backup or cancel).
         Nothing was changed. Try again when it has finished.
         Right after a restart it tidies up for a minute or two."
}

# ---- one command, a menu instead of four flags --------------------------------------------------
# The flags were the part people got wrong: --backup and --arm differ by one word, and one of them
# cannot be undone. A list says what each one does at the moment of choosing, which a flag typed from
# memory never does.
#
# Only when there is a terminal on both ends. Without one -- a pipe, a script, --yes -- the bare
# command keeps its old meaning, "inspect, change nothing", so nothing automated is disturbed.
#
# Choosing is NOT confirming. Item 3 walks into exactly the same summary and the same `yes` typed out in
# full as --arm; the target device is not typed (see the top of this file; wording 2026-12-14). The menu
# shortens the path to that question, never the question.
# What an earlier backup left on the stick, above the menu (2026-12-26). The flasher checks a new set as <name>.new and
# renames it only then, its .sha256 last: a name with its .sha256 is a complete backup, a .new is an unfinished one.
backup_state() {
  local EMMC="${EMMC:-}" usb f n sz seen=" "
  [ -n "$EMMC" ] || EMMC="$(detect_emmc 2>/dev/null)" || return 0
  usb="$(find_usb_dir)" || return 0
  for f in "$usb"/arco-emmc-backup*.img.gz.sha256; do
    [ -f "$f" ] || continue
    f="${f%.sha256}"; sz=$(img_size_of "$f"); [ "${sz:-0}" -gt 0 ] || continue
    note "backup on the stick: $(basename "$f")  ($(( sz / 1000000000 )).$(( sz / 100000000 % 10 )) GB)  complete"
  done
  for f in "$usb"/arco-emmc-backup*.img.gz.new "$usb"/arco-emmc-backup*.img.gz.new.[0-9][0-9][0-9]; do
    [ -f "$f" ] || continue
    n=$(basename "$f"); n="${n%%.new*}"
    case "$seen" in *" $n "*) continue ;; esac
    seen="$seen$n "
    warn "the last backup ($n) is NOT complete — make it again (2)."
  done
  return 0
}

choose_mode() {
  local a
  backup_state
  hr
  echo "  What would you like to do?"
  echo
  echo "    1) Check      Find the image, verify it, show the target."
  echo "                  Changes nothing."
  echo "    2) Back up    Optional, recommended: copy THIS printer's eMMC onto"
  echo "                  the stick first. It brings back what you have today."
  echo "    3) Install    Flash the image. Asks again before it writes."
  echo "                  IRREVERSIBLE once the write has started."
  echo "    4) Cancel     Undo a flash or backup that is already armed."
  echo "    5) Quit"
  hr
  read -rp "  Choice [1]: " a || a=""
  case "${a:-1}" in
    1|"") MODE=inspect ;;
    2)    MODE=backup  ;;
    3)    MODE=arm     ;;
    4)    MODE=disarm  ;;
    5)    note "nothing done."; exit 0 ;;
    # Anything else is a slip, and the safe reading of a slip in front of an irreversible tool is the
    # one that changes nothing -- never the one that flashes.
    *)    warn "not one of the choices -- taking it as 1 (check only)."; MODE=inspect ;;
  esac
}

if [ "$MODE_EXPLICIT" = 0 ] && [ "$ASSUME_YES" = 0 ] && [ -t 0 ] && [ -t 1 ]; then
  choose_mode
fi

case "$MODE" in
  inspect) stick_leftover_note; disclaimer; hr; echo "  INSPECT (no changes)"; hr; plan; echo; note "looks flashable. Arm with: sudo bash $0 --arm"; ;;
  arm)     take_lock; arm ;;
  backup)  take_lock; backup_emmc ;;
  disarm)  take_lock; disarm ;;
  check)   check_image ;;
esac
