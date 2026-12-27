#!/bin/bash
# render-png.sh — the theme's .png files from its .svg files (Inkscape 1.x on the PATH, or INKSCAPE=/path/to/it).
#   sidebar-logo.svg   -> sidebar-logo.png 144x144 (+ the copy in variants/shared)
#   unbound-wordmark.svg -> unbound-wordmark.png 1474x180 (for the flasher's progress screen)
#   favicon-source.svg -> favicon-16x16 / -32x32 (+ copies), apple-touch-icon 180, android-chrome 192 / 512
# The .svg files carry outlines only (gen_worm.py, gen_logo.py, gen_fav_burst.py), so the result does not depend on any font.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
set -euo pipefail
cd "$(dirname "$0")"
INK="${INKSCAPE:-inkscape}"
command -v "$INK" >/dev/null 2>&1 || { echo "Inkscape not found (set INKSCAPE=/path/to/inkscape)"; exit 1; }
png() { "$INK" "$1" --export-type=png --export-filename="$2" -w "$3" -h "$4" ${5:+-b "$5"} >/dev/null 2>&1; echo "  $2 (${3}x${4})"; }
png sidebar-logo.svg   sidebar-logo.png 144 144
png unbound-wordmark.svg unbound-wordmark.png 1474 180
png favicon-source.svg favicon-16x16.png 16 16
png favicon-source.svg favicon-32x32.png 32 32
png favicon-source.svg apple-touch-icon.png 180 180 '#0e2247'     # iOS paints transparent parts black
png favicon-source.svg android-chrome-192x192.png 192 192
png favicon-source.svg android-chrome-512x512.png 512 512
# Inkscape writes its name into a tEXt chunk; strip_png.py removes text and time chunks before the copies are made
command -v python3 >/dev/null 2>&1 || { echo "python3 not found (needed by strip_png.py)"; exit 1; }
python3 strip_png.py sidebar-logo.png unbound-wordmark.png favicon-16x16.png favicon-32x32.png apple-touch-icon.png \
  android-chrome-192x192.png android-chrome-512x512.png
cp sidebar-logo.png favicon-16x16.png favicon-32x32.png variants/shared/
echo "copies in variants/shared refreshed"
