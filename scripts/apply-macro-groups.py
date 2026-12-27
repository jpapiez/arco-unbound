#!/usr/bin/env python3
# apply-macro-groups.py — sort the macro wall into groups, once, on a printer that has none.
#
# WHAT THE PROBLEM IS. An Arco running this kit exposes several dozen macros. Mainsail and Fluidd both
# render that as one undifferentiated wall, in which PAUSE sits next to a calibration routine that homes
# the head. Grouping it is the difference between a control panel and a list.
#
# The groups: Printing, Filament & AMS, Calibration, Maintenance, Kit & Updates. A printer that came over
# from the earlier kit also loses the KAOS group and the old / KAOS macros nobody has any more (RETIRED,
# RETIRED_GROUPS below) -- on top-up, without touching anything the owner arranged.
#
# WHY IT IS NOT A CONFIG FILE. Both interfaces keep this in Moonraker's database, in their own namespace
# and in two different shapes: Mainsail a dict of groups keyed by id, Fluidd a flat list of macros plus a
# separate list of categories. So it has to be written through the HTTP API after Moonraker is up, which
# is why it is a service and not something the image can carry as a file.
#
# 🔴 SEEDS ONLY ON AN EMPTY WALL. If the owner has ANY group of their own, this does nothing at all and
# says so. Arranging your own macros is exactly the kind of work nobody should lose to an update, and the
# first version of this script -- written to set the test printer up by hand -- began by assigning
# `macrogroups = {}`. That is correct for a one-off and would have been destructive as a shipped default.
#
# 🔴 IDS ARE REUSED, NEVER RE-ROLLED. Every Mainsail group becomes a dashboard panel called
# "macrogroup_<id>", and the widescreen/desktop/tablet/mobile layouts each reference that id. Re-running
# with fresh UUIDs tears up every arranged dashboard -- 24 references across four layouts, the first time
# this was measured. So a group whose NAME already exists keeps its old id.
#
# THE THREE VISIBILITY CLASSES are the point of the exercise, more than the grouping is:
#   always      harmless at any moment (queries, light, pause/resume)
#   print_only  in a print and its pause only (M600, M601: nothing to pause in the idle printer)
#   pause_only  hidden while printing, wanted while paused (filament work)
#   idle_only   idle only -- homes, heats, calibrates, or restarts a service
# Anything that would disturb or destroy a running print is therefore out of reach while one is running,
# rather than one mis-tap away.
#
# Usage:  python3 apply-macro-groups.py [--force]
#         --force re-seeds even when groups exist (ids of same-named groups are still reused).
import json, os, sys, urllib.error, urllib.request, uuid

API = "http://127.0.0.1:7125"
FORCE = "--force" in sys.argv


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


class Unreadable(Exception):
    """Moonraker's database did not answer a read (anything but "no such key")"""


def get(ns, key, default):
    """the stored value, or `default` when the key (or its namespace) does not exist.

    (2026-12-14) Only a 404 is "nothing stored". Every failure used to count as that: one read that timed out made
    an arranged wall look empty, the kit's groups were seeded again over the owner's own, with new ids, and the
    dashboard layouts pointed at panels that no longer existed. Any other failure raises Unreadable, and main()
    then changes nothing."""
    try:
        return call("GET", "/server/database/item?namespace=%s&key=%s" % (ns, key))["result"]["value"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return default
        raise Unreadable("%s/%s: HTTP %s" % (ns, key, e.code))
    except Exception as e:                        # noqa: BLE001 -- timeout, refused, a broken answer
        raise Unreadable("%s/%s: %s" % (ns, key, e.__class__.__name__))


def wrapped_macros():
    """Macro names Mainsail will not render, however they are grouped.

    🔴 MAINSAIL SKIPS EVERY gcode_macro CARRYING rename_existing. Not a bug and not configurable --
    its getMacros reads `if ("rename_existing" in f) return`, because such a macro overrides a native
    command and would otherwise appear twice. Placing one in a group produces an entry that renders
    nowhere: Settings shows it as "Deleted macro" with no group control, and the panel simply omits
    it. Seven of ours were in that state, which is how this was found.

    FLUIDD HAS NO SUCH RULE and draws them perfectly well, so this is deliberately asymmetric: the
    names come out of the Mainsail groups and stay in the Fluidd categories. Taking them from both
    would remove working buttons for no reason.

    Read from configfile.settings rather than kept as a list here, because that is where the truth
    is and it follows whatever the owner's config does.
    An unreachable Moonraker means an empty set, so nothing is pruned on a guess.
    """
    try:
        st = call("GET", "/printer/objects/query?configfile=settings")
        cfg = st["result"]["status"]["configfile"]["settings"]
    except Exception:
        return set()
    pre = "gcode_macro "
    return {k[len(pre):].lower() for k, v in cfg.items()
            if k.startswith(pre) and isinstance(v, dict) and "rename_existing" in v}


A, P, I = "always", "pause_only", "idle_only"
# print_only (2026-12-14): in a print and in its pause, never in the idle printer. M600 and M601 sat in "always":
# a click on them with nothing printing set Klipper's pause flag, and the idle timeout then kept the bed on for
# good. The macros refuse outside a print now; Mainsail hides the buttons as well (Fluidd has no such flag).
R = "print_only"

# Klipper hides macros whose name starts with "_", so only the visible ones are worth placing. Everything
# visible that is NOT named here is a call target rather than a button -- it gets hidden instead, which is
# what keeps the wall short.
# Macros the kit used to ship and has since withdrawn. They are removed from whatever group or
# category they were sorted into, on both interfaces -- otherwise a printer that has been running for
# a while keeps a button for a macro that no longer exists, and the button does nothing when pressed.
# Add to this list when a macro is retired, never as a way of hiding one that still exists.
RETIRED = (
    # the AMS switch and dialogs of the earlier AMS module (arco_ams detects and maps the AMS itself)
    "AMS_ON", "AMS_OFF", "AMS_STATUS", "AMS_SETUP", "AMS_SLOTS", "AMS_REFEED", "FILA_STATUS",
    # macros the old macro file defined and Arco Unbound does not (unbound_macro.cfg replaces it)
    "G29", "G40", "M303", "M304",
    # KAOS (not part of Arco Unbound) -- its macros, and the ones its bridge defined under other names
    "MAGIC_AMS_ON", "MAGIC_AMS_OFF", "MAGIC_AMS_STAGE", "MAGIC_AMS_STATUS",
    "KAOS_ON", "KAOS_OFF", "KAOS_UPDATE", "KAOS_STATUS", "KAOS_MENU", "KAOS_MENU_TEXT",
    "KAOS_HEALTH_CHECK", "KAOS_PAUSE", "KAOS_RESUME", "KAOS_LIGHTS_ON", "KAOS_LIGHTS_OFF",
    "KAOS_LIGHTS_TOGGLE", "KAOS_FILAMENT_LOAD", "KAOS_FILAMENT_UNLOAD", "KAOS_SET_BOARD_FAN_MODE",
    "TOOLCHANGE", "ORCA_PURGE", "BED_MESH_CALIBRATE", "BED_MESH_CALIBRATE_CUSTOM", "Z_TILT_ONCE",
    "Z_TILT_CLEAR", "AUTHORIZE_POWER_LOSS_RECOVERY", "M300", "PRZ_GEOMETRY", "PRZ_RUNTIME_STATE",
    # renamed to UNBOUND_* on 2026-11-19 (the new names are in GROUPS and get placed by the top-up)
    "ARCO_UPDATE", "ARCO_UPDATE_CHECK", "ARCO_SUPPORT", "ARCO_FILA_EMPTY", "ARCO_AMS_CUT",
    "ARCOSCREEN_TEXTS",
)

# Whole groups the kit used to seed and has withdrawn. On top-up the Mainsail group is taken out (and
# its panel out of the dashboard layouts) and the Fluidd category is removed, its remaining entries
# left uncategorised. Only groups the KIT named -- an owner's own group is never touched.
RETIRED_GROUPS = ("KAOS",)

# Macros that still EXIST and still work, but no longer belong on the wall. Kept separate from
# RETIRED on purpose, because the two mean different things and the message says which happened.
#
#   TOGGLE_LIGHT              the chamber light is a switch in Miscellaneous ([output_pin
#                             chamber_light]), and two controls for one lamp is one too many
#   ARCO_HOME_IF_NEEDED       old name of UNBOUND_HOME_IF_NEEDED (2026-11-19), kept only as a forwarder
#                             for an AddOn.cfg written before the rename (unbound-homing.cfg)
#
# 🔴 Being absent from GROUPS is not enough. Top-up only ever ADDS, so a macro sorted into a group
# by an earlier version stays there forever unless it is named here.
#   UNBOUND_FILA_EMPTY        the runout action arco_ams calls in a print; it refuses outside one (2026-12-14),
#                             and its button was shown only there ("idle_only"), so it could only refuse
#   CAL_Z_OFFSET              the kit took it out (2026-12-26); an existing button would lead nowhere
UNGROUPED = ("TOGGLE_LIGHT", "ARCO_HOME_IF_NEEDED", "UNBOUND_FILA_EMPTY", "CAL_Z_OFFSET")

# Kit macros that went from a button in every state to print_only (2026-12-14). Top-up never changes an entry that
# is already placed, so their Mainsail entries are switched to "not in standby" ONCE (marker below); an owner who
# shows them again afterwards keeps that.
TO_PRINT_ONLY = ("M600", "M601")
STANDBY_MARK = "~/.arco-unbound/macro-standby-print-only"

GROUPS = [
    ("Printing", [("PAUSE", A), ("RESUME", A), ("CANCEL_PRINT", A),
                  ("M600", R), ("M601", R), ("M84", I), ("UNBOUND_HOME_IF_NEEDED", I)]),
    # The AMS itself is driven by commands of arco_ams (ARCO_AMS_*), which are not macros and therefore
    # cannot be grouped; UNBOUND_AMS_CUT is the one macro that belongs to the driver.
    ("Filament & AMS", [("LOAD_FILAMENT", P), ("UNLOAD_FILAMENT", P), ("FILAMENT_TEMP", A),
                        ("UNBOUND_AMS_CUT", I)]),
    # UNBOUND_Z_OFFSET_TEST: its pick and save steps are dialog buttons, so they need none here. Position only matters
    # on a fresh setup -- a top-up appends to whatever order the groups already have, so nobody's buttons
    # move underneath them.
    ("Calibration", [(m, I) for m in
                     ["UNBOUND_Z_OFFSET_TEST",
                      "G30", "G31", "bed_screw_adjust", "Z_TILT_LEVEL",
                      "SCREWS_TILT_CALCULATE",
                      "Z_TILT_ADJUST", "SHAPER_CALIBRATE", "CALIBRATE_SHAPER_NEW", "PID_BED",
                      "PID_NOZZLE", "BELT_TENSION", "probe_off", "probe_up"]]),
    ("Maintenance", [("NOZZLE_CLEAN", I), ("CLEAN_IDLERS", I), ("CLEAN_IDLERS_STOP", A),
                     ("BELT_WARMUP", I), ("SWITCH_THEME", I),
                     ("UNBOUND_SUPPORT", I)]),
    # SWITCH_THEME and UNBOUND_UPDATE_CHECK run a shell command, which holds Klipper's G-code lock until it
    # ends and stalls a running print; the macros refuse in a print, so the buttons stay out of one (2026-11-27).
    ("Kit & Updates", [("UNBOUND_UPDATE", I), ("UNBOUND_UPDATE_CHECK", I), ("UNBOUND_SCREEN_TEXTS", A), ("UNBOUND_THEME_PAINTER", A)]),
]
FLAGS = {A: (True, True), P: (False, True), I: (False, False), R: (True, True)}   # (showInPrinting, showInPause)
# showInStandby is c != R: every class but print_only is shown in the idle printer


KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The files the kit's macros come from: its own includes, the AddOn.cfg template, the Beacon template and the theme
# macros (copied to printer_data/config, the same text).
KIT_MACRO_FILES = ("config/*.cfg", "config/templates/AddOn.cfg.template", "config/templates/beacon.cfg.template",
                   "theme/mainsail/*.cfg")


def kit_macros(root=None):
    """the names (lower case) of every [gcode_macro ...] the kit's own files declare, switched-off blocks included"""
    import glob
    import re
    names = set()
    pat = re.compile(r'^(?:#:off:)?\[gcode_macro\s+([^\]\s]+)\s*\]', re.M)
    for g in KIT_MACRO_FILES:
        for path in glob.glob(os.path.join(root or KIT, g)):
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    names.update(n.lower() for n in pat.findall(fh.read()))
            except OSError:
                pass
    return names


def mark_done(path):
    """a "done once" marker (an empty file); a marker that cannot be written only means the step runs again"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
    except OSError:
        pass


def topup(have, ms, fl, ms_groups, fl_cats):
    """Place macros that appeared AFTER the groups were made, without touching anything arranged.

    The seed runs once, on an empty wall, and then never again -- which is what protects an owner's own
    arrangement. The cost: macros that appear later (a new kit feature, an owner's include) sit outside
    the grouping entirely, and in Fluidd they are not even hidden, because the hidden list was computed
    at seed time.

    🔴 THE RULE IS "UNPLACED ONLY". A macro is added only if it is in no group at all. Somebody who moved
    PAUSE into a group of their own keeps it there and gets no duplicate; somebody who deleted a macro
    from a group on purpose does not get it pushed back. Nothing the owner arranged is removed, reordered,
    or renamed here -- the only removals are what the KIT withdrew (RETIRED, RETIRED_GROUPS).
    """
    wrapped = wrapped_macros()
    known = {m: c for _, members in GROUPS for m, c in members}

    # Groups the kit withdrew (KAOS). Mainsail: the group goes, and so does its panel from every
    # dashboard layout -- a layout entry for a group that no longer exists is a reference to nothing.
    # Fluidd: the category goes; whatever still points at it is left uncategorised, not deleted.
    gone_ids = [gid for gid, g in ms_groups.items()
                if isinstance(g, dict) and g.get("name") in RETIRED_GROUPS]
    for gid in gone_ids:
        ms_groups.pop(gid, None)
    if gone_ids:
        dash = get("mainsail", "dashboard", {}) or {}
        panels_gone = {"macrogroup_" + gid for gid in gone_ids}
        changed = False
        for key, val in list(dash.items()):
            if isinstance(val, list):
                keep = [p for p in val if not (isinstance(p, dict) and p.get("name") in panels_gone)]
                if len(keep) != len(val):
                    dash[key] = keep
                    changed = True
        if changed:
            call("POST", "/server/database/item", {"namespace": "mainsail", "key": "dashboard", "value": dash})
    gone_cats = {c.get("id") for c in fl_cats if isinstance(c, dict) and c.get("name") in RETIRED_GROUPS}
    if gone_cats:
        fl_cats[:] = [c for c in fl_cats if not (isinstance(c, dict) and c.get("id") in gone_cats)]
        fl["categories"] = fl_cats
        for e in fl.get("stored") or []:
            if isinstance(e, dict) and e.get("categoryId") in gone_cats:
                e["categoryId"] = None
    if gone_ids or gone_cats:
        print("[macro-groups] withdrew the group(s) %s (Mainsail %d, Fluidd %d)"
              % (", ".join(RETIRED_GROUPS), len(gone_ids), len(gone_cats)))

    # Macros the KIT withdrew, cleared out of the groups they were sorted into. A named list rather
    # than "everything that is not registered right now", which looks equivalent and is not: an owner's
    # include that is switched off for a while would have its macros emptied out of their group and
    # re-appended in a different order the next time it is switched on. Only the kit can know that a
    # macro is gone for good rather than gone for now.
    dropped_ms = dropped_fl = 0
    for g in ms_groups.values():
        if not isinstance(g, dict):
            continue
        lst = g.get("macros")
        if not isinstance(lst, list):
            continue
        keep = [e for e in lst
                if not (isinstance(e, dict)
                        and (e.get("name") in RETIRED + UNGROUPED
                             or (e.get("name") or "").lower() in wrapped))]
        if len(keep) != len(lst):
            dropped_ms += len(lst) - len(keep)
            for i, e in enumerate(keep):     # pos is 1-based and Mainsail sorts by it
                e["pos"] = i + 1
            g["macros"] = keep
    ms_by_name = {g.get("name"): g for g in ms_groups.values() if isinstance(g, dict)}
    ms_placed = {e.get("name") for g in ms_groups.values() if isinstance(g, dict)
                 for e in g.get("macros", []) if isinstance(e, dict)}
    added_ms = 0
    for name, members in GROUPS:
        g = ms_by_name.get(name)
        if not g:
            continue                      # a group the owner deleted, or one never made here -- leave it
        lst = g.setdefault("macros", [])
        for m, c in members:
            if m.lower() in wrapped:
                continue          # Mainsail cannot draw it; Fluidd gets it below
            if m in have and m not in ms_placed:
                lst.append({"pos": len(lst) + 1, "name": m, "color": "group", "showInStandby": c != R,
                            "showInPrinting": FLAGS[c][0], "showInPause": FLAGS[c][1]})
                ms_placed.add(m)
                added_ms += 1
        # A group's own panel flags have to widen with it: a group that held only always-safe macros was
        # marked "show while printing", and filament ones arriving later must not drag the whole panel
        # into a print.
        g["showInPause"] = any(e.get("showInPause") for e in lst) or g.get("showInPause", False)
        g["showInPrinting"] = any(e.get("showInPrinting") for e in lst) or g.get("showInPrinting", False)
    # 🔴 AND THE MODE, in the top-up path too. Setting it only while seeding was right until an image
    # that had already seeded its groups took an update: the groups were all there, "Simple" hid every
    # one of them, and top-up cheerfully added macros to a panel nobody could see. Reported from a
    # printer flashed from an older image and updated through Mainsail (2026-08-21).
    #
    # Mainsail shows "Simple" both for an explicit "simple" and for no key at all, so the earlier
    # reasoning -- absence means nobody chose, an explicit value means somebody did -- cannot be relied
    # on from the outside. Instead: set it ONCE, record that we did, and never touch it again. Somebody
    # who switches back to Simple afterwards keeps it, because the marker stops us from fighting them
    # at every boot.
    mode_set = False
    ours = {name for name, _ in GROUPS}
    have_ours = any(isinstance(g, dict) and g.get("name") in ours for g in ms_groups.values())
    mark = os.path.expanduser("~/.arco-unbound/mainsail-expert-set")
    # the earlier kit kept the same marker under its own state dir; either one means "done once"
    mark_old = os.path.expanduser("~/.arco-unleashed/mainsail-expert-set")
    if have_ours and ms.get("mode") != "expert" and not (os.path.exists(mark) or os.path.exists(mark_old)):
        ms["mode"] = "expert"
        mode_set = True
        try:
            os.makedirs(os.path.dirname(mark), exist_ok=True)
            open(mark, "w").close()
        except OSError:
            pass
        print("[macro-groups] Mainsail was on Simple, which hides groups entirely — switched to Expert "
              "once. Switch it back in the macro settings if you prefer the flat list.")
    # M600 / M601 out of the idle printer, once (TO_PRINT_ONLY). Only in the kit's own groups: an owner's group is
    # theirs. The marker is written after the database has taken it, so a failed write is tried again next time.
    standby_set = 0
    smark = os.path.expanduser(STANDBY_MARK)
    if not os.path.exists(smark):
        for g in ms_groups.values():
            if not (isinstance(g, dict) and g.get("name") in ours):
                continue
            for e in g.get("macros") or []:
                if isinstance(e, dict) and e.get("name") in TO_PRINT_ONLY and e.get("showInStandby", True):
                    e["showInStandby"] = False
                    standby_set += 1
    if added_ms or dropped_ms or mode_set or gone_ids or standby_set:
        call("POST", "/server/database/item", {"namespace": "mainsail", "key": "macros", "value": ms})
    if not os.path.exists(smark):
        mark_done(smark)
    if standby_set:
        print("[macro-groups] M600 / M601 are buttons for a print only now: hidden in the idle printer "
              "(%d entr(ies), once)." % standby_set)

    # Fluidd: one flat list. "Placed" means it carries a categoryId; anything else is fair game.
    stored = fl.get("stored") or []
    keep = [e for e in stored
            if not (isinstance(e, dict) and e.get("name") in RETIRED + UNGROUPED)]
    dropped_fl = len(stored) - len(keep)
    stored = keep
    cat_id = {c.get("name"): c.get("id") for c in fl_cats if isinstance(c, dict)}
    by_name = {e.get("name"): e for e in stored if isinstance(e, dict)}
    added_fl = 0
    for name, members in GROUPS:
        cid = cat_id.get(name)
        if not cid:
            continue
        for m, c in members:
            if m not in have:
                continue
            e = by_name.get(m)
            if e is not None and e.get("categoryId"):
                continue                  # already somewhere, including a category of the owner's
            new = {"alias": "", "visible": True, "disabledWhilePrinting": c not in (A, R),
                   "color": "", "categoryId": cid, "name": m}
            if e is None:
                stored.append(new); by_name[m] = new
            else:
                e.update(new)
            added_fl += 1
    # Macros that are new AND unknown to us are call targets by elimination -- hide them, which is what
    # keeps the wall from growing back. Only the KIT's own (2026-12-14): an owner's macro added later was hidden in
    # Fluidd as well, at the next start, because the kit did not know it. The kit's own are read out of its files.
    hidden_fl = 0
    kit = kit_macros()
    for m in have:
        if m.startswith("_") or m in known or m in by_name or m.lower() not in kit:
            continue
        stored.append({"alias": "", "visible": False, "disabledWhilePrinting": True,
                       "color": "", "categoryId": None, "name": m})
        hidden_fl += 1
    if added_fl or hidden_fl or dropped_fl or gone_cats:
        fl["stored"] = stored
        call("POST", "/server/database/item", {"namespace": "fluidd", "key": "macros", "value": fl})

    if dropped_ms or dropped_fl:
        print("[macro-groups] cleared %d entr(ies) from Mainsail groups and %d from Fluidd — "
              "withdrawn: %s; still available but ungrouped: %s"
              % (dropped_ms, dropped_fl, ", ".join(sorted(RETIRED)), ", ".join(sorted(UNGROUPED))))
    if added_ms or added_fl or hidden_fl:
        print("[macro-groups] filled in what appeared since: %d into Mainsail groups, %d into Fluidd "
              "categories, %d newly hidden." % (added_ms, added_fl, hidden_fl))
    elif not (dropped_ms or dropped_fl or gone_ids or gone_cats):
        print("[macro-groups] groups are already in place and nothing new to sort — unchanged.")
    return 0


def main():
    try:
        return run()
    except Unreadable as e:
        print("[macro-groups] Moonraker's database did not answer a read (%s) - nothing changed; the next start "
              "tries again." % e)
        return 0


def run():
    try:
        objs = call("GET", "/printer/objects/list")["result"]["objects"]
    except Exception as e:
        print("[macro-groups] Moonraker did not answer (%s) — nothing done." % e.__class__.__name__)
        return 0
    have = sorted({o.split("gcode_macro ", 1)[1] for o in objs if o.startswith("gcode_macro ")})
    if not have:
        print("[macro-groups] no macros reported — nothing done.")
        return 0
    visible = [m for m in have if not m.startswith("_")]

    ms = get("mainsail", "macros", {}) or {}
    fl = get("fluidd", "macros", {}) or {}
    ms_groups = ms.get("macrogroups") or {}
    fl_cats = fl.get("categories") or []
    if (ms_groups or fl_cats) and not FORCE:
        return topup(have, ms, fl, ms_groups, fl_cats)

    grouped = {m for _, members in GROUPS for m, _ in members}
    hide = [m for m in visible if m not in grouped]
    placed = [(name, [(m, c) for m, c in members if m in have]) for name, members in GROUPS]
    placed = [(name, members) for name, members in placed if members]
    if not placed:
        print("[macro-groups] none of the known macros are on this printer — nothing done.")
        return 0

    # Mainsail: a dict of groups keyed by id, each carrying its own macro list.
    #
    # 🔴 AND THE MODE, or none of it is visible. Mainsail's macro settings have a Management switch with
    # two positions, and the default -- "Simple" -- renders a flat list of toggles and ignores groups
    # entirely. The first version of this seeded six groups onto a fresh printer and the owner saw no
    # change at all, in either the settings or the dashboard, while the database held exactly what it
    # was supposed to. Fluidd showed the same data immediately, which is what made it look like a
    # Mainsail fault rather than a missing field.
    #
    # The default is the ABSENCE of the key, not the string "simple" -- so there is nothing to read and
    # compare, and writing it is the only way to be in the mode the groups need. Written only here,
    # inside the branch that has already established the owner has no groups of their own, so somebody
    # who chose Simple deliberately keeps it.
    old_ids = {g.get("name"): gid for gid, g in ms_groups.items() if isinstance(g, dict)}
    ms["mode"] = "expert"
    wrapped = wrapped_macros()
    ms["macrogroups"] = {}
    for name, members in placed:
        ms["macrogroups"][old_ids.get(name) or str(uuid.uuid4())] = {
            "name": name, "color": "primary", "colorCustom": "#fff",
            "showInStandby": True,
            "showInPause": any(FLAGS[c][1] for _, c in members),
            "showInPrinting": any(FLAGS[c][0] for _, c in members),
            "macros": [{"pos": i + 1, "name": m, "color": "group", "showInStandby": c != R,
                        "showInPrinting": FLAGS[c][0], "showInPause": FLAGS[c][1]}
                       for i, (m, c) in enumerate(
                           [mc for mc in members if mc[0].lower() not in wrapped])],
        }
    call("POST", "/server/database/item",
         {"namespace": "mainsail", "key": "macros", "value": ms})
    mark_done(os.path.expanduser(STANDBY_MARK))      # seeded print_only already: nothing for top-up to switch later

    # ── the dashboard, which is where the groups actually become visible ──────────────────────────
    # Seeding groups is only half of it. Every Mainsail group is a dashboard panel named
    # "macrogroup_<id>", and a panel that no layout mentions is not shown -- so a fresh printer had six
    # correct groups and a dashboard that looked exactly as before.
    #
    # The arrangement below is not invented here: it is the one worked out on the test printer and read
    # back out of its database, so it is a considered layout rather than a default nobody chose. Groups
    # are named rather than numbered, and resolved to THIS printer's ids at write time -- shipping the
    # test printer's uuids would produce a layout that references panels no other machine has.
    #
    # A group that does not exist here is dropped from the layout rather than left dangling: a group
    # with none of its macros on this printer is never created, and its panel would be a reference to
    # nothing.
    # A dashboard that cannot be read is left alone (2026-12-14): it may well be an arranged one.
    try:
        dash_empty = not (get("mainsail", "dashboard", {}) or {})
    except Unreadable as e:
        print("[macro-groups] the Mainsail dashboard could not be read (%s) - left as it is." % e)
        dash_empty = False
    if dash_empty:
        by_name = {g["name"]: gid for gid, g in ms["macrogroups"].items()}

        def panels(*names):
            out = []
            for n in names:
                vis = True
                if isinstance(n, tuple):
                    n, vis = n
                if n.startswith("@"):           # @Group name -> macrogroup_<id>, dropped if absent
                    gid = by_name.get(n[1:])
                    if not gid:
                        continue
                    n = "macrogroup_" + gid
                out.append({"name": n, "visible": vis})
            return out

        C1 = ("@Calibration", "@Maintenance", "@Kit & Updates")
        C2 = ("@Printing", "@Filament & AMS")
        call("POST", "/server/database/item", {"namespace": "mainsail", "key": "dashboard", "value": {
            "nonExpandPanels": {"widescreen": []},
            # Widescreen has three columns; desktop and tablet two, with the third column's panels
            # folded in: Miscellaneous (fans, light, switches) stands on the right under the console on each of them
            # (owner's wish, 2026-12-27), the webcam and the rest on the left.
            "widescreenLayout1": panels("toolhead-control", "extruder-control", *C1),
            "widescreenLayout2": panels("temperature", "machine-settings", *C2),
            "widescreenLayout3": panels("webcam", "miniconsole", "miscellaneous"),
            "desktopLayout1": panels("webcam", "toolhead-control", "extruder-control",
                                     "machine-settings", *C1),
            "desktopLayout2": panels("temperature", "miniconsole", "miscellaneous", *C2),
            "tabletLayout1": panels("webcam", "toolhead-control", "extruder-control",
                                    "machine-settings", *C1),
            "tabletLayout2": panels("temperature", "miniconsole", "miscellaneous", *C2),
            # Mobile is one column, so everything competes for the same scroll. The webcam and the mini
            # console are the two that cost the most room for the least use on a phone.
            "mobileLayout": panels(("webcam", False), "toolhead-control", "extruder-control",
                                   "machine-settings", "miscellaneous", "temperature",
                                   ("miniconsole", False),
                                   "@Printing", "@Filament & AMS", "@Calibration",
                                   "@Maintenance", "@Kit & Updates"),
        }})
        print("[macro-groups] dashboard arranged (4 layouts).")

    # Fluidd: one flat list plus separate categories, and only a single flag -- it knows
    # disabledWhilePrinting but has no separate notion of "allowed while paused". pause_only therefore
    # collapses into "not while printing", which is the safe direction.
    old_cats = {c.get("name"): c.get("id") for c in fl_cats if isinstance(c, dict)}
    cats, stored = [], []
    for name, members in placed:
        cid = old_cats.get(name) or str(uuid.uuid4())
        cats.append({"id": cid, "name": name})
        for m, c in members:
            stored.append({"alias": "", "visible": True, "disabledWhilePrinting": c not in (A, R),
                           "color": "", "categoryId": cid, "name": m})
    for m in hide:
        stored.append({"alias": "", "visible": False, "disabledWhilePrinting": True,
                       "color": "", "categoryId": None, "name": m})
    fl["categories"], fl["stored"] = cats, stored
    fl.setdefault("expanded", [0])
    call("POST", "/server/database/item", {"namespace": "fluidd", "key": "macros", "value": fl})

    n = {A: 0, P: 0, I: 0, R: 0}
    for _, members in placed:
        for _, c in members:
            n[c] += 1
    print("[macro-groups] %d group(s): %d always available, %d in a print only, %d only outside a print, "
          "%d idle only, %d hidden call targets."
          % (len(placed), n[A], n[R], n[P], n[I], len(hide)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
