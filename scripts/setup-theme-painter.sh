#!/bin/bash
# setup-theme-painter.sh — the Theme Painter (colours of the display) in the browser, and its popup in Mainsail/Fluidd.
#
# Usage:  sudo bash setup-theme-painter.sh            (idempotent; optimize-boot.sh runs it after every kit update)
#         sudo bash setup-theme-painter.sh remove     (takes the two lines out of both sites again)
#
# What it does to the nginx sites "mainsail" and "fluidd", and nothing else:
#   * one include line in the server block  -> http://<printer>/server/theme-painter/ serves web/theme-painter/ of the kit.
#     Under /server/ because both interfaces leave these addresses to the printer. The "^~" makes it win over the
#     site's own rule that hands /server/ to Moonraker.
#   * one include line in "location = /index.html" -> nginx adds popup.js to the page it hands out. The files of
#     Mainsail and Fluidd stay as they are, so their updates go on as before.
#
# A site that looks different from what is expected is left alone, and a configuration nginx does not accept is taken
# back: the web interface must never be down because of a colour page.
set -uo pipefail
NG="${ARCO_NGINX_DIR:-/etc/nginx}"
NGINX="${ARCO_NGINX_BIN:-nginx}"
LOGS="${ARCO_NGINX_LOG:-/var/log/nginx}"
KIT="$(cd "$(dirname "$0")/.." && pwd)"
WEB="$KIT/web/theme-painter"
S1="$NG/snippets/arco-theme-painter.conf"
S2="$NG/snippets/arco-theme-painter-index.conf"
L1="include $S1;"
L2="include $S2;"
# before kit 1.2.6 the page was for the design Flexit only and had other names
O1="$NG/snippets/arco-flexit.conf"
O2="$NG/snippets/arco-flexit-index.conf"
[ -d "$NG/sites-available" ] || { echo "no nginx sites at $NG -- nothing to do"; exit 0; }
[ "$(id -u)" = 0 ] || [ -n "${ARCO_NGINX_DIR:-}" ] || { echo "run with sudo"; exit 1; }
[ -f "$WEB/theme_painter.html" ] || [ "${1:-}" = remove ] || { echo "Theme Painter missing in $WEB"; exit 1; }

# While the image is built there is no log folder yet (it comes with the first start), and "nginx -t" fails without it:
# the colour page was missing in the image. So the folder is there for the check, and gone again when it was not before.
TMP="$(mktemp -d)" || exit 1
MADE=""
trap 'rm -rf "$TMP"; [ -z "$MADE" ] || rm -rf "$MADE"' EXIT
if [ ! -d "$LOGS" ]; then mkdir -p "$LOGS" && MADE="$LOGS"; fi

# A configuration that is broken already is not ours to judge: change nothing, or the check below blames this script.
if ! "$NGINX" -t >/dev/null 2>&1; then
  echo "nginx does not accept its own configuration right now -- colour page not set up"
  "$NGINX" -t 2>&1 | sed 's/^/    /'
  exit 1
fi

CHANGED=0
for f in "$S1" "$S2" "$O1" "$O2" "$NG/sites-available/mainsail" "$NG/sites-available/fluidd"; do
  [ -f "$f" ] && cp -p "$f" "$TMP/$(basename "$f")"
done
put(){  # put <file>: stdin -> file, only when it differs
  cat > "$TMP/new"
  if ! cmp -s "$TMP/new" "$1"; then cat "$TMP/new" > "$1" && CHANGED=1; fi
}
back(){
  for f in "$S1" "$S2" "$O1" "$O2" "$NG/sites-available/mainsail" "$NG/sites-available/fluidd"; do
    if [ -f "$TMP/$(basename "$f")" ]; then cat "$TMP/$(basename "$f")" > "$f"; else rm -f "$f"; fi
  done
}

if [ "${1:-}" != remove ]; then
  mkdir -p "$NG/snippets"
  put "$S1" <<CONF
# written by $KIT/scripts/setup-theme-painter.sh -- changes here are overwritten
location ^~ /server/theme-painter/ {
    alias $WEB/;
    index theme_painter.html;
    add_header Cache-Control "no-cache";
}
CONF
  put "$S2" <<'CONF'
# written by the kit's scripts/setup-theme-painter.sh -- changes here are overwritten
sub_filter '</title>' '</title><script src="/server/theme-painter/popup.js"></script>';
CONF
fi

for name in mainsail fluidd; do
  site="$NG/sites-available/$name"
  [ -f "$site" ] || continue
  # without our lines first, then put in where they belong: the same result however often it runs
  grep -vF -e "$L1" -e "$L2" -e "include $O1;" -e "include $O2;" "$site" > "$TMP/site"
  if [ "${1:-}" != remove ]; then
    if [ "$(grep -cE '^[[:space:]]*server_name[[:space:]]' "$TMP/site")" != 1 ]; then
      echo "$name: not one server block as expected -- left alone"
      continue
    fi
    awk -v a="$L1" -v b="$L2" '
      { print }
      /^[ \t]*server_name[ \t]/ { print "    " a }
      /^[ \t]*location[ \t]*=[ \t]*\/index\.html[ \t]*\{[ \t]*$/ { print "        " b }' "$TMP/site" > "$TMP/site2"
    grep -qF "$L2" "$TMP/site2" || echo "$name: no rule for index.html -- the colour page works, the popup does not"
    put "$site" < "$TMP/site2"
  else
    put "$site" < "$TMP/site"
  fi
done
if [ -f "$O1" ] || [ -f "$O2" ]; then rm -f "$O1" "$O2"; CHANGED=1; fi
if [ "${1:-}" = remove ] && { [ -f "$S1" ] || [ -f "$S2" ]; }; then rm -f "$S1" "$S2"; CHANGED=1; fi

[ "$CHANGED" = 1 ] || { echo "Theme Painter: already set up -- unchanged"; exit 0; }
if ! "$NGINX" -t >"$TMP/log" 2>&1; then
  echo "nginx rejected the change -- taken back:"
  sed 's/^/    /' "$TMP/log"
  back
  exit 1
fi
# only a running nginx: during the bake there is none, and while the setup portal is up it is stopped on purpose
if [ -z "${ARCO_NGINX_DIR:-}" ] && systemctl is-active --quiet nginx 2>/dev/null; then
  systemctl reload nginx 2>/dev/null || echo "nginx was not reloaded -- the change comes with the next start"
fi
if [ "${1:-}" = remove ]; then echo "Theme Painter: removed from the web interface"
else echo "Theme Painter: http://<printer>/server/theme-painter/ (popup: macro UNBOUND_THEME_PAINTER)"; fi
