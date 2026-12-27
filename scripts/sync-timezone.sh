#!/bin/sh
# sync-timezone.sh — keep /etc/timezone in step with /etc/localtime. Root; root-hook.sh calls it at every
# klipper start, by hand:  sudo sh scripts/sync-timezone.sh
#
# The display's setup sets the time zone with `timedatectl set-timezone` (polkit rule from optimize-boot.sh).
# systemd only moves the /etc/localtime link; Debian's old /etc/timezone stays at what the image shipped,
# Etc/UTC (test printer, 2026-11-20: localtime Europe/Berlin, /etc/timezone Etc/UTC). Klipper, Moonraker, Python and
# the display clock go by /etc/localtime, so nothing printed wrong -- but whatever still reads the old file
# sees UTC, and two answers to "which zone is this printer in" is one too many. The setup runs as the printer
# user and cannot write /etc, so the file is put right here, as root, at the next klipper start.
#
# Only when /etc/localtime is a link into zoneinfo (the zone's name is in the link); a copied file names no
# zone, and then nothing is touched. Never fails: root-hook.sh must not stop klipper over this.
lt="${ARCO_LOCALTIME:-/etc/localtime}"
tzf="${ARCO_TIMEZONE_FILE:-/etc/timezone}"

[ -L "$lt" ] || exit 0
target="$(readlink "$lt" 2>/dev/null)"        # one step only: -f would follow a zone alias to another name
case "$target" in
  */zoneinfo/*) zone="${target##*/zoneinfo/}" ;;
  *) exit 0 ;;
esac
case "$zone" in posix/*|right/*) zone="${zone#*/}" ;; esac
case "$zone" in
  ''|*[!A-Za-z0-9/_+-]*|/*|*/) exit 0 ;;
esac

[ "$(head -n 1 "$tzf" 2>/dev/null)" = "$zone" ] && exit 0
tmp="$tzf.arco-tmp.$$"
if printf '%s\n' "$zone" > "$tmp" 2>/dev/null && chmod 644 "$tmp" && mv -f "$tmp" "$tzf"; then
  echo "time zone: $tzf set to $zone (as /etc/localtime)"
else
  rm -f "$tmp" 2>/dev/null
  echo "time zone: could not write $tzf"
fi
exit 0
