#!/usr/bin/env python3
# addon_merge.py - bring NEW #@FEAT blocks from the kit template into an AddOn.cfg that already exists.
#
#   python3 addon_merge.py check [AddOn.cfg] [template]     report only, change nothing
#   python3 addon_merge.py apply [AddOn.cfg] [template]     append the blocks that are missing
#   python3 addon_merge.py refresh [AddOn.cfg] [template]   only bring the KIT_OWNED pieces up to date
#
# KIT-OWNED PIECES (2026-11-27). A few pieces of AddOn.cfg are the kit's, not the owner's: they are listed
# in KIT_OWNED below, and every run of `apply` or `refresh` replaces each of them by the template's current
# version when the two differ -- hand edits inside them included. That is the beta rule: three macros got a
# lock against running in a print, and a printer that already had them would otherwise never get it. The
# toggle of a feature block is kept, the rest of the file is not touched, the file's own line endings stay,
# and the previous file is kept as a backup (keep_backup). From the public release on, a change to a feature
# block goes through #@REVISE instead. The theme macros file is the third such piece; it is not in AddOn.cfg
# and apply-theme-variants.sh refreshes it the same way.
#
# WHY THIS EXISTS. AddOn.cfg is the one file that holds the owner's own settings -- the #@FEAT toggles
# and whatever they added themselves -- so install-addon-cfg.sh only ever CREATES a missing one and
# never overwrites. Correct, and it has a cost nobody noticed until 2026-08-15: a feature added to the
# template reached fresh flashes only. The startup banner and the one-time welcome dialog shipped, and
# every existing printer silently did not get them, including two owners' printers and the test printer.
#
# WHAT IT WILL NOT DO. It never reorders, and it never changes a toggle. Blocks that are absent get
# appended; a block that is present is left exactly as it stands UNLESS the template names it in a
# #@REVISE, which is the one deliberate exception and is described below (the KIT_OWNED pieces above are
# the other one, for the beta only). That exception is recent:
# for a long time a change INSIDE an existing block could not be delivered at all, which is why the
# banner was split out of the `beeper` feature into a block of its own -- splitting was the only
# honest way round it.
#
# RETIRING A FEATURE. Adding was enough until a feature turned out to be wrong rather than merely
# improvable -- the AMS on/off switch, which asked the owner a question the printer answers better by
# itself, and could only ever agree with the hardware or be silently wrong. Deleting its block from
# the template alone would have left it sitting in every existing AddOn.cfg forever, since this file
# is never regenerated. So the template can also carry
#
#     #@RETIRE <feature-id> | why it is going
#
# and a retired block is removed from AddOn.cfg, in the same run and under the same backup as the
# additions.
#
# REPLACING A LOOSE SECTION. Some sections were written outside every #@FEAT block -- the P114 gate
# is the one that forced this. Block-level delivery could never reach them: a change went to fresh
# flashes and nowhere else, which is how a printer in the field ended up running a gate two versions
# old with nobody able to tell. So the template can also carry
#
#     #@DROP <section name> | why it is being replaced
#
# which removes that loose section, comment header and all, while the same run adds the replacement
# from a #@FEAT block. The pairing is the safety, and it is checked twice: the named section must
# appear inside some #@FEAT block of the template, and that block must actually be among the ones
# being added this run. Either check failing means nothing is removed. An unpaired #@DROP is a
# delete instruction sitting in a template, one typo from taking a working macro off every printer.
#
# UPDATING A BLOCK IN PLACE. Splitting works when the change can be expressed as a NEW block. It does
# not when the thing to fix is a line in the middle of a macro that already ships. PHROZEN_TOOLCHANGE
# opened its retract without setting the extrusion mode, and the block that carries it carries the
# printer's two print macros as well -- so retiring it to ship a corrected copy under a new id would
# have meant taking those two off every printer for the length of one merge, and would have renamed a
# feature the owner can see for a reason that is none of their business. So the template can carry
#
#     #@REVISE <feature-id> | why
#
# and the printer's copy of that block is replaced, in place and at the same position in the file, by
# the template's current version. This is the only operation that reaches INSIDE a block, so it is
# deliberately narrow:
#
#   * It acts only on a block that is ALREADY THERE. A #@REVISE never adds and never resurrects; a
#     block the owner deleted by hand stays deleted, which is still the seeded record's decision.
#   * The owner's toggle is carried over. A body that was switched off comes back switched off, line
#     for line the way addon_features.set_block writes it -- otherwise an update would quietly switch
#     a feature back on, which is the one thing a toggle exists to prevent.
#   * A block that already matches is not touched and not reported, so the marker can stay in the
#     template for good instead of needing to be cleaned up a release later.
#   * The #@ENDFEAT guard applies as everywhere else: an unterminated block is left alone.
#   * Only the sections the newer version GAINS are checked for collision. The ones the block already
#     owns are its own, and would otherwise read as a clash with itself.
#
# And it has a real cost, stated here rather than discovered: a revised block belongs to the kit, not
# to the owner. Hand edits inside it are overwritten the next time the template moves -- loudly, and
# with the previous whole file kept as a backup (see keep_backup), but overwritten. Anyone wanting their own
# version should switch the feature off and put theirs outside the block.
#
# REMOVING A LOOSE SECTION FOR GOOD. Arco Unbound took out three Klipper extras that only made sense next to
# the earlier AMS module (arco_tool_gate, arco_sdcard_select, arco_fila_status). Their sections were written
# outside every #@FEAT block, and a section whose extra is gone stops Klipper at start-up ("Section ... is
# not a valid config section"). A #@DROP cannot take them out -- it insists on a replacement, and there is
# none on purpose. So the template can also carry
#
#     #@REMOVE <section name> | why it is going
#
# which removes that loose section, with the comment block directly above it and the body directly below
# it (up to the first blank line that is not followed by more indented gcode). It is the unpaired delete
# the #@DROP rule warns about, so it carries its own guard instead: the named section must not be declared
# ANYWHERE in the template -- a #@REMOVE for a section the kit still ships is ignored and reported. A section
# inside a #@FEAT block is never touched; blocks have #@RETIRE.
#
# A section that already sits inside a #@FEAT block is never touched by #@DROP -- the block
# machinery owns it -- which is also what makes the operation idempotent once it has run. Removal is deliberately blunt and deliberately loud: whole block, reported by name, with
# the owner's previous file kept. Two guards sit on it -- a block whose #@ENDFEAT is missing is left
# alone rather than swallowing the rest of the file, and a retirement never runs on a feature the
# template still ships, so a stale #@RETIRE cannot quietly delete a live feature.
#
# THE TWO HAZARDS, and what is actually done about them:
#
#  1. "absent" vs "deliberately deleted". Mostly a non-problem, and the reason is worth writing down:
#     turning a feature OFF does NOT remove its block -- addon_features.py prefixes every body line with
#     "#:off:" and leaves the block in place. So an absent block really does mean "the template is newer",
#     not "the owner said no". Only a hand-deletion is ambiguous, so every feature this script adds is
#     recorded, and a recorded feature is never added again. The residual case is one single re-add of a
#     block hand-deleted BEFORE this script first ran -- after that the record makes the removal stick.
#
#  2. Section-name collisions. This is the one that can halt a printer: two [gcode_macro FOO] sections
#     and klippy refuses the whole config with "Option ... in section ... must be specified" or a
#     duplicate-section error, on a machine that was working a moment ago. So every section header in an
#     incoming block is checked against every section already declared anywhere in the config directory,
#     INCLUDING ones currently switched off -- an "#:off:" section is one toggle away from being real.
#     A block that collides is skipped and reported, never merged and never silently renamed.
import sys, os, re, shutil, glob, tempfile

FEAT = re.compile(r'^#@FEAT\s+(\S+)\s*\|\s*(.*)$')
RETIRE = re.compile(r'^#@RETIRE\s+(\S+)\s*\|\s*(.*)$')
REVISE = re.compile(r'^#@REVISE\s+(\S+)\s*\|\s*(.*)$')
DROP = re.compile(r'^#@DROP\s+(.+?)\s*\|\s*(.*)$')
REMOVE = re.compile(r'^#@REMOVE\s+(.+?)\s*\|\s*(.*)$')
END = "#@ENDFEAT"
OFF = "#:off:"
# Section headers sit at column 0 in these files; gcode bodies are indented, so this cannot mistake a
# Jinja expression or an array index inside a macro for a section.
SECTION = re.compile(r'^(?:' + re.escape(OFF) + r')?\[([^\]]+)\]\s*$')

# The pieces of AddOn.cfg that belong to the kit while it is a beta (see KIT-OWNED PIECES at the top):
# refreshed at every klipper start, whatever the owner changed inside them. From the public release on,
# feature blocks change through #@REVISE instead and this list should shrink to the marker blocks.
# A fourth piece is one more entry: ("feature", <feature id>) or ("markers", <start line>, <end line>).
KIT_OWNED = (
    # UNBOUND_UPDATE / UNBOUND_UPDATE_CHECK; apply-arco-extras.sh appends it when it is missing
    ("markers", "# >>> arco-update-console >>>", "# <<< arco-update-console <<<"),
    # UNBOUND_SUPPORT; a missing block arrives through the normal merge
    ("feature", "support_bundle"),
    # UNBOUND_Z_OFFSET_TEST: its order of heating and feeding was wrong (the AMS stopped feeding mid-test,
    # 2026-11-27), and a printer that already had the block would have kept printing half a row
    ("feature", "z_offset_test"),
    # M600 + RESUME: outside a print M600 set Klipper's pause flag with nothing printing, and the idle timeout then
    # kept the bed on for good; both refuse / clear that now (2026-12-14), and the start question closes on RESUME
    ("feature", "filament"),
    # UNBOUND_FILA_EMPTY: called by hand outside a print it set the pause flag through PAUSE / M600; it refuses
    # there now, and its AMS text names the slot (2026-12-14; printers that had the block kept the old one)
    ("feature", "fila_empty_action"),
    # CLEAN_IDLERS: its dialog said to wipe in the pauses only; the bud is held against the turning pulley (2026-12-25)
    ("feature", "clean_idlers"),
    # The owner's own M600 values and empty-toolhead action are NOT in these two blocks: an edit there is lost at
    # the next start. They live in the feature block filament_own (_UNBOUND_M600_OWN, _UNBOUND_FILA_EMPTY_OWN),
    # which is deliberately not in this list -- the two kit blocks read it when it is there (review 1.0.11).
)


def read_lines(path, errors=None):
    """the lines of a text file, and the file closed again (2026-11-27: every read left its file open until
    the garbage collector came by)"""
    with open(path, encoding="utf-8", errors=errors) as f:
        return f.read().split("\n")


def blocks(path):
    """[(feature_id, description, [lines including the #@FEAT and #@ENDFEAT])]

    A block whose #@ENDFEAT is missing ends where the next #@FEAT begins (2026-12-14), without an #@ENDFEAT line in
    its body. It read on to the neighbour's #@ENDFEAT before: the neighbour then counted as absent, and the merge
    tried to add it a second time (refused only by the section check). block_span still refuses such a block for
    every change, so it is counted as present and never rewritten."""
    try:
        lines = read_lines(path)
    except OSError:
        return []
    out, i = [], 0
    while i < len(lines):
        m = FEAT.match(lines[i])
        if m:
            j = i + 1
            while j < len(lines) and not lines[j].startswith(END) and not FEAT.match(lines[j]):
                j += 1
            if j < len(lines) and FEAT.match(lines[j]):
                out.append((m.group(1), m.group(2).strip(), lines[i:j]))
                i = j
                continue
            out.append((m.group(1), m.group(2).strip(), lines[i:min(j + 1, len(lines))]))
            i = j
        i += 1
    return out


def retirements(path):
    """{feature_id: reason} declared by the template."""
    try:
        lines = read_lines(path)
    except OSError:
        return {}
    out = {}
    for l in lines:
        m = RETIRE.match(l)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out




def revisions(path):
    """{feature_id: reason} the template wants brought up to date IN PLACE."""
    try:
        lines = read_lines(path)
    except OSError:
        return {}
    out = {}
    for l in lines:
        m = REVISE.match(l)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def block_is_off(body):
    """The owner's toggle, read the way addon_features.py writes it: the FIRST non-blank body line
    between the markers decides. Nothing else in the block is consulted, so a block that is half
    prefixed -- a hand edit, or an older toggle -- reads as whatever its first real line says, which
    is exactly what the features tool would report and what SET_FEATURE would act on."""
    for l in body[1:]:
        if l.startswith(END):
            break
        if l.strip():
            return l.startswith(OFF)
    return False


def with_off(body):
    """Put a block into the switched-off shape: the sentinel on every non-blank BODY line, the #@FEAT
    and #@ENDFEAT lines left bare. Mirrors set_block() in addon_features.py line for line -- if the
    two ever disagree, the features tool would report a state the file does not have."""
    out = [body[0]]
    for l in body[1:]:
        if l.startswith(END) or not l.strip() or l.startswith(OFF):
            out.append(l)
        else:
            out.append(OFF + l)
    return out


def body_key(body):
    """A block reduced to what a revision actually cares about. The toggle is not content, and neither
    is trailing whitespace -- an owner who opened AddOn.cfg in a Windows editor gets a CR on every
    line, and without rstrip every one of those blocks would read as stale for good. The trailing
    blank trim is for the one body that does not end at #@ENDFEAT: blocks() returns a final
    unterminated block all the way to EOF. CI refuses to ship a template like that, but this function
    is not the place to assume it. Equal keys mean no revision, which is what makes a #@REVISE that
    has already run a silent no-op rather than a rewrite on every boot."""
    out = [l[len(OFF):] if l.startswith(OFF) else l for l in body]
    out = [l.rstrip() for l in out]
    while out and not out[-1]:
        out.pop()
    return out

def block_span(lines, fid):
    """(start, end_inclusive) of a complete #@FEAT block, or None if absent or unterminated."""
    for i, l in enumerate(lines):
        m = FEAT.match(l)
        if not m or m.group(1) != fid:
            continue
        for j in range(i + 1, len(lines)):
            # The next block starting first means this one was never closed. Its own #@ENDFEAT is
            # missing, so the next one found belongs to the neighbour -- and removing that span
            # would take the neighbour with it. Tested: with the #@ENDFEAT of the retired block
            # deleted by hand, this took PHROZEN_AMS_START and PHROZEN_TOOLCHANGE out of the file,
            # which is every print on that printer.
            if FEAT.match(lines[j]):
                return None
            if lines[j].startswith(END):
                return (i, j)
        return None          # no #@ENDFEAT at all: refuse rather than eat the rest of the file
    return None


def drops_declared(path):
    """{section name: reason} the template wants replaced rather than left as it stands."""
    try:
        lines = read_lines(path)
    except OSError:
        return {}
    out = {}
    for l in lines:
        m = DROP.match(l)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def removals_declared(path):
    """{section name: reason} the template wants gone from AddOn.cfg with no replacement."""
    try:
        lines = read_lines(path)
    except OSError:
        return {}
    out = {}
    for l in lines:
        m = REMOVE.match(l)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def feat_ranges(lines):
    """Line ranges covered by #@FEAT..#@ENDFEAT, so a section inside one can be told from a loose one."""
    out, i = [], 0
    while i < len(lines):
        if FEAT.match(lines[i]):
            end = len(lines) - 1
            for j in range(i + 1, len(lines)):
                if lines[j].startswith(END):
                    end = j
                    break
            out.append((i, end))
            i = end
        i += 1
    return out


def section_span(lines, name):
    """(start, end) of a LOOSE section -- one declared outside every #@FEAT block -- or None.

    The comment block sitting directly above a section is part of it: leaving forty lines of
    explanation behind, describing a macro that is no longer there, is its own kind of wrong. Only
    column-0 comments are absorbed; a gcode body's comments are indented, so a previous section
    cannot be eaten by mistake."""
    inside = feat_ranges(lines)
    target = '[%s]' % name
    for i, l in enumerate(lines):
        if l.strip() != target:
            continue
        if any(a <= i <= b for a, b in inside):
            return None
        j = i + 1
        while j < len(lines) and not (lines[j].startswith('[') or lines[j].startswith('#@')):
            j += 1
        k = i
        while k > 0 and lines[k - 1].startswith('#') and not lines[k - 1].startswith('#@'):
            k -= 1
        return (k, j - 1)
    return None


def removal_span(lines, name):
    """(start, end) of a LOOSE section to remove for good, or None.

    Narrower than section_span on the way DOWN: the body ends at the first blank line, unless more
    indented lines (a gcode body with a blank line in it) follow. section_span runs on to the next
    section header, which in AddOn.cfg would also take the column-0 comment header of whatever comes
    next -- next to arco_fila_status that is the `# >>> arco-update-console >>>` marker, and losing a
    marker is how a managed block stops being managed. Upwards it is the same: the column-0 comments
    directly above belong to the section."""
    inside = feat_ranges(lines)
    target = '[%s]' % name
    for i, l in enumerate(lines):
        if l.strip() != target or l.startswith('#'):
            continue
        if any(a <= i <= b for a, b in inside):
            return None
        j = i + 1
        while j < len(lines):
            cur = lines[j]
            if cur.startswith('[') or cur.startswith('#@'):
                break
            if not cur.strip():
                k = j
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and lines[k][:1] in (' ', '\t'):
                    j = k
                    continue
                break
            j += 1
        k = i
        while k > 0 and lines[k - 1].startswith('#') and not lines[k - 1].startswith('#@'):
            k -= 1
        # one blank line that separated it from the previous text goes with it, so no double gap remains
        end = j - 1
        if j < len(lines) and not lines[j].strip():
            end = j
        return (k, end)
    return None


def sections_in(lines):
    return {m.group(1).strip() for m in (SECTION.match(l) for l in lines) if m}


def declared_everywhere(cfg_dir):
    """Every section name declared by any .cfg in the config directory, switched off ones included."""
    found = {}
    for f in sorted(glob.glob(os.path.join(cfg_dir, "**", "*.cfg"), recursive=True)):
        try:
            for name in sections_in(read_lines(f, errors="replace")):
                found.setdefault(name, os.path.basename(f))
        except OSError:
            pass
    return found


def write_atomic(path, text):
    """Replace path with text so that a power loss leaves either the old or the new file, never half of one.

    Written to a temporary file in the same directory, flushed and fsynced, then renamed over the target;
    the directory is fsynced too. This runs immediately before selfupdate.sh asks for a power-cycle, and
    the rootfs is mounted commit=120 (see the sync in selfupdate.sh). Mode and owner of the old file stay.
    """
    path = os.path.realpath(path)        # a symlinked AddOn.cfg keeps its link; the file behind it is replaced
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        # newline="": the text is written as given. The same on Linux; elsewhere a "\n" would become "\r\n"
        # and a CRLF line written by refresh_kit_owned would end in "\r\r\n" (2026-11-27).
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            st = os.stat(path)
            os.chmod(tmp, st.st_mode & 0o7777)
            if hasattr(os, "geteuid") and os.geteuid() == 0:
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
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def keep_backup(cfg):
    """Copy cfg aside before it is merged, without losing a backup that is already there.

    There used to be exactly one, AddOn.cfg.pre-merge.bak, rewritten by every merge: the second update
    replaced the owner's file from before the first one with a file the kit had already edited. Now the
    first .pre-merge.bak stays as it is, and every later merge keeps the state right before it as
    .pre-merge.last.bak (that one is replaced each time). Returns the path written."""
    first = cfg + ".pre-merge.bak"
    bak = first if not os.path.lexists(first) else cfg + ".pre-merge.last.bak"
    shutil.copy2(cfg, bak)
    return bak


def looks_damaged(cfg, cfg_lines, have):
    """Why AddOn.cfg looks emptied or cut short, or None. A merge into such a file would rebuild it from the
    template alone -- the owner's settings gone without a word -- and its backup would then replace the last
    good copy (keep_backup). So nothing is merged into a file that is empty, that has lost every #@FEAT
    block the copy kept before the last merge still had, or that is less than half that copy's size."""
    if not any(l.strip() for l in cfg_lines):
        return "it is empty"
    first, last = cfg + ".pre-merge.bak", cfg + ".pre-merge.last.bak"
    bak = last if os.path.isfile(last) else first if os.path.isfile(first) else None
    if bak is None:
        return None
    if not have and blocks(bak):
        return "it carries no #@FEAT block, the copy kept before the last merge (%s) does" % os.path.basename(bak)
    size, ref = os.path.getsize(cfg), os.path.getsize(bak)
    if ref > 0 and size * 2 < ref:
        return "it is %d bytes, the copy kept before the last merge (%s) %d" % (size, os.path.basename(bak), ref)
    return None


def piece_name(piece):
    return piece[1] if piece[0] == "feature" else piece[1].strip("# >")


def piece_span(lines, piece):
    """(span, problem) of a KIT_OWNED piece in lines: span is (start, end_inclusive) or None; problem says why a
    piece that is there cannot be refreshed safely (then span is None). Absent: (None, None)."""
    if piece[0] == "feature":
        fid = piece[1]
        if not any(m and m.group(1) == fid for m in map(FEAT.match, lines)):
            return None, None
        span = block_span(lines, fid)
        return (span, None) if span else (None, "its #@ENDFEAT is missing")
    start, end = piece[1], piece[2]
    starts = [i for i, l in enumerate(lines) if l.rstrip() == start]
    if not starts:
        return None, None
    if len(starts) > 1:
        return None, "its start marker is there %d times" % len(starts)
    for j in range(starts[0] + 1, len(lines)):
        if lines[j].rstrip() == end:
            return (starts[0], j), None
    return None, "its closing marker is missing"


def refresh_kit_owned(cfg, tpl, write=True):
    """Bring every KIT_OWNED piece that AddOn.cfg already carries to the template's version (beta rule, see the
    top of this file). Returns (number refreshed, backup path or None). Nothing is written when every piece is
    equal; a piece that is absent is left to the paths that add it; a damaged piece is reported and skipped.

    The file is read and written with its bytes as they are (newline=""), so everything outside the pieces stays
    exactly as it was and a CRLF file stays CRLF: the new lines get the file's own line ending."""
    try:
        with open(cfg, encoding="utf-8", newline="") as fh:
            raw = fh.read()
        tpl_lines = read_lines(tpl)
    except (OSError, UnicodeError) as e:
        print("  kit-owned pieces: cannot read %s (%s) — not refreshed." % (os.path.basename(cfg), e))
        return 0, None
    lines = raw.split("\n")
    crlf = raw.count("\r\n") * 2 > raw.count("\n")
    edits, notes, declared = [], [], None
    for piece in KIT_OWNED:
        name = piece_name(piece)
        span, problem = piece_span(lines, piece)
        if problem:
            print("  SKIP %-18s kit-owned, but %s in %s — left alone" % (name, problem, os.path.basename(cfg)))
            continue
        if span is None:
            continue                      # absent: added by apply-arco-extras.sh or the merge, not here
        new_span, problem = piece_span(tpl_lines, piece)
        if new_span is None:
            if problem:
                print("  SKIP %-18s kit-owned, but %s in the template — left alone" % (name, problem))
            continue                      # the kit no longer ships it: nothing to refresh to
        old = lines[span[0]:span[1] + 1]
        new = [l.rstrip("\r") for l in tpl_lines[new_span[0]:new_span[1] + 1]]
        off = piece[0] == "feature" and block_is_off(old)
        if off:
            new = with_off(new)
        if [l.rstrip() for l in old] == [l.rstrip() for l in new]:
            continue                      # equal apart from line endings: silent, nothing written
        # The same guard as a #@REVISE: a section the newer version gains must not exist anywhere else yet,
        # or klippy would get it twice and the printer would not start.
        gained = sections_in(new) - sections_in(old)
        if gained:
            if declared is None:
                declared = declared_everywhere(os.path.dirname(cfg))
            clash = sorted(s for s in gained if s in declared)
            if clash:
                print("  SKIP %-18s its newer version would add %s (already in %s) — left alone"
                      % (name, ", ".join("[%s]" % c for c in clash), declared[clash[0]]))
                continue
        if any(a <= span[1] and span[0] <= b for a, b, _ in edits):
            print("  SKIP %-18s it overlaps another kit-owned piece — left alone" % name)
            continue
        edits.append((span[0], span[1], [l + "\r" for l in new] if crlf else new))
        notes.append((name, off))
    if not edits:
        return 0, None
    if not write:
        for name, off in notes:
            print("  would refresh %-18s kit-owned, differs from the kit's version%s"
                  % (name, " (stays off)" if off else ""))
        return len(edits), None
    out, i = [], 0
    for a, b, body in sorted(edits):
        out.extend(lines[i:a])
        out.extend(body)
        i = b + 1
    out.extend(lines[i:])
    bak = keep_backup(cfg)
    write_atomic(cfg, "\n".join(out))
    for name, off in notes:
        print("  refreshed    %-18s kit-owned, now the kit's version%s; previous file kept as %s"
              % (name, " (stays off)" if off else "", os.path.basename(bak)))
    return len(edits), bak


def main():
    verb = sys.argv[1] if len(sys.argv) > 1 else "check"
    if verb not in ("check", "apply", "refresh"):
        sys.exit("usage: addon_merge.py check|apply|refresh [AddOn.cfg] [template]")
    home = os.path.expanduser("~")
    cfg = sys.argv[2] if len(sys.argv) > 2 else os.path.join(home, "printer_data/config/AddOn.cfg")
    here = os.path.dirname(os.path.abspath(__file__))
    tpl = sys.argv[3] if len(sys.argv) > 3 else os.path.join(here, "../config/templates/AddOn.cfg.template")
    state = os.path.join(home, ".arco-unbound/addon-seeded-features")
    # A printer that came over from Arco Unleashed keeps its record under the old state dir until the
    # migration moves it; reading both keeps a block the owner deleted there deleted here.
    old_state = os.path.join(home, ".arco-unleashed/addon-seeded-features")

    if not os.path.isfile(cfg):
        print("  AddOn.cfg not found (%s) — nothing to merge into." % cfg)
        return 0
    if not os.path.isfile(tpl):
        print("  template not found (%s) — nothing to merge from." % tpl)
        return 0

    try:
        cfg_lines = read_lines(cfg)
    except (OSError, UnicodeError) as e:
        # a damaged file is reported, not a traceback; the guard goes on and klipper starts (2026-11-27)
        print("  AddOn.cfg cannot be read (%s) — nothing merged, nothing written." % e)
        return 1
    have = {f for f, _, _ in blocks(cfg)}
    want = blocks(tpl)
    if not want:
        print("  the template carries no #@FEAT blocks — refusing to guess.")
        return 1
    why = looks_damaged(cfg, cfg_lines, have)
    if why:
        print("  AddOn.cfg looks emptied or cut short: %s — nothing merged, nothing written." % why)
        print("  Compare it with its backups beside it (AddOn.cfg.pre-merge*.bak) and put the right one back.")
        print("  If the smaller file is what you want, rename those backups and run this again.")
        return 1

    # The kit-owned pieces first, as a step of their own: it writes only when a piece differs, and the merge
    # below then works on the refreshed file. Its backup stands for this whole run, so a merge in the same
    # run does not replace the state from before the refresh with the refreshed one.
    refreshed, bak = refresh_kit_owned(cfg, tpl, write=(verb != "check"))
    if verb == "refresh":
        return 0
    if bak:
        cfg_lines = read_lines(cfg)
        have = {f for f, _, _ in blocks(cfg)}
    seeded = set()
    for st in (state, old_state):
        try:
            seeded |= {l.strip() for l in read_lines(st) if l.strip()}
        except OSError:
            pass

    want_ids = {f for f, _, _ in want}
    retire = retirements(tpl)
    revise = revisions(tpl)
    drop = []
    for fid in sorted(retire):
        if fid in want_ids:
            print("  SKIP %-18s the template still ships it — ignoring the #@RETIRE" % fid)
            continue
        if fid not in have:
            continue
        span = block_span(cfg_lines, fid)
        if span is None:
            # (2026-12-14) said what it means and how to fix it: the block stays, and what it defines still
            # counts (a retired block's copy wins over the kit's fixed one, being read later)
            print("  SKIP %-18s withdrawn by the kit, but its #@ENDFEAT is missing in %s — NOT removed. Its "
                  "macros stay in use. Add a line '#@ENDFEAT' after the block's last line (backups: "
                  "AddOn.cfg.pre-merge*.bak), then restart Klipper." % (fid, os.path.basename(cfg)))
            continue
        drop.append((fid, retire[fid], span))

    # Loose sections -- the ones written outside every #@FEAT block, like the P114 gate. Blocks were
    # the only unit this script had, so a change to one of those could never reach a printer that
    # already had an AddOn.cfg: it would ship to fresh flashes and nowhere else.
    #
    # A #@DROP is therefore always PAIRED: the section is removed here and the template hands the
    # replacement back inside a #@FEAT block in the same run. That pairing is enforced below rather
    # than trusted, because an unpaired #@DROP is just a delete instruction sitting in a template,
    # one typo away from taking a working macro off every printer in the field.
    tpl_sections = set()
    for _, _, body in want:
        tpl_sections |= sections_in(body)
    loose = []
    for name, why in sorted(drops_declared(tpl).items()):
        if name not in tpl_sections:
            print("  SKIP %-18s #@DROP with no replacement in any #@FEAT block — refusing to remove it"
                  % name.split()[-1])
            continue
        span = section_span(cfg_lines, name)
        if span is None:
            continue          # absent, or already inside a block: either way not ours to touch
        loose.append((name, why, span))

    # Loose sections that go for good (#@REMOVE). Guarded by the template itself: a section it still
    # declares anywhere -- in a block or loose, switched on or off -- is never removed, so a stale or
    # mistyped #@REMOVE can only ever miss, not take a live section off the printer.
    try:
        tpl_all = sections_in(read_lines(tpl))
    except OSError:
        tpl_all = set()
    gone = []
    for name, why in sorted(removals_declared(tpl).items()):
        if name in tpl_all:
            print("  SKIP %-18s #@REMOVE for a section the template still ships — ignoring it"
                  % name.split()[-1])
            continue
        span = removal_span(cfg_lines, name)
        if span is None:
            continue          # absent, or inside a block: not ours to touch here
        gone.append((name, why, span))


    # A block that is PRESENT but out of date. Adding and retiring move whole blocks around; this is
    # the only operation that reaches INSIDE a printer's existing file, so it is deliberately narrow.
    # It acts on a block that is already there and never on one that is not: resurrecting a block the
    # owner deleted by hand is what the seeded record exists to prevent, and a #@REVISE must not walk
    # around it. A block that already matches the template is left alone and not reported, so the
    # marker can stay in the template for good instead of being cleaned up one release later.
    skip_rev = []
    rev = []
    for fid in sorted(revise):
        if fid not in have:
            continue                      # absent: the add path and the seeded record decide, not this
        if fid in {f for f, _, _ in drop}:
            skip_rev.append((fid, "the template both retires and revises it — doing neither"))
            continue
        span = block_span(cfg_lines, fid)
        if span is None:
            skip_rev.append((fid, "its #@ENDFEAT is missing — left alone rather than rewriting past it"))
            continue
        old = cfg_lines[span[0]:span[1] + 1]
        new = None
        for f, _, body in want:
            if f == fid:
                new = body
                break
        if new is None:
            skip_rev.append((fid, "the template revises a block it no longer ships — ignoring it"))
            continue
        if body_key(old) == body_key(new):
            continue                      # already current: silent, so a run changes nothing twice
        rev.append((fid, revise[fid], span, with_off(new) if block_is_off(old) else new))

    missing = [(f, d, b) for f, d, b in want if f not in have]
    if not missing and not drop and not loose and not rev and not skip_rev and not gone:
        if not refreshed:
            print("  AddOn.cfg already carries all %d features — nothing to do." % len(want))
        return 0

    declared = declared_everywhere(os.path.dirname(cfg))
    # A section being removed this run is no longer a collision for the block that replaces it --
    # without this the paired add would refuse itself, and the printer would end up with the section
    # removed and nothing put back. Retired BLOCKS count as well as dropped loose sections: retiring
    # `switches` to ship a corrected `light_switch` carrying the same sections is a replacement, and
    # it would otherwise collide with the very thing being taken out.
    for name, _, _ in loose + gone:
        declared.pop(name, None)
    for _, _, (a, b) in drop:
        for name in sections_in(cfg_lines[a:b + 1]):
            declared.pop(name, None)

    # A revision normally hands back the same sections it takes out, so it cannot collide with itself.
    # It CAN collide if the newer version of the block declares a section that meanwhile exists
    # somewhere else in the config directory -- then applying it would hand klippy two of the same
    # section and the printer would not come back. Only the genuinely NEW names are checked; the ones
    # the block already owns are its own and are not a clash.
    kept_rev = []
    for fid, why, span, body in rev:
        gained = sections_in(body) - sections_in(cfg_lines[span[0]:span[1] + 1])
        clash = sorted(s for s in gained if s in declared)
        if clash:
            skip_rev.append((fid, "its newer version would add %s (already in %s) — not revising it"
                             % (", ".join("[%s]" % c for c in clash), declared[clash[0]])))
            continue
        kept_rev.append((fid, why, span, body))
        # The names this revision brings in are declared from now on. Without this the add loop that
        # runs next would test its blocks against a map that predates the revision and could hand
        # klippy the same section twice -- the one failure mode this whole check exists to stop.
        for s in gained:
            declared[s] = os.path.basename(cfg)
    rev = kept_rev

    add, skip = [], []
    for fid, desc, body in missing:
        if fid in seeded:
            skip.append((fid, "added once before and removed since — leaving it out"))
            continue
        clash = sorted(s for s in sections_in(body) if s in declared)
        if clash:
            skip.append((fid, "would redefine %s (already in %s) — klipper would refuse the config"
                         % (", ".join("[%s]" % c for c in clash), declared[clash[0]])))
            continue
        add.append((fid, desc, body))

    # Filtered BEFORE anything is reported: announcing a replacement and withdrawing it two lines
    # later reads like the script changed its mind about a file it had already touched.
    unpaired = [n for n, _, _ in loose
                if not any(n in sections_in(b) for _, _, b in add)]
    for n in unpaired:
        skip.append((n.split()[-1],
                     "its replacement block is not being added this run — not removing it"))
    loose = [t for t in loose if t[0] not in unpaired]

    # The same pairing rule for a retired BLOCK, and for the same reason. A retirement is usually a
    # genuine withdrawal with no replacement, and that stays allowed -- but when the template hands
    # the retired block's sections back inside another block, the two belong together. If that other
    # block is not being added this run, taking the old one out would leave the printer with neither.
    def replaced_elsewhere(span):
        gone = sections_in(cfg_lines[span[0]:span[1] + 1])
        return gone and any(gone & sections_in(b) for _, _, b in want)

    # A revision hands sections back exactly like an addition does, so it counts here too: retiring a
    # block whose sections a REVISED block takes over is a replacement, and looking only at `add`
    # would hold the retirement back and leave both copies in the file.
    handed_back = [b for _, _, b in add] + [b for _, _, _, b in rev]
    held = [f for f, _, s in drop
            if replaced_elsewhere(s)
            and not any(sections_in(cfg_lines[s[0]:s[1] + 1]) & sections_in(b)
                        for b in handed_back)]
    for f in held:
        skip.append((f, "the block that carries its sections is not being added this run — "
                        "not retiring it"))
    drop = [d for d in drop if d[0] not in held]

    skip.extend(skip_rev)
    for fid, why in skip:
        print("  SKIP %-18s %s" % (fid, why))
    for fid, why, _ in drop:
        print("  %s %-18s %s" % ("would remove" if verb == "check" else "removing    ", fid, why))
    for name, why, _ in loose:
        print("  %s %-18s %s" % ("would replace" if verb == "check" else "replacing   ",
                                 name.split()[-1], why))
    for name, why, _ in gone:
        print("  %s %-18s %s" % ("would remove" if verb == "check" else "removing    ",
                                 "[%s]" % name, why))
    for fid, why, _, _ in rev:
        print("  %s %-18s %s" % ("would revise" if verb == "check" else "revising    ", fid, why))
    for fid, desc, _ in add:
        print("  %s %-18s %s" % ("would add   " if verb == "check" else "adding      ", fid, desc))

    if verb == "check":
        print("  (check only — nothing written. Run with 'apply' to merge %d, retire %d, replace %d, "
              "revise %d, remove %d.)" % (len(add), len(drop), len(loose), len(rev), len(gone)))
        return 0
    if not add and not drop and not loose and not rev and not gone:
        if not refreshed:
            print("  nothing to add.")
        return 0

    bak = bak or keep_backup(cfg)
    # ONE edit map, over the ORIGINAL line numbers. Every span in drop / loose / rev was measured
    # against cfg_lines, so they are only valid together: applying them one after another would shift
    # every span that comes after the first edit. Walking the file once and consulting the map keeps
    # them all correct, and it is the same walk whether a span is being emptied (a removal) or
    # refilled (a revision) -- which is why those two do not need separate code paths.
    edit = {}
    for _, _, span in drop:
        edit[span[0]] = (span[1], [])
    for _, _, span in loose:
        edit[span[0]] = (span[1], [])
    for _, _, span, body in rev:
        edit[span[0]] = (span[1], body)
    # #@REMOVE spans may touch each other (two retired extras written one under the other); they are all
    # plain deletions, so neighbouring or overlapping ones are joined into one span first. They must
    # still not reach into any other edit -- that stays the overlap refusal below.
    merged = []
    for a, b in sorted(span for _, _, span in gone):
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        edit[a] = (b, [])
    # Overlap would mean one edit eating another's lines, and a file nobody intended. It cannot
    # happen as things stand -- blocks do not nest, and a #@DROP only ever names a section that sits
    # outside every block -- so this is a check that should never fire rather than a fix for a known
    # case. If it ever does, refusing is right: nothing has been written yet at this point, so the
    # printer keeps the file it had.
    covered = set()
    for a, (b, _) in sorted(edit.items()):
        span_lines = set(range(a, b + 1))
        if span_lines & covered:
            print("  two edits overlap in this file — refusing to write anything.")
            return 1
        covered |= span_lines
    kept, i = [], 0
    while i < len(cfg_lines):
        if i in edit:
            end, body = edit[i]
            kept.extend(body)
            i = end + 1
        else:
            kept.append(cfg_lines[i])
            i += 1
    text = "\n".join(kept).rstrip("\n") + "\n"
    for _, _, body in add:
        text += "\n" + "\n".join(body).rstrip("\n") + "\n"
    write_atomic(cfg, text)
    os.makedirs(os.path.dirname(state), exist_ok=True)
    with open(state, "a", encoding="utf-8") as fh:
        for fid, _, _ in add:
            fh.write(fid + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    print("  merged %d, retired %d, replaced %d, revised %d, removed %d; previous file kept as %s"
          % (len(add), len(drop), len(loose), len(rev), len(gone), os.path.basename(bak)))
    print("  They take effect when the klipper SERVICE restarts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
