# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The colour files of the display's designs, one each in ~/printer_data/config (editable in Mainsail / Fluidd under
Machine): arcoscreen_unbound.cfg, arcoscreen_graphite.cfg, arcoscreen_flexit.cfg. Colours and the colours of single keys;
for Flexit also the temperature bars and the size of the key labels. The Theme Painter (web/theme-painter) writes them.

    [look]
    button_text = normal                 ; small, normal or large
    [areas]
    left = #1a222d
    [tiles]
    move = #1f3f47, #22d3ee              ; ground, text and symbol
    fans = #1f3f47                       ; ground only: the text keeps the colour of [text] tile

Unbound and Graphite take a third colour for the symbol of a key. DESIGNS holds what is special about each design; the names
without a design in this module (KEYS, STANDARD, SETS, ...) are Flexit's.

A line left out keeps the built-in value. A file with a mistake (unknown entry, bad colour, a text that cannot be read
on its ground) is not used at all: the built-in colours are shown and `problems` says why. The emergency stop and Stop
print are red in every file on purpose and have no entry.

The panel holds every colour in a global variable of its program (`n_...` Unbound, `g_...` Graphite, `c_...` Flexit);
commands() gives the assignments. New colours therefore need no new display firmware. The display project's page generator imports this module too, so the
names below are the interface between both.
"""
import configparser
import logging
import os
import re

log = logging.getLogger('arcoscreen.look')

#        file entry             panel variable
KEYS = {
    'areas': {'left': 'c_zl', 'right': 'c_zr', 'card': 'c_fe', 'tile': 'c_ka', 'main_action': 'c_ha',
              'pressed': 'c_ge'},
    'text': {'left': 'c_sl', 'left_muted': 'c_sm', 'right': 'c_sr', 'tile': 'c_sk', 'main_action': 'c_sh',
             'pressed': 'c_sg'},
    'bars': {'nozzle': 'c_b1', 'bed': 'c_b2', 'chamber': 'c_b3', 'target_mark': 'c_zs'},
    'print_page': {'button': 'c_pb', 'button_text': 'c_pt'},
}
# the menu keys that can have colours of their own, in the order of the panel's variables (c_gNN ground, c_sNN text):
# add new ones at the end only
TILES = ('move', 'fans', 'filament', 'calibrate', 'more', 'print',
         'console', 'maintenance', 'files', 'settings', 'system', 'history', 'macros', 'power',
         'language', 'wifi', 'theme', 'setup',
         'usb_update', 'updates', 'privacy', 'reset',
         'bed_mesh', 'input_shaper', 'bed_screws', 'z_tilt', 'pid')
TILE_GROUPS = (('home page', TILES[0:6]), ('More', TILES[6:14]),
               ('settings page (system: see More)', TILES[14:18]),
               ('system page (console, maintenance: see More)', TILES[18:22]), ('calibrate page', TILES[22:27]))
SIZES = ('small', 'normal', 'large')
STANDARD = {
    'c_zl': '#0c0e0d', 'c_zr': '#121512', 'c_fe': '#1b1f1d', 'c_ka': '#29302c', 'c_ha': '#b8f04a', 'c_ge': '#dcf7a8',
    'c_sl': '#ffffff', 'c_sm': '#9aa69f', 'c_sr': '#ffffff', 'c_sk': '#ffffff', 'c_sh': '#101312', 'c_sg': '#101312',
    'c_b1': '#c2410c', 'c_b2': '#8a6400', 'c_b3': '#0f766e', 'c_zs': '#ffffff', 'c_pb': '#29302c', 'c_pt': '#ffffff'}
LEAST = 4.5                              # contrast between a text and its ground (WCAG AA)
FIGURES = 4.0                            # the same for figures as large as the percentage
# text, ground
PAIRS = (('c_sl', 'c_zl'), ('c_sm', 'c_zl'), ('c_sl', 'c_fe'), ('c_sm', 'c_fe'), ('c_sr', 'c_zr'), ('c_sk', 'c_ka'),
         ('c_sh', 'c_ha'), ('c_sg', 'c_ge'), ('c_pt', 'c_pb'))
BAR_PAIRS = (('c_sl', 'c_b1'), ('c_sl', 'c_b2'), ('c_sl', 'c_b3'))
RE_COLOUR = re.compile(r'#[0-9a-fA-F]{6}$')


def rgb565(colour):
    r, g, b = (int(colour[k:k + 2], 16) for k in (1, 3, 5))
    return r >> 3 << 11 | g >> 2 << 5 | b >> 3


def luminance(colour):
    parts = [int(colour[k:k + 2], 16) / 255 for k in (1, 3, 5)]
    r, g, b = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in parts]
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def mix(a, b, share):
    """share of a, the rest b"""
    ca, cb = ([int(c[k:k + 2], 16) for k in (1, 3, 5)] for c in (a, b))
    return '#%02x%02x%02x' % tuple(int(round(x * share + y * (1 - share))) for x, y in zip(ca, cb))


class Look(object):
    """colours {panel variable: '#rrggbb'}, tiles {key name: (ground, text)}, bars on?, size of the key labels"""

    def __init__(self, colours=None, tiles=None, bars=True, size='normal'):
        self.colours = dict(STANDARD, **(colours or {}))
        self.tiles = dict(tiles or {})
        self.bars = bars
        self.size = size

    design = 'flexit'

    def __eq__(self, other):
        return isinstance(other, Look) and self.commands() == other.commands()

    __hash__ = None

    def tile(self, name):
        """(ground, text) of a menu key; without an entry the colours of [areas] / [text]"""
        c = self.colours
        return self.tiles.get(name) or ((c['c_ha'], c['c_sh']) if name == 'print' else (c['c_ka'], c['c_sk']))

    def values(self):
        """{panel variable: number}"""
        c = dict(self.colours)
        # the empty part of a progress bar on a dark page: it stays when the temperature bars are off
        c['c_pr'] = c['c_zl' if self.bars else 'c_fe']
        if not self.bars:
            c.update({k: c['c_zl'] for k in ('c_fe', 'c_b1', 'c_b2', 'c_b3', 'c_zs')})
        # the wall on the print page: the main colour, as strong as the large white figures in front of it allow
        c['c_wb'] = next((m for m in (mix(c['c_ha'], c['c_fe'], n / 20.0) for n in range(11, 1, -1))
                          if contrast(c['c_sl'], m) >= FIGURES), c['c_fe'])
        out = {k: rgb565(v) for k, v in c.items()}
        for i, name in enumerate(TILES):
            ground, text = self.tile(name)
            out['c_g%02d' % i], out['c_s%02d' % i] = rgb565(ground), rgb565(text)
        out['c_fs'] = SIZES.index(self.size)
        return out

    def commands(self):
        """the assignments that bring this look to the panel"""
        return ['%s=%d' % kv for kv in self.values().items()]


def parse(content, design='flexit'):
    """-> (Look, [problems]); with a problem the built-in look"""
    d = DESIGNS[design]
    keys, new, most = d['keys'], d['look'], d['tile_colours']
    cp = configparser.ConfigParser(inline_comment_prefixes=(';',), interpolation=None)
    try:
        cp.read_string(content)
    except configparser.Error as e:
        return new(), ['the file cannot be read: %s' % ' '.join(str(e).split())]
    bad, colours, tiles, bars, size = [], {}, {}, True, 'normal'

    def colour(where, value):
        if RE_COLOUR.match(value):
            return value.lower()
        bad.append('%s: a colour like #2450d6 is needed, not "%s"' % (where, value))
        return None

    for section in cp.sections():
        if section not in keys and section not in ('look', 'tiles'):
            bad.append('unknown section [%s]' % section)
            continue
        for key, value in cp.items(section):
            value, where = value.strip(), '[%s] %s' % (section, key)
            if (section, key) == ('look', 'button_text') and d['sizes']:
                if value.lower() in SIZES:
                    size = value.lower()
                else:
                    bad.append('%s: small, normal or large, not "%s"' % (where, value))
            elif (section, key) == ('bars', 'show'):
                if value.lower() in ('yes', 'no'):
                    bars = value.lower() == 'yes'
                else:
                    bad.append('%s: yes or no, not "%s"' % (where, value))
            elif section == 'tiles' and key in TILES:
                parts = [p.strip() for p in value.split(',')]
                if len(parts) > most:
                    bad.append('%s: %s colours, "%s" has more' % (where, 'one or two' if most == 2 else 'one to three', value))
                    continue
                parts = [colour(where, p) for p in parts]
                if None not in parts:
                    tiles[key] = parts
            elif section in keys and key in keys[section]:
                colours[keys[section][key]] = colour(where, value)
            else:
                bad.append('unknown entry %s' % where)
    if bad:
        return new(), bad
    look = new(colours, None, bars, size)
    for name, parts in tiles.items():
        look.tiles[name] = tuple(parts) + tuple(look.tile(name))[len(parts):]
    names = {var: '[%s] %s' % (s, k) for s, m in keys.items() for k, var in m.items()}
    for text, ground, least in d['pairs'] + (tuple(p + (LEAST,) for p in BAR_PAIRS) if d['bars'] and bars else ()):
        q = contrast(look.colours[text], look.colours[ground])
        if q < least:
            bad.append('%s is hard to read on %s (contrast %.1f, at least %.1f)' % (names[text], names[ground], q, least))
    for name, (ground, text) in ((n, t[:2]) for n, t in look.tiles.items()):
        if name == 'print' and design != 'flexit':       # white on the main colour, large: as delivered
            continue
        q = contrast(text, ground)
        if q < LEAST:
            bad.append('[tiles] %s: its text is hard to read on its ground (contrast %.1f, at least %.1f)'
                       % (name, q, LEAST))
    return (new(), bad) if bad else (look, [])


# ------------------------------------------------------------------ Unbound and Graphite
class Painted(Look):
    """the look of a design whose keys and cards have round corners; a menu key has a ground, a text and a symbol"""

    def __init__(self, colours=None, tiles=None, bars=True, size='normal'):
        self.colours = dict(DESIGNS[self.design]['standard'], **(colours or {}))
        self.tiles = dict(tiles or {})
        self.bars, self.size = True, 'normal'

    def tile(self, name):
        c = self.colours
        if name in self.tiles:
            return self.tiles[name]
        if name == 'print':
            return c['aa'], c['on'], c['on']
        tone = DESIGNS[self.design]['tones'].get(name)
        if tone:
            return mix(tone, c['cc'], .14), c['tx'], tone
        # Unbound: the menu keys lie on one plate in the colour of a card; only a key with a ground of its own stands out
        return c['cc' if self.design == 'unbound' else 'dd'], c['tx'], c['ic']

    def values(self):
        c, p = self.colours, DESIGNS[self.design]['prefix']
        out = dict(c)
        for i, name in enumerate(TILES):
            ground, text, symbol = self.tile(name)
            out.update({'g%02d' % i: ground, 's%02d' % i: text, 'i%02d' % i: symbol, 'l%02d' % i: mix(symbol, c['cc'], .45)})
        for tone in ('b1', 'b2', 'b3', 'aa'):            # keys in the colour of a temperature or of the main action
            out['g' + tone], out['l' + tone] = mix(c.get(tone, c['aa']), c['cc'], .14), mix(c.get(tone, c['aa']), c['cc'], .45)
        if 'be' in c:                                    # soft edges of the bed on the print page
            for k, (a, b) in enumerate((('be', 'cc'), ('gr', 'be'), ('ed', 'cc'), ('ed', 'be'), ('ho', 'cc'), ('ho', 'be'))):
                out['m%d' % k], out['m%d' % (k + 6)] = mix(c[a], c[b], .375), mix(c[a], c[b], .625)
        return {p + k: rgb565(v) for k, v in out.items()}


class Unbound(Painted):
    design = 'unbound'


class Graphite(Painted):
    design = 'graphite'


_AREAS = {'background': 'bg', 'bar': 'bb', 'card': 'cc', 'line': 'cl', 'key': 'dd', 'main_action': 'aa', 'pressed': 'ah',
          'inactive': 'di'}
_TEXT = {'normal': 'tx', 'muted': 'mu', 'symbol': 'ic', 'on_main_action': 'on'}
_PAIRS = (('tx', 'bg', LEAST), ('tx', 'bb', LEAST), ('tx', 'cc', LEAST), ('tx', 'dd', LEAST), ('mu', 'bg', 3), ('mu', 'cc', 3),
          ('on', 'aa', 2), ('on', 'ah', 2))
DESIGNS = {
    'unbound': dict(
        title='Unbound', prefix='n_', file='arcoscreen_unbound.cfg', look=Unbound, tile_colours=3, sizes=False, bars=False,
        pairs=_PAIRS, tones={},
        keys={'areas': _AREAS, 'text': _TEXT,
              'printer': {'spool': 're', 'spool_in_use': 'ic2', 'tube': 'dm', 'tube_in_use': 'tu', 'head': 'hb', 'head_idle': 'pa',
                          'fan': 'hd', 'nozzle': 'so', 'hot': 'ho', 'bed': 'be', 'bed_grid': 'gr', 'bed_edge': 'ed', 'frame': 'ln'}},
        standard={'bg': '#0b1638', 'bb': '#0b1638', 'cc': '#111f50', 'cl': '#2b3f86', 'dd': '#1b2d6c', 'aa': '#3a5fe6',
                  'ah': '#5d7ff2', 'di': '#3a4e92', 'tx': '#ffffff', 'mu': '#9db0e0', 'ic': '#c6d4ff', 'on': '#ffffff',
                  're': '#3a54ab', 'ic2': '#c6d4ff', 'dm': '#2b3f86', 'tu': '#c6d4ff', 'hb': '#c6d4ff', 'pa': '#7f97dc',
                  'hd': '#1d2f6e', 'so': '#8fa9ee', 'ho': '#ffb05c', 'be': '#4a67c6', 'gr': '#6f8ce0', 'ed': '#2f4797',
                  'ln': '#5b78cf'}),
    'graphite': dict(
        title='Graphite', prefix='g_', file='arcoscreen_graphite.cfg', look=Graphite, tile_colours=3, sizes=False, bars=False,
        pairs=_PAIRS,
        keys={'areas': _AREAS, 'text': _TEXT, 'temperatures': {'nozzle': 'b1', 'bed': 'b2', 'chamber': 'b3'}},
        tones={'move': '#22c3e6', 'fans': '#22c3e6', 'filament': '#a46cff', 'calibrate': '#3ddc84', 'more': '#7c8cff',
               'console': '#3ddc84', 'maintenance': '#ffc23d', 'files': '#22c3e6', 'settings': '#ffc23d', 'system': '#7c8cff',
               'history': '#ff7a1a', 'macros': '#a46cff', 'power': '#ff5a5f', 'language': '#22c3e6', 'wifi': '#3ddc84',
               'theme': '#ff5fa2', 'setup': '#ffc23d', 'usb_update': '#22c3e6', 'updates': '#a46cff', 'privacy': '#3ddc84',
               'reset': '#ff5a5f', 'bed_mesh': '#3ddc84', 'input_shaper': '#3ddc84', 'bed_screws': '#3ddc84',
               'z_tilt': '#3ddc84', 'pid': '#3ddc84'},
        standard={'bg': '#17191d', 'bb': '#0e0f12', 'cc': '#23262c', 'cl': '#3a3e47', 'dd': '#2c3038', 'aa': '#ff6a13',
                  'ah': '#ff9248', 'di': '#4a4f59', 'tx': '#ffffff', 'mu': '#b4b9c3', 'ic': '#d0d4dc', 'on': '#ffffff',
                  'b1': '#ff6a3d', 'b2': '#ffc23d', 'b3': '#22c3e6'}),
    'flexit': dict(
        title='Flexit', prefix='', file='arcoscreen_flexit.cfg', look=Look, tile_colours=2, sizes=True, bars=True,
        pairs=tuple(p + (LEAST,) for p in PAIRS), keys=KEYS, standard=STANDARD, tones={})}

# ------------------------------------------------------------------ the ready colour sets
_STEEL = {'c_zl': '#1a222d', 'c_zr': '#d7dce2', 'c_fe': '#2a3543', 'c_ka': '#f7f8fa', 'c_ha': '#2450d6', 'c_ge': '#7ea2ff',
          'c_sl': '#ffffff', 'c_sm': '#a9b6c6', 'c_sr': '#1a222d', 'c_sk': '#1a222d', 'c_sh': '#ffffff', 'c_sg': '#101820',
          'c_b1': '#b8560f', 'c_b2': '#85690f', 'c_b3': '#2c6f6b', 'c_zs': '#ffffff', 'c_pb': '#2a3543', 'c_pt': '#ffffff'}
SETS = {
    'lime': Look(),
    'bright': Look({'c_zl': '#101312', 'c_zr': '#e9ede6', 'c_fe': '#232927', 'c_ka': '#ffffff', 'c_ha': '#b8f04a', 'c_ge': '#dcf7a8',
                    'c_sl': '#ffffff', 'c_sm': '#a3b0a8', 'c_sr': '#101312', 'c_sk': '#101312', 'c_sh': '#101312', 'c_sg': '#101312',
                    'c_b1': '#c2410c', 'c_b2': '#8a6400', 'c_b3': '#0f766e', 'c_zs': '#ffffff', 'c_pb': '#232927', 'c_pt': '#ffffff'}),
    'steel': Look(_STEEL),
    'plain': Look(_STEEL, bars=False),
    'blue': Look({'c_zl': '#0a1330', 'c_zr': '#0a1330', 'c_fe': '#1f3170', 'c_ka': '#152250', 'c_ha': '#2f52d6',
                  'c_ge': '#a9c0ff', 'c_sl': '#ffffff', 'c_sm': '#93a5d2', 'c_sr': '#ffffff', 'c_sk': '#ffffff',
                  'c_sh': '#ffffff', 'c_sg': '#0a1330', 'c_pb': '#152250', 'c_pt': '#ffffff'}, bars=False),
    'graphite': Look(
        {'c_zl': '#0e0f12', 'c_zr': '#17191d', 'c_fe': '#23262c', 'c_ka': '#2c3038', 'c_ha': '#ff7a1a',
         'c_ge': '#d0d4dc', 'c_sl': '#ffffff', 'c_sm': '#b4b9c3', 'c_sr': '#ffffff', 'c_sk': '#ffffff',
         'c_sh': '#17191d', 'c_sg': '#0e0f12', 'c_b1': '#b8450f', 'c_b2': '#85690f', 'c_b3': '#1d6f80',
         'c_zs': '#ffffff', 'c_pb': '#2c3038', 'c_pt': '#ffffff'},
        {'move': ('#1f3f47', '#22d3ee'), 'fans': ('#1f3f47', '#22d3ee'), 'filament': ('#372c49', '#c9a6ff'),
         'calibrate': ('#24432f', '#3ddc84'), 'more': ('#2e3149', '#a3adff'),
         'console': ('#24432f', '#3ddc84'), 'maintenance': ('#463a1e', '#ffc23d'), 'files': ('#4a2f1c', '#ff9a52'),
         'settings': ('#4a2a3c', '#ff8fc0'), 'system': ('#2e3149', '#a3adff'), 'history': ('#1f3f47', '#22d3ee'),
         'macros': ('#372c49', '#c9a6ff'), 'power': ('#4a2528', '#ff9a9d'),
         'language': ('#1f3f47', '#22d3ee'), 'wifi': ('#24432f', '#3ddc84'), 'theme': ('#4a2a3c', '#ff8fc0'),
         'setup': ('#463a1e', '#ffc23d'),
         'usb_update': ('#1f3f47', '#22d3ee'), 'updates': ('#372c49', '#c9a6ff'), 'privacy': ('#24432f', '#3ddc84'),
         'reset': ('#4a2528', '#ff9a9d'),
         'bed_mesh': ('#1f3f47', '#22d3ee'), 'input_shaper': ('#372c49', '#c9a6ff'),
         'bed_screws': ('#463a1e', '#ffc23d'), 'z_tilt': ('#24432f', '#3ddc84'), 'pid': ('#4a2f1c', '#ff9a52')}),
}
READY = {'flexit': SETS, 'unbound': {
    'blue': Unbound(),
    'petrol': Unbound({'bg': '#08262b', 'bb': '#08262b', 'cc': '#0e363d', 'cl': '#1f5a64', 'dd': '#17505a', 'aa': '#0f8f8c',
                       'ah': '#2bb3ad', 'di': '#3d6b73', 'mu': '#9cc6c9', 'ic': '#bfeceb', 're': '#2f7681', 'ic2': '#bfeceb',
                       'dm': '#1f5a64', 'tu': '#bfeceb', 'hb': '#bfeceb', 'pa': '#77a9ae', 'hd': '#0e3f47', 'so': '#84c1c4',
                       'be': '#357f8a', 'gr': '#5fa8b0', 'ed': '#1f5a64', 'ln': '#4d939b'}),
    'grey': Unbound({'bg': '#16181c', 'bb': '#16181c', 'cc': '#22252b', 'cl': '#3b404a', 'dd': '#343943', 'aa': '#3a5fe6',
                     'ah': '#5d7ff2', 'di': '#565c68', 'mu': '#a9afbb', 'ic': '#dfe3ea', 're': '#5a616e', 'ic2': '#dfe3ea',
                     'dm': '#3b404a', 'tu': '#dfe3ea', 'hb': '#dfe3ea', 'pa': '#99a0ad', 'hd': '#2a2e36', 'so': '#aab1bd',
                     'be': '#5f6674', 'gr': '#858d9c', 'ed': '#3b404a', 'ln': '#79808e'})},
    'graphite': {
    'colourful': Graphite(),
    'plain': Graphite(tiles={n: ('#2c3038', '#ffffff', '#d0d4dc') for n in TILES if n != 'print'}),
    'blue': Graphite({'aa': '#2f6bff', 'ah': '#6a95ff'}, {n: ('#262d3b', '#ffffff', '#8fb0ff') for n in TILES if n != 'print'})}}
NOTES = {'left': 'start page, print page, reading pages, the strip with the side keys', 'right': 'behind the keys of all other pages',
         'card': 'the fields of the start page and the print page', 'tile': 'keys without a colour of their own',
         'main_action': 'the key that matters most: Print, Next, Yes', 'pressed': 'a key under the finger',
         'button': 'Tune on the print page and the keys on dark pages'}
PAINTED_NOTES = {'background': 'behind everything', 'bar': 'top bar and the strip with the side keys', 'line': 'lines around cards and keys',
                 'key': 'keys without a colour of their own', 'main_action': 'the key that matters most: Print, Next, Yes',
                 'pressed': 'a key under the finger, the chosen one of several', 'inactive': 'symbols of what is off',
                 'hot': 'nozzle and bed while they are heated', 'head_idle': 'print head and bed while they are cold'}
UNBOUND_NOTES = dict(PAINTED_NOTES, card='fields, and what the keys lie on', line='lines between keys, in lists and around fields',
                     key='keys and key strips that lie on a card')
HEADER = """# Colours of the display design "Flexit" -- change a value, save: the display takes it within a few seconds.
# Choose the design on the display: Settings -> Theme -> Flexit.
# Colours are written like #2450d6. What stands after a ; is a note. Delete a line to get the built-in value back.
# A mistake, or a text that would be hard to read on its ground, and the display keeps the built-in colours; the
# console says which line it was. The emergency stop and Stop print are always red.
"""


def notes(design):
    return {'flexit': NOTES, 'unbound': UNBOUND_NOTES}.get(design, PAINTED_NOTES)


def template(look):
    """the file for a look, every entry written out"""
    d = DESIGNS[look.design]
    lines = [HEADER.replace('Flexit', d['title'])]
    if d['sizes']:
        lines += ['[look]', '%-12s = %-9s ; text on the keys: small, normal or large. A text too long for its key '
                  'is shown smaller.' % ('button_text', look.size)]
    for section, entries in d['keys'].items():
        lines += ['', '[%s]' % section]
        if section == 'bars':
            lines.append('%-12s = %-9s ; yes or no' % ('show', 'yes' if look.bars else 'no'))
        for key, var in entries.items():
            note = notes(look.design).get(key) if section in ('areas', 'print_page', 'printer') else None
            lines.append(('%-12s = %s   %s' % (key, look.colours[var], '; ' + note if note else '')).rstrip())
    lines += ['', '# single menu keys: %s. Take the # in front of a line away to use it.' % (
        'ground, text and symbol' if d['tile_colours'] == 2 else 'ground, text, symbol'), '[tiles]']
    for title, names in TILE_GROUPS:
        lines.append('# %s' % title)
        for name in names:
            lines.append('%s%-12s = %s' % ('' if name in look.tiles else '#', name, ', '.join(look.tile(name))))
    return '\n'.join(lines) + '\n'


class LookFile(object):
    """the file on the printer: load() when it changed, `look` is what the panel shall show"""

    def __init__(self, path, design='flexit'):
        self.path, self.design = path, design
        self.look, self.problems, self.stamp = DESIGNS[design]['look'](), [], None

    def _stat(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime, st.st_size
        except OSError:
            return None

    def changed(self):
        return self._stat() != self.stamp

    def load(self):
        """read the file again; True when the look or the problems changed"""
        before = (self.look, self.problems)
        self.stamp = self._stat()
        try:
            with open(self.path, 'rb') as f:
                content = f.read().decode('utf-8-sig', 'replace')
        except OSError:
            content = ''
        self.look, self.problems = parse(content, self.design)
        for p in self.problems[:20]:
            log.warning('%s: %s', self.path, p)
        return (self.look, self.problems) != before

    def write_set(self, name):
        """write a ready colour set into the file; a file that is there is kept beside it -> name of the copy or None"""
        text, kept = template(READY[self.design][name]), None
        try:
            with open(self.path, 'rb') as f:
                old = f.read()
        except OSError:
            old = None
        if old is not None and old != text.encode('utf-8'):
            root, ext = os.path.splitext(self.path)
            n = 1
            while os.path.exists('%s.old%d%s' % (root, n, ext)):
                n += 1
            kept = '%s.old%d%s' % (root, n, ext)
            os.replace(self.path, kept)
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(tmp, self.path)
        return os.path.basename(kept) if kept else None
