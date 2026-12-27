#!/bin/bash
# settings-backup.sh — save and put back everything an owner configured and measured on this printer.
#
# Not a system image (that is the main menu's i) entry, selfflash/install-unbound.sh): this is a few MB
# of YOUR things -- printer configuration, calibration, the web interface's settings and history, WiFi,
# hostname and timezone. The kit itself, Klipper and the guards are software; they can be reinstalled or
# repaired (r) Emergency repair). The numbers your machine measured cannot be guessed back.
#
# Usage:
#   bash settings-backup.sh backup              # save everything you configured, here on the printer
#   bash settings-backup.sh usb [dir]           # copy that save onto a USB stick (survives a reflash)
#   bash settings-backup.sh import [file]       # read a stick archive back onto this printer
#   bash settings-backup.sh restore-settings    # put your settings back (config, web interface, display, WiFi)
#   bash settings-backup.sh restore-calibration # put only the SAVE_CONFIG block (PID, mesh, ...) back
#
# Archives from Arco Unleashed's phrozen-recover.sh have the same layout and can be imported. Their
# printer.cfg and AddOn.cfg belong to that system, though, so only their calibration and the
# non-config parts are put back automatically -- see restore_config().
set -uo pipefail
CFGDIR="$HOME/printer_data/config"
BK="$HOME/arco-settings-backup"
SYSBK="$BK/system"
# Written into every save so a restore can tell an Unbound save from an older one.
FORMAT_FILE="$BK/FORMAT"
# The kit version a save was made with (2026-12-14), beside FORMAT and not in it: an older kit compares FORMAT as a
# whole and would take any change there for a save of the older system. A save from a newer kit put back on an older
# one (the beta, then back to the release image) can carry AddOn.cfg sections whose module the older kit lacks.
KIT_VERSION_FILE="$BK/KIT-VERSION"
SB_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
KITDIR="$(cd "$SB_DIR/.." 2>/dev/null && pwd)"
FORMAT="arco-unbound-settings 1"
# The display's own settings (arcoscreen/ownpanel.py SETTINGS_FILE); kept in the save as system/ownpanel.json.
PANEL_FILE="$HOME/.config/arcoscreen/ownpanel.json"
MOONRAKER="${ARCO_MOONRAKER:-http://127.0.0.1:7125}"
WPA_DIR="${ARCO_WPA_DIR:-/etc/wpa_supplicant}"     # overridable for the tests only

# ── the parts that need more than the shell (2026-11-30) ──────────────────────────────────────────────
# One small Python program, the mode first:
#   includes <printer.cfg> <live config dir>  every [include] resolves (Klipper's own rules: relative to the file
#                                             that names it, a glob may match nothing, a plain name must exist);
#                                             an absolute path into the live config dir is looked up beside the
#                                             checked printer.cfg instead. Missing ones on stdout, exit 1.
#   calfix <printer.cfg> <config dir> <stamp> an option of the SAVE_CONFIG block that is also set above it, in
#                                             printer.cfg or an include inside the config dir, is commented out
#                                             the way Klipper's SAVE_CONFIG does it, with a dated note; an include
#                                             is kept as <name>.pre-calrestore-<stamp> first
#   calcheck <printer.cfg>                    the values in effect, read as Klipper reads them (main part and its
#                                             includes, then the SAVE_CONFIG block without the options set above);
#                                             z_offset and PID on stdout, exit 1 when a value of the block is not
#                                             the one in effect, 2 when Klipper could not read the file at all
#   dbcopy <src> <dst>                        SQLite's online backup (consistent while Moonraker writes), checked
#   dbcheck <file>                            PRAGMA integrity_check says ok
#   backup-path <answer> <wanted path>        Moonraker's answer to /server/database/backup names that file
# Klipper (klippy/configfile.py) lets an option set in the main part win over the same option in the SAVE_CONFIG
# block: it drops the block's one without a word while loading, and its own SAVE_CONFIG comments the main part's
# line out ('#' in front) and refuses one set in an include ("conflicts with included value").
_py(){
  python3 - "$@" <<'PY'
import configparser, datetime, glob, json, os, re, shutil, sqlite3, sys

HEADER = ("\n#*# <---------------------- SAVE_CONFIG ---------------------->\n"
          "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n")
COMMENT_R = re.compile('[#;].*$')
VALUE_R = re.compile('[^A-Za-z0-9_].*$')


class Fail(Exception):
    pass


def read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read().replace('\r\n', '\n')
    except OSError:
        raise Fail('cannot read %s' % path)


def write(path, text):
    tmp = path + '.calrestore-new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    shutil.copymode(path, tmp)
    os.replace(tmp, path)


def split_autosave(data):
    """(main part, block without its #*# prefixes); block None: Klipper would not read it"""
    pos = data.find(HEADER)
    if pos < 0:
        return data, ''
    regular, auto = data[:pos], data[pos + len(HEADER):].strip()
    if '\n#*# ' in regular:
        return data, None
    out = ['']
    for line in auto.split('\n'):
        if (not line.startswith('#*#') or (len(line) >= 4 and not line.startswith('#*# '))) and auto:
            return data, None
        out.append(line[4:])
    out.append('')
    return regular, '\n'.join(out)


def new_cp():
    return configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#'))


class Reader(object):
    """Klipper's _parse_config: lines up to an [include] are one unit, an include is read where it stands"""

    def __init__(self, remap=None, collect=False):
        self.remap, self.collect = remap, collect
        self.missing, self.files = [], []

    def resolve(self, source, spec):
        pattern = os.path.join(os.path.dirname(source), spec.strip())
        if self.remap:
            pattern = self.remap(pattern)
        names = sorted(glob.glob(pattern))
        if not names and not glob.has_magic(pattern):
            if self.collect:
                self.missing.append(pattern)
                return []
            raise Fail("include file '%s' does not exist" % pattern)
        return names

    def parse(self, data, filename, cp, visited):
        path = os.path.abspath(filename)
        if path in visited:
            raise Fail("recursive include of '%s'" % filename)
        visited.add(path)
        self.files.append(path)
        buf = []
        for line in data.split('\n'):
            pos = line.find('#')
            if pos >= 0:
                line = line[:pos]
            mo = configparser.RawConfigParser.SECTCRE.match(line)
            header = mo and mo.group('header')
            if header and header.startswith('include '):
                self.flush(buf, filename, cp)
                for inc in self.resolve(filename, header[8:]):
                    self.parse(read(inc), inc, cp, visited)
            else:
                buf.append(line)
        self.flush(buf, filename, cp)
        visited.remove(path)

    @staticmethod
    def flush(buf, filename, cp):
        if not buf:
            return
        data = '\n'.join(buf)
        del buf[:]
        try:
            cp.read_string(data, filename)
        except configparser.Error as e:
            raise Fail(str(e).splitlines()[0])

    def build(self, data, filename):
        cp = new_cp()
        self.parse(data, filename, cp, set())
        return cp


def keys(cp):
    return set((s, o) for s in cp.sections() for o in cp.options(s))


def strip(text, known, note=None):
    """Klipper's _strip_duplicates: an option of `known` (with its continuation lines) commented out; the note
    once above each run of such lines"""
    out, hits = [], []
    section, dup, run = None, False, False
    for line in text.split('\n'):
        pruned = COMMENT_R.sub('', line).rstrip()
        if not pruned:
            out.append(line)
            continue
        if pruned[0].isspace():
            out.append('#' + line if dup else line)
            continue
        dup = False
        if pruned[0] == '[':
            section, run = pruned[1:-1].strip(), False
            out.append(line)
            continue
        field = VALUE_R.sub('', pruned)
        if (section, field.lower()) in known:
            dup = True
            hits.append((section, field))
            if note and not run:
                out.append(note)
            run = True
            out.append('#' + line)
        else:
            run = False
            out.append(line)
    return '\n'.join(out), hits


def mode_includes(main, live_dir):
    live = os.path.abspath(live_dir).rstrip('/') + '/'
    here = os.path.dirname(os.path.abspath(main)) + '/'

    def remap(p):
        return here + p[len(live):] if p.startswith(live) else p
    data = read(main)
    regular, _ = split_autosave(data)
    r = Reader(remap=remap, collect=True)
    try:
        r.build(regular, main)
    except Fail as e:
        r.missing.append(str(e))
    for m in r.missing:
        print(m)
    return 1 if r.missing else 0


def mode_calfix(main, cfg_dir, stamp):
    data = read(main)
    regular, auto = split_autosave(data)
    if not auto:
        return 0
    acp = new_cp()
    acp.read_string(auto)
    known = keys(acp)
    note = '# (%s) restore-calibration: the SAVE_CONFIG block at the end of printer.cfg holds this value' \
        % datetime.date.today().isoformat()
    inside = os.path.realpath(cfg_dir).rstrip('/') + '/'
    r = Reader()
    try:
        r.build(regular, main)
    except Fail as e:
        print('  ! %s' % e)
        return 2
    new_regular, hits = strip(regular, known, note)
    if hits:
        write(main, new_regular + data[len(regular):])
        for s, o in hits:
            print('  commented out in printer.cfg: [%s] %s (the SAVE_CONFIG block holds it)' % (s, o))
    for path in r.files[1:]:
        text = read(path)
        new_text, hits = strip(text, known, note)
        if not hits:
            continue
        if not os.path.realpath(path).startswith(inside):
            for s, o in hits:
                print('  ! [%s] %s is also set in %s, outside the config folder: not changed' % (s, o, path))
            continue
        shutil.copy2(path, path + '.pre-calrestore-' + stamp)
        write(path, new_text)
        for s, o in hits:
            print('  commented out in %s: [%s] %s (the SAVE_CONFIG block holds it; the file before: %s)'
                  % (os.path.relpath(path, cfg_dir), s, o, os.path.basename(path) + '.pre-calrestore-' + stamp))
    return 0


def mode_calcheck(main):
    data = read(main)
    regular, auto = split_autosave(data)
    if auto is None:
        print('  ! Klipper would not read the SAVE_CONFIG block of printer.cfg (lines changed below its header)')
        return 1
    try:
        reg = Reader().build(regular, main)
        acp = new_cp()
        acp.read_string(auto)
        eff = Reader().build(regular + strip(auto, keys(reg))[0], main)
    except (Fail, configparser.Error) as e:
        print('  ! Klipper could not read printer.cfg: %s' % str(e).splitlines()[0])
        return 2
    bad = 0
    for s, o in sorted(keys(acp)):
        want = acp.get(s, o)
        have = eff.get(s, o) if eff.has_option(s, o) else None
        if have != want:
            bad += 1
            print('  ! [%s] %s: the SAVE_CONFIG block has %s, but %s is in effect (set above the block)'
                  % (s, o, want.strip(), (have or '-').strip()))
    for s in eff.sections():
        if eff.has_option(s, 'z_offset'):
            print('  in effect: [%s] z_offset = %s' % (s, eff.get(s, 'z_offset').strip()))
        if eff.has_option(s, 'pid_kp'):
            print('  in effect: [%s] pid_Kp = %s, pid_Ki = %s, pid_Kd = %s'
                  % tuple([s] + [(eff.get(s, k).strip() if eff.has_option(s, k) else '-')
                                 for k in ('pid_kp', 'pid_ki', 'pid_kd')]))
    return 1 if bad else 0


def integrity(path):
    c = sqlite3.connect(path)
    try:
        return c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    finally:
        c.close()


def mode_dbcopy(src, dst):
    s = sqlite3.connect(src, timeout=30)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    return mode_dbcheck(dst)


def mode_dbcheck(path):
    try:
        ok = integrity(path)
    except sqlite3.Error:
        ok = False
    return 0 if ok else 1


def mode_backup_path(answer, wanted):
    try:
        got = json.loads(answer)['result']['backup_path']
    except (ValueError, KeyError, TypeError):
        return 1
    return 0 if os.path.abspath(got) == os.path.abspath(wanted) and os.path.isfile(got) else 1


MODES = {'includes': mode_includes, 'calfix': mode_calfix, 'calcheck': mode_calcheck, 'dbcopy': mode_dbcopy,
         'dbcheck': mode_dbcheck, 'backup-path': mode_backup_path}
try:
    sys.exit(MODES[sys.argv[1]](*sys.argv[2:]))
except Fail as e:
    print('  ! %s' % e)
    sys.exit(2)
except (OSError, sqlite3.Error) as e:
    print('  ! %s' % e)
    sys.exit(2)
PY
}

# ── user settings that do NOT live in printer_data/config ──────────────────────────────────────────
# "Back up your config" is the standard advice everywhere, and it quietly loses half of what a user
# actually set. Moonraker's database is where Mainsail and Fluidd keep the theme, the temperature
# presets, the macro groups, the job history and the per-object settings -- none of it in config/.
# Hostname and timezone are two more things a person set once and would have to rediscover.
# Moonraker's own consistent copy of its database (POST /server/database/backup, written to
# printer_data/backup/database/<name>): the path of that file on stdout, nothing when Moonraker does not make one
# (not running, an older Moonraker, a print running -- the API refuses then).
_moonraker_db_backup(){
  command -v curl >/dev/null 2>&1 || return 0
  local name want out
  name="arco-settings-backup-$(date +%Y%m%d-%H%M%S).db"
  want="$HOME/printer_data/backup/database/$name"
  out="$(curl -s --max-time 60 -X POST -H 'Content-Type: application/json' -d "{\"filename\": \"$name\"}" \
         "$MOONRAKER/server/database/backup" 2>/dev/null)" || return 0
  _py backup-path "$out" "$want" >/dev/null 2>&1 && printf '%s\n' "$want"
  return 0
}

# The Moonraker database into the save (2026-11-30). A plain copy of a database that Moonraker writes to can catch
# half a transaction -- an interrupted copy did, and its integrity check still said ok (audit 2026-11-30). So a
# SQLite file is never copied as a file while it may be written: Moonraker makes the copy itself when it runs
# (its backup API), and otherwise SQLite's online backup does (consistent even under a writer). Each copy is
# checked (PRAGMA integrity_check). Any other file (an older Moonraker's LMDB) is copied only while Moonraker is
# stopped. Built beside the old save and swapped in only when complete: a failed copy (full disk) used to leave no
# database in the save at all, the earlier one already deleted.
capture_database(){
  local live="$HOME/printer_data/database" new="$SYSBK/database.new" f n mst api="" ok=1 how=""
  [ -d "$live" ] || return 0
  rm -rf "$new"
  mkdir -p "$new" || { echo "  ! web-interface settings NOT saved (cannot write $new)"; SAVE_FAILED=1; return 0; }
  mst="$(systemctl is-active moonraker 2>/dev/null)"
  if command -v python3 >/dev/null 2>&1 && _unit_running "$mst" && [ -f "$live/moonraker-sql.db" ]; then
    api="$(_moonraker_db_backup)"
  fi
  for f in "$live"/* "$live"/.[!.]*; do
    { [ -e "$f" ] && [ ! -L "$f" ]; } || continue
    n="$(basename "$f")"
    case "$n" in *-wal|*-shm|*-journal) continue;; esac      # part of the database, taken in by the backup
    if [ -f "$f" ] && [ "$(head -c 15 "$f" 2>/dev/null)" = "SQLite format 3" ]; then
      if ! command -v python3 >/dev/null 2>&1; then
        echo "  ! $n NOT saved: python3 is missing (it makes the consistent copy)"; ok=0
      elif [ "$n" = moonraker-sql.db ] && [ -n "$api" ]; then
        if cp -f "$api" "$new/$n" && _py dbcheck "$new/$n" >/dev/null; then how="Moonraker's own backup"
        else echo "  ! $n NOT saved: Moonraker's backup of it did not copy or check"; ok=0; fi
      elif _py dbcopy "$f" "$new/$n" >/dev/null; then
        [ -n "$how" ] || how="SQLite's online backup"
      else
        echo "  ! $n NOT saved: the online backup failed or its copy does not check"; ok=0
      fi
    elif _unit_stopped "$mst"; then
      cp -rp "$f" "$new/$n" || { echo "  ! $n NOT saved (copy failed)"; ok=0; }
    else
      echo "  ! $n NOT saved: it is no SQLite file and Moonraker is not stopped (${mst:-no answer from systemd});"
      echo "    a copy of a file in use can mix two states. Stop Moonraker and save again."
      ok=0
    fi
  done
  [ -n "$api" ] && rm -f "$api"
  if [ "$ok" = 1 ] && rm -rf "$SYSBK/database" && mv "$new" "$SYSBK/database"; then
    echo "  + web-interface settings and history (Moonraker database${how:+, $how})"
  else
    rm -rf "$new"
    echo "  ! web-interface settings NOT saved — the earlier save of them is kept"
    SAVE_FAILED=1
  fi
}

# The WiFi file this printer's wpa_supplicant reads (2026-11-30). The image runs wpa_supplicant@wlan0, which reads
# wpa_supplicant-<iface>.conf; a restore that went by the path recorded in the save wrote an older save's generic
# wpa_supplicant.conf, which nothing reads here, and said "restored" (audit 2026-11-30). So the running system
# decides: the instance for wlan0 when it is active or enabled, else the first active wpa_supplicant@<iface>, else
# the kit's standard file (the one the setup portal and the WiFi scripts write).
wifi_target(){
  local u i
  if systemctl is-active --quiet wpa_supplicant@wlan0 >/dev/null 2>&1 \
     || systemctl is-enabled --quiet wpa_supplicant@wlan0 >/dev/null 2>&1; then
    echo "$WPA_DIR/wpa_supplicant-wlan0.conf"; return 0
  fi
  u="$(systemctl list-units 'wpa_supplicant@*' --state=active --plain --no-legend 2>/dev/null | awk 'NR == 1 { print $1 }')"
  i="${u#wpa_supplicant@}"; i="${i%.service}"
  case "$i" in
    ''|*[!A-Za-z0-9_.-]*) echo "$WPA_DIR/wpa_supplicant-wlan0.conf";;
    *) echo "$WPA_DIR/wpa_supplicant-$i.conf";;
  esac
}

capture_user_state(){
  mkdir -p "$SYSBK"
  capture_database
  # The record of AddOn.cfg features already offered once ("added, removed by the owner since"). It
  # belongs to the AddOn.cfg of this save: restored without it, the next klipper start would add back
  # every feature the owner had deleted. Mirrors the live state -- a record that is gone now is gone
  # from the save as well.
  local sd
  for sd in .arco-unbound .arco-unleashed; do
    if [ -f "$HOME/$sd/addon-seeded-features" ]; then
      cp -f "$HOME/$sd/addon-seeded-features" "$SYSBK/addon-seeded-features$sd" 2>/dev/null \
        || { echo "  ! record of offered AddOn.cfg features ($sd) NOT saved (copy failed)"; SAVE_FAILED=1; }
    else
      rm -f "$SYSBK/addon-seeded-features$sd"
    fi
  done
  # The display's own settings (2026-11-30): language, brightness, standby, sounds, the owner's temperature presets
  # (presets_n / presets_b since display 0.6.11) and the rest of what the panel's menus set. They live outside
  # printer_data, and no save carried them. The whole file, so a key the panel adds later travels without a change
  # here; it mirrors the live state like the record above.
  if [ -f "$PANEL_FILE" ] && [ ! -L "$PANEL_FILE" ]; then
    if cp -f "$PANEL_FILE" "$SYSBK/ownpanel.json.new" && mv -f "$SYSBK/ownpanel.json.new" "$SYSBK/ownpanel.json"; then
      echo "  + display settings (language, brightness, temperature presets, ...)"
    else
      rm -f "$SYSBK/ownpanel.json.new"
      echo "  ! display settings NOT saved (copy failed) — the earlier save of them is kept"
      SAVE_FAILED=1
    fi
  else
    rm -f "$SYSBK/ownpanel.json"
  fi
  for f in /etc/hostname /etc/timezone; do
    [ -f "$f" ] && cp -f "$f" "$SYSBK/$(basename "$f")" 2>/dev/null
  done
  echo "  + hostname and timezone"
  # WiFi comes last and is kept apart on purpose: wpa_supplicant.conf holds the pre-shared key in
  # CLEAR TEXT. Keeping it in a backup on this machine changes nothing -- the file is already here.
  # Copying it onto a removable stick is a genuinely different decision, so pack_usb asks first
  # rather than deciding for the owner.
  # Reading it needs root, and root may not be available without a password prompt. If that fails the
  # backup MUST say so: a silently WiFi-less backup looks complete and is discovered to be incomplete
  # at the worst possible moment, on a freshly flashed printer with no network to ask for help on.
  local wpa=""
  for f in "$(wifi_target)" "$WPA_DIR/wpa_supplicant-wlan0.conf" "$WPA_DIR/wpa_supplicant.conf"; do
    [ -f "$f" ] && { wpa="$f"; break; }
  done
  if [ -z "$wpa" ]; then
    echo "  - no WiFi config here (wired, or set up another way) — nothing to save"
  elif sudo cp -f "$wpa" "$SYSBK/wpa_supplicant.conf" 2>/dev/null; then
    sudo chown "$(id -u):$(id -g)" "$SYSBK/wpa_supplicant.conf" 2>/dev/null || true
    chmod 600 "$SYSBK/wpa_supplicant.conf" 2>/dev/null || true
    printf '%s\n' "$wpa" > "$SYSBK/wpa_supplicant.path"
    echo "  + WiFi credentials (kept local; you are asked before they go on a stick)"
  else
    rm -f "$SYSBK/wpa_supplicant.conf" "$SYSBK/wpa_supplicant.path"
    echo "  ! WiFi NOT saved — reading it needs root and sudo was refused."
    echo "    Everything else was saved. To include WiFi, run the backup again from"
    echo "    the setup menu (it can ask for your password there)."
  fi
}

# ── the configuration directory ──────────────────────────────────────────────────────────────────────
# Put printer_data/config back from the save. The current directory is never overwritten in place: it
# is moved aside whole first, so a wrong choice here costs a rename, not the owner's files.
#
# A save from Arco Unleashed (no FORMAT file) is a different case. Its printer.cfg includes
# Unleashed's macro files and modules that do not exist here, and its AddOn.cfg carries features that
# were removed -- written back, Klipper would not start. What IS portable is the calibration, so that
# is offered, and the old files stay readable in the backup for anything the owner wants by hand.
# A configuration folder of a save that Klipper could start from: it has a printer.cfg, and every [include] of it
# (and of the files it includes) resolves inside the folder, or -- an absolute path outside printer_data/config, like
# the kit's own macro files -- on this printer (2026-11-30).
check_save_config(){   # $1 = the config folder of a save
  local out
  if [ ! -f "$1/printer.cfg" ]; then
    echo "  ! the save has no printer.cfg in $1"; return 1
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    echo "  ! python3 is missing: the includes of the saved printer.cfg cannot be checked"; return 1
  fi
  if ! out="$(_py includes "$1/printer.cfg" "$CFGDIR")"; then
    echo "  ! the saved printer.cfg includes files the save does not have — Klipper would not start with it:"
    printf '%s\n' "$out" | head -10 | sed 's/^/      /'
    return 1
  fi
  return 0
}

# The AMS slot in the toolhead is no setting but the state of the machine right now (save_variables
# arco_ams_loaded, read by klippy-extras/arco_ams at its start; 0 or missing = none). A save's value is from the
# day of the save: restored, the driver took that slot as loaded, and with the sensor seeing filament it skipped
# a change to that very slot while another slot's filament was in the head (audit 2026-11-30). So the restored
# variables.cfg keeps what this printer knows now. Where this printer has no value at all, the restored file gets
# -1 (2026-12-01): "filament in the head from an unknown slot" to the driver, which then looks at the toolhead
# sensor at its start -- an empty head counts as nothing loaded, filament in it refuses every load and change until
# its slot is named (AMS page, ARCO_AMS_SET_LOADED) or the head is unloaded. A 0 on this printer stays "nothing".
keep_ams_loaded(){   # $1 = the restored variables.cfg, $2 = the one it replaced
  local f="$1" live="$2" saved now was
  [ -f "$f" ] || return 0
  saved="$(sed -n 's/^arco_ams_loaded[[:space:]]*=[[:space:]]*//p' "$f" | tail -1 | tr -d '[:space:]')"
  now="$(sed -n 's/^arco_ams_loaded[[:space:]]*=[[:space:]]*//p' "$live" 2>/dev/null | tail -1 | tr -d '[:space:]')"
  case "$now" in -1) ;; ''|*[!0-9]*) now=-1;; esac
  case "$saved" in -1) ;; ''|*[!0-9]*) saved=0;; esac
  [ "$saved" = "$now" ] && return 0
  case "$saved" in
    0)  was="no slot as loaded";;
    -1) was="an unknown slot as loaded";;
    *)  was="slot $saved as loaded";;
  esac
  grep -v '^arco_ams_loaded[[:space:]]*=' "$f" > "$f.new"      # exit 1 only says no line was left
  [ "$now" != 0 ] && printf 'arco_ams_loaded = %s\n' "$now" >> "$f.new"
  if [ -s "$f.new" ] && mv -f "$f.new" "$f"; then
    if [ "$now" = -1 ]; then
      echo "  AMS: the save names $was in the toolhead (the day of the save); it is NOT taken over."
      echo "       This printer has no slot on record: the AMS driver checks the toolhead sensor at its start. If filament"
      echo "       is in the head, name its slot on the AMS page (ARCO_AMS_SET_LOADED SLOT=<n>) or unload by hand."
    elif [ "$now" != 0 ]; then
      echo "  AMS: the save names $was in the toolhead (the day of the save); slot $now, as this printer knows it now, stays"
    else
      echo "  AMS: the save names $was in the toolhead (the day of the save); it is NOT taken over."
      echo "       The AMS counts the toolhead as empty now: unload by hand before the next colour change if filament is in it."
    fi
  else
    rm -f "$f.new"
    echo "  ! AMS: could not reset the loaded slot in variables.cfg (arco_ams_loaded = $saved from the save stays)"
    RESTORE_FAILED=1
  fi
}

restore_config(){
  [ -d "$BK/config" ] || { echo "  no configuration in the backup."; return 0; }
  if [ "$(cat "$FORMAT_FILE" 2>/dev/null)" != "$FORMAT" ]; then
    echo "  This save was made by an older kit (Arco Unleashed). Its printer.cfg and AddOn.cfg"
    echo "  belong to that system and are NOT put back — Klipper would not start with them."
    echo "  Your calibration can come over: use 'restore-calibration' (menu 2 -> 4)."
    echo "  The old files stay readable in $BK/config"
    return 0
  fi
  # A save Klipper could not start from is not put in place (2026-11-30): a cut-off import once left a printer.cfg
  # whose printer_MCU.cfg was missing, and the restore said done. Every [include] has to resolve in the save.
  if ! check_save_config "$BK/config"; then
    echo "  ! the configuration in the save is NOT put back — the current one is untouched."
    return 1
  fi
  # A save from a newer kit than this one (2026-12-14): its AddOn.cfg may name sections whose module this kit does
  # not have, and Klipper would not start. Said and asked; a save without the record (made before) is not compared.
  # The record counts only when it is not older than FORMAT: an older kit's later save rewrote FORMAT, not this.
  local sv="" kv=""
  if [ -f "${KIT_VERSION_FILE:-}" ] && ! [ "$KIT_VERSION_FILE" -ot "$FORMAT_FILE" ]; then
    sv="$(sed -n 's/^version=//p' "$KIT_VERSION_FILE" 2>/dev/null | head -n 1 | tr -dc '0-9A-Za-z.+-')"
  fi
  kv="$(head -n 1 "${KITDIR:-.}/VERSION" 2>/dev/null | tr -dc '0-9A-Za-z.+-')"
  if [ -n "$sv" ] && [ -n "$kv" ] && [ "$sv" != "$kv" ] \
     && [ "$(printf '%s\n%s\n' "$sv" "$kv" | sort -V | tail -n 1)" = "$sv" ]; then
    echo "  ! This save was made by a NEWER kit ($sv) than the one installed here ($kv). Its AddOn.cfg may"
    echo "    use features this kit does not have, and Klipper would then not start. Updating the kit first is safer."
    printf "  Put this configuration back anyway? [y/N]: "
    read -r c
    case "$c" in y|Y) : ;; *) echo "  configuration left as it is"; return 0;; esac
  fi
  printf "  Put the printer configuration back? The current one is kept as\n"
  printf "  config.pre-restore-<date> beside it. [y/N]: "
  read -r c
  case "$c" in y|Y) : ;; *) echo "  configuration left as it is"; return 0;; esac
  # Klipper writes printer.cfg (SAVE_CONFIG) and variables.cfg (every SAVE_VARIABLE) from what it holds in memory:
  # put back under a running Klipper, either could be written over before the next start (2026-11-30). So the
  # swap is refused during a print, Klipper is stopped for it and started again afterwards.
  # Asked again right before the stop (a print may have started while the questions waited), and with Moonraker
  # silent while the klipper service runs, asked of the owner before Klipper is stopped (2026-12-14): Moonraker
  # restarting during a print looked like "no print", and the stop below ended the print.
  local pst pg=0
  if declare -F arco_refuse_if_printing_strict >/dev/null; then
    arco_refuse_if_printing_strict "putting the configuration back stops Klipper" || pg=$?
    if [ "$pg" = 2 ]; then
      if [ "${PRINT_CONFIRMED:-0}" = 1 ]; then pg=0; else arco_go_on_unknown && pg=0; fi
    fi
    if [ "$pg" != 0 ]; then
      echo "  ! the configuration is NOT put back now (Klipper would have to stop)."
      return 1
    fi
  else
    pst=$(curl -s --max-time 4 "${MOONRAKER:-http://127.0.0.1:7125}/printer/objects/query?print_stats" 2>/dev/null \
          | tr ',{}' '\n' | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)
    case "$pst" in
      printing|paused) echo "  ! a print is $pst: the configuration is NOT put back now (Klipper would have to stop)."
                       return 1;;
    esac
  fi
  local kstopped=0
  if [ "$(systemctl is-active klipper 2>/dev/null)" = active ]; then
    if sudo systemctl stop klipper 2>/dev/null && [ "$(systemctl is-active klipper 2>/dev/null)" != active ]; then
      kstopped=1
      echo "  Klipper stopped for the swap"
    else
      echo "  ! Klipper could not be stopped — the configuration is NOT put back (Klipper writes it itself)."
      return 1
    fi
  fi
  local rc=0
  _restore_config_files || rc=1
  if [ "$kstopped" = 1 ]; then
    if sudo systemctl start klipper 2>/dev/null; then
      echo "  Klipper started again"
    else
      echo "  ! Klipper did not start again — start it by hand:  sudo systemctl start klipper"; rc=1
    fi
  else
    echo "  It takes effect when Klipper starts:  sudo systemctl restart klipper"
  fi
  return $rc
}

# the swap itself (restore_config has asked, checked for a print and stopped Klipper)
_restore_config_files(){
  local stamp; stamp=$(date +%Y%m%d-%H%M%S)
  local aside="$HOME/printer_data/config.pre-restore-$stamp"
  if [ -d "$CFGDIR" ] && ! mv "$CFGDIR" "$aside"; then
    echo "  could not move the current configuration aside — nothing changed."; return 1
  fi
  if cp -a "$BK/config" "$CFGDIR"; then
    echo "  configuration restored (previous one: $(basename "$aside"))"
    RESTORED=1
    keep_ams_loaded "$CFGDIR/variables.cfg" "$aside/variables.cfg"
    # The restored AddOn.cfg is from the day of the save, and the record of offered features has to match
    # it. The live one says "added once, removed since" for every feature merged after the save, so the
    # merge would never offer those again; no record at all would add back every feature the owner had
    # deleted before the save. So the save's own copy goes in when it has one. A save without one (made
    # by an earlier kit) can only move the live record aside, and the owner is told what that means.
    # The live record is kept as .pre-restore-<date> either way, never deleted.
    local sd st saved kept
    for sd in .arco-unbound .arco-unleashed; do
      st="$HOME/$sd/addon-seeded-features"; saved="$SYSBK/addon-seeded-features$sd"
      if [ -f "$saved" ] && [ ! -L "$saved" ]; then
        kept=""
        if [ -e "$st" ]; then
          if ! mv -f "$st" "$st.pre-restore-$stamp"; then
            echo "  ! could not move $sd/addon-seeded-features aside — left as it is"
            continue
          fi
          kept=", previous one kept as addon-seeded-features.pre-restore-$stamp"
        fi
        if mkdir -p "$HOME/$sd" && cp -f "$saved" "$st"; then
          echo "  record of offered AddOn.cfg features restored from the save ($sd$kept)"
        else
          rm -f "$st"; [ -e "$st.pre-restore-$stamp" ] && mv -f "$st.pre-restore-$stamp" "$st"
          echo "  ! record of offered AddOn.cfg features ($sd) NOT restored — the previous one is back in place"
        fi
      elif [ -f "$st" ]; then
        mv -f "$st" "$st.pre-restore-$stamp" \
          && echo "  this save carries no record of offered AddOn.cfg features ($sd): feature blocks missing from the restored AddOn.cfg are added again at the next klipper start (record kept as addon-seeded-features.pre-restore-$stamp)"
      fi
    done
    # The marker of the one-time printer.cfg safety values (migrate-printer-cfg.py) describes the printer.cfg that
    # was just moved aside, not the one from the save: a save from before 2026-11-26 brings back the 41-day idle
    # timeout and min_temp -100, and with the marker left in place the migration would never look at them again
    # (2026-12-14). The migration only changes lines that still carry the old template value, so running it again
    # on an already migrated file changes nothing. Moved aside (never deleted), it runs on the restored file at
    # the next klipper start (apply-addon-merge.sh, ExecStartPre).
    local pmark="$HOME/.arco-unbound/printer-cfg-safety-migrated"
    if [ -e "$pmark" ] || [ -L "$pmark" ]; then
      if mv -f "$pmark" "$pmark.pre-restore-$stamp"; then
        echo "  printer.cfg safety values are checked again at the next klipper start (marker kept as printer-cfg-safety-migrated.pre-restore-$stamp)"
      else
        echo "  ! could not move the printer.cfg safety marker aside — run:  python3 ~/arco-unbound/scripts/migrate-printer-cfg.py --force"
      fi
    fi
  else
    rm -rf "$CFGDIR"; [ -d "$aside" ] && mv "$aside" "$CFGDIR"
    echo "  copy FAILED — the previous configuration is back in place."; return 1
  fi
}

# What systemd says of a unit (is-active): running, or certainly not. Anything else -- no answer at all, a unit
# on its way up or down -- is neither, and a file the service holds is not swapped under it.
_unit_running(){ case "${1:-}" in active|activating|deactivating|reloading|refreshing) return 0;; esac; return 1; }
_unit_stopped(){ case "${1:-}" in inactive|failed) return 0;; esac; return 1; }
# arcoscreen is a systemd USER service of the printer's user (the one this runs as, like _display_ctl in _arco-lib.sh)
_display_ctl(){ XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" systemctl --user "$1" arcoscreen 2>/dev/null; }

# The display settings back (2026-11-30). The running display host keeps them in memory and writes the whole file at
# its next change, so a file swapped under it would be overwritten again: it is stopped first, when it runs, and
# started again after on every way. One that does not stop keeps the current file. The current one is kept as
# ownpanel.json.pre-restore-<date> beside it.
restore_display(){
  local saved="$SYSBK/ownpanel.json" st was=0 pstamp
  [ -f "$saved" ] && [ ! -L "$saved" ] || return 0
  st="$(_display_ctl is-active)"
  if _unit_running "$st"; then
    was=1
    echo "  stopping the display host to swap its settings safely..."
    if _display_ctl stop >/dev/null; then st="$(_display_ctl is-active)"; else st="the stop failed"; fi
  fi
  if ! _unit_stopped "$st"; then
    echo "  ! display settings NOT restored — the display host is not stopped (${st:-no answer from systemd}); the current ones are untouched"
    RESTORE_FAILED=1
  else
    pstamp=$(date +%Y%m%d-%H%M%S)
    rm -f "$PANEL_FILE.restore-new"
    if ! { mkdir -p "$(dirname "$PANEL_FILE")" && cp -f "$saved" "$PANEL_FILE.restore-new"; }; then
      rm -f "$PANEL_FILE.restore-new"
      echo "  ! display settings NOT restored (copy failed) — the current ones are untouched"
      RESTORE_FAILED=1
    elif [ -e "$PANEL_FILE" ] && ! mv -f "$PANEL_FILE" "$PANEL_FILE.pre-restore-$pstamp"; then
      rm -f "$PANEL_FILE.restore-new"
      echo "  ! could not move the current display settings aside — left as they are"
      RESTORE_FAILED=1
    elif mv -f "$PANEL_FILE.restore-new" "$PANEL_FILE"; then
      echo "  display settings restored (language, brightness, temperature presets, ...)"
      [ -e "$PANEL_FILE.pre-restore-$pstamp" ] && echo "    previous ones: $(basename "$PANEL_FILE").pre-restore-$pstamp"
      RESTORED=1
    else
      rm -f "$PANEL_FILE.restore-new"
      [ -e "$PANEL_FILE.pre-restore-$pstamp" ] && mv -f "$PANEL_FILE.pre-restore-$pstamp" "$PANEL_FILE"
      echo "  ! display settings NOT restored — the previous ones are back in place"
      RESTORE_FAILED=1
    fi
  fi
  if [ "$was" = 1 ] && ! _display_ctl start >/dev/null; then
    echo "  ! the display host did not start again — start it with:  systemctl --user start arcoscreen"
    RESTORE_FAILED=1
  fi
}

# Put the captured user state back -- config, web interface, display, WiFi. Each part is asked or reported on
# its own, so "give me my settings again" never silently means more than the owner expected. A part that failed
# makes the whole run fail (exit 1), after the others had their turn (2026-11-30).
restore_user_state(){
  [ -d "$BK" ] || { echo "No settings backup found in $BK."; return 1; }
  # Not during a print, for the whole run (2026-12-14). Only the configuration used to ask: a restore during a print
  # refused that part and then stopped Moonraker for the database swap and the display host for its settings. With
  # Moonraker silent while the klipper service runs, the owner is asked once (PRINT_CONFIRMED, see restore_config).
  PRINT_CONFIRMED=0
  if [ -n "${SB_DIR:-}" ] && . "$SB_DIR/_print-guard.sh" 2>/dev/null; then
    local pg=0
    arco_refuse_if_printing_strict "putting settings back stops Klipper, Moonraker and the display host for a moment" || pg=$?
    if [ "$pg" = 2 ]; then arco_go_on_unknown && { pg=0; PRINT_CONFIRMED=1; }; fi
    [ "$pg" = 0 ] || return 1
  else
    echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
  fi
  RESTORED=0
  RESTORE_FAILED=0
  restore_config || RESTORE_FAILED=1
  # Each part asks (2026-12-14), as the menu says ("asks each"): the web-interface settings and the display settings
  # used to come back without a question, also after "N" to the configuration.
  local ans
  if [ -d "$SYSBK/database" ]; then
    printf "  Put the web-interface settings back (Mainsail theme, presets, print history)? Moonraker restarts\n"
    printf "  for it; the current ones are kept as database.pre-restore-<date>. [y/N]: "
    read -r ans || ans=""
    case "$ans" in y|Y) : ;; *) echo "  web-interface settings left as they are";; esac
  fi
  if [ -d "$SYSBK/database" ] && [[ "${ans:-}" =~ ^[yY]$ ]]; then
    # Moonraker holds the database open; writing under it corrupts the file rather than updating it, and a
    # connection it keeps open goes on reading the old data. So the swap needs Moonraker stopped: the stop answered
    # 0 and systemd calls it inactive. A failed stop (sudo refused, a timeout) used to be ignored, the database
    # swapped under the running Moonraker and "restored" said (audit 2026-11-30).
    echo "  stopping moonraker to swap its database safely..."
    local mst
    if sudo systemctl stop moonraker 2>/dev/null; then mst="$(systemctl is-active moonraker 2>/dev/null)"
    else mst="the stop failed"; fi
    # Copied in beside the live one first; only a complete copy replaces it, and the one it replaces is kept
    # as database.pre-restore-<date>. It used to be deleted before the copy, so a failed copy left Moonraker
    # with no database at all.
    local db="$HOME/printer_data/database" dstamp; dstamp=$(date +%Y%m%d-%H%M%S)
    if ! _unit_stopped "$mst"; then
      echo "  ! web-interface settings NOT restored — moonraker is not stopped (${mst:-no answer from systemd}); the current ones are untouched"
      echo "    Stop it by hand (sudo systemctl stop moonraker), then run the restore again."
      RESTORE_FAILED=1
    else
      rm -rf "$db.restore-new"
      if cp -r "$SYSBK/database" "$db.restore-new"; then
        if [ -d "$db" ] && ! mv "$db" "$db.pre-restore-$dstamp"; then
          rm -rf "$db.restore-new"
          echo "  ! could not move the current web-interface settings aside — left as they are"
          RESTORE_FAILED=1
        elif mv "$db.restore-new" "$db"; then
          echo "  web-interface settings restored${dstamp:+ (previous ones: database.pre-restore-$dstamp)}"
          RESTORED=1
        else
          [ -d "$db.pre-restore-$dstamp" ] && mv "$db.pre-restore-$dstamp" "$db"
          echo "  ! web-interface settings NOT restored — the previous ones are back in place"
          RESTORE_FAILED=1
        fi
      else
        rm -rf "$db.restore-new"
        echo "  ! web-interface settings NOT restored (copy failed) — the current ones are untouched"
        RESTORE_FAILED=1
      fi
    fi
    # Started again on every way, the refused one too: a stop that failed half-way can leave it down as well.
    if ! sudo systemctl start moonraker 2>/dev/null; then
      echo "  ! moonraker did not start again — start it with:  sudo systemctl start moonraker"
      RESTORE_FAILED=1
    fi
  fi
  if [ -f "$SYSBK/ownpanel.json" ] && [ ! -L "$SYSBK/ownpanel.json" ]; then
    printf "  Put the display settings back (language, brightness, temperature presets)? The display restarts\n"
    printf "  for it; the current ones are kept as ownpanel.json.pre-restore-<date>. [y/N]: "
    read -r ans || ans=""
    case "$ans" in y|Y) restore_display;; *) echo "  display settings left as they are";; esac
  fi
  # Not a symlink: root would copy whatever it points at (any file on the printer) over the WiFi config.
  if [ -f "$SYSBK/wpa_supplicant.conf" ] && [ ! -L "$SYSBK/wpa_supplicant.conf" ]; then
    # Where it goes is the running system's answer (wifi_target), never the path the save recorded: that one
    # names the machine the save came from, and an imported archive can carry any text there.
    local target saved_at; target="$(wifi_target)"
    saved_at="$(head -c 200 "$SYSBK/wpa_supplicant.path" 2>/dev/null | head -1)"
    [ -n "$saved_at" ] && [ "$saved_at" != "$target" ] \
      && echo "  (the save came from $saved_at; this printer's WiFi reads $target -- it goes there)"
    printf "  Restore WiFi too? It overwrites the network this printer uses now (%s) [y/N]: " "$target"
    read -r w
    case "$w" in
      y|Y) if sudo cp -f "$SYSBK/wpa_supplicant.conf" "$target" && sudo chmod 600 "$target"; then
             echo "  WiFi restored into $target — takes effect after a reboot"; RESTORED=1
           else
             echo "  ! WiFi NOT restored — writing $target needs root and failed"; RESTORE_FAILED=1
           fi;;
      *)   echo "  WiFi left as it is";;
    esac
  fi
  [ -f "$SYSBK/hostname" ] && ! diff -q "$SYSBK/hostname" /etc/hostname >/dev/null 2>&1 \
    && echo "  note: the backup has hostname '$(cat "$SYSBK/hostname")' — not applied automatically" \
    && echo "        (set it under n) Network in the menu if you want it back)"
  if [ "$RESTORE_FAILED" = 1 ]; then
    echo "  The restore is NOT complete (see the lines marked ! above)."
    return 1
  fi
  [ "$RESTORED" = 1 ] || echo "  nothing was restored."
  return 0
}

# Pack the whole backup into ONE portable archive on a USB stick. This is the copy that matters: the
# local backup lives on the same eMMC it is supposed to protect, so it dies with it. A reflash, a
# dead chip or a failed self-flash all take the local copy with them and leave the stick untouched.
pack_usb(){
  local dest="${1:-$HOME/printer_data/gcodes/USB}"
  [ -d "$BK" ] || { echo "No backup to copy yet — run the backup first."; return 1; }
  # "The directory exists" is NOT "a stick is there". ~/printer_data/gcodes/USB is a permanent mount
  # POINT: it exists whether or not anything is mounted on it, so a -d test happily writes the archive
  # onto the eMMC and reports success. That is precisely the failure this whole feature exists to
  # prevent -- a backup the owner believes is safe on a stick, dying with the chip it was protecting
  # against. Found by testing with no stick inserted; it wrote 21 MB and said "Saved".
  # Compare device numbers instead: a real mount is a different filesystem from $HOME.
  if [ ! -d "$dest" ]; then
    echo "No such directory: $dest"
    echo "Insert the stick, or find it with 'lsblk' and mount it there:"
    echo "  sudo mkdir -p $dest && sudo mount /dev/sda1 $dest"
    return 1
  fi
  if [ "$(stat -c %d "$dest" 2>/dev/null)" = "$(stat -c %d "$HOME" 2>/dev/null)" ]; then
    echo "NOT SAVED — $dest is on the printer's own eMMC, not on a stick."
    echo "That directory exists even with no stick in, so writing there gives you"
    echo "a backup that dies with the very chip you are backing up against."
    echo
    echo "Insert the stick and try again. If it does not mount by itself, find it with"
    echo "'lsblk' and mount it:   sudo mount /dev/sda1 $dest"
    echo "Or pass a different path if you keep backups on a network share."
    return 1
  fi
  local excl=()
  if [ -f "$SYSBK/wpa_supplicant.conf" ]; then
    printf "Include WiFi credentials? The file holds your WiFi PASSWORD IN CLEAR TEXT,\n"
    printf "and a stick is easy to lose. Say no and the rest is still saved. [y/N]: "
    read -r w
    case "$w" in
      y|Y) echo "  including WiFi — treat this stick as a password.";;
      *)   excl=( --exclude=./system/wpa_supplicant.conf ); echo "  WiFi excluded from the stick.";;
    esac
  fi
  local out; out="$dest/arco-user-settings-$(date +%Y%m%d-%H%M).tar.gz"
  if tar czf "$out" "${excl[@]}" -C "$BK" . 2>/dev/null; then
    sync
    echo "Saved -> $out  ($(du -h "$out" | cut -f1))"
    echo "Keep it off the printer. Restore it with:  bash settings-backup.sh import <file>"
  else
    echo "Writing to the stick FAILED — is it full or read-only?"; return 1
  fi
}

# Read a stick archive back into the local backup directory, so every restore path below works
# exactly as if the backup had been made on this machine.
import_backup(){
  local src="${1:-}"
  if [ -z "$src" ]; then
    src=$(ls -1t "$HOME/printer_data/gcodes/USB"/arco-user-settings-*.tar.gz 2>/dev/null | head -1)
    [ -n "$src" ] && echo "Using the newest archive on the stick: $src"
  fi
  [ -f "$src" ] || { echo "No archive given and none found on the stick."; return 1; }
  # Unpacked into a folder of its own first, and the active save is replaced only once that is complete
  # (2026-11-30). A cut-off archive used to be unpacked straight into the active save: the import said FAILED,
  # but what had come out stayed there as the source of the next restore, which then put a printer.cfg without
  # its printer_MCU.cfg in place and said done.
  local tmp stamp
  tmp="$(mktemp -d "$HOME/.arco-settings-import.XXXXXX" 2>/dev/null)" \
    || { echo "Import FAILED — no temporary folder in $HOME (disk full?). Nothing changed."; return 1; }
  if ! gzip -t "$src" 2>/dev/null || ! tar xzf "$src" -C "$tmp" 2>/dev/null; then
    rm -rf "$tmp"
    echo "Import FAILED — the archive is damaged or cut off (copy it to the stick again). Nothing changed."
    return 1
  fi
  # A save of this kit: the configuration has to be one Klipper can start from. A save of the older kit has its
  # own printer.cfg, which is never put back (restore_config), so only its calibration counts there.
  if [ "$(cat "$tmp/FORMAT" 2>/dev/null)" = "$FORMAT" ] && [ -d "$tmp/config" ] && ! check_save_config "$tmp/config"; then
    rm -rf "$tmp"
    echo "Import FAILED — the archive is incomplete. Nothing changed."
    return 1
  fi
  # Never overwrite a local backup without keeping the old one -- the person importing is already
  # having a bad day.
  stamp="$(date +%Y%m%d-%H%M%S)"
  if [ -d "$BK" ]; then
    if ! mv "$BK" "$BK.replaced-$stamp"; then
      rm -rf "$tmp"
      echo "Import FAILED — could not move the existing local backup aside. Nothing changed."
      return 1
    fi
    echo "Existing local backup kept as $BK.replaced-$stamp"
  fi
  if ! mv "$tmp" "$BK"; then
    [ -d "$BK.replaced-$stamp" ] && mv "$BK.replaced-$stamp" "$BK"
    rm -rf "$tmp"
    echo "Import FAILED — could not put the import in place; the previous local backup is back. Nothing changed."
    return 1
  fi
  echo "Imported -> $BK"
  if [ "$(cat "$FORMAT_FILE" 2>/dev/null)" != "$FORMAT" ]; then
    echo "Note: this archive comes from an older kit (Arco Unleashed). Its calibration and"
    echo "web-interface settings can come over; its printer.cfg/AddOn.cfg are not put back."
  fi
  echo "Now: bash settings-backup.sh restore-settings      (everything)"
  echo "  or bash settings-backup.sh restore-calibration   (only PID values and bed mesh)"
}

backup(){
  [ -d "$CFGDIR" ] || { echo "ERROR: $CFGDIR not found"; exit 1; }
  mkdir -p "$BK"
  # The new copy first, the old save only after it is complete: "Backup saved" used to follow a cp whose
  # result nobody looked at, right after the previous save had been deleted.
  SAVE_FAILED=0
  rm -rf "$BK/config.new"
  if ! cp -r "$CFGDIR" "$BK/config.new"; then
    rm -rf "$BK/config.new"
    echo "ERROR: copying $CFGDIR failed (disk full?) — the previous backup in $BK is kept as it was."
    exit 1
  fi
  rm -rf "$BK/config" && mv "$BK/config.new" "$BK/config" \
    || { echo "ERROR: could not put the new copy in place — see $BK/config.new"; exit 1; }
  printf '%s\n' "$FORMAT" > "$FORMAT_FILE"
  # Written after FORMAT on purpose: a save an older kit makes later rewrites FORMAT but leaves this file, which is
  # then older than FORMAT and is not believed (saved_kit_version).
  local kv kc
  kv="$(head -n 1 "$KITDIR/VERSION" 2>/dev/null | tr -dc '0-9A-Za-z.+-')"
  kc="$( { git -C "$KITDIR" rev-parse -q --verify HEAD || tr -dc '0-9a-f' < "$KITDIR/.kit-commit"; } 2>/dev/null)"
  if [ -n "$kv" ]; then
    printf 'version=%s\ncommit=%s\n' "$kv" "$kc" > "$KIT_VERSION_FILE"
  else
    rm -f "$KIT_VERSION_FILE"
  fi
  echo "  + printer configuration (printer.cfg, AddOn.cfg, variables.cfg, ...)"
  capture_user_state
  if [ "$SAVE_FAILED" = 1 ]; then
    echo "Backup saved -> $BK, but NOT complete (see the lines marked ! above)."
    exit 1
  fi
  echo "Backup saved -> $BK"
  echo "This copy is on the printer's own eMMC, so it does NOT survive a reflash."
  echo "Put it on a USB stick as well:  bash settings-backup.sh usb"
  echo "Restore it later with:          bash settings-backup.sh restore-settings"
}

# restore-calibration — put the SAVE_CONFIG block back from the backup.
#
# restore-settings puts back whole files; this is the narrow tool for the case where only the measured
# numbers matter -- a fresh printer.cfg after a reflash, or a save from an older kit whose printer.cfg
# does not fit any more. Then the backup holds the only copy of your PID values and bed mesh.
#
# Only the trailing `#*# ... SAVE_CONFIG ...` block is touched; everything above it stays exactly as it
# is, so structural changes and any manual edits survive. Klipper owns that block, which is why replacing
# it wholesale is safe — but it is also why this asks first: if you re-tuned after the backup, the backup
# is the older truth.
restore_calibration(){
  local cur="$CFGDIR/printer.cfg" bak="$BK/config/printer.cfg"
  local marker='^#\*# <-* SAVE_CONFIG'
  [ -f "$bak" ] || { echo "ERROR: no backup at $bak — run 'backup' first (it is what this restores from)."; exit 1; }
  [ -f "$cur" ] || { echo "ERROR: no $cur"; exit 1; }
  grep -q "$marker" "$bak" || { echo "ERROR: the backup has no SAVE_CONFIG block — nothing to restore."; exit 1; }

  local bl cl
  bl=$(grep -c '^#\*#' "$bak"); cl=$(grep -c '^#\*#' "$cur")
  echo "Calibration block:  backup $bl lines   ·   current $cl lines"
  if [ "$cl" -gt 0 ] && diff -q <(grep '^#\*#' "$cur") <(grep '^#\*#' "$bak") >/dev/null; then
    echo "Identical — nothing to restore."; return 0
  fi
  echo
  echo "What the backup has that differs (first 12 lines):"
  diff <(grep '^#\*#' "$cur") <(grep '^#\*#' "$bak") | head -12 | sed 's/^/   /'
  echo
  printf "Replace the current calibration with the backup's? [y/N]: "; read -r a
  case "$a" in y|Y) : ;; *) echo "Cancelled — nothing changed."; return 0;; esac

  command -v python3 >/dev/null 2>&1 \
    || { echo "ERROR: python3 is missing — the values in effect afterwards cannot be checked. Nothing changed."; exit 1; }
  local stamp; stamp=$(date +%Y%m%d-%H%M%S)
  cp -a "$cur" "$cur.pre-calrestore-$stamp" \
    || { echo "ERROR: could not keep a copy of $cur — nothing changed."; exit 1; }
  # everything before the marker from the CURRENT file + the whole block from the backup
  { sed "/$marker/,\$d" "$cur"; sed -n "/$marker/,\$p" "$bak"; } > "$cur.new" \
    && mv -f "$cur.new" "$cur" \
    || { rm -f "$cur.new"; echo "ERROR: rewrite failed — $cur untouched."; exit 1; }
  # Klipper lets an option set above the block win over the block's own (klippy/configfile.py drops the block's
  # one while loading). With the current printer.cfg, which sets z_offset in [probe] and the PID values in
  # [extruder] and [heater_bed], the restored numbers stood in the block and the template's stayed in effect
  # (audit 2026-11-30). So the option above the block is commented out, as Klipper's SAVE_CONFIG does it, and
  # then the file is read the way Klipper reads it: every value of the block has to be the one in effect.
  echo "Values set both in the configuration and in the SAVE_CONFIG block:"
  local out
  out="$(_py calfix "$cur" "$CFGDIR" "$stamp")"
  [ -n "$out" ] && printf '%s\n' "$out" || echo "  none"
  if out="$(_py calcheck "$cur")"; then
    printf '%s\n' "$out"
    echo "Restored. Previous file kept as $(basename "$cur.pre-calrestore-$stamp")."
    echo "Now:  sudo systemctl restart klipper     (or FIRMWARE_RESTART in Mainsail)"
    return 0
  fi
  printf '%s\n' "$out"
  # Not in effect as restored: everything goes back as it was, the includes this run changed as well.
  local f
  mv -f "$cur.pre-calrestore-$stamp" "$cur"
  while IFS= read -r f; do
    mv -f "$f" "${f%.pre-calrestore-$stamp}"
  done < <(find "$CFGDIR" -name "*.pre-calrestore-$stamp" 2>/dev/null)
  echo "ERROR: the calibration from the backup would not be in effect (lines marked ! above) — printer.cfg and"
  echo "       its includes are back as they were. Set the values named there by hand, or remove them above the block."
  exit 1
}

case "${1:-}" in
  backup)              backup;;
  restore-calibration) restore_calibration;;
  restore-settings)    restore_user_state;;
  usb)                 pack_usb "${2:-}";;
  import)              import_backup "${2:-}";;
  *) echo "Usage: bash settings-backup.sh backup|usb [dir]|import [file]|restore-settings|restore-calibration"
     exit 1;;
esac
