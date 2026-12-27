#!/bin/bash
# _arco-lib.sh — shared helpers + actions for the `unbound` menu (scripts/unbound_setup.sh) and the menu
# scripts it calls (display-menu.sh, ams-menu.sh, net-menu.sh, ...).
# Not meant to be run directly; sourced by the front-ends (which set $DIR). Defines functions and colours only,
# so sourcing it has no side effects.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.

C0='\033[0m'; CG='\033[1;32m'; CC='\033[1;36m'; CY='\033[1;33m'; CR='\033[1;31m'; CW='\033[1;37m'

header() {
  clear 2>/dev/null || true
  printf "${CC}
   /=================================================\\
   |     ${CW}~~  Arco Unbound - Bookworm Edition  ~~${CC}     |
   \\=================================================/${C0}\n"
  if [ -n "${1:-}" ]; then printf "${CW}   %s${C0}\n\n" "$1"; else printf "\n"; fi
}

# ── does the MCU firmware fit the Klipper on this host? ─────────────────────────────────────────────
# Menu item 1 used to assert "your MCUs still need v0.13 firmware!" unconditionally, and someone who had
# already flashed read it as a fault on the printer. Ask the machine instead.
#
# ONE RULE, the same one the display applies (arcoscreen/ownmcu.py) and docs/MCU-FLASH.md describes:
#   CURRENT    every MCU runs exactly the host Klipper's version ("-dirty" ignored on both sides: the
#              kit's Klipper tree is dirty by design, and firmware built from it says so)
#   DIFFERENT  at least one MCU runs another version, but every one is v0.13 or later: the printer works,
#              flashing is recommended -- a hint, not a fault
#   OLD        at least one MCU is older than v0.13: it has to be flashed
#   UNKNOWN    klippy is not up, or a version cannot be read -- and that is exactly the moment somebody is
#              deciding whether to flash, so guessing either way is worse than saying so
# Same source as the display: Moonraker -- printer/info for the host version, mcu_version of every mcu
# object for the firmware. Every MCU is checked, not just the first: the F407 and the F103 are flashed in
# separate steps and one of them can fail on its own.
mcu_state(){
  python3 - <<'PY' 2>/dev/null || printf 'UNKNOWN\n'
import json, re, sys, urllib.parse, urllib.request
B = "http://127.0.0.1:7125"
def get(p):
    with urllib.request.urlopen(B + p, timeout=3) as r:
        return json.load(r)["result"]
def base(v):
    v = (v or "").strip()
    return v[:-6] if v.endswith("-dirty") else v
def num(v):
    m = re.match(r"v?(\d+)\.(\d+)", (v or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None
try:
    host = base(get("/printer/info").get("software_version", ""))
    names = [o for o in get("/printer/objects/list")["objects"]
             if o == "mcu" or o.startswith("mcu ")]
    if not names:
        print("UNKNOWN"); sys.exit()
    st = get("/printer/objects/query?" + "&".join(urllib.parse.quote(n) for n in names))["status"]
    vers = [base((st.get(n) or {}).get("mcu_version", "")) for n in names]
    if not all(vers) or None in [num(v) for v in vers]:
        print("UNKNOWN")                      # answered, but without a readable version: do not guess
    elif [v for v in vers if num(v) < (0, 13)]:
        print("OLD")
    elif host and all(v == host for v in vers):
        print("CURRENT")
    elif host:
        print("DIFFERENT")
    else:
        print("UNKNOWN")                      # MCUs fine, but the host version cannot be read to compare
except Exception:
    print("UNKNOWN")
PY
}

pause(){ printf "\n${CW}   ... press ENTER to continue${C0}"; read -r _; }

# printing | paused | standby | complete | cancelled | error | "" (Moonraker not answering)
print_state(){
  curl -s --max-time 4 "http://127.0.0.1:7125/printer/objects/query?print_stats" 2>/dev/null \
    | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1
}
is_printing(){ case "$(print_state)" in printing|paused) return 0;; esac; return 1; }

# ── the display host ──────────────────────────────────────────────────────────────────────────────
# arcoscreen is a systemd USER service of mks (linger on). As mks that is plain `systemctl --user`; as root
# (sudo, a root shell) it has to be asked through mks's own user manager, or systemctl finds nothing.
_display_ctl(){   # start|stop|restart|is-active
  local uid; uid=$(id -u mks 2>/dev/null || echo 1000)
  if [ "$(id -u)" = 0 ]; then
    sudo -u mks XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user "$1" arcoscreen 2>/dev/null
  else
    XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$uid}" systemctl --user "$1" arcoscreen 2>/dev/null
  fi
}
_display_is_active(){ _display_ctl is-active >/dev/null; }

# ── the USB stick, if one is mounted and writable ─────────────────────────────────────────────────
find_stick(){
  local d
  for d in /media/usb* /media/*/* /mnt/usb* "$HOME/printer_data/gcodes/USB"; do
    [ -d "$d" ] && touch "$d/.arco-probe" 2>/dev/null && { rm -f "$d/.arco-probe"; echo "$d"; return 0; }
  done
  return 1
}

# ── marked blocks in config files (optional packages) ──────────────────────────────────────────────
# _cfg_block add <file> <tag> <where>   (block text on stdin)    _cfg_block remove <file> <tag>
#                _cfg_block has <file> <tag>
# A block sits between "# >>> arco-unbound: <tag> >>>" and "# <<< arco-unbound: <tag> <<<", so `remove`
# takes out exactly what `add` put in and nothing of the owner's. <where>:
#   end      the end of the file -- but above Klipper's SAVE_CONFIG block, because a normal line after its
#            "#*# <--- SAVE_CONFIG" header makes Klipper throw the whole autosave block away
#   include  right after the last [include ...] of the file's top block of includes (falls back to `end`)
# A copy of the file is kept as <file>.<tag>.bak before every change.
_cfg_block(){
  # The block arrives on OUR stdin; python's stdin is the heredoc with its code, so hand it over by env.
  local body=""; [ "${1:-}" = add ] && body="$(cat)"
  ARCO_BLOCK="$body" python3 - "$@" <<'PY'
import os, re, shutil, sys, tempfile
op, path, tag = sys.argv[1], sys.argv[2], sys.argv[3]
where = sys.argv[4] if len(sys.argv) > 4 else 'end'
BEGIN, END = '# >>> arco-unbound: %s >>>' % tag, '# <<< arco-unbound: %s <<<' % tag
try:
    src = open(path, encoding='utf-8', errors='surrogateescape').read()
except FileNotFoundError:
    src = ''
nl = '\r\n' if '\r\n' in src else '\n'
lines = src.replace('\r\n', '\n').split('\n')
has = BEGIN in lines
if op == 'has':
    sys.exit(0 if has else 1)
if op == 'remove':
    if not has:
        sys.exit(0)
    a = lines.index(BEGIN)
    b = lines.index(END, a) if END in lines[a:] else a
    del lines[a:b + 1]
    if a < len(lines) and a > 0 and not lines[a].strip() and not lines[a - 1].strip():
        del lines[a]                                 # the blank line `add` put after the block
elif op == 'add':
    if has:
        sys.exit(0)                                  # already there: adding twice must change nothing
    body = os.environ.get('ARCO_BLOCK', '').rstrip('\n').split('\n')
    block = [BEGIN] + body + [END]
    pos = None
    if where == 'include':
        last = None
        for i, l in enumerate(lines):
            s = l.strip()
            if s.startswith('[include '):
                last = i
            elif s.startswith('[') and last is not None:
                break
        if last is not None:
            pos = last + 1
    if pos is None:
        save = next((i for i, l in enumerate(lines) if re.match(r'^#\*#\s*<-+\s*SAVE_CONFIG', l)), None)
        if save is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += [''] + block + ['']
            pos = -1
        else:
            k = save
            while k > 0 and not lines[k - 1].strip():
                k -= 1
            lines[k:k] = [''] + block
            pos = -1
    if pos != -1:
        lines[pos:pos] = block
else:
    sys.exit('usage: _cfg_block add|remove|has <file> <tag> [end|include]')
if src:
    shutil.copy2(path, '%s.%s.bak' % (path, tag))
# written beside the file and moved over it in one step: cut short half-way (a full disk, a power cut)
# the old file is still whole. Mode and owner stay; a link stays a link.
real = os.path.realpath(path)
fd, tmp = tempfile.mkstemp(prefix='.%s.' % os.path.basename(real), dir=os.path.dirname(real))
try:
    with os.fdopen(fd, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(nl.join(lines))
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(real):
        st = os.stat(real)
        os.chmod(tmp, st.st_mode & 0o7777)
        if (os.stat(tmp).st_uid, os.stat(tmp).st_gid) != (st.st_uid, st.st_gid):
            os.chown(tmp, st.st_uid, st.st_gid)
    else:
        os.chmod(tmp, 0o644)
    os.replace(tmp, real)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
}

# ---- 1  MCUs -------------------------------------------------------------------------------------
a_flash(){ bash "$DIR/flash_mcus.sh"; }

# ---- i  whole system: image backup / restore / back to Buster ----------------------------------
a_image_backup(){
  printf "${CW}   Save the whole system${C0} — a disk image of this printer onto a USB stick.\n\n"
  printf "   What you get: ${CW}arco-emmc-backup-unbound.img.gz${C0} (about 2 GB), with a .sha256\n"
  printf "   and a .rawsize beside it. A ${CW}bootable disk image${C0}: every file, the\n"
  printf "   partition table, the bootloader. It can be written back onto an eMMC to put\n"
  printf "   this printer back exactly as it is now.\n\n"
  printf "   Entry ${CW}2${C0} is the other kind — your ${CW}settings${C0} only, as\n"
  printf "   arco-user-settings-<date>.tar.gz, a few MB. Quick and no reboot, but it\n"
  printf "   cannot be flashed and will not revive a printer that no longer boots.\n\n"
  printf "${CC}   How it works: the printer reboots, images the eMMC before the system starts\n"
  printf "   (the only moment it is not in use, which is what makes the copy consistent),\n"
  printf "   then reboots back into what you have now. Nothing here is written to or\n"
  printf "   changed. Pulling the stick at any point cancels it.${C0}\n\n"
  printf "   Measured on a 32 GB eMMC: about half an hour, and the file came out at\n"
  printf "   2.3 GB. An 8 GB eMMC is proportionally quicker. Use a stick of 8 GB or\n"
  printf "   more; it tells you before starting if there is not enough room.\n\n"
  printf "${CR}   Keep the file to yourself:${C0} it is a byte-for-byte copy, so it carries your\n"
  printf "   WiFi password, SSH keys and any API tokens. Never post it anywhere.\n\n"
  local sf="$DIR/../selfflash/install-unbound.sh"
  if [ ! -f "$sf" ]; then
    printf "${CR}   selfflash/install-unbound.sh is not in this kit — cannot back up.${C0}\n"; return 1
  fi
  # Say it here, before the confirmation, rather than letting the script refuse after the reboot prompt.
  local stick; stick="$(find_stick)" || stick=""
  if [ -z "$stick" ]; then
    printf "${CR}   No writable USB stick found.${C0} Plug a FAT32 stick in (it mounts under\n"
    printf "   ~/printer_data/gcodes/USB), then come back — nothing was changed.\n"
    return 1
  fi
  printf "   Stick found at ${CW}%s${C0}, %s free.\n\n" "$stick" \
    "$(df -h --output=avail "$stick" 2>/dev/null | tail -1 | tr -d ' ')"
  # Said at the point of saving, because this is the only moment it can still be acted on: an image
  # taken now restores Arco Unbound. The one that takes a printer back to the factory system has to be
  # made BEFORE the migration, on the original Buster, and afterwards it cannot be produced at all --
  # the system it would copy is gone.
  printf "${CY}   Going back to the factory Buster system later needs an image of\n"
  printf "   the ORIGINAL system — made before this project was installed. Saving\n"
  printf "   now gives you an Arco Unbound image, which restores Arco Unbound.${C0}\n\n"
  # Three items on one prompt line came to 87 characters, which wraps in an 80-column PuTTY.
  printf "   [s] save an image now      [r] restore from an image\n"
  printf "   [b] going back to Buster   ${CC}(removes Arco Unbound entirely)${C0}\n\n"
  printf "   Choose, or ENTER to go back: "; read -r x
  case "$x" in
    s|S) printf "\n${CC}   Starting — the first step measures the eMMC and takes about a\n"
         printf "   minute with nothing on screen. That is normal. Please wait.${C0}\n"
         sudo bash "$sf" --backup;;
    r|R) a_image_restore "$stick" "$sf";;
    b|B) a_revert_to_buster "$stick" "$sf";;
    *) echo "  (nothing done)";;
  esac
}

# Going back to the original Buster system. This lives next to restore because it IS a restore -- plus
# the half that a restore alone silently skips: the MCUs. Swapping the eMMC back to Buster is not
# enough, the firmware sits on the chips. A Buster host (Klipper v0.11) will not talk to MCUs running
# v0.13, so the printer boots and then cannot find its own hardware, with nothing saying why.
#
# The order is the whole reason this is a guided action rather than a note in the manual: the MCU
# flasher needs katapult, dfu-util and a modern Python, i.e. it needs THIS system. Do it after the
# eMMC is back on Buster and the tools are gone -- then only opening the printer helps. So: MCUs
# first, eMMC second, and the menu enforces it.
#
# We cannot always tell an original image from one of ours: backups are named by the system they hold
# (-stock, -unbound, -unleashed), but older tools wrote a bare arco-emmc-backup.img.gz, and looking
# inside would mean unpacking gigabytes. So it is asked, and the question says exactly what is asserted.
#
# Everything is checked before the first write (audit 2026-11-30). The checks used to come with each step: the MCUs
# and the display were flashed, and only then did the installer refuse a damaged image -- or take a "no" at its own
# last question and report "nothing changed" over two boards already on Buster firmware. Now: the two MCU files
# (flash-buster-mcus.sh check), the display file as factory firmware (flashcli --check --factory) and the image as
# restorable (install-unbound.sh --check: checksum, size against this eMMC, the whole gzip stream), then ONE
# confirmation naming every step, then the steps. The installer is called with --yes: its question would come after
# the boards were written, which is the very order this replaces.
#
# The state reached is kept per step in ~/.arco-unbound/revert-to-buster.state, so a way back cut short (a failed
# display upload, the stick pulled, a "no" from a tool) is continued at the open step instead of starting from a
# printer whose state nobody remembers. The eMMC step reads it too: it is armed only once that file says the MCUs
# are on Buster firmware and the display is settled.
_revert_file(){ printf '%s/.arco-unbound/revert-to-buster.state' "$HOME"; }
_revert_get(){ sed -n "s/^$1=//p" "$(_revert_file)" 2>/dev/null | tail -1; }
_revert_set(){
  local f; f="$(_revert_file)"
  mkdir -p "${f%/*}" 2>/dev/null || return 1
  { grep -v "^$1=" "$f" 2>/dev/null; printf '%s=%s\n' "$1" "$2"; } > "$f.new" && mv -f "$f.new" "$f"
}
_revert_display_settled(){ case "$(_revert_get display)" in done|skipped) return 0;; esac; return 1; }
_revert_say_state(){
  case "$(_revert_get mcus)" in
    done)    printf "     · MCUs: Buster firmware (v0.11) written\n";;
    partial) printf "     · MCUs: touched, not complete (the MCU output said which board)\n";;
    *)       printf "     · MCUs: not touched\n";;
  esac
  case "$(_revert_get display)" in
    done)    printf "     · display: factory firmware written, the panel checked afterwards\n";;
    skipped) printf "     · display: kept as it was (no factory display firmware, as chosen)\n";;
    failed)  printf "     · display: upload not complete or not confirmed\n";;
    *)       printf "     · display: not touched\n";;
  esac
  if [ "$(_revert_get emmc)" = armed ]; then
    printf "     · eMMC: armed earlier, but this system still runs: it was not written\n"
  else
    printf "     · eMMC: not touched\n"
  fi
}
# The display file must be the factory firmware, not the kit's own under another name (flashcli exit 3 refuses it).
_revert_tft_check(){ (cd "$DIR/.." && python3 -m arcoscreen.flashcli --check --factory "$1"); }
# The image, checked the way the installer will write it, with nothing written. Sets REVERT_TARGET from the line
#   CHECK OK image=<name> target=<device> raw=<bytes>
REVERT_TARGET=""
_revert_image_check(){
  local sf="$1" img="$2" log rc
  REVERT_TARGET=""
  log=$(mktemp 2>/dev/null) || log="/tmp/arco-revert-check.$$"
  sudo ARCO_RESTORING=1 bash "$sf" --check --image "$img" 2>&1 | tee "$log"
  rc=${PIPESTATUS[0]}
  REVERT_TARGET=$(sed -n 's/^CHECK OK .*target=\([^ ]*\).*/\1/p' "$log" | tail -1)
  if [ "$rc" = 2 ] && grep -q 'unknown arg: --check' "$log"; then
    printf "${CR}   This kit's selfflash/install-unbound.sh cannot check an image without\n"
    printf "   arming it (no --check). Update the kit, then start again.${C0}\n"
  fi
  rm -f "$log"
  [ "$rc" = 0 ] && [ -n "$REVERT_TARGET" ]
}
# Said wherever the way back stops: before anything was written that is "nothing", afterwards it is the state.
_revert_stopped(){   # $1 = 1 when a state file was there or something was written in this run
  if [ "$1" = 1 ] && [ -f "$(_revert_file)" ]; then
    printf "   Where things stand:\n"
    _revert_say_state
  else
    printf "   Nothing was written: the MCUs, the display and the eMMC are as they were.\n"
  fi
}

a_revert_to_buster(){
  local stick="$1" sf="$2" pick="${3:-}" fb="$DIR/../revert-to-buster/flash-buster-mcus.sh"
  local tft="" y sure prior=0 fresh=1 mcus_done=0 disp_done=0 rc steps=0 s=0
  printf "\n${CR}   ══ Going back to Buster ══${C0}\n\n"
  printf "${CW}   This removes Arco Unbound from this printer, completely.${C0}\n\n"
  printf "   Gone afterwards, among others:\n"
  printf "     · the current Klipper and the Bookworm system — back to v0.11 on Buster\n"
  printf "     · the Unbound display firmware and the arco_ams AMS driver\n"
  printf "     · sensorless XY homing, the AddOn macros, the belt and idler tools\n"
  printf "     · Fluidd, the Arco Mainsail theme, the WiFi setup portal\n"
  printf "     · this backup and restore feature itself\n"
  printf "   Your prints and your Orca profiles stay on the stick or PC they are on —\n"
  printf "   this is about the printer's own system.\n\n"
  printf "${CY}   You need an image of the ORIGINAL system on the stick${C0} — one made\n"
  printf "   BEFORE this project (or its predecessor) was installed. A factory\n"
  printf "   firmware update package is not one: that is an update, not a system.\n"
  printf "   Without such an image this cannot be done from here at all.\n\n"
  printf "${CY}   The display firmware is not part of the eMMC.${C0} The panel runs the\n"
  printf "   Unbound display firmware; the factory system needs its own. Put the\n"
  printf "   factory display firmware (.tft from Phrozen's official Arco firmware\n"
  printf "   package) on the stick too: it is written between the MCUs and the eMMC.\n\n"
  if [ ! -f "$fb" ]; then
    printf "${CR}   revert-to-buster/flash-buster-mcus.sh is not in this kit — stopping.${C0}\n"; return 1
  fi
  # A way back that was started here and did not finish: continue at the open step, or start from the first.
  if [ -f "$(_revert_file)" ]; then
    prior=1
    printf "${CY}   A way back to Buster was started here and did not finish:${C0}\n"
    _revert_say_state
    printf "\n   [c] continue at the open step   [s] start again from the first step\n"
    printf "   Choose, or ENTER to go back: "; read -r y
    case "$y" in
      c|C) fresh=0
           pick=$(_revert_get image); tft=$(_revert_get tft); [ "$tft" = none ] && tft=""
           [ "$(_revert_get mcus)" = done ] && mcus_done=1
           _revert_display_settled && disp_done=1
           if [ -z "$pick" ] || ! _arco_img_present "$pick"; then
             printf "${CR}   The image of that run is not there:${C0} %s\n" "${pick:-?}"
             printf "   Put that stick back in, then continue. Nothing more was done.\n"
             return 1
           fi
           if [ "$disp_done" = 0 ] && [ -n "$tft" ] && [ ! -f "$tft" ]; then
             printf "${CR}   The display firmware of that run is not there:${C0} %s\n" "$tft"
             printf "   Put that stick back in, then continue. Nothing more was done.\n"
             return 1
           fi;;
      s|S) pick="";;
      *)   echo "  (nothing done)"; return 0;;
    esac
  fi
  if [ "$fresh" = 1 ]; then
    if [ -z "$pick" ]; then
      # Any *.img.gz with a checksum, minus our release images: a factory image the owner named something of
      # their own is still perfectly valid, and refusing it over a filename would be silly.
      local imgs="" f skipped=0 n
      # BOTH shapes. The glob alone matches whole files only -- a split backup exists solely as
      # PREFIX.img.gz.001, .002, ... The second arm picks up the .001 part and hands on the plain name,
      # which is what the flasher wants and what the sidecar is called.
      for f in "$stick"/*.img.gz "$stick"/*.img.gz.001; do
        case "$f" in *.001) f="${f%.001}";; esac
        _arco_img_present "$f" && [ -f "$f.sha256" ] || continue
        case "
$imgs" in *"
$f
"*) continue;; esac
        case "$(basename "$f")" in
          Arco-Unbound*|Arco-Unleashed*) continue;;   # release images, not anyone's backup
          # A backup named -unbound or -unleashed holds a Bookworm system of this project, so writing it here
          # would flash the MCUs back to v0.11 for a system that needs v0.13. It is not a candidate at any
          # price; the name answers it, so nobody has to remember.
          *-unbound*|*-unleashed*) skipped=$((skipped+1)); continue;;
        esac
        imgs="$imgs$f
"
      done
      if [ -z "$imgs" ]; then
        printf "${CR}   No usable image on this stick:${C0} %s\n" "$stick"
        printf "   There must be a .img.gz — or the .001, .002 parts of one —\n"
        printf "   with its .sha256 beside it. If you never took one before installing,\n"
        printf "   this is the end of the road from here: the original system no longer\n"
        printf "   exists on this printer to copy.\n"
        [ "$skipped" -gt 0 ] && printf "   (%s image(s) of this project were left out on purpose.)\n" "$skipped"
        _revert_stopped "$prior"
        return 1
      fi
      # NUMBERED, because the prompt below asks for a number.
      printf "   Found:\n\n"
      printf '%s' "$imgs" | { i=0; while IFS= read -r f; do
        [ -n "$f" ] || continue
        i=$((i+1))
        printf "     ${CW}%s)${C0} %s  ${CC}%s, %s${C0}\n" "$i" "$(basename "$f")" \
          "$(_arco_img_size "$f")$(_arco_img_parts "$f")" "$(_arco_img_date "$f")"
      done; }
      n=$(printf '%s' "$imgs" | grep -c .)
      if [ "$n" = 1 ]; then
        pick=$(printf '%s' "$imgs" | head -1)
      else
        printf "\n   Which one? [1-%s] / ENTER=back: " "$n"; read -r y
        case "$y" in ''|*[!0-9]*) echo "  (nothing done)"; return 0;; esac
        [ "$y" -ge 1 ] && [ "$y" -le "$n" ] || { echo "  (nothing done)"; return 0; }
        pick=$(printf '%s' "$imgs" | sed -n "${y}p")
      fi
    fi
    printf "\n   Using: ${CW}%s${C0}\n" "$(basename "$pick")"
    printf "${CR}   Is that an image of the ORIGINAL factory system, taken before this\n"
    printf "   project was installed?${C0} If it is not, the MCUs would be flashed back\n"
    printf "   to v0.11 for a system that expects v0.13 or newer, and the printer would not\n"
    printf "   run. [y/N]: "; read -r y
    case "$y" in y|Y) : ;; *) echo "  (nothing done)"; return 0;; esac
    # The factory display firmware (2026-11-14: under Unleashed the panel kept its factory firmware, so the
    # display was never part of the way back; under Unbound it is). Any .tft on the stick except our own: by name
    # here, by content in the check below (a renamed copy of the kit's own passed as factory firmware, 2026-11-30).
    local tfts="" t ntft
    for t in "$stick"/*.tft "$stick"/*.TFT; do
      [ -f "$t" ] || continue
      case "$(basename "$t")" in [Aa]rco-[Uu]nbound*) continue;; esac
      tfts="$tfts$t
"
    done
    ntft=$(printf '%s' "$tfts" | grep -c .)
    if [ "$ntft" = 0 ]; then
      printf "\n${CY}   No factory display firmware (.tft) on the stick.${C0} Without it the\n"
      printf "   panel keeps the Unbound display firmware, which the factory system\n"
      printf "   cannot drive: the display will not work on Buster until it is flashed.\n"
      printf "   Go on WITHOUT the display? [y/N]: "; read -r y
      case "$y" in y|Y) : ;; *) echo "  (nothing done -- put the .tft on the stick and start again)"; return 0;; esac
    elif [ "$ntft" = 1 ]; then
      tft=$(printf '%s' "$tfts" | head -1)
    else
      printf "\n   Display firmware found:\n\n"
      printf '%s' "$tfts" | { i=0; while IFS= read -r t; do
        [ -n "$t" ] || continue
        i=$((i+1)); printf "     ${CW}%s)${C0} %s\n" "$i" "$(basename "$t")"
      done; }
      printf "\n   Which one? [1-%s] / ENTER=back: " "$ntft"; read -r y
      case "$y" in ''|*[!0-9]*) echo "  (nothing done)"; return 0;; esac
      [ "$y" -ge 1 ] && [ "$y" -le "$ntft" ] || { echo "  (nothing done)"; return 0; }
      tft=$(printf '%s' "$tfts" | sed -n "${y}p")
    fi
    [ -n "$tft" ] && printf "   Display: ${CW}%s${C0}\n" "$(basename "$tft")"
    [ -z "$tft" ] && disp_done=1                 # kept as it is, by choice: settled once the way back starts
  fi

  # Everything checked before anything is written; the first problem stops it.
  printf "\n${CC}   Checking everything before anything is written...${C0}\n"
  rc=0
  if [ "$mcus_done" = 0 ]; then
    printf "\n   MCU firmware (both files against SHA256SUMS.txt):\n"
    bash "$fb" check || rc=1
  fi
  if [ "$rc" = 0 ] && [ -n "$tft" ] && [ "$disp_done" = 0 ]; then
    printf "\n   Display firmware (must be the factory firmware):\n"
    _revert_tft_check "$tft" || rc=1
  fi
  if [ "$rc" = 0 ]; then
    printf "\n   eMMC image (checksum, size against this eMMC, the whole gzip stream;\n"
    printf "   reads all of it, a few minutes):\n"
    _revert_image_check "$sf" "$pick" || rc=1
  fi
  if [ "$rc" != 0 ]; then
    printf "\n${CR}   Stopped by the check above — nothing was written by this run.${C0}\n"
    _revert_stopped "$prior"
    printf "   Fix what is named above and start again.\n"
    return 1
  fi

  # ONE confirmation for the whole way, naming every step still to come.
  [ "$mcus_done" = 0 ] && steps=$((steps+1))
  [ -n "$tft" ] && [ "$disp_done" = 0 ] && steps=$((steps+1))
  steps=$((steps+1))
  printf "\n${CR}   Last stop.${C0} Everything was checked. These happen in this order and\n"
  printf "   without a way back, each only when the one before it succeeded:\n"
  if [ "$mcus_done" = 0 ]; then
    s=$((s+1))
    printf "     %s. both MCUs (F103 toolhead, F407 mainboard) are flashed to Buster\n" "$s"
    printf "        firmware (Klipper v0.11). Klipper here stops connecting straight\n"
    printf "        away — that is expected.\n"
  fi
  if [ -n "$tft" ] && [ "$disp_done" = 0 ]; then
    s=$((s+1))
    printf "     %s. the factory display firmware %s is written to the panel\n" "$s" "$(basename "$tft")"
    printf "        (about 15 minutes; do not switch off), then the panel is asked\n"
    printf "        that it no longer runs the Unbound display firmware.\n"
  elif [ -z "$tft" ]; then
    printf "        (the display keeps the Unbound display firmware, as chosen: it will\n"
    printf "        not work on Buster until it is flashed)\n"
  fi
  s=$((s+1))
  printf "     %s. the eMMC %s is armed to be overwritten with\n" "$s" "$REVERT_TARGET"
  printf "        %s, and the printer reboots into that at once.\n" "$(basename "$pick")"
  printf "   The eMMC must come last: afterwards this system is gone, and with it\n"
  printf "   the only tools that can reach the MCUs and the panel without opening\n"
  printf "   the printer. If a step fails, the steps after it do not run, and [b]\n"
  printf "   continues at the open step.\n\n"
  printf "${CW}   Type${C0} REMOVE UNBOUND ${CW}to go ahead, anything else cancels: ${C0}"
  read -r sure
  if [ "$sure" != "REMOVE UNBOUND" ]; then
    if [ "$prior" = 1 ]; then echo "  (nothing more done)"; else echo "  (nothing done)"; fi
    return 0
  fi
  _revert_set image "$pick"
  _revert_set tft "${tft:-none}"
  [ -z "$tft" ] && _revert_set display skipped
  s=0

  if [ "$mcus_done" = 0 ]; then
    s=$((s+1))
    printf "\n${CC}   %s/%s — flashing the MCUs back to v0.11...${C0}\n" "$s" "$steps"
    bash "$fb" all; rc=$?
    case "$rc" in
      0) _revert_set mcus done;;
      1) printf "\n${CR}   MCU flash did not start — nothing was written to the MCUs.${C0}\n"
         # nothing written by this run and nothing before it: no state to continue from
         [ "$prior" = 0 ] && rm -f "$(_revert_file)"
         _revert_stopped "$prior"
         printf "   Read the output above, fix it, and start again.\n"
         return 1;;
      *) _revert_set mcus partial
         printf "\n${CR}   MCU flash did NOT complete — stopping here.${C0} The output above says\n"
         printf "   what state each board is in. Nothing has been armed, the eMMC is\n"
         printf "   untouched and this system still works. Do NOT restore the image on\n"
         printf "   its own: a Buster system with newer MCU firmware cannot repair itself.\n"
         printf "   Start [b] again: it continues with the MCU step.\n"
         return 1;;
    esac
  fi
  if [ -n "$tft" ] && [ "$disp_done" = 0 ]; then
    s=$((s+1))
    printf "\n${CC}   %s/%s — writing the factory display firmware (about 15 minutes)...${C0}\n" "$s" "$steps"
    # The display host must not put its own firmware back in the minutes before the reboot.
    mkdir -p "$HOME/.arco-unbound" && : > "$HOME/.arco-unbound/display-flash.never"
    bash "$DIR/display-flash.sh" "$tft" --baud 115200 --factory; rc=$?
    if [ "$rc" = 0 ]; then
      _revert_set display done
    else
      # 2, 3 and 5 sent nothing to the panel (busy, file refused, display-flash.sh refused: a print or an MCU flash
      # running): no "failed" on record for those, the panel is as it was (2026-12-14).
      case "$rc" in 2|3|5) ;; *) _revert_set display failed;; esac
      printf "\n${CR}   Display step FAILED — stopping before the eMMC.${C0}\n"
      case "$rc" in
        2) printf "   The panel was busy (is the display service still running?); nothing was sent: the panel is as it was.\n";;
        3) printf "   The file was refused before anything was sent: the panel is as it was.\n";;
        5) printf "   The flash was refused before anything was sent (see above): the panel is as it was.\n";;
        4) printf "   The upload went through, but the panel does not answer the way the\n"
           printf "   factory firmware should (see above).\n";;
        *) printf "   The upload did not complete: the panel waits in its update mode.\n";;
      esac
      _revert_stopped 1
      printf "   The eMMC is untouched and this system still runs. Start [b] again:\n"
      printf "   it continues with the display step.\n"
      return 1
    fi
  fi
  # On the word of the state file only: both earlier steps settled.
  if [ "$(_revert_get mcus)" != done ] || ! _revert_display_settled; then
    printf "\n${CR}   The MCUs or the display are not confirmed — the eMMC is not armed.${C0}\n"
    _revert_stopped 1
    return 1
  fi
  s=$((s+1))
  printf "\n${CC}   %s/%s — arming the eMMC restore...${C0}\n" "$s" "$steps"
  # ARCO_RESTORING: this IS a restore, even though the file is not one of our arco-emmc-backup* names.
  # Without it the flasher would treat it as an install -- capture the Wi-Fi, print the disclaimer.
  # --yes: the confirmation above covered this step (see the comment at the top).
  # ARCO_GUIDED_REVERT: the MCUs and the display are back on factory firmware (checked just above), so the
  # installer may write a backup of the factory system from Arco Unbound; without it it refuses one
  # (2026-12-14). Set here and nowhere else. It is given to sudo as VAR=value on the command line, like
  # ARCO_RESTORING, which sudo passes on to the command (env_reset does not drop it); a sudo that may not
  # set it refuses to run the command at all, so the eMMC is then not armed.
  if sudo ARCO_RESTORING=1 ARCO_GUIDED_REVERT=1 bash "$sf" --arm --yes --image "$pick"; then
    _revert_set emmc armed
    return 0
  fi
  printf "\n${CR}   The eMMC was NOT armed.${C0} Where the installer says \"nothing changed\",\n"
  printf "   it means the eMMC only:\n"
  _revert_say_state
  printf "   This system still runs. Start [b] again: it continues with the eMMC\n"
  printf "   step. To stay on Arco Unbound instead, flash the MCUs back to the Unbound firmware\n"
  printf "   (scripts/flash_mcus.sh) and the display (unbound -> d).\n"
  return 1
}

# ---- split backups -------------------------------------------------------------------------------
# A backup that would cross FAT32's 4 GiB per-file ceiling is written as PREFIX.001, .002, ... and then
# NO file exists under the plain name. The collectors here have to see both shapes, or a split set is
# silently missing from the restore list while its parts sit right there on the stick.
# The sidecar requirement does not change: a split set carries one .sha256 under the plain name too,
# holding a "# arco-stream-sha256:" line for the whole stream plus one line per part.
_arco_img_present(){   # <plain base name> — here as one file, or as a set of parts?
  [ -f "$1" ] || [ -f "$1.001" ]
}
_arco_img_size(){      # <plain base name> — human size, summed across the parts of a split set
  if [ -f "$1" ]; then
    du -h "$1" 2>/dev/null | cut -f1
  else
    du -ch "$1".[0-9][0-9][0-9] 2>/dev/null | awk '$2=="total"{print $1}'
  fi
}
_arco_img_date(){      # <plain base name> — timestamp of the file, or of the first part
  local r="$1"; [ -f "$r" ] || r="$1.001"
  date -r "$r" '+%Y-%m-%d %H:%M' 2>/dev/null
}
_arco_img_parts(){     # <plain base name> — "" for one file, " (N parts)" for a set
  local c=0 f; [ -f "$1" ] && { printf ''; return; }
  for f in "$1".[0-9][0-9][0-9]; do [ -e "$f" ] && c=$((c + 1)); done
  [ "$c" -gt 0 ] && printf ' (%s part%s)' "$c" "$([ "$c" = 1 ] || echo s)"
  return 0   # the test above is the last command: without this the function reports 1 for a whole file
}

# Restoring belongs next to saving -- someone who made the backup here should not have to find a command
# line to use it. It is also the most destructive thing this kit can do, so it names the file it will
# write, says plainly what happens if it fails, and then hands over to install-unbound.sh, which still
# shows one summary and demands `yes` typed out in full before anything is armed. The target is not typed:
# the installer takes only the eMMC the running system boots from (wording 2026-12-14).
a_image_restore(){
  local stick="$1" sf="$2" n f k
  printf "\n${CW}   Restore this printer from a disk image${C0}\n\n"
  # Backups are named for the system they hold: -stock is the factory one, -unbound is this project,
  # -unleashed its predecessor. The bare name is what old tools produced, so it is still listed.
  local imgs=""
  for f in "$stick"/arco-emmc-backup-stock.img.gz "$stick"/arco-emmc-backup-unbound.img.gz \
           "$stick"/arco-emmc-backup-unleashed.img.gz "$stick"/arco-emmc-backup.img.gz \
           "$stick"/arco-emmc-backup-stock.img.gz.previous "$stick"/arco-emmc-backup-unbound.img.gz.previous \
           "$stick"/arco-emmc-backup-unleashed.img.gz.previous "$stick"/arco-emmc-backup.img.gz.previous; do
    _arco_img_present "$f" && [ -f "$f.sha256" ] && imgs="$imgs$f
"
  done
  if [ -z "$imgs" ]; then
    printf "${CR}   No restorable image on the stick.${C0} There must be an\n"
    printf "   arco-emmc-backup-*.img.gz — or its .001, .002 parts — ${CW}and${C0} its\n"
    printf "   .sha256 beside it. Without the checksum the flasher refuses, rightly.\n"
    return 1
  fi
  printf "   Found on %s:\n\n" "$stick"
  printf '%s' "$imgs" | { i=0; while IFS= read -r f; do
    [ -n "$f" ] || continue
    i=$((i+1))
    # Say what each one IS. The name carries it, but only if you know the convention -- and the wrong
    # choice here is the one that leaves a printer unable to talk to its own MCUs.
    case "$(basename "$f")" in
      *-stock*)     k="the original factory system (Buster)";;
      *-unbound*)   k="Arco Unbound";;
      *-unleashed*) k="Arco Unleashed (the predecessor)";;
      *)            k="older backup, system unknown";;
    esac
    printf "     ${CW}%s)${C0} %-38s ${CC}%s, %s${C0}\n        ${CY}%s${C0}\n" "$i" "$(basename "$f")" \
      "$(_arco_img_size "$f")$(_arco_img_parts "$f")" "$(_arco_img_date "$f")" "$k"
  done; }
  n=$(printf '%s' "$imgs" | grep -c .)
  # The trap this closes: restoring a FACTORY image leaves the MCUs on v0.13 under a Buster host that
  # speaks v0.11, so the printer boots and cannot find its own hardware -- and by then the tools to
  # reflash them are gone with the system that had them. A backup named as the original system is not
  # restored here at all (audit 2026-11-30: it went through with a warning only); it goes the guided way.
  printf "${CY}   Restoring the FACTORY system? That is [b] going back to Buster.${C0}\n"
  printf "   It flashes the MCUs and the display back first, which this does not —\n"
  printf "   and afterwards there is no way left to do it without opening the\n"
  printf "   printer. arco-emmc-backup-stock.img.gz goes there by itself. For an\n"
  printf "   image of Arco Unbound (or Unleashed), carry on here.\n\n"
  printf "${CR}   This overwrites the whole eMMC.${C0} Everything on this printer is\n"
  printf "   replaced by the image — anything done since it was taken is gone.\n"
  printf "   Once writing starts it cannot be undone, and a failure part-way\n"
  printf "   leaves a printer that only opening it and pulling the eMMC can save.\n\n"
  printf "   First it refuses any image whose CONTENTS would not fit this\n"
  printf "   printer's eMMC, then it verifies the .sha256, which reads the whole\n"
  printf "   file off the stick and takes a few minutes. Only after that does it\n"
  printf "   show one summary (the image, and the internal eMMC it goes to) and\n"
  printf "   ask you to type yes. The printer restarts at once after that answer.\n\n"
  local pick
  if [ "$n" = 1 ]; then
    pick=$(printf '%s' "$imgs" | head -1)
  else
    printf "   Which one? [1-%s], in the order listed / ENTER=back: " "$n"; read -r y
    case "$y" in ''|*[!0-9]*) echo "  (nothing done)"; return 0;; esac
    { [ "$y" -ge 1 ] && [ "$y" -le "$n" ]; } || { echo "  (nothing done)"; return 0; }
    pick=$(printf '%s' "$imgs" | sed -n "${y}p")
  fi
  case "$(basename "$pick")" in
    *-stock*)
      printf "\n${CY}   %s holds the original system (Buster).${C0}\n" "$(basename "$pick")"
      printf "   On its own it would leave the MCUs and the display on Arco Unbound\n"
      printf "   firmware, which Buster cannot drive, with no tools left to change\n"
      printf "   them. It is restored the guided way: everything checked first, then\n"
      printf "   the MCUs, the display and the eMMC, under one confirmation.\n"
      printf "   Go the guided way back to Buster now? [y/N]: "; read -r c
      case "$c" in y|Y) a_revert_to_buster "$stick" "$sf" "$pick"; return $?;; esac
      echo "  (nothing done)"; return 0;;
  esac
  printf "   Restore ${CW}%s${C0}? [y/N]: " "$(basename "$pick")"; read -r c
  case "$c" in y|Y) : ;; *) echo "  (nothing done)"; return 0;; esac
  sudo bash "$sf" --arm --image "$pick"
}

# ---- 3  guards -----------------------------------------------------------------------------------
a_guards(){
  printf "${CW}   Self-heal guards${C0} — the klipper and moonraker services run each one before\n"
  printf "   every start. A Klipper update or Moonraker's \"hard recover\" removes files the\n"
  printf "   kit put into Klipper (arco_ams, the MCU timing); the guards put them back.\n"
  printf "   They are installed when the image is built, so a kit that updated itself\n"
  printf "   since then can be missing one, with no symptom until it is needed.\n\n"
  bash "$DIR/check-guards.sh"
  local rc=$?
  if [ "$rc" != 0 ]; then
    printf "\n   Install the missing ones now? [y/N]: "; read -r x
    case "$x" in y|Y) bash "$DIR/check-guards.sh" --fix;; *) echo "  (left unchanged)";; esac
  fi
  # Individual control, because a guard is not only repair -- it can also put a file back the way this
  # project wants it, before every start. Anyone running their own changes needs to be able to say so.
  printf "\n${CC}   Guards also enforce. Most check first and do nothing on a healthy\n"
  printf "   printer, but some do put a file back the way this project wants it,\n"
  printf "   which can undo your own edit. If you mod the printer yourself you can\n"
  printf "   switch individual ones off — each with a full description of what it\n"
  printf "   covers, what breaks without it, and whether it would touch your work.${C0}\n"
  # E2: the switched-off state IS the .conf.disabled file. Deleting it does not keep a guard off -- the
  # next kit update finds the drop-in missing and installs it again, switched on. That happened.
  printf "${CY}   A guard that is off is a file ending in .conf.disabled. That file IS the\n"
  printf "   off-switch: do NOT delete it. Without it, the next update puts the guard\n"
  printf "   back, switched on. Switch guards on and off only from here.${C0}\n"
  printf "   [c]heckbox: switch individual guards / [d]etails / ENTER=back: "; read -r y
  case "$y" in
    c|C) bash "$DIR/guards-toggle.sh" checkbox;;
    d|D) bash "$DIR/guards-toggle.sh" detail;;
    *) echo "  (back)";;
  esac
}

# ---- r  emergency repair -------------------------------------------------------------------------
# One action for "something broke", so nobody has to diagnose before they may repair. Everything it runs
# is idempotent, so it is safe on a healthy printer.
a_emergency(){
  printf "${CW}   Emergency repair${C0} — when a Klipper or Moonraker update broke something,\n"
  printf "   or Klipper halts at start. Puts back the Klipper extras and the MCU\n"
  printf "   timing, fixes file ownership, then restarts — and reports what was\n"
  printf "   actually wrong. Safe to run on a healthy printer.\n"
  if is_printing; then
    printf "${CY}   A print is running — the repair restarts Klipper, which ends it.${C0}\n"
  fi
  printf "   Klipper will be restarted at the end. Continue? [y/N]: "; read -r x
  case "$x" in
    y|Y) bash "$DIR/emergency-repair.sh";;
    *) echo "  (cancelled)";;
  esac
}

# ---- b  Beacon -----------------------------------------------------------------------------------
# An experimental HARDWARE conversion, not a config preference — hence its own entry rather than a
# checkbox in the feature list. Turning it on with no probe attached would leave the printer unable to
# home, so the script itself refuses unless the module and the device are both there.
a_beacon(){
  bash "$DIR/beacon_toggle.sh" status
  printf "\n${CY}   EXPERIMENTAL — not yet hardware-tested${C0}: contributed config,\n"
  printf "   never run on a machine by an Arco Unbound developer. You would be\n"
  printf "   the first. Needs a physically installed Beacon.\n"
  printf "   After switching, do NOT use the display for Z-calibration,\n"
  printf "   auto-levelling or mesh — use Mainsail/Fluidd instead.\n"
  # 2026-12-14: both directions restart Klipper; the script refuses during a print, this says so up front.
  if is_printing; then
    printf "${CY}   A print is running — switching restarts Klipper, so both ways are refused until it ends.${C0}\n"
  fi
  printf "   [o]n  /  o[f]f  /  ENTER=back: "; read -r x
  case "$x" in
    o|O) bash "$DIR/beacon_toggle.sh" on;;
    f|F) bash "$DIR/beacon_toggle.sh" off;;
    *) echo "  (unchanged)";;
  esac
}

# ---- s  sensorless -------------------------------------------------------------------------------
# Deliberately not a checkbox in the feature list either: this one is PROVEN on hardware, but a wrong
# sensitivity means the carriage grinds into the rail instead of stopping. That is a decision to make
# while looking at the machine, not while scrolling a list.
a_sensorless(){
  bash "$DIR/sensorless_toggle.sh" status
  printf "\n${CY}   An ALTERNATIVE to the microswitches, not an improvement.${C0} The\n"
  printf "   switches stay the default and the recommendation: same stopping\n"
  printf "   point every time, no tuning.\n\n"
  printf "${CC}   Turn this on when a switch or its wiring has failed.${C0} X's switch\n"
  printf "   hangs off the TOOLHEAD MCU while its DIAG line goes to the main\n"
  printf "   one, so a broken toolhead cable kills the switch but not this\n"
  printf "   path — which can get a printer working again. Z is untouched\n"
  printf "   either way; it keeps its load-cell probe.\n\n"
  printf "${CY}   Watch the first few homings.${C0} If the sensitivity is wrong the\n"
  printf "   carriage grinds into the rail rather than stopping — have ${CW}M112${C0}\n"
  printf "   within reach. Listen for the endstop to click: that is how you\n"
  printf "   know it reached the wall, because Klipper reports position 0\n"
  printf "   either way.\n"
  printf "   Sensitivity is ${CW}driver_SGT${C0} in the [tmc5160 ...] sections —\n"
  printf "   ${CW}lower is MORE sensitive${C0}.\n"
  printf "   [o]n  /  o[f]f  /  ENTER=back: "; read -r x
  case "$x" in
    o|O) bash "$DIR/sensorless_toggle.sh" on;;
    f|F) bash "$DIR/sensorless_toggle.sh" off;;
    *) echo "  (unchanged)";;
  esac
}

# ---- 4  features, theme, Fluidd ------------------------------------------------------------------
a_addon(){
  bash "$DIR/addon-toggle.sh" status
  # Two lines, because one was 103 characters and PuTTY opens 80.
  printf "   [o]n all  /  o[f]f all  /  [c]heckbox features\n"
  printf "   [t]heme on/off  /  [w]eb: Fluidd  /  ENTER=back: "; read -r x
  case "$x" in
    o|O) bash "$DIR/addon-toggle.sh" on;;
    f|F)
      # Asks first (2026-11-27): off comments out the whole include. The print start macro is in the kit's fixed
      # part since 2026-12-14; what still goes with the include is G30, the only mesh step of the kit's slicer
      # profile UNBOUND, and the two-step M600. (2026-12-14) unbound_macro.cfg keeps fallbacks, so a print no
      # longer runs on without a mesh: G30 stops it with a message, M600 only pauses. The core sections and the
      # board fan stay (addon-toggle.sh switches printer.cfg's plain board fan on through addon_features.py).
      printf "${CY}   All off also takes out the bed mesh step of the slicer profile UNBOUND\n"
      printf "   (G30) and the two-step filament change (M600): a print sliced with UNBOUND\n"
      printf "   then stops at G30 with a message, M600 only pauses. Kept: [respond],\n"
      printf "   [exclude_object], [save_variables], [arco_mcu_timing] and the board fan.${C0}\n"
      printf "   Switch all optional macros off? [y/N]: "; read -r y
      case "$y" in
        y|Y) bash "$DIR/addon-toggle.sh" off;;
        *) echo "  (unchanged)";;
      esac;;
    c|C) bash "$DIR/addon-features.sh";;
    t|T) a_theme;;
    w|W) a_fluidd;;
    *) echo "  (unchanged)";;
  esac
}
a_fluidd(){  # second web interface on :8808
  local code
  # curl already prints 000 on a failed connect AND exits non-zero -- a '|| echo ...' fallback would
  # append to that, not replace it ("000---").
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 http://localhost:8808/ 2>/dev/null)
  [ -n "$code" ] || code='---'
  # Report what is actually true, not just whether the directory exists: the two can disagree.
  if [ -d "$HOME/fluidd" ] && [ "$code" = 200 ]; then
    printf "   Fluidd: ${CG}installed and answering${C0} on http://<printer-ip>:8808/\n"
  elif [ -d "$HOME/fluidd" ]; then
    printf "   Fluidd: files are here, but :8808 says ${CY}HTTP %s${C0}\n" "$code"
    printf "           — the nginx site is missing or down\n"
  elif [ "$code" = 200 ]; then
    printf "   Fluidd: ${CY}answers on :8808, but not from %s${C0}\n" "$HOME/fluidd"
    printf "           — served from elsewhere; check the site's root path.\n"
    printf "           Installing now would add a second copy.\n"
  else
    printf "   Fluidd: ${CY}not installed${C0} — :8808 says HTTP %s\n" "$code"
  fi
  printf "   [i]nstall / update to the latest release\n"
  printf "   [s]how the AMS / USB-stick indicators (Fluidd hides that card by default)\n"
  printf "   ENTER=back: "; read -r y
  case "$y" in
    i|I) bash "$DIR/install-fluidd.sh";;   # needs internet; no restart, safe during a print
    # Shown before it is applied: this rearranges the owner's own dashboard, so it prints what it
    # would do and waits. Safe during a print -- it writes one flag to the Moonraker database.
    s|S) python3 "$DIR/../theme/fluidd/show-runout-card.py" || return
         printf "   apply? [y/N]: "; read -r a
         case "$a" in
           y|Y) python3 "$DIR/../theme/fluidd/show-runout-card.py" --write;;
           *) echo "  (unchanged)";;
         esac;;
    *) echo "  (unchanged)";;
  esac
}
a_theme(){   # Mainsail theme: light/dark or stock (off)
  local T="$DIR/../theme/mainsail" TS=""
  # The theme switch is installed into the config folder by setup-theme-macros.sh. Its name followed the
  # product; both spellings are accepted so a printer set up before the rename still has a working entry.
  for f in "$HOME/printer_data/config/unbound-theme.sh" "$HOME/printer_data/config/unleashed-theme.sh"; do
    [ -f "$f" ] && { TS="$f"; break; }
  done
  [ -n "$TS" ] || { printf "   Mainsail theme not installed yet. Install it with:\n     bash %s/setup-theme-macros.sh\n" "$T"; return; }
  printf "   %s\n" "$(sh "$TS" | head -1)"
  printf "   theme  [l]ight  /  [d]ark  /  o[f]f (stock)\n"
  printf "   [o]rder the Miscellaneous panel\n"
  printf "   [r]einstall theme + macro groups  /  ENTER=back: "; read -r t
  case "$t" in
    l|L) sh "$TS" light;;
    d|D) sh "$TS" dark;;
    f|F) sh "$TS" stock;;
    # Shown first, applied only on confirmation. It prints the order it believes the panel has,
    # and that is the one thing the owner can check against the screen and this script cannot.
    o|O) python3 "$T/panel-order.py" || return
         printf "   apply this order? [y/N]: "; read -r y
         case "$y" in
           y|Y) python3 "$T/panel-order.py" --write --rebuild;;
           *) echo "  (unchanged)"; return;;
         esac;;
    r|R) printf "   Re-applying the Arco Unbound Mainsail theme (theme + macro groups/filters)...\n"
         bash "$T/setup-theme-macros.sh" 2>/dev/null || true
         bash "$T/mainsail-seed.sh" apply;;
    *) echo "  (unchanged)"; return;;
  esac
  printf "   -> reload Mainsail in the browser (Ctrl+F5)\n"
}

# ---- 2  settings ---------------------------------------------------------------------------------
# SAVE above PUT BACK in the order the job is actually done, and numbers instead of letters so nothing
# collides with the main menu, where 'i' means the whole-system image.
a_recover(){
  printf "${CW}   Your settings — save and put back${C0}\n"
  printf "${CC}   Everything you configured and measured: printer config, calibration,\n"
  printf "   the web interface (theme, presets, history), WiFi, host name. The kit\n"
  printf "   and Klipper can be reinstalled — but nothing can guess back the numbers\n"
  printf "   YOUR machine measured.${C0}\n"
  printf "${CC}   What you get: ${CW}arco-user-settings-<date>.tar.gz${C0}${CC}, a few MB. NOT\n"
  printf "   bootable and not flashable. For something that is, use ${CW}i)${C0}${CC} in the main\n"
  printf "   menu: a full disk image of the whole system, ~2 GB, that can be written\n"
  printf "   back onto an eMMC. That one reboots the printer; this one does not.${C0}\n\n"
  printf "${CY}   SAVE:${C0}\n"
  printf "    1) Save my settings now        ${CC}(here on the printer — do it once)${C0}\n"
  printf "    2) Copy that save to a stick   ${CC}(the one on the printer dies with the eMMC)${C0}\n\n"
  printf "${CY}   PUT BACK:${C0}\n"
  printf "    3) Put my settings back        ${CC}(config, web interface, WiFi, display — asks each)${C0}\n"
  printf "    4) Put only calibration back   ${CC}(PID values and bed mesh; asks first)${C0}\n"
  printf "    5) Read a save off a stick     ${CC}(fetches it, then use 3 or 4)${C0}\n\n"
  printf "   Select 1-5 / ENTER=back: "; read -r x
  case "$x" in
    1) bash "$DIR/settings-backup.sh" backup;;
    2) local d="$HOME/printer_data/gcodes/USB"
       printf "   Save to USB stick, or somewhere else?\n"
       printf "   USB path [%s]: " "$d"; read -r p
       bash "$DIR/settings-backup.sh" usb "${p:-$d}";;
    3) bash "$DIR/settings-backup.sh" restore-settings;;
    4) bash "$DIR/settings-backup.sh" restore-calibration;;
    5) printf "   Archive file (ENTER = newest on the stick): "; read -r f
       bash "$DIR/settings-backup.sh" import "${f:-}";;
    *) echo "  (back)";;
  esac
}

# ---- d / a / n  display, AMS, network ----------------------------------------------------------
a_display(){ bash "$DIR/display-menu.sh"; }
a_ams(){ bash "$DIR/ams-menu.sh"; }
a_net(){ bash "$DIR/net-menu.sh"; }

# ---- 6 / c  updates and channel ------------------------------------------------------------------
# Deliberately shows the status first and only then offers to move. Which channel a printer is on is
# the thing an owner actually needs to know here, and a menu entry that switches before saying where you
# are makes the answer cost a switch.
a_channel(){
  bash "$DIR/channel.sh" status
  printf "\n${CC}   beta carries features that are not proven yet. Nothing is lost by trying it —\n"
  printf "   'stable' brings the files straight back. Config a beta feature already wrote is\n"
  printf "   NOT undone; it gets listed so you can switch it off yourself.${C0}\n"
  # alpha is offered, not hidden: hiding it would only mean the people who go looking find it without
  # the warning attached -- the phrase is what decides who gets in, not the menu.
  printf "   [s]table / [b]eta / [a]lpha (needs an access phrase) / ENTER=leave as it is: "; read -r x
  case "$x" in
    s|S) bash "$DIR/channel.sh" stable;;
    b|B) bash "$DIR/channel.sh" beta;;
    a|A) bash "$DIR/channel.sh" alpha;;
    *) echo "  (unchanged)";;
  esac
}

a_selfupdate(){
  local KITDIR; KITDIR="$(cd "$DIR/.." && pwd)"
  # A flat copy from the image cannot pull anything, so offering "update now" there would be a button
  # that only ever fails. Offer the one thing that helps instead.
  if [ ! -d "$KITDIR/.git" ]; then
    printf "${CW}   This kit came from the image as a plain copy${C0}, so it has nothing to\n"
    printf "   pull updates from yet. Adopting it teaches git where these files came\n"
    printf "   from — your files are not replaced and no kit is downloaded.\n"
    printf "   [a]dopt now (needs internet) / ENTER=back: "; read -r x
    case "$x" in
      # check returns 0 only when there is something to apply, so an already-current kit does not get a
      # pointless prompt.
      a|A) if bash "$DIR/selfupdate.sh" adopt && bash "$DIR/selfupdate.sh" check; then
             printf "   [u]pdate now / ENTER=back: "; read -r y
             case "$y" in u|U) bash "$DIR/selfupdate.sh" update;; *) echo "  (back)";; esac
           fi;;
      *) echo "  (back)";;
    esac
    return 0
  fi
  bash "$DIR/selfupdate.sh" check
  printf "   [u]pdate now / ENTER=back: "; read -r x
  case "$x" in u|U) bash "$DIR/selfupdate.sh" update;; *) echo "  (back)";; esac
}

# Runs once at menu start: if a kit update is on GitHub, ask y/n and (on yes) pull + reload.
startup_update_check(){
  local SELF="${1:-}"
  local KIT; KIT="$(cd "$DIR/.." && pwd)"
  [ -d "$KIT/.git" ] || return 0                 # not a git clone -> skip silently
  command -v git >/dev/null 2>&1 || return 0
  # Said while it asks (2026-12-14): against a GitHub that does not answer (Wi-Fi up, no internet) the menu used to
  # stand here without a word. selfupdate.sh check gives up after its time limit; the line is cleared afterwards.
  printf "   checking for a kit update ...\r"
  local out; out=$(bash "$DIR/selfupdate.sh" check 2>/dev/null || true)
  printf "\r\033[K"
  echo "$out" | grep -q "Update available" || return 0
  printf "\n${CY}   === Kit update available ===${C0}\n"
  echo "$out" | sed 's/^/   /'
  # Not offered under a print (2026-12-14): selfupdate.sh refuses then, and this function went on to "Reloading
  # updated menu..." and asked the same question again after the reload.
  if is_printing; then
    echo "   A print is running or paused - the update is offered again after the print."
    return 0
  fi
  printf "${CG}   Apply this update now? [y/N]: ${C0}"; read -r yn
  [[ "${yn:-}" =~ ^[yY]$ ]] || { echo "   (skipped — continuing with current version)"; return 0; }
  # Reloaded only when the kit moved (2026-12-14): a refused or failed update (a print started meanwhile, another update
  # holding the lock, no network) used to reload the menu all the same, which asked the same question again. A kit
  # that moved but whose after-update failed is reloaded: its files are the new ones, and the update said what failed.
  local before after rc=0
  before="$(git -C "$KIT" rev-parse -q --verify HEAD 2>/dev/null)"
  bash "$DIR/selfupdate.sh" update || rc=$?
  after="$(git -C "$KIT" rev-parse -q --verify HEAD 2>/dev/null)"
  if [ -z "$after" ] || [ "$after" = "$before" ]; then
    echo "   (not updated — continuing with the current version; see above)"
    return 0
  fi
  [ "$rc" = 0 ] || echo "   (the kit was updated, but not every step after it worked; see above)"
  echo "   Reloading updated menu..."; sleep 1
  [ -n "$SELF" ] && exec bash "$SELF"             # restart with the pulled version
}
