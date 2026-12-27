#!/usr/bin/env python3
# migrate-printer-cfg.py - bring the safety values of the 2026-11-26 printer.cfg template into a printer.cfg
# that was written from an older template. ONCE.
#
#   python3 migrate-printer-cfg.py [--config PATH] [--state PATH] [--dry-run] [--force]
#
#   --config   the printer.cfg (default: $UNBOUND_PRINTER_CFG, else ~/printer_data/config/printer.cfg)
#   --state    the marker that says "done" (default: $UNBOUND_PRINTER_CFG_STATE,
#              else ~/.arco-unbound/printer-cfg-safety-migrated)
#   --dry-run  print what would change; write nothing (no file, no backup, no marker)
#   --force    run even if the marker exists
#
# WHY THIS EXISTS. printer.cfg belongs to the owner: the kit writes it once and otherwise never patches it.
# The template has since got safer values, and a printer installed before keeps the old ones for good:
#   [idle_timeout]           timeout 3600000 (about 41 days, heaters stay on)  ->  3600 + _UNBOUND_IDLE_TIMEOUT
#   [extruder]               min_temp -100 (an open thermistor still reads "valid")  ->  -20
#   [heater_bed]             min_temp -50                                            ->  -20
#   [verify_heater extruder] check_gain_time 100, heating_gain 1                     ->  20, 2
# This is the one exception to "never patched", decided for exactly these lines.
#
# WHAT IT WILL NOT DO.
#   * Touch anything from the SAVE_CONFIG line on: that block stays byte for byte.
#   * Change a value that is not exactly the old template value. Another value is the owner's choice; it is
#     left and reported as "left as it is".
#   * Add a section or an option, with one exception: an [idle_timeout] that still has the old timeout and no
#     gcode: gets the call to _UNBOUND_IDLE_TIMEOUT -- but only if this printer.cfg includes unbound_macro.cfg
#     and that file defines the macro. Otherwise the whole section stays as it is: with a one-hour timeout and
#     Klipper's own idle action (heaters AND motors off) a print that is paused over night would be lost, and
#     the old timeout at least never did that. The same holds when the section has a gcode: of its own.
#   * Touch commented lines, other sections (e.g. [temperature_sensor host] has a min_temp too) or included files.
#   * Run twice. After the first real run a marker is written, and from then on this does nothing, even if the
#     owner later puts the old values back. --force overrides the marker.
#
# HOW IT WRITES. Before the first change a backup next to the file (printer.cfg.pre-safety.bak, never
# overwritten once it exists). Then a temporary file in the same directory, flushed and fsynced, renamed over
# the original; mode and owner stay, line endings stay as they were (only replaced values change).
#
# Exit codes: 0 done or nothing to do, 1 error (nothing written), 2 usage. The caller (apply-addon-merge.sh,
# before every klipper start) ignores the code: this must never keep klipper from starting.
import argparse
import os
import re
import sys
import tempfile

SAVE_CONFIG_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"
MACRO = "_UNBOUND_IDLE_TIMEOUT"
BACKUP_SUFFIX = ".pre-safety.bak"

# (section, option, old value, new value). Values are compared as numbers, so "-100.0" counts as -100.
CHANGES = (
    ("idle_timeout", "timeout", "3600000", "3600"),
    ("extruder", "min_temp", "-100", "-20"),
    ("heater_bed", "min_temp", "-50", "-20"),
    ("verify_heater extruder", "check_gain_time", "100", "20"),
    ("verify_heater extruder", "heating_gain", "1", "2"),
)

SECTION_RE = re.compile(r"^\[([^\]]+)\]")
# An option line: starts in column 0 (an indented line continues the previous value), name, ':' or '='.
# Groups: 1 = everything up to the value, 2 = the value, 3 = the rest (spaces, comment).
OPTION_RE = re.compile(r"^([A-Za-z0-9_]+[ \t]*[:=][ \t]*)([^#;\s](?:[^#;]*[^#;\s])?)?([ \t]*(?:[#;].*)?)$")
INCLUDE_RE = re.compile(r"^\[include[ \t]+([^\]]+?)[ \t]*\]")


def norm_section(name):
    return " ".join(name.split()).lower()


def split_eol(line):
    """('text', 'eol') -- the line ending is kept apart so it can be put back exactly."""
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n") or line.endswith("\r"):
        return line[:-1], line[-1]
    return line, ""


def same_number(a, b):
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def save_config_index(lines):
    """Index of the SAVE_CONFIG line, or len(lines) when there is none."""
    for i, line in enumerate(lines):
        if split_eol(line)[0].rstrip() == SAVE_CONFIG_MARK:
            return i
    return len(lines)


def macro_available(lines, cfg_path):
    """True if an active [include] in the upper part names unbound_macro.cfg and that file defines the macro."""
    base = os.path.dirname(os.path.abspath(cfg_path))
    for line in lines:
        m = INCLUDE_RE.match(split_eol(line)[0])
        if not m:
            continue
        inc = m.group(1).strip()
        if os.path.basename(inc) != "unbound_macro.cfg":
            continue
        path = inc if os.path.isabs(inc) else os.path.join(base, inc)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if re.search(r"^\[gcode_macro[ \t]+" + MACRO + r"[ \t]*\]", text, re.M):
            return True
    return False


def plan(lines, cfg_path):
    """Work out the new upper part. Returns (new_lines, changed, left) -- changed/left are report lines."""
    end = save_config_index(lines)
    upper = list(lines[:end])
    changed, left = [], []
    seen = set()
    idle_old_at = []          # indexes of [idle_timeout] timeout lines that had the old value
    idle_before = {}          # index -> the line as it was (the timeout only changes together with the macro)
    idle_has_gcode = False

    section = None
    for i, line in enumerate(upper):
        text, eol = split_eol(line)
        m = SECTION_RE.match(text)
        if m:
            section = norm_section(m.group(1))
            continue
        if section is None:
            continue
        om = OPTION_RE.match(text)
        if not om:
            continue
        opt = om.group(1).split(":")[0].split("=")[0].strip().lower()
        value = om.group(2) or ""
        if section == "idle_timeout" and opt == "gcode":
            idle_has_gcode = True
        for sec, name, old, new in CHANGES:
            if section != sec or opt != name:
                continue
            seen.add((sec, name))
            where = "[%s] %s" % (sec, name)
            if same_number(value, old):
                if sec == "idle_timeout":
                    idle_old_at.append(i)
                    idle_before[i] = line
                upper[i] = om.group(1) + new + om.group(3) + eol
                changed.append("%s: %s -> %s" % (where, value, new))
            else:
                left.append("%s: %s (left as it is)" % (where, value or "(empty)"))

    for sec, name, _old, _new in CHANGES:
        if (sec, name) not in seen:
            left.append("[%s] %s: not in this file (nothing added)" % (sec, name))

    if idle_old_at:
        why = None
        if idle_has_gcode:
            why = "the section has a gcode: of its own"
        elif not macro_available(upper, cfg_path):
            why = "unbound_macro.cfg is not included, and Klipper's own idle action would switch a paused print off"
        if why is None:
            i = idle_old_at[-1]
            text, eol = split_eol(upper[i])
            nl = eol or file_eol(lines)
            upper[i] = text + nl
            upper.insert(i + 1, "gcode:" + nl + "    " + MACRO + (eol or ""))
            changed.append("[idle_timeout] gcode: added (%s)" % MACRO)
        else:
            # the one-hour timeout only ever comes together with the macro that leaves a paused print alone
            for i in idle_old_at:
                upper[i] = idle_before[i]
            changed[:] = [c for c in changed if not c.startswith("[idle_timeout] timeout")]
            left.append("[idle_timeout] timeout: 3600000 (left as it is -- %s)" % why)

    return upper + list(lines[end:]), changed, left


def file_eol(lines):
    for line in lines:
        eol = split_eol(line)[1]
        if eol:
            return eol
    return "\n"


def write_atomic(path, data):
    """Replace path with data (bytes): temp file in the same directory, fsync, rename; mode and owner stay."""
    path = os.path.realpath(path)
    d = os.path.dirname(path)
    st = os.stat(path)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, st.st_mode & 0o7777)
        except OSError:
            pass
        if hasattr(os, "chown") and hasattr(os, "geteuid"):
            try:
                if os.geteuid() == 0 or (st.st_uid, st.st_gid) != (os.geteuid(), os.getegid()):
                    os.chown(tmp, st.st_uid, st.st_gid)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(d, os.O_RDONLY)
    except (OSError, AttributeError):
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def copy_backup(src, dst):
    """Backup with the original's bytes and mode; an existing backup is never overwritten."""
    if os.path.exists(dst):
        return False
    with open(src, "rb") as fh:
        data = fh.read()
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        st = os.stat(src)
        os.chmod(dst, st.st_mode & 0o7777)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            os.chown(dst, st.st_uid, st.st_gid)
    except OSError:
        pass
    return True


def write_marker(state, report):
    d = os.path.dirname(state)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(state, "w", encoding="utf-8") as fh:
        fh.write(report)
        fh.flush()
        os.fsync(fh.fileno())


def default_paths():
    home = os.environ.get("HOME") or os.path.expanduser("~")
    cfg = os.environ.get("UNBOUND_PRINTER_CFG") or os.path.join(home, "printer_data", "config", "printer.cfg")
    state = os.environ.get("UNBOUND_PRINTER_CFG_STATE") or os.path.join(
        home, ".arco-unbound", "printer-cfg-safety-migrated")
    return cfg, state


def run(cfg, state, dry_run=False, force=False, out=sys.stdout):
    say = lambda s: print(s, file=out)  # noqa: E731
    if not force and os.path.exists(state):
        say("printer.cfg safety values: already done once (%s) -- nothing to do" % state)
        return 0
    if not os.path.isfile(cfg):
        say("printer.cfg safety values: %s not found -- nothing to do" % cfg)
        return 0
    with open(cfg, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8", errors="surrogateescape")
    lines = text.splitlines(keepends=True)
    new_lines, changed, left = plan(lines, cfg)
    new_raw = "".join(new_lines).encode("utf-8", errors="surrogateescape")

    head = "printer.cfg safety values%s:" % (" (dry run, nothing written)" if dry_run else "")
    say(head)
    for c in changed:
        say("  changed: " + c)
    for c in left:
        say("  left:    " + c)
    if not changed:
        say("  nothing to change")
    if dry_run:
        return 0

    if new_raw != raw:
        bak = cfg + BACKUP_SUFFIX
        if copy_backup(cfg, bak):
            say("  backup:  " + bak)
        else:
            say("  backup:  %s exists, kept" % bak)
        write_atomic(cfg, new_raw)
    report = "".join("changed: %s\n" % c for c in changed) + "".join("left: %s\n" % c for c in left)
    write_marker(state, report or "nothing to change\n")
    return 0


def main(argv=None):
    cfg_d, state_d = default_paths()
    ap = argparse.ArgumentParser(description="One-time update of the printer.cfg safety values.")
    ap.add_argument("--config", default=cfg_d)
    ap.add_argument("--state", default=state_d)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    try:
        return run(a.config, a.state, a.dry_run, a.force)
    except Exception as e:  # noqa: BLE001 -- report, never a traceback in the klipper journal
        print("printer.cfg safety values: ERROR %s: %s (see above for what was done)" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
