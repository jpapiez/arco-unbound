#!/usr/bin/env python3
# addon_features.py - parse / toggle the #@FEAT ... #@ENDFEAT blocks in AddOn.cfg, and keep the
# board_fan <-> printer.cfg [output_pin board_fan] coupling consistent. Driven by addon-features.sh.
#
#   python3 addon_features.py --list  <AddOn.cfg>
#       -> one line per feature:  id<TAB>ON|OFF<TAB>description
#   python3 addon_features.py --apply <AddOn.cfg> <printer.cfg> "id1 id2 ..."
#       -> the listed ids are ON, all others OFF; board_fan also (un)comments printer.cfg.
#   python3 addon_features.py --include <AddOn.cfg> <printer.cfg> on|off
#       -> the whole AddOn.cfg include was switched (addon-toggle.sh): printer.cfg's plain board fan follows.
#   python3 addon_features.py --sync <AddOn.cfg> <printer.cfg>
#       -> before every Klipper start (apply-addon-merge.sh): the plain board fan follows the real state of PA2.
#
# OFF = every non-blank body line of a feature block is prefixed with the sentinel "#:off:".
import sys, re, shutil, os, tempfile, fnmatch

OFF = "#:off:"
FEAT = re.compile(r'^#@FEAT\s+(\S+)\s*\|\s*(.*?)\r?$')

def read_lines(path):
    # newline="": a file with CRLF line ends (a printer.cfg carried over from the factory system) keeps them --
    # the default turned every line end into LF on the way through (2026-11-27)
    with open(path, encoding="utf-8", newline="") as f:
        return f.read().split("\n")

def write_atomic(path, text):
    # Written beside the file, synced, then renamed over it (2026-11-27): the files were rewritten in place, and
    # a power cut inside the commit window of the file system left printer.cfg or AddOn.cfg empty or cut off.
    # Owner and mode of the old file are kept.
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".addon-features.", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        try:
            st = os.stat(path)
            os.chmod(tmp, st.st_mode & 0o7777)
            if hasattr(os, "chown"):
                try:
                    os.chown(tmp, st.st_uid, st.st_gid)
                except OSError:
                    pass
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
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass

def parse_all(path):
    """(lines, feats, damaged): feats = [(id, desc, ON|OFF, start, end)] of the complete blocks, damaged =
    [(id, line number)] of the blocks whose #@ENDFEAT is missing.

    A block ends at its #@ENDFEAT; the next #@FEAT (or the end of the file) coming first means that line is
    missing (2026-12-14). It used to read on to the neighbour's #@ENDFEAT: switching such a block off put #:off:
    in front of the neighbour too -- its #@FEAT line included, so the neighbour vanished from the list and from
    every later merge (switching off `light` took M600 and RESUME with it, unseen). A damaged block is neither
    listed nor switched; the menu says which one and how to repair it."""
    lines = read_lines(path)
    feats, damaged, i = [], [], 0
    while i < len(lines):
        m = FEAT.match(lines[i])
        if m:
            fid, desc, start = m.group(1), m.group(2).strip(), i
            j, body_off = i + 1, None
            while j < len(lines) and not lines[j].startswith("#@ENDFEAT") and not FEAT.match(lines[j]):
                if body_off is None and lines[j].strip():
                    body_off = lines[j].startswith(OFF)
                j += 1
            if j >= len(lines) or FEAT.match(lines[j]):
                damaged.append((fid, start + 1))
                i = j
                continue
            feats.append((fid, desc, "OFF" if body_off else "ON", start, j))
            i = j
        i += 1
    return lines, feats, damaged

def parse(path):
    lines, feats, _ = parse_all(path)
    return lines, feats

def say_damaged(path, damaged, out):
    for fid, n in damaged:
        print("!! AddOn.cfg: the feature '%s' (line %d of %s) has no #@ENDFEAT line - it is not offered and not "
              "switched. Add a line '#@ENDFEAT' after its last line, then run this again." % (fid, n, path), file=out)

def set_block(lines, start, end, on):
    for k in range(start + 1, end):          # body = between #@FEAT and #@ENDFEAT
        ln = lines[k]
        if on:
            if ln.startswith(OFF):
                lines[k] = ln[len(OFF):]
        elif ln.strip() and not ln.startswith(OFF):
            lines[k] = OFF + ln

BOARD_FAN_HEAD = "[output_pin board_fan]"
# the block the printer.cfg template ships (commented); written back when an owner's printer.cfg has none
BOARD_FAN_BLOCK = ("# The board fan, plain on/off: added by the AddOn features menu, because the PID-controlled one",
                   "# (AddOn feature board_fan) is off and nothing else drove PA2. Commented while board_fan is on.",
                   "[output_pin board_fan]", "pin:PA2", "value:1")
SAVE_CONFIG_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"
# an option line of the block, as Klipper reads one: a name at the start, then ':' or '='
OPTION_LINE = re.compile(r'^[A-Za-z0-9_]+\s*[:=]')

def _bare(ln):
    """the line without leading spaces and '#' (any number of them, with or without a space after them)"""
    return re.sub(r'^[\s#]+', '', ln)

INCLUDE_LINE = re.compile(r'^\s*\[include\s+([^\]]+?)\s*\]')
# an option that claims PA2 of the main board: "pin: PA2", "pin: !PA2", "switch_pin = mcu:PA2" (not MKS_THR:PA2)
PA2_CLAIM = re.compile(r'^[A-Za-z0-9_]*pin\s*[:=]\s*[!^~\s]*(?:mcu:)?PA2\s*(?:[#;].*)?$', re.I)

def include_active(ppath):
    """True when printer.cfg includes AddOn.cfg (an active [include ...] whose file name or pattern matches
    AddOn.cfg, in whatever folder), False when it does not, None without a printer.cfg. Lenient on purpose: a
    form read wrongly as "off" would bring the plain board fan back next to AddOn.cfg's, on the same pin."""
    if not os.path.isfile(ppath):
        return None
    for ln in read_lines(ppath):
        m = INCLUDE_LINE.match(ln)
        if m and fnmatch.fnmatchcase("AddOn.cfg", m.group(1).replace("\\", "/").rsplit("/", 1)[-1]):
            return True
    return False

def pa2_claimed(ppath, apath):
    """Does anything but printer.cfg's own [output_pin board_fan] drive PA2? Active lines of printer.cfg outside that
    block, and of AddOn.cfg when apath is given (only when it is included; a switched-off feature's lines start with
    '#:off:' and do not count)."""
    blk = False
    for ln in read_lines(ppath):
        bare = ln.rstrip("\r")
        if _bare(bare).strip() == BOARD_FAN_HEAD:
            blk = True
            continue
        if blk and OPTION_LINE.match(_bare(bare)):
            continue
        blk = False
        if not bare.lstrip().startswith(("#", ";")) and PA2_CLAIM.match(bare.strip()):
            return True
    if apath and os.path.isfile(apath):
        for ln in read_lines(apath):
            bare = ln.rstrip("\r").strip()
            if not bare.startswith(("#", ";")) and PA2_CLAIM.match(bare):
                return True
    return False

def board_fan_printer(ppath, commented, out=None, add_missing=True, backup=None):
    # commented=True  -> ensure printer.cfg's [output_pin board_fan] block is commented (AddOn fan active)
    # commented=False -> uncomment it (AddOn fan off, so the pin drives the fan as plain on/off)
    # (2026-12-14) The block is its header and the option lines right under it, nothing else. It used to run to the
    # next blank line and take one character off every line: a block commented as "# pin: PA2" (the Mainsail
    # editor's shortcut) became " pin: PA2", and a comment line right under it became indented text -- both read by
    # Klipper as the continuation of the value before, and Klipper did not start. Now the leading '#' and spaces go,
    # and the block ends at the first line that is not an option (a blank line, a section, a comment in words).
    # A printer.cfg without the block got no board fan at all with board_fan off, without a word: the block is
    # added then (before the SAVE_CONFIG block), and the menu says so.
    if not os.path.isfile(ppath):
        return
    lines = read_lines(ppath)
    eol = "\r" if lines and lines[0].endswith("\r") else ""
    res, blk, changed, found = [], False, False, False
    for ln in lines:
        bare = _bare(ln).rstrip("\r")
        if bare.strip() == BOARD_FAN_HEAD:
            blk, found = True, True
        elif blk and not OPTION_LINE.match(bare):
            blk = False                       # a blank line, the next section, a comment in words: the block is over
        if not blk:
            res.append(ln)
            continue
        new = ("#" + _bare(ln)) if commented else _bare(ln)
        if commented and ln.startswith("#"):
            new = ln                          # already commented, in whatever form: left as it is
        if new != ln:
            changed = True
        res.append(new)
    if not found:
        if commented or not add_missing:
            return                            # nothing to keep quiet: there is no plain board fan to clash with
        at = next((i for i, ln in enumerate(res) if ln.rstrip("\r").rstrip() == SAVE_CONFIG_MARK), len(res))
        while at > 0 and not res[at - 1].strip():
            at -= 1                           # before the blank lines that lead up to the SAVE_CONFIG block
        res[at:at] = ([eol] if at else []) + [ln + eol for ln in BOARD_FAN_BLOCK]
        changed = True
        print("   printer.cfg had no [output_pin board_fan] block: added it, so the board fan (PA2) runs while the "
              "AddOn feature board_fan is off.", file=out or sys.stdout)
    if changed:                              # its .addon.bak was taken by the caller, before any change
        if backup:
            shutil.copy2(ppath, backup)      # (the Klipper-start sync: its own backup, only when it changes)
        write_atomic(ppath, "\n".join(res))
    return changed

def cmd_apply(apath, ppath, selected):
    sel = set(selected.split())
    lines, feats, damaged = parse_all(apath)
    say_damaged(apath, damaged, sys.stdout)       # after the checklist, where the owner reads it
    shutil.copy2(apath, apath + ".addon.bak")
    # printer.cfg's backup is taken on EVERY apply, not only when board_fan changes it: addon-features.sh
    # rolls back by copying both .addon.bak files, and a printer.cfg.addon.bak left from an earlier toggle
    # would otherwise put an old printer.cfg back (losing every SAVE_CONFIG since).
    if os.path.isfile(ppath):
        shutil.copy2(ppath, ppath + ".addon.bak")
    # (review 1.0.12) with the whole AddOn.cfg include off, its PID board fan is not read at all: the plain fan of
    # printer.cfg stays on whatever the board_fan toggle says -- it was commented out, and PA2 ran without a fan
    inc = include_active(ppath)
    for fid, desc, state, start, end in feats:
        on = fid in sel
        set_block(lines, start, end, on)
        if fid == "board_fan":
            board_fan_printer(ppath, commented=on and inc is not False)
    write_atomic(apath, "\n".join(lines))

def board_fan_on_in(apath):
    """True when AddOn.cfg drives the board fan itself ([temperature_fan board_fan] switched on), False when it
    does not, None when that cannot be told (no AddOn.cfg)"""
    if not os.path.isfile(apath):
        return None
    _, feats, _ = parse_all(apath)
    for fid, _desc, state, _start, _end in feats:
        if fid == "board_fan":
            return state == "ON"
    # no complete board_fan block (deleted by hand, or its #@ENDFEAT lost): an active section anywhere decides
    return any(ln.strip() == "[temperature_fan board_fan]" for ln in read_lines(apath))

def cmd_include(apath, ppath, state):
    """addon-toggle.sh switched the whole [include AddOn.cfg] (2026-12-14). Off takes the PID board fan with it, and
    PA2 was then driven by nothing -- hours of printing with the drivers unventilated -- so printer.cfg's plain
    [output_pin board_fan] comes on. On gives the pin back to AddOn.cfg's fan when that one is switched on (both on
    claim the same pin and Klipper refuses to start).
    (Review 1.0.12) What printer.cfg really says wins over the word passed: an "off" whose sed did not match the
    include line (or an include switched on again by hand) un-commented the plain fan next to AddOn.cfg's."""
    real = include_active(ppath)
    if real is not None:
        state = "on" if real else "off"
    if state == "off":
        commented = False
    else:
        fan = board_fan_on_in(apath)
        if fan is None:
            return
        commented = fan
    if os.path.isfile(ppath):
        shutil.copy2(ppath, ppath + ".addon.bak")
    board_fan_printer(ppath, commented=commented)

def cmd_sync(apath, ppath, out=None):
    """Before every Klipper start (apply-addon-merge.sh, review 1.0.12): printer.cfg's plain board fan follows the
    REAL state, not the last switch. addon-toggle.sh off un-commented it whatever the sed had done, and an include
    switched on again by hand (or written in a form the sed does not match) then claimed PA2 twice: "pin PA2 used
    multiple times", and Klipper did not start. Here: the plain fan is on exactly when nothing else drives PA2 --
    neither AddOn.cfg's PID fan (only while AddOn.cfg is included) nor any other active line of printer.cfg.
    Unlike the menu, a missing block is not added (nothing is written into printer.cfg that was not there), and the
    backup goes to printer.cfg.boardfan.bak, only when something changes: the features menu's .addon.bak is its
    roll-back and stays its own. Writes nothing when all is in order."""
    if not os.path.isfile(ppath):
        return
    inc = include_active(ppath)
    want_commented = pa2_claimed(ppath, apath if inc else None)
    if board_fan_printer(ppath, commented=want_commented, out=out, add_missing=False,
                         backup=ppath + ".boardfan.bak"):
        print("printer.cfg: the plain board fan [output_pin board_fan] %s (AddOn.cfg %s, PA2 %s); the previous "
              "printer.cfg is printer.cfg.boardfan.bak" % (
                  "commented out" if want_commented else "switched on again",
                  "included" if inc else "not included",
                  "driven elsewhere" if want_commented else "driven by nothing else"), file=out or sys.stdout)

if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--list":
        _, feats, damaged = parse_all(sys.argv[2])
        say_damaged(sys.argv[2], damaged, sys.stderr)   # stdout is the list the menu reads
        for fid, desc, state, *_ in feats:
            print(f"{fid}\t{state}\t{desc}")
    elif len(sys.argv) >= 4 and sys.argv[1] == "--apply":
        cmd_apply(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "")
    elif len(sys.argv) == 5 and sys.argv[1] == "--include" and sys.argv[4] in ("on", "off"):
        cmd_include(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) == 4 and sys.argv[1] == "--sync":
        cmd_sync(sys.argv[2], sys.argv[3])
    else:
        sys.exit("usage: addon_features.py --list <AddOn.cfg> | --apply <AddOn.cfg> <printer.cfg> \"ids\""
                 " | --include <AddOn.cfg> <printer.cfg> on|off | --sync <AddOn.cfg> <printer.cfg>")
