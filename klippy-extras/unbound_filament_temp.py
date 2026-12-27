# unbound_filament_temp.py -- the load temperatures of the materials, set in a dialog of Mainsail and Fluidd.
#
# Copyright (C) 2026  Arco Unbound contributors
#
# This file may be distributed under the terms of the GNU AGPLv3 license (see LICENSE). It is a
# Klipper extra and therefore runs inside Klipper (GPL-3.0); GPL-3.0 section 13 expressly permits
# that combination. No Klipper code is copied here.
#
# Why this exists (2026-12-25): the temperatures of the display's three material buttons (load, unload) stand in
# arcoscreen_filament.cfg next to printer.cfg, and could only be changed by editing that file. The macro FILAMENT_TEMP
# (unbound_macro.cfg) opens a dialog instead. The file stays the only place they are kept: the display reads it every
# time it asks, and lines edited by hand count here too.
#
#   _UNBOUND_FILAMENT_TEMP                        the dialog
#   _UNBOUND_FILAMENT_TEMP BUTTON=<n> TEMP=<C>    set one material, then the dialog again
#   _UNBOUND_FILAMENT_TEMP RESET=1                the kit's three temperatures again, then the dialog
#
# The display never loads with less than 10 C above its own nozzle preset (its temperature page). The dialog reads those
# presets, shows the temperature the display really takes, and does not go below it.
#
# An AMS slot remembers the temperature it was loaded with ([save_variables] arco_ams_temp<n>). Slots with the old
# temperature of a changed material get the new one, so LOAD_FILAMENT, auto-refill and the nozzle clean go by it. Not
# when another material had the same temperature: then it is not known which of the two a slot holds.
#
# Config (unbound_macro.cfg): [unbound_filament_temp]

import json
import logging
import os
import re

COMMAND = '_UNBOUND_FILAMENT_TEMP'
FILE = 'arcoscreen_filament.cfg'
DEFAULTS = [(230, 'PLA · TPU'), (250, 'PETG'), (270, 'ABS · ASA · PA')]        # as arcoscreen/ownams.py has them
LOW, HIGH = 170, 300                       # what the display accepts
STEP = 5
PANEL = '~/.config/arcoscreen/ownpanel.json'      # the display's settings: presets_n = [PLA, PETG, ABS]
PRESETS = (220, 240, 260)                  # its presets until the owner changes them (arcoscreen/ownpages.py)
PRESET_RANGE = (150, 290)
ABOVE = 10
SLOTS = 16
RE_LINE = re.compile(r'^(\s*)(\d+(?:\.\d+)?)(\s*(?:°C)?\s*=\s*)(.*?)\s*$')
HEAD = """\
# Arco Unbound: temperatures for loading and unloading filament by hand.
# Three buttons, one line each:  <temperature in °C> = <materials>      (or in Mainsail / Fluidd: FILAMENT_TEMP)
# About 10 °C above the usual printing temperature. Changes count the next time the display asks; no restart.
[buttons]
"""


def read(text):
    """[(line number, temperature, materials)] of the first three usable lines under [buttons]"""
    out, inside = [], False
    for i, line in enumerate(text.splitlines()):
        if line.strip().startswith('['):
            inside = line.strip() == '[buttons]'
            continue
        m = RE_LINE.match(line) if inside else None
        if m and LOW <= int(float(m.group(2))) <= HIGH:
            out.append((i, int(float(m.group(2))), ' '.join(m.group(4).split())))
    return out[:3]


def changed(text, number, temp):
    """the file's text with another temperature in line `number`; everything else stays as the owner wrote it"""
    lines = text.splitlines()
    lines[number] = RE_LINE.sub(lambda m: '%s%d%s%s' % (m.group(1), temp, m.group(3), m.group(4)), lines[number])
    return '\n'.join(lines) + '\n'


def plain(text):
    """for a dialog line: the dialog's own separator and quotes would break it"""
    return re.sub(r'[|"\r\n]+', ' ', text).strip()


def floors(path):
    """the lowest load temperature the display takes for each of the three buttons; none without its settings file"""
    try:
        with open(path, encoding='utf-8') as f:
            got = json.load(f)
    except (OSError, ValueError):
        return []
    got = got.get('presets_n') if isinstance(got, dict) else None
    out = []
    for i, preset in enumerate(PRESETS):
        try:
            value = int(got[i])
        except (IndexError, KeyError, TypeError, ValueError):
            value = preset
        out.append((value if PRESET_RANGE[0] <= value <= PRESET_RANGE[1] else preset) + ABOVE)
    return out


class UnboundFilamentTemp:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        main = self.printer.get_start_args().get('config_file') or ''
        self.path = os.path.join(os.path.dirname(os.path.abspath(main)), FILE)
        self.panel = os.path.expanduser(PANEL)
        self.gcode.register_command(COMMAND, self.cmd, desc='internal - the load temperatures of the materials')

    def _text(self):
        """the file, or the defaults when it is missing or has no usable line"""
        try:
            with open(self.path, encoding='utf-8') as f:
                text = f.read()
            if read(text):
                return text
        except (OSError, UnicodeDecodeError) as e:
            logging.info('unbound_filament_temp: %s', e)
        return HEAD + ''.join('%d = %s\n' % entry for entry in DEFAULTS)

    def _entries(self, text):
        """[(line number, temperature, materials, lowest)], the temperature as the display takes it"""
        low = floors(self.panel) + [LOW] * 3
        return [(line, max(temp, low[i]), name, low[i]) for i, (line, temp, name) in enumerate(read(text))]

    def _write(self, text):
        new = self.path + '.new'
        with open(new, 'w', encoding='utf-8') as f:
            f.write(text)                      # no fsync: it could hold a running print's reactor
        os.replace(new, self.path)

    def _slots_follow(self, old, new):
        store = self.printer.lookup_object('save_variables', None)
        saved = dict(getattr(store, 'allVariables', {}))
        for name in ('arco_ams_temp%d' % n for n in range(1, SLOTS + 1)):
            try:
                same = round(float(saved.get(name) or 0)) == old
            except (TypeError, ValueError):
                continue
            if same:
                self.gcode.run_script_from_command('SAVE_VARIABLE VARIABLE=%s VALUE=%d' % (name, new))

    def cmd(self, gcmd):
        text = self._text()
        entries = self._entries(text)
        try:
            if gcmd.get_int('RESET', 0):
                self._write(HEAD + ''.join('%d = %s\n' % entry for entry in DEFAULTS))
            elif gcmd.get('BUTTON', None) is not None:
                number = gcmd.get_int('BUTTON', minval=1, maxval=len(entries))
                temp = gcmd.get_int('TEMP', minval=LOW, maxval=HIGH)
                line, old, name, low = entries[number - 1]
                name = name or 'Material %d' % number
                if temp < low:
                    gcmd.respond_info('%s: not below %d C, %d C above the preset of the display. Lower the preset on its '
                                      'temperature page first.' % (name, low, ABOVE))
                    temp = low
                if temp != old:
                    self._write(changed(text, line, temp))
                    if [e[1] for e in entries].count(old) == 1:
                        self._slots_follow(old, temp)
                    gcmd.respond_info('%s: loads at %d C now (was %d C)' % (name, temp, old))
        except OSError as e:
            raise gcmd.error('FILAMENT_TEMP: %s could not be written (%s)' % (FILE, e))
        self._dialog(self._entries(self._text()))

    def _dialog(self, entries):
        def say(what):
            self.gcode.respond_raw('// action:prompt_' + what)
        say('begin Filament temperatures')
        say('text For loading and unloading, with and without the AMS. The printer always loads and purges hotter than '
            'it prints: set about 10 °C more than you print this material with.')
        for i, (_, temp, name, low) in enumerate(entries, 1):
            say('text %s: %d °C%s' % (plain(name) or 'Material %d' % i, temp, ' (lowest)' if temp <= low else ''))
            say('button_group_start')
            for step in (-STEP, STEP):
                to = min(max(temp + step, low), HIGH)
                if to == temp:
                    continue                                   # at the end of the range: no button that does nothing
                say('button %+d °C|%s BUTTON=%d TEMP=%d|secondary' % (step, COMMAND, i, to))
            say('button_group_end')
        say('text The print itself runs at the temperature of your slicer. Lowest means 10 °C above the preset on the '
            'temperature page of the display: to go lower, change the preset there first.')
        say('footer_button Defaults|%s RESET=1|warning' % COMMAND)
        say('footer_button Done|RESPOND TYPE=command MSG=action:prompt_end|primary')
        say('show')


def load_config(config):
    return UnboundFilamentTemp(config)
