#!/bin/bash
# lock-default-root.sh — lock root's password while it is still the one the base image came with.
#
# The image this kit is baked from shipped root with the base distribution's default password, the same on
# every such image, and its SSH server lets root log in with a password: every device on the network could log
# in as root. Nothing in the kit needs that login -- the printer's user has sudo, and the kit's own root work
# runs from systemd.
#
# Run by optimize-boot.sh as root: in the image bake, at the first start, and in the root-side run after an
# update. ONCE per printer: it looks at root's entry, acts, and writes a stamp; with the stamp in place it does
# nothing and says nothing. So an owner who gives root a password of their own (sudo passwd root, docs/FAQ.md)
# keeps it, whatever it is.
#   the default password   -> locked (passwd -l root)                      stamp "locked"
#   locked already         -> nothing to do                                stamp "was-locked"
#   any other password     -> left alone                                   stamp "own-password"
#   no password at all     -> left alone (SSH refuses an empty password)   stamp "no-password"
#   cannot tell            -> no stamp, exit 1: the next run tries again
#                             (no perl, an entry that cannot be read or compared, the lock did not take)
# Locking puts "!" in front of the stored password and nothing else: no login as root with a password (SSH,
# console, su); sudo, root's services and root's cron jobs are not affected.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
SHADOW=/etc/shadow
STAMP=/var/lib/arco-unbound/root-login
DEFAULT=1234

[ -e "$STAMP" ] && exit 0
[ "$(id -u)" = 0 ] || { echo "  root login: not checked (needs root)"; exit 1; }
[ -r "$SHADOW" ] || { echo "  root login: not checked ($SHADOW cannot be read)"; exit 1; }

entry() { awk -F: '$1 == "root" { print $2; found = 1 } END { exit !found }' "$SHADOW"; }
stamp() {
  mkdir -p "$(dirname "$STAMP")" 2>/dev/null
  printf '%s %s\n' "$1" "$(date -u +%Y-%m-%d)" > "$STAMP" 2>/dev/null \
    || { echo "  root login: could not write $STAMP -- checked again at the next run"; exit 1; }
}

hash="$(entry)" || { echo "  root login: not checked (no entry for root in $SHADOW)"; exit 1; }
case "$hash" in
  '!'*|'*'*) stamp was-locked
             echo "  root login: root's password is locked already -- nothing to do"; exit 0;;
  '')        stamp no-password
             echo "  root login: root has no password at all -- left as it is"; exit 0;;
esac

command -v perl >/dev/null 2>&1 || { echo "  root login: not checked (perl is missing)"; exit 1; }
# crypt() with the stored entry as the salt gives the entry back when the password fits. A hash type the C
# library does not know comes back as a short failure token: then nothing can be said, and nothing is done.
H="$hash" P="$DEFAULT" perl -e '
  my $r = crypt($ENV{P}, $ENV{H});
  exit 2 unless defined $r && length($r) == length($ENV{H});
  exit($r eq $ENV{H} ? 0 : 1);'
case $? in
  1) stamp own-password
     echo "  root login: root has a password of its own -- left as it is"; exit 0;;
  0) ;;
  *) echo "  root login: not checked (root's entry cannot be compared on this system)"; exit 1;;
esac

if command -v passwd >/dev/null 2>&1; then passwd -l root >/dev/null 2>&1
else usermod -L root >/dev/null 2>&1; fi
case "$(entry)" in
  '!'*) stamp locked
        echo "  root login: root still had the base image's default password -- locked."
        echo "              Everything goes through the printer's user and sudo; 'sudo passwd root' sets a"
        echo "              password of your own and unlocks it again (docs/FAQ.md, \"Can I log in as root?\")";;
  *)    echo "  root login: WARN root still has the default password and locking it did not work"; exit 1;;
esac
exit 0
