# unbound_filecheck.py -- looks at a print file before the print starts, and asks when it does not fit the printer.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here.
#
# Why this exists (2026-12-22). Nothing looked at a file before it was printed:
#   * Sliced with the slicer's own profile for this printer (easily picked after a slicer update), the file does
#     not call UNBOUND_PRINT_START: a single colour gets the multicolour work mode, a colour change purges a fixed
#     amount instead of the slicer's, and without an AMS the print pauses at the start.
#   * A command Klipper does not know is only written to the console, and the print goes on without it.
#   * A move outside the travel stops the print, but only when the print gets there.
#   * A file whose end is missing (an upload that broke off) counts as printed, and no end G-code switches the
#     heaters off.
#
# What it does: Mainsail, Fluidd, the display and "upload and print" of the slicer all start a file with
# SDCARD_PRINT_FILE. At klippy:connect that command is replaced by one that looks at the file first. Nothing heats
# or moves until it has.
#   * Nothing found: the print starts as before.
#   * Something found: a question (Mainsail and Fluidd: a dialog; the display: printer.unbound_filecheck), print
#     anyway or cancel. A file once answered with "print anyway" is not asked about again until Klipper restarts or
#     the file changes.
#   * The end is missing: refused, there is nothing to print anyway.
#   * The check itself fails, or the file cannot be read: the print starts as before. A check is no reason to stop one.
#
# It also counts the colours the file really uses (2026-12-25): printer.unbound_filecheck.colours, for the file being
# printed, 0 = not known. The slicer calls a file multicolour as soon as its project lists several filaments, used or
# not; UNBOUND_PRINT_START and UNBOUND_SPOOLCHANGE go by this number in a print without an AMS. Counted with the switch
# off as well, then while the print starts already.
#
# And it reads which filaments the slicer's project lists: printer.unbound_filecheck.filaments, [colour, material] in the
# order of the project, used or not. The auto-refill of arco_ams compares the slots by it (watch.listed_apart).
#
# And the temperature it prints its first layer at: printer.unbound_filecheck.nozzle, of the first filament it uses, 0 =
# not known (2026-12-27). The clean before the mesh heats to it when nothing else says what is in the nozzle.
#
# The file is read by a process of its own (this file run as a script), so Klipper's reactor is never held up. It
# stops after `scan_time` seconds: beginning and end are always read, of a very large file only a part in between.
#
# The switch in Mainsail and Fluidd: they draw an [output_pin] as a switch, like the chamber light. This module
# registers the pin chip `unbound_filecheck`, whose one pin `switch` does nothing electrical (the stand-in of
# arco_virtual_pins.py). Off = every print starts unchecked. The position is kept in [save_variables]
# (unbound_filecheck = 0 | 1) and the switch is put back to it after a restart; without a saved value it is on.
#
# Config (unbound_macro.cfg):
#   [unbound_filecheck]            # before the [output_pin] below
#   #scan_time: 6                  # s
#   [output_pin file_check]
#   pin: unbound_filecheck:switch
#   value: 1

import json
import logging
import os
import re
import subprocess
import sys
import time

CMD = 'SDCARD_PRINT_FILE'
INNER = '_UNBOUND_SDCARD_PRINT_FILE'          # Klipper's own command, or the macro that had wrapped it
ANSWER = '_UNBOUND_FILECHECK'
SAVED = 'unbound_filecheck'                   # the switch in [save_variables]
# The print start of the kit's slicer profiles, and its old name (files sliced before the rename)
START_MARKS = ('UNBOUND_PRINT_START', 'PHROZEN_AMS_START')
OWN_MODEL = 'phrozen arco'                    # printer_model of the slicer's own profile for this printer
# Commands without an effect on the part when Klipper does not know them: progress, limits the config sets, notes
# and bookkeeping (the spool macros of a printer without a spool manager). EXCLUDE_OBJECT*: see unknown().
HARMLESS = frozenset((
    'M73', 'M75', 'M76', 'M77', 'M78', 'M92', 'M105', 'M106', 'M107', 'M108', 'M110', 'M115', 'M117', 'M118', 'M155',
    'M201', 'M203', 'M205', 'M300', 'M413', 'M486', 'M900', 'G17', 'M21', 'SET_ACTIVE_SPOOL', 'CLEAR_ACTIVE_SPOOL',
    'TIMELAPSE_TAKE_FRAME', 'SET_PRINT_STATS_INFO'))
EDGE = 1024 * 1024                            # bytes read of the beginning and the end for the slicer's own notes
CHUNK = 256 * 1024
MAX_NAMES = 400
SHOWN = 4                                     # unknown commands named in the question


# ── the reading process ────────────────────────────────────────────────────────────────────────────────────────

# every line that is no plain move, and the moves with a negative coordinate or one of 300 and more
RE_LINE = re.compile(
    rb'^[ \t]*(?:(?!G[0-3][ \t])[A-Za-z_*][^\r\n]*'
    rb'|G[0-3][ \t][^;\r\n]*?[XYZ](?:-|[3-9]\d\d|\d{4})[^;\r\n]*)', re.M)
RE_CMD = re.compile(r'([A-Z_]+|\*)([^A-Z_*]*)')
RE_NUMBER = re.compile(r'N\d+\s*(?=[A-Z])')         # a line number, skipped by Klipper too
RE_AXIS = re.compile(r'([XYZ])(-?\d*\.?\d+)')
RE_TOOL = re.compile(r'T\d+')
RE_USED = re.compile(rb'^; filament used \[mm\] = ([^\r\n]*)', re.M)      # one length per listed filament
RE_LISTED = re.compile(rb'^; (filament_colour|filament_type) = ([^\r\n]*)', re.M)      # one entry per filament
RE_TEMP = re.compile(rb'^; nozzle_temperature_initial_layer = ([^\r\n]*)', re.M)       # C, one per listed filament
RE_NOTE = re.compile(rb'^; (printer_model|printer_settings_id|gcode_flavor) = ([^\r\n]*)', re.M)


def command(line):
    """the command of a line as Klipper's own parser names it: letters, then everything up to the next letter"""
    m = RE_CMD.match(line)
    return (m.group(1) + m.group(2)).strip() if m else ''


class Moves:
    """is a coordinate outside the travel? Only absolute moves in the printer's own coordinates count: after G91, a
    G92 on an axis or a restored state it is not known, and nothing is said"""
    def __init__(self, limits):
        self.limits = limits or {}
        self.known, self.absolute = True, True
        self.first = ''

    def see(self, cmd, line):
        if cmd == 'G90':
            self.absolute = True
        elif cmd in ('G91', 'RESTORE_GCODE_STATE'):
            self.absolute = False
        elif cmd == 'G92':
            if RE_AXIS.search(line[3:]) or not line[3:].strip():
                self.known = False
        elif cmd in ('G0', 'G1', 'G2', 'G3') and self.known and self.absolute and not self.first:
            for axis, value in RE_AXIS.findall(line[2:]):
                low, high = self.limits.get(axis, (None, None))
                if low is not None and not low <= float(value) <= high:
                    self.first = line[:60]
                    return


def colours(names, tail, all_seen):
    """how many filaments the file really uses, 0 = not known: its tool numbers, or the slicer's own lengths at the end
    when a part of the file was skipped"""
    if all_seen:
        return sum(1 for name in names if RE_TOOL.fullmatch(name))
    noted = RE_USED.search(tail)
    try:
        return sum(1 for part in noted.group(1).split(b',') if float(part) > 0) if noted else 0
    except ValueError:
        return 0


def filaments(text):
    """[[colour, material]] of the filaments the project lists, in its order; [] when the file does not say both"""
    listed = {}
    for key, value in RE_LISTED.findall(text):
        listed[key] = [v.strip(' "').upper() for v in value.decode('utf-8', 'replace').split(';')]
    tones, types = listed.get(b'filament_colour', []), listed.get(b'filament_type', [])
    if len(tones) != len(types):
        return []
    return [[tone[:7], kind] for tone, kind in zip(tones, types)]           # #RRGGBB, without the alpha some add


def nozzle(names, text):
    """the first layer's nozzle temperature (C) of the filament the file starts with, 0 = not known"""
    noted = RE_TEMP.search(text)
    if not noted:
        return 0
    first = next((int(name[1:]) for name in names if RE_TOOL.fullmatch(name)), 0)     # the names are in file order
    try:
        return int(float(noted.group(1).split(b',')[first]))
    except (ValueError, IndexError, OverflowError):
        return 0


def scan(path, budget=6., limits=None, clock=time.monotonic):
    """what the file says about itself and the commands it uses, as a dict for json"""
    end_at = clock() + budget
    size = os.path.getsize(path)
    names, moves = {}, Moves(limits)
    out = {'orca': False, 'cut': False, 'model': '', 'settings': '', 'flavor': '', 'whole': True}

    def look(data):
        for raw in RE_LINE.findall(data):
            line = raw.split(b';', 1)[0].decode('utf-8', 'replace').strip().upper()
            line = RE_NUMBER.sub('', line, count=1) if line[:1] == 'N' and line[1:2].isdigit() else line
            cmd = command(line)[:60]
            if not cmd:
                continue
            if cmd in names or len(names) < MAX_NAMES:
                names[cmd] = names.get(cmd, 0) + 1
            moves.see(cmd, line)

    with open(path, 'rb') as f:
        head = f.read(EDGE)
        f.seek(max(0, size - EDGE))
        tail = f.read(EDGE)
        out['orca'] = b'generated by OrcaSlicer' in head[:4096]
        # Orca frames the printed part: the end mark missing means the end of the G-code is missing
        out['cut'] = (out['orca'] and b'; EXECUTABLE_BLOCK_START' in head
                      and b'; EXECUTABLE_BLOCK_END' not in tail)
        for part in (head, tail):
            for key, value in RE_NOTE.findall(part):
                name = {b'printer_model': 'model', b'printer_settings_id': 'settings'}.get(key, 'flavor')
                out[name] = value.decode('utf-8', 'replace').strip()[:60]
        f.seek(0)
        rest = b''
        while True:
            data = f.read(CHUNK)
            if not data:
                look(rest)
                break
            data = rest + data
            cut = data.rfind(b'\n') + 1
            rest = data[cut:] if len(data) - cut < CHUNK else b''       # no line is that long: not kept
            look(data[:cut])
            if clock() > end_at:
                if f.tell() < size - EDGE:
                    out['whole'] = False
                    moves.known = False                 # the middle was skipped: absolute or not is not known
                    look(tail[tail.find(b'\n') + 1:])
                    break
    out['commands'] = names
    out['colours'] = colours(names, tail, out['whole'] and len(names) < MAX_NAMES)
    out['filaments'] = filaments(tail)
    out['nozzle'] = nozzle(names, tail)
    out['outside'] = moves.first
    return out


# ── what it means for this printer ─────────────────────────────────────────────────────────────────────────────

def unknown(commands, known):
    """the commands of the file this Klipper does not know and that matter, the most frequent first"""
    out = []
    for cmd, count in commands.items():
        word = cmd.split()[0]
        if cmd in known or word in known or word in HARMLESS or word.startswith(('EXCLUDE_OBJECT', 'M862')):
            continue
        out.append((-count, cmd))
    return [cmd for _, cmd in sorted(out)]


def judge(found, known):
    """[(reason, detail)]: standard / other (no kit print start), unknown, outside"""
    commands = found.get('commands') or {}
    reasons = []
    if not any(mark in commands for mark in START_MARKS):
        own = found.get('model', '').lower().startswith(OWN_MODEL)
        reasons.append(('standard' if own else 'other', found.get('settings') or found.get('model') or ''))
    names = unknown(commands, known)
    if names:
        more = len(names) - SHOWN
        reasons.append(('unknown', ', '.join(names[:SHOWN]) + (' (+%d)' % more if more > 0 else '')))
    if found.get('outside'):
        reasons.append(('outside', found['outside']))
    return reasons


def plain(text):
    """for a dialog line: the dialog's own separator and quotes would break it"""
    return re.sub(r'[|"\r\n]+', ' ', str(text)).strip()


def sentence(reason, detail):
    name = ' (%s)' % plain(detail) if detail else ''
    return {
        'standard': "It was sliced with the slicer's own profile%s, not with an UNBOUND profile: the AMS mode and "
                    "the purge amount of a colour change are then wrong." % name,
        'other': "It was not sliced with an UNBOUND profile%s. Is it a file for this printer?" % name,
        'unknown': 'It uses commands this printer does not know and skips: %s.' % plain(detail),
        'outside': 'It moves outside the travel of this printer, the print would stop there: %s' % plain(detail),
    }[reason]


CUT_TEXT = ('File check: the end of this file is missing (the upload or the export broke off). Not started - slice '
            'or upload it again.')


class UnboundFileCheck:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.scan_time = config.getfloat('scan_time', 6., above=0., maxval=60.)
        self.active = self.checking = False
        self.question = None               # {'id', 'file', 'params', 'key', 'reasons', 'at'}
        self.last_id = 0
        self.agreed = set()                # files answered with "print anyway": (path, size, time)
        self.current = None                # the file started last, as in `agreed`
        self.counted = {}                  # the colours used, of the files looked at since the start
        self.listed = {}                   # the filaments their projects list
        self.heat = {}                     # the nozzle temperature of their first layer
        self.gcode.register_command(ANSWER, self.cmd_ANSWER,
                                    desc='internal - the answer to the file check: ANSWER=GO or CANCEL, ID=<n>')
        # imported here: the reading process runs this file as a script, outside Klipper's package
        from . import arco_virtual_pins
        self.enabled = True
        self.mcu = arco_virtual_pins.VirtualMcu(self.printer)
        self.pin = arco_virtual_pins.VirtualPin(self, 'switch')
        self.printer.lookup_object('pins').register_chip('unbound_filecheck', self)
        self.printer.register_event_handler('klippy:connect', self._connect)
        self.printer.register_event_handler('klippy:ready', self._ready)

    # ------------------------------------------------------------------ the switch
    def setup_pin(self, pin_type, pin_params):
        if pin_type not in ('digital_out', 'pwm') or pin_params.get('pin') != 'switch':
            raise self.printer.config_error("unbound_filecheck has one pin, 'switch', as an output_pin")
        return self.pin

    def _ready(self):
        """the saved position counts at once; the switch itself is moved a moment later, as SET_PIN needs Klipper up"""
        store = self.printer.lookup_object('save_variables', None)
        saved = getattr(store, 'allVariables', {}).get(SAVED, 1)
        self.enabled = str(saved).strip() not in ('0', '0.0', 'False')
        if self.enabled != bool(self.pin.value):
            self.reactor.register_callback(lambda et: self._run('SET_PIN PIN=file_check VALUE=%d' % self.enabled),
                                           self.reactor.monotonic() + 2.)

    def notify(self, name, value):
        """the switch moved (VirtualPin). Called from the motion queue: the G-code runs in a callback of its own"""
        self.reactor.register_callback(lambda et, on=bool(value): self._switched(on))

    def _switched(self, on):
        if on == self.enabled:
            return                         # it only followed the saved position
        self.enabled = on
        kept = self.printer.lookup_object('save_variables', None) is not None
        if kept:
            self._run('SAVE_VARIABLE VARIABLE=%s VALUE=%d' % (SAVED, on))
        self.gcode.respond_info('File check before a print: %s%s' % (
            'on' if on else 'off - every file starts unchecked',
            '' if kept else ' (until the next restart: [save_variables] is missing)'))

    def _run(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:                  # noqa: BLE001 -- a refused switch is no reason to stop Klipper
            logging.exception('unbound_filecheck: %s failed', script)

    def _connect(self):
        self.mcu.connect()
        if self.printer.lookup_object('virtual_sdcard', None) is None:
            return
        # the way gcode_macro's rename_existing does it. A macro of the owner around SDCARD_PRINT_FILE keeps working
        try:
            inner = self.gcode.register_command(CMD, None)
            if inner is None:
                return
            self.gcode.register_command(INNER, inner, desc="Klipper's own SDCARD_PRINT_FILE")
            self.gcode.register_command(CMD, self.cmd_PRINT_FILE,
                                        desc='Check a file, then print it (asks when it does not fit the printer)')
            self.active = True
        except Exception:                  # noqa: BLE001 -- another Klipper: prints start unchecked
            logging.exception('unbound_filecheck: could not take over %s - files are not checked', CMD)

    # ------------------------------------------------------------------ the check
    def _path(self, name):
        """the file as Klipper finds it below the G-code folder, None when it is not there"""
        root = getattr(self.printer.lookup_object('virtual_sdcard'), 'sdcard_dirname', None)
        if not root or not name:
            return None
        path = os.path.normpath(os.path.join(root, name.lstrip('/')))
        return path if os.path.isfile(path) else None

    def _busy(self):
        """a print runs or is paused: Klipper's own answer to a second start stays as it is"""
        now = self.reactor.monotonic()
        stats = self.printer.lookup_object('print_stats', None)
        state = stats.get_status(now).get('state') if stats is not None else ''
        sd = self.printer.lookup_object('virtual_sdcard')
        return state in ('printing', 'paused') or bool(sd.get_status(now).get('is_active'))

    def _limits(self):
        st = self.printer.lookup_object('toolhead').get_status(self.reactor.monotonic())
        low, high = st['axis_minimum'], st['axis_maximum']
        return dict((axis, (float(low[i]), float(high[i]))) for i, axis in enumerate('XYZ'))

    def _scan(self, path):
        """scan() in a process of its own; the reactor goes on meanwhile. None when it did not work out"""
        proc = subprocess.Popen(
            [sys.executable, '-I', os.path.abspath(__file__), path, str(self.scan_time),
             json.dumps(self._limits())],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            end = self.reactor.monotonic() + self.scan_time + 5.
            while proc.poll() is None:
                now = self.reactor.monotonic()
                if now > end:
                    logging.warning('unbound_filecheck: reading %s took too long', path)
                    return None
                self.reactor.pause(now + .05)
            if proc.returncode:
                logging.warning('unbound_filecheck: reading %s failed (%s)', path, proc.returncode)
                return None
            return json.loads(proc.stdout.read().decode())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def _known(self):
        return self.gcode.get_status(self.reactor.monotonic())['commands']

    def _running(self, kept, unknown):
        """what `kept` has about the running print, `unknown` when it is not known (not started here, not read yet)"""
        sd = self.printer.lookup_object('virtual_sdcard', None)
        running = sd.file_path() if hasattr(sd, 'file_path') else None
        if not running or self.current is None or os.path.normpath(running) != self.current[0]:
            return unknown
        return kept.get(self.current, unknown)

    def _note(self, key, found):
        self.counted[key] = int(found.get('colours', 0))
        self.listed[key] = found.get('filaments') or []
        self.heat[key] = int(found.get('nozzle') or 0)

    def _count(self, key):
        """the switch is off: only the colours, while the print starts already"""
        try:
            self._note(key, self._scan(key[0]) or {})
        except Exception:                  # noqa: BLE001 -- not known then, the start macro asks as before
            logging.exception('unbound_filecheck: the colours of %s could not be counted', key[0])

    def _look(self, path, key):
        """(the file's end is missing, reasons); (False, []) when the check did not work out"""
        self.checking = True
        try:
            found = self._scan(path)
            if found is None:
                return False, []
            self._note(key, found)
            if not found.get('whole'):
                logging.info('unbound_filecheck: %s is large, only a part of it was read', path)
            return bool(found.get('cut')), judge(found, self._known())
        except Exception:                  # noqa: BLE001 -- the check failed, not the file
            logging.exception('unbound_filecheck: the check of %s failed - it starts unchecked', path)
            return False, []
        finally:
            self.checking = False

    def cmd_PRINT_FILE(self, gcmd):
        params = gcmd.get_raw_command_parameters().strip()
        self._forget_question()
        path = None if self._busy() else self._path(gcmd.get('FILENAME', ''))
        if path is None:                   # Klipper says itself what is wrong ("SD busy", "Unable to open file")
            self._start(params)
            return
        st = os.stat(path)
        self.current = key = (path, st.st_size, st.st_mtime)
        if not self.enabled:
            self._start(params)
            if key not in self.counted:
                self.reactor.register_callback(lambda et: self._count(key))
            return
        if key in self.agreed:
            self._start(params)
            return
        cut, reasons = self._look(path, key)
        if cut:
            self._drop_map(self.reactor.monotonic())
            raise gcmd.error(CUT_TEXT)
        if not reasons:
            self._start(params)
            return
        name = os.path.basename(path)
        logging.info('unbound_filecheck: %s: %s', name, reasons)
        self._ask(name, params, key, reasons)

    def _start(self, params):
        self.gcode.run_script_from_command('%s %s' % (INNER, params))

    # ------------------------------------------------------------------ the question
    def _ask(self, name, params, key, reasons):
        # an id no earlier question had, not before a Klipper restart either: Mainsail shows an old dialog again
        self.last_id = max(self.last_id + 1, int(time.time()))
        self.question = {'id': self.last_id, 'file': name, 'params': params, 'key': key, 'reasons': reasons,
                         'at': self.reactor.monotonic()}
        say = self.gcode.respond_raw
        say('// action:prompt_begin Check this file first')
        say('// action:prompt_text %s' % plain(name))
        for reason, detail in reasons:
            say('// action:prompt_text %s' % sentence(reason, detail))
        say('// action:prompt_text Nothing has been heated or moved yet.')
        say('// action:prompt_button Cancel|%s ANSWER=CANCEL ID=%d|primary' % (ANSWER, self.last_id))
        say('// action:prompt_button Print anyway|%s ANSWER=GO ID=%d|warning' % (ANSWER, self.last_id))
        say('// action:prompt_show')

    def _close(self):
        """the question is over, however it ended; returns it"""
        q, self.question = self.question, None
        self.gcode.respond_raw('// action:prompt_end')
        return q

    def _drop_map(self, before):
        """the slots the display chose for a start that does not happen must not reach the next print"""
        ams = self.printer.lookup_object('arco_ams', None)
        if hasattr(ams, 'drop_map'):
            ams.drop_map(before)

    def _forget_question(self):
        """another start came while a question was open: that start is not going to happen"""
        if self.question is not None:
            self._drop_map(self._close()['at'])

    def cmd_ANSWER(self, gcmd):
        q = self.question
        if q is None or gcmd.get_int('ID', 0) != q['id']:
            if q is None:                  # an old dialog, still open in a browser
                self.gcode.respond_raw('// action:prompt_end')
            gcmd.respond_info('File check: no print is waiting for this answer.')
            return
        self._close()
        if gcmd.get('ANSWER', '').upper() != 'GO':
            self._drop_map(q['at'])
            gcmd.respond_info('File check: %s was not started.' % q['file'])
            return
        if self._busy():
            gcmd.respond_info('File check: another print is running - %s was not started.' % q['file'])
            return
        self.agreed.add(q['key'])
        self.current = q['key']
        ams = self.printer.lookup_object('arco_ams', None)
        if hasattr(ams, 'keep_map'):
            ams.keep_map()                 # the question may have stood longer than a map waits for its print
        self._start(q['params'])

    def get_status(self, eventtime=None):
        q = self.question
        return {'active': self.active, 'enabled': self.enabled, 'checking': self.checking, 'pending': q['id'] if q else 0,
                'file': q['file'] if q else '', 'colours': self._running(self.counted, 0),
                'filaments': self._running(self.listed, []), 'nozzle': self._running(self.heat, 0),
                'reasons': [list(r) for r in q['reasons']] if q else []}


def load_config(config):
    return UnboundFileCheck(config)


if __name__ == '__main__':
    if hasattr(os, 'nice'):
        os.nice(5)
    sys.stdout.write(json.dumps(scan(sys.argv[1], float(sys.argv[2]), json.loads(sys.argv[3]))))
