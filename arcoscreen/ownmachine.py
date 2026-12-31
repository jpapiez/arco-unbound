# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The display design "Unbound", display 0.7.5 and newer: the page shows the printer itself.

Six pages have a layout of their own there (u_home, u_printing, ... from page number UNBOUND['first_page'] on); every
other page keeps its places and only looks calmer. The rest of the host goes on writing to `home`, `printing`, ...
(ownpaint.py). What moves is drawn here from short lists of commands that came with the display firmware, in the
colours of its variables (n_...): on the start page the AMS spools, the tube from the one in use to the head, a hot or cold head and bed; on
the print page the slicer's preview on the bed, growing layer by layer (stage.py), and the head above it.

With an older display firmware (or another design) every method here hands over to the one it replaces.
"""
import asyncio
import logging
import os
import re
import time

from . import own_hmi, ownpaint, stage, textfit, thumb, views
from .ownbig import glyphs

log = logging.getLogger('arcoscreen.ownmachine')

UB = own_hmi.UNBOUND
SINCE = (0, 7, 5)                                    # 0.7.2 to 0.7.4 had other places on these pages (never released)
PAGES = UB['pages']
LINE, HEAD, HOT, COLLAR = 'n_ln', 'n_hd', 'n_ho', 'n_so'     # variables of the panel only these drawings use
CX, TIP, TUBE, BEND = UB['middle'], UB['tip'], UB['tube'], UB['bend']     # start page: head, nozzle, tube to the head
TRAVEL = (0, 7, 6)                                   # since then the map shows all the way the head can go, and pages have drawings of their own
SEVERAL = (0, 7, 7)                                  # since then one click may do several stored drawings (panel.pack)
LATE = 2500                                          # characters: more change than this and the model is written anew
FEW = 12                                             # commands sent in one go
ROOM = 400                                           # px, the size a preview is wanted in
ROOM_TEMP = 25                                       # °C, where the bar of the heating bed begins
NOZ_HOT, BED_HOT = 50, 40                            # °C, warm without a target: still drawn as hot
PILL_Y, PILL_FONTS = 275, (7, 10, 4)                  # the field "loaded" under a spool
SPEED = (82, 290, 100, 26), (82, 316, 110, 32)        # print page, left of the bed: the word, the figure with its unit
ACCEL = (382, 290, 100, 26), (332, 316, 88, 32), (424, 316, 58, 32)      # right of it: the word, the figure, the unit
KEY_LEAD = ' \r \r'                                  # start page keys: two empty lines above the label

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'm_noz': ('Düse', 'Nozzle', '喷嘴', '噴嘴', 'Buse', 'Boquilla'),
    'm_bed': ('Bett', 'Bed', '热床', '熱床', 'Plateau', 'Cama'),
    'm_cham': ('Kammer', 'Chamber', '腔体', '腔體', 'Chambre', 'Cámara'),
    'm_to': ('auf %d°', 'to %d°', '目标 %d°', '目標 %d°', 'cible %d°', 'a %d°'),
    'm_off': ('aus', 'off', '关', '關', 'éteint', 'apagado'),
    'm_loaded': ('geladen', 'loaded', '已进料', '已進料', 'chargé', 'cargado'),
    'm_spool': ('Spule', 'Spool', '料盘', '料盤', 'Bobine', 'Bobina'),
    'm_ready': ('bereit', 'ready', '就绪', '就緒', 'prêt', 'listo'),
    'm_none': ('Nichts geladen. Spule antippen.', 'Nothing loaded. Tap a spool to load.', '未进料。点按料盘进料。',
               '未進料。點按料盤進料。', 'Rien de chargé. Touchez une bobine.', 'Nada cargado. Toca una bobina.'),
    'm_speed': ('Tempo', 'Speed', '速度', '速度', 'Vitesse', 'Velocidad'),
    'm_accel': ('Beschl.', 'Accel.', '加速度', '加速度', 'Accél.', 'Acel.'),
    # the first key of each group on the temperature page: it names the heater (2026-12-26: which row was which?)
    'm_noz_off': ('Düse\raus', 'Nozzle\roff', '喷嘴\r关', '噴嘴\r關', 'Buse\roff', 'Boquilla\rapagar'),
    'm_bed_off': ('Bett\raus', 'Bed\roff', '热床\r关', '熱床\r關', 'Plateau\roff', 'Cama\rapagar'),
    'm_fil_out': ('Kein Filament', 'No filament', '无耗材', '無線材', 'Pas de filament', 'Sin filamento'),
}


AUTO_FONTS = {('home', 'b_print'): (None, 12, 4), ('temps', 'b_n0'): (4,), ('temps', 'b_b0'): (4,), ('job', 't_ji1'): (15, 23, 12, 11, 4),
              ('printing', 'b_pause'): (14, 12, 11, 4),
              ('ams', 't_conn'): (7, 10, 4), ('ams', 't_head'): (7, 10, 4),
              **{('home', o): (7, 10, 4) for o in ['t_ln', 't_lb', 't_lc', 't_gn', 't_gb'] + ['t_%s%d' % (k, i) for k in 'm' for i in range(5)]}}


def drawing(name, x=None, y=None):
    """the commands of a small drawing, at its own place or with its left upper corner at x, y"""
    x0, y0, _, _, cmds = UB['drawings'][name]
    return cmds if x is None else ownpaint.moved(cmds, x - x0, y - y0)


OLD_MAP = 47                                         # px of 50 mm on the move page before 0.7.6: the bed fills the map
BED = 300                           # mm; past it: the purge area behind the bed, the ends of the axes
OFF_BED = 65056                     # yellow: the head is not over the bed


def sizes(own):
    out = ownpaint.sizes(own, 'unbound')
    for page, objs in UB['objects'].items():
        there = out.setdefault(page, {})
        for n, o in objs.items():
            if o['type'] == 'text':
                there[n] = tuple(o['box'][2:])
    return out


def fonts(own):
    out = {page: dict(objs) for page, objs in own.items()}
    for page, objs in UB['objects'].items():
        out.setdefault(page, {}).update({n: o['font'] for n, o in objs.items() if 'font' in o})
    return out


class MachineMixin(object):
    """in front of the other mixins of OwnScreen: replaces what they show on the six pages"""

    def init_machine(self):
        self.mach = {}                                   # what is drawn on the page shown; empty = draw all of it
        self.mach_task = None
        self.mach_last = (None, None, [], [])            # the model in the panel's store (stage_begin)
        self.models = {}                                 # {file: (stage.Part or None, metadata)}, only the current file
        self.panel.packs = lambda: self.panel_fw_at_least(SEVERAL)
        self.panel.objects = {page: dict(objs, **{n: (0, o['type']) for n, o in UB['objects'].get(page, {}).items()
                                                  if o.get('new')}) for page, objs in self.panel.objects.items()}

    @property
    def machine(self):
        return self.theme == 0 and self.painted

    def draw(self, *cmds):
        for c in cmds:
            self.panel.command(c)

    def heat(self, obj, warm):
        d = self.state.get(obj) or {}
        return bool((d.get('target') or 0) > 0 or (d.get('temperature') or 0) >= warm)

    def swap(self, key, value, *cmds):
        """draw only what is not on the page already"""
        if self.mach.get(key) != value:
            self.mach[key] = value
            self.draw(*cmds)

    def degrees(self, obj):
        t = (self.state.get(obj or '') or {}).get('temperature')
        return '%d°' % round(t) if t is not None else '–'

    def stored(self, name):
        """a drawing at its own place: since 0.7.6 the page has the code for it and only needs to be told which"""
        if name in UB.get('stored', ()) and self.panel_fw_at_least(TRAVEL):
            return ['c_dr=%d' % UB['stored'][name], 'click m_dr,1']
        return drawing(name)

    # ------------------------------------------------------------------ start page
    def machine_home(self):
        p = self.panel
        for obj, key in (('extruder', 'noz'), ('heater_bed', 'bed')):
            goal = round((self.state.get(obj) or {}).get('target') or 0)
            p.set('home.t_%s.txt' % key, self.degrees(obj))
            p.set('home.t_l%s.txt' % key[0], self.msg('m_' + key))
            p.set('home.t_g%s.txt' % key[0], self.msg('m_to', goal) if goal > 0 else self.msg('m_off'))
        p.set('home.t_cham.txt', self.degrees(getattr(self, 'chamber', None)))
        p.set('home.t_lc.txt', self.msg('m_cham'))
        if p.current_page == 'home':
            hot = 'hot' if self.heat('heater_bed', BED_HOT) else 'cold'
            self.swap('bed', hot, *self.stored('bed_' + hot))
            if 'ams' in self.mach:                       # else render_ams_lights draws the head, behind the tube
                self.home_head()

    def home_head(self):
        """bright with filament in it or while it is warm, the nozzle orange when it is hot"""
        look = 'hot' if self.heat('extruder', NOZ_HOT) else 'on' if self.mach.get('fed') else 'off'
        self.swap('head', look, *(self.stored('head_' + look) + self.home_tube_end()))

    def home_tube_end(self):
        """the last bit of the tube, inside the picture of the head"""
        feed = self.mach.get('feed')
        return ['fill %d,%d,6,2,%s' % (CX - 3, TIP - 86, feed)] if feed else []

    def render_print_tile(self):
        if not self.machine:
            return super().render_print_tile()
        self.panel.set('home.b_print.txt', KEY_LEAD + (
            '%d %%' % int(self.pr_progress() * 100) if self.printing else self.msg('home_print')))

    def render_noams(self):
        if not self.machine:
            return super().render_noams()
        self.home_words(self.home_ams_look())

    def home_words(self, look):
        """what stands below the spools: material, `loaded`, a hint"""
        p = self.panel
        full, on = self.home_slots(look)
        one = look == 'none'
        there = self.sensor_state() if one else None
        for k in (1, 2, 3, 4, 0) if one else range(5):      # hiding a word clears its place: first hide, then show
            shown = one if k == 0 else not one
            loaded = bool(there) if k == 0 else on == k
            if k == 0:
                word = self.msg('m_spool')
            elif look != 'slots':
                word = ''
            elif loaded or full >> k - 1 & 1:
                word = self.slot_mat_name(k) or ('' if loaded else self.msg('m_ready'))
            else:
                word = self.msg('a_empty')
            p.vis('home', 't_m%d' % k, shown)
            if shown:
                p.set('home.t_m%d.txt' % k, word)
                p.set('home.t_m%d.pco' % k, self.colour('text' if loaded or k == 0 else 'muted'))
        if p.current_page == 'home':
            self.home_pill(0 if one and there else on or None)
        hint = ''
        if look == 'mute':
            hint = self.msg('no_ams_mute')
        elif one:
            hint = self.msg('m_fil_out') if there is False else ''
        elif look == 'slots' and not on and full:
            hint = self.msg('m_none')
        p.vis('home', 't_noams', bool(hint))
        if hint:
            p.set('home.t_noams.txt', hint)

    def home_pill(self, on):
        """the word "loaded" on a round field under the spool in use; on: 1..4, 0 the single one, None"""
        word, old = self.msg('m_loaded'), self.mach.get('pill')
        if old == (on, word):
            return
        self.mach['pill'] = (on, word)
        places = dict(enumerate([UB['one']] + list(UB['spools'])))
        cmds = []
        if old and old[0] in places:
            cmds.append('fill %d,%d,92,28,%d' % (places[old[0]] - 46, PILL_Y, self.colour('card')))
        if on in places:
            x = places[on] - 46
            font = next((f for f in PILL_FONTS if textfit.holds(f, word) and textfit.width(f, word) <= 80), PILL_FONTS[-1])
            cmds += drawing('pill', x, PILL_Y) + [views.xstr(x, PILL_Y, 92, 28, word, self.colour('on'), font=font)]
        self.draw(*cmds)

    def home_slots(self, look):
        """(bits of the slots with filament, slot in use or 0)"""
        a = (self.state.get('arco_ams') or {}) if look == 'slots' else {}
        slots = (list(a.get('slots') or []) + [False] * 4)[:4]
        on = a.get('loaded') or 0
        on = on if 1 <= on <= 4 else 0
        return sum(1 << k for k in range(4) if slots[k] or on == k + 1), on

    def render_ams_lights(self, force=True):
        """the spools and the tube to the head: large and bright = in use, blue = ready, a ring = empty; a single spool
        without an AMS"""
        if not self.machine:
            return super().render_ams_lights(force)
        if self.panel.current_page != 'home':
            return
        look = self.home_ams_look()
        self.home_words(look)
        if look == 'none':
            places, full, on = (UB['one'],), 1, 1 if self.sensor_state() else 0
        else:
            places, (full, on) = UB['spools'], self.home_slots(look)
        new = (len(places), full, on)
        old = self.mach.get('ams')
        if new == old:
            return
        self.mach['ams'] = new
        self.mach['fed'] = bool(on)
        card, dim, light = self.colour('card'), 'n_dm', 'n_tu'
        top = UB['spool_y'] - 51                                      # where the pictures of the spools begin
        x0, x1 = min(UB['spools']) - 3, CX + 4
        cmds = []
        if old:                                                       # what stood there before goes
            cmds.append('fill %d,%d,%d,%d,%d' % (x0, TUBE - 3, x1 - x0, TIP - 86 - TUBE + 3, card))
            cmds.append('fill %d,%d,%d,%d,%d' % (x0, TUBE - 3, max(UB['spools']) + 3 - x0, top - TUBE + 3, card))
            if old[0] != new[0]:
                cmds.append('fill %d,%d,%d,102,%d' % (x0 - 49, top, max(UB['spools']) + 51 - x0 + 49, card))
        state = ['on' if on == k + 1 else 'ok' if full >> k & 1 else 'empty' for k in range(len(places))]
        order = sorted(range(len(places)), key=lambda k: state[k] == 'on')      # the large one last, over the corners
        ready = [places[k] for k in order if state[k] == 'ok']
        if ready:
            left = min(ready)
            cmds.append('fill %d,%d,%d,6,%s' % (left - 3, TUBE - 3, CX - BEND - left + 3, dim))
            cmds += ['fill %d,%d,6,%d,%s' % (x - 3, TUBE - 3, top - TUBE + 3, dim) for x in ready]
        if on:
            x = places[on - 1]
            cmds += drawing('start_join' if ready and min(ready) < x else 'start_on', x - 4, TUBE - 3)
            cmds += ['fill %d,%d,%d,6,%s' % (x + BEND, TUBE - 3, CX - BEND - x - BEND, light),
                     'fill %d,%d,6,%d,%s' % (x - 3, TUBE + BEND, UB['spool_y'] - UB['spool_r'][1] - TUBE - BEND, light)]
        feed = light if on else dim if full else None
        if feed:
            cmds.append('fill %d,%d,6,%d,%s' % (CX - 3, TUBE + BEND, TIP - 84 - TUBE - BEND, feed))
            cmds += self.stored('bend_on' if on else 'bend_dim')         # next to the spools: one click for all of them
        name = 'one_%s' if len(places) == 1 else 'spool%d_%s'
        for k in order:
            pic = name % (state[k] if len(places) == 1 else (k + 1, state[k]))
            cmds += self.stored(pic)
        self.draw(*cmds)
        if self.mach.get('feed', 0) != feed:
            self.mach['feed'] = feed
            self.mach.pop('head', None)
        self.home_head()

    # ------------------------------------------------------------------ the print on the bed
    def build_model(self, filename, meta):
        """in a worker thread: decoding a preview takes a moment"""
        try:
            path = os.path.join(self.gcodes, filename)
            png = thumb.from_metadata(self.gcodes, filename, meta, ROOM) if meta else None
            if png is None:
                png = thumb.from_gcode(path, ROOM)
            if not png:
                return None
            objects, height = stage.read_objects(path)
            part = stage.Part(self.coloured(filename, png), objects, height or (meta or {}).get('object_height'),
                              self.real('n_be'), self.fine)
            return part if part.rows else None
        except Exception as e:                           # the file comes from outside, see thumb_commands
            log.warning('preview of %s: %r', filename, e)
            return None

    async def model_ready(self, filename, meta=None):
        meta = self.pr_meta if meta is None else meta
        if not self.model_known(filename, meta):
            key = self.bands_key(filename)
            for known in (key in self.pr_bands, True):   # its colours became known meanwhile: once more, with them
                model = await asyncio.get_event_loop().run_in_executor(None, self.build_model, filename, meta)
                if known or key not in self.pr_bands:
                    break
            self.models = {filename: (model, meta)}
        self.bands_begin(filename)
        return self.models[filename][0]

    async def bands_show(self, filename):
        if not self.machine:
            return await super().bands_show(filename)
        await self.drawn()
        old, meta = self.models.get(filename, (None, None))
        if not old:
            return
        new = await asyncio.get_event_loop().run_in_executor(None, self.build_model, filename, meta)
        if not new or self.models.get(filename, (None, None))[0] is not old:
            return
        self.models = {filename: (new, meta)}
        page = self.bands_page(filename)
        if page == 'printing':
            self.draw_thumb()
        elif page == 'job':
            grids = [stage.empty(), stage.empty()]
            for grid, model in zip(grids, (old, new)):
                model.paint(grid, 1.0, None)
            await self.send_cmds(self.stage_cmds(*grids), page)

    def model_known(self, filename, meta):
        """built already, and from this metadata (that of a print's file arrives a moment after its name)"""
        return self.models.get(filename, (None, None))[1] is meta

    def pr_share(self):
        """how much of the object stands already, 0..1: by layers where both are known, else the progress"""
        cur, total = self.pr_layers()
        try:
            if cur is not None and total:
                return max(0.0, min(1.0, float(cur) / float(total)))
        except (TypeError, ValueError):
            pass
        return max(0.0, min(1.0, self.pr_progress()))

    def bed_share(self):
        """the front edge of the bed as a bar: 0..1 on the way to the target, full when it is there or still hot"""
        d = self.state.get('heater_bed') or {}
        now, goal = d.get('temperature') or 0, d.get('target') or 0
        if goal <= 0:
            return 1.0 if now >= BED_HOT else 0.0
        if now >= goal - 1 or goal <= ROOM_TEMP:
            return 1.0
        return max(0.0, round((now - ROOM_TEMP) / (goal - ROOM_TEMP), 2))

    def draw_thumb(self):
        if not self.machine:
            return super().draw_thumb()
        if self.panel.current_page != 'printing':
            return
        filename = self.state.get('print_stats', {}).get('filename') or self.pr_meta_file
        if not filename or self.model_known(filename, self.pr_meta):
            self.show_stage(self.models[filename][0] if filename else None)
            return
        task = self.pr_thumb_task
        if task and not task.done():
            if getattr(self, 'model_wait', None) == filename:
                return                                   # on its way
            task.cancel()
        self.model_wait = filename
        self.show_stage(None)                            # the head and the warm bed at once
        self.pr_thumb_task = self.spawn(self.model_then_show(filename))

    async def model_then_show(self, filename):
        model = await self.model_ready(filename)
        if self.panel.current_page == 'printing' and self.machine:
            self.show_stage(model)

    def show_stage(self, model):
        """what changed since the last time; all of it on a fresh page"""
        if self.mach.get('busy'):                        # a long drawing is on its way; it looks again at its end
            return
        share, warm, hot = self.pr_share(), self.bed_share(), self.heat('extruder', NOZ_HOT)
        tip = model.tip(share) if model else (stage.COLS // 2, stage.ROWS // 2)
        key = (id(model), model.step(share) if model else 0, warm, tip)
        if self.mach.get('stage_key') != key:
            grid = stage.empty()
            stage.heat_edge(grid, warm)
            if model:
                model.paint(grid, share, self.real(HOT))
            rects = stage.head_rects(*tip)
            stage.mark_head(grid, rects)
            old, cmds = self.mach.get('stage'), []
            if old is None:
                old, cmds = self.stage_begin(model, share, grid)
            cmds = cmds + self.stage_cmds(old, grid, warm)
            new_head = self.mach.get('stage_head') != tip
            self.mach.update(stage_key=key, stage=grid, stage_head=tip)
        elif self.mach.get('stage_hot') != hot:
            cmds, new_head, rects = [], True, stage.head_rects(*tip)
        else:
            return
        if new_head or self.mach.get('stage_hot') != hot:
            cmds += stage.head_commands(rects, {'case': 'n_hb', 'tube': 'n_tu', 'collar': COLLAR,
                                                'nozzle': HOT if hot else COLLAR}, lambda x, y: drawing('body', x, y))
        self.mach['stage_hot'] = hot
        self.draw_long(cmds, 'printing')

    def stage_cmds(self, old, new, warm=None):
        cmds, items = stage.changes(old, new, warm, self.fine)
        return cmds + self.panel.store.commands(items)

    def stage_begin(self, model, share, grid):
        """(grid, commands) to begin a fresh page with: the model as the panel has it in its store, from the last visit.
        What was printed since is little and comes after it; when it is much, the model is written anew"""
        if not (self.fine and model):
            return stage.empty(), []
        last, base, cmds, items = self.mach_last
        if last is model:
            late, more = stage.changes(base, grid)
            if sum(map(len, late)) + sum(len(t[5]) for t in more) > LATE:
                last = None
        if last is not model:
            base = stage.empty()
            model.paint(base, share, self.real(HOT))
            cmds, items = stage.changes(stage.empty(), base)
            self.mach_last = model, base, cmds, items
        return base, cmds + self.panel.store.commands(items)

    def draw_long(self, cmds, page):
        """a few commands at once; a whole preview piece by piece, so that taps and other pages do not wait for it"""
        if self.mach_task and not self.mach_task.done():
            self.mach_task.cancel()                      # the page was left and opened again meanwhile
        if len(cmds) <= FEW:
            self.draw(*cmds)
            return
        self.mach['busy'] = True
        self.mach_task = self.spawn(self.draw_paced(cmds, page, self.mach))

    async def draw_paced(self, cmds, page, mach):
        await self.send_cmds(cmds, page)
        if self.mach is mach:                            # still the same visit to the page
            mach.pop('busy', None)
            self.draw_thumb()

    # ------------------------------------------------------------------ print page
    def render_printing(self):
        if not self.machine:
            return super().render_printing()
        p, prog, rem = self.panel, self.pr_progress(), self.pr_remaining()
        p.set('printing.t_file.txt', self.one_line(self.pr_name(), 'printing', 't_file'))
        p.set('printing.t_pct.txt', '%d%%' % int(prog * 100))
        p.set('printing.t_state.txt', self.pr_state_line())
        eta = time.strftime('%H:%M', time.localtime(time.time() + rem)) if rem is not None else '–'
        p.set('printing.t_i2.txt', self.msg('pr_eta', eta))
        cur, total = self.pr_layers()
        p.set('printing.t_i1.txt', hms(rem))
        p.set('printing.t_i3.txt', '%s / %s' % ('–' if cur is None else cur, '–' if total is None else total))
        p.set('printing.t_i4.txt', self.temp_short('extruder'))
        p.set('printing.t_i5.txt', self.temp_short('heater_bed'))
        p.set('printing.b_pause.txt', ' \r \r' + self.msg(self.pr_pause_label()))
        if p.current_page == 'printing':
            self.motion_corners()
            if 'stage' in self.mach:
                self.draw_thumb()

    def motion_corners(self):
        """speed and acceleration in the lower corners of the stage, beside the bed"""
        speed, accel = self.pr_motion()
        if 'speed' not in self.mach:
            self.draw(*(glyphs(SPEED[0], self.msg('m_speed'), 4, COLLAR) + glyphs(ACCEL[0], self.msg('m_accel'), 4, COLLAR, 2)
                        + glyphs(ACCEL[2], 'mm/s²', 4, 'n_tx', 2)))
        x, y, w, h = SPEED[1]
        n = textfit.width(21, speed) + 6
        self.swap('speed', speed, *(glyphs((x, y, n, h), speed, 21, 'n_tx', 0, 'n_cc')
                                    + glyphs((x + n, y, w - n, h), 'mm/s', 4, 'n_tx', 0, 'n_cc')))
        self.swap('accel', accel, *glyphs(ACCEL[1], accel, 21, 'n_tx', 2, 'n_cc'))

    def one_line(self, text, page, obj):
        o = UB['objects'][page][obj]
        return textfit.clip(text, o['box'][2] - 4, o['font'])

    # ------------------------------------------------------------------ before a print
    def render_job(self):
        super().render_job()
        if self.machine and getattr(self, 'job', None):
            name = os.path.basename(self.job['file'])
            self.panel.set('job.t_jfile.txt', self.one_line(name[:-6] if name.lower().endswith('.gcode') else name,
                                                            'job', 't_jfile'))

    @property
    def job_note_box(self):
        return tuple(UB['objects']['job']['t_jnote']['box']) if self.machine else super().job_note_box

    def job_places(self):
        """slot buttons and colour squares of the job page (x, y, w, h each), the colour under a button not used"""
        if not self.machine:
            return super().job_places()
        keys = [tuple(UB['objects']['job']['b_m%d' % i]['box']) for i in range(1, 5)]
        return keys, [(x - 36, y + 8, 28, 28) for x, y, _, _ in keys], 'bg'

    def job_preview(self):
        if not self.machine:
            return super().job_preview()
        model = self.models.get(self.job['file'], (None, None))[0]
        if not model:
            return []
        grid = stage.empty()
        model.paint(grid, 1.0, None)                     # as it will stand there
        return self.stage_cmds(stage.empty(), grid)

    async def job_send(self):
        if self.machine:
            await self.model_ready(self.job['file'], self.job['meta'])
            await self.send_cmds(self.job_drawing(), 'job')
            return
        await super().job_send()

    # ------------------------------------------------------------------ temperature
    def render_temps(self):
        if not self.machine:
            return super().render_temps()
        p = self.panel
        self.render_presets()
        self.render_soak()
        self.render_preset_on()
        for obj, box, target in (('extruder', 't_tn', 't_nv'), ('heater_bed', 't_tb', 't_bv')):
            p.set('temps.%s.txt' % box, self.degrees(obj))
            p.set('temps.%s.txt' % target, '%d°' % round((self.state.get(obj) or {}).get('target') or 0))
        p.set('temps.b_n0.txt', self.msg('m_noz_off'))
        p.set('temps.b_b0.txt', self.msg('m_bed_off'))
        p.set('temps.t_tc.txt', self.degrees(getattr(self, 'chamber', None)))
        if p.current_page != 'temps':
            return
        for obj, warm, name in (('extruder', NOZ_HOT, 'thead'), ('heater_bed', BED_HOT, 'tbed')):
            hot = 'hot' if self.heat(obj, warm) else 'cold'
            self.swap(name, hot, *self.stored('%s_%s' % (name, hot)))

    # ------------------------------------------------------------------ AMS
    def render_ams(self):
        super().render_ams()
        if not self.machine or self.panel.current_page != 'ams':
            return
        a, p = self.state.get('arco_ams', {}), self.panel
        slots, loaded = (list(a.get('slots') or []) + [False] * 4)[:4], a.get('loaded') or 0
        states = ['on' if loaded == k + 1 else 'ok' if slots[k] else 'empty' for k in range(4)]
        for k, state in enumerate(states):                                # one after the other: one click for all four
            self.swap('big%d' % k, state, *self.stored('big%d_%s' % (k + 1, state)))
        for k, state in enumerate(states):
            p.set('ams.b_ld%d.pco' % (k + 1), self.colour('text' if state == 'ok' else 'muted'))
            p.set('ams.b_un%d.pco' % (k + 1), self.colour('muted' if state == 'empty' else 'text'))

    # ------------------------------------------------------------------ move: the head over the bed
    def render_move(self):
        super().render_move()
        if not self.machine or self.panel.current_page != 'move':
            return
        th = self.state.get('toolhead', {})
        pos = self.state.get('gcode_move', {}).get('gcode_position') or th.get('position') or [0, 0, 0]
        x0, y0, w, h = UB['map']
        bx, by, field, (ring, inner, dot) = self.map_bed()
        left, top, wide, high = self.map_inside()
        spot = None
        if self.homed('x') and self.homed('y'):
            over = all(0 <= round(pos[i], 1) <= BED for i in (0, 1))
            # the grid is the bed: 6 x 6 fields of 50 mm; past it the head still has 30 mm to go. The ring stays inside
            # the frame, which matters on the older map only: there the grid fills the frame
            dx, dy = (round(pos[i] * field / 50.0) for i in (0, 1))
            spot = (max(x0 + ring + 4, min(x0 + w - ring - 4, bx + dx)),
                    max(y0 + ring + 4, min(y0 + h - ring - 4, by + 6 * field - dy)), over)
        old = self.mach.get('spot')
        if spot == old:
            return
        self.mach['spot'] = spot
        cmds = []
        if old:                                          # the map again where the mark was
            x, y = old[:2]
            for box in ((left, y - 1, wide, 3), (x - 1, top, 3, high), (x - ring - 1, y - ring - 1, 2 * ring + 3, 2 * ring + 3)):
                u, v = max(box[0], left), max(box[1], top)                 # never a piece of the frame
                cmds += self.map_part(u, v, min(box[0] + box[2], left + wide) - u, min(box[1] + box[3], top + high) - v)
        if spot:
            x, y, over = spot
            light = self.colour('icon') if over else OFF_BED       # at the edge of the map and past the bed look alike
            cmds += ['fill %d,%d,%d,3,%s' % (left, y - 1, wide, LINE), 'fill %d,%d,3,%d,%s' % (x - 1, top, high, LINE),
                     'cirs %d,%d,%d,%d' % (x, y, ring, light), 'cirs %d,%d,%d,%s' % (x, y, inner, HEAD),
                     'cirs %d,%d,%d,%d' % (x, y, dot, light)]
        self.draw(*cmds)

    def map_bed(self):
        """(left, top, px of 50 mm, radii of the mark) of the bed on the move page"""
        if self.panel_fw_at_least(TRAVEL):
            m = UB['travel']
            return m['bed'][0], m['bed'][1], m['field'], m['ring']
        return UB['map'][0], UB['map'][1], OLD_MAP, (20, 16, 5)

    def map_inside(self):
        """(left, top, width, height) of the map within its frame"""
        x0, y0, w, h = UB['map']
        if self.panel_fw_at_least(TRAVEL):
            return x0 + 4, y0 + 4, w - 9, h - 9
        return x0 + 3, y0 + 3, w - 6, h - 6

    def map_part(self, x, y, w, h):
        """a piece of the map, pixel by pixel as the page itself paints it: its ground, the lines of the bed's grid and the
        bed's outline"""
        bx, by, field, _ = self.map_bed()
        out, grid, outline = ['fill %d,%d,%d,%d,%d' % (x, y, w, h, self.colour('card'))], self.colour('tile'), []
        left, top, wide, high = self.map_inside()                              # how far the lines go
        if self.panel_fw_at_least(TRAVEL):
            left, top, wide, high = bx, by, 6 * field, 6 * field
            outline = [(bx + 2, by, wide - 4, 2), (bx + 2, by + high - 2, wide - 4, 2),
                       (bx, by + 2, 2, high - 4), (bx + wide - 2, by + 2, 2, high - 4)]
        lines = [(bx + k * field - 1, top, 2, high, grid) for k in range(1, 6)]
        lines += [(left, by + k * field - 1, wide, 2, grid) for k in range(1, 6)] + [(*b, LINE) for b in outline]
        for u, v, a, b, colour in lines:
            a, b, u, v = min(x + w, u + a), min(y + h, v + b), max(x, u), max(y, v)
            if u < a and v < b:
                out.append('fill %d,%d,%d,%d,%s' % (u, v, a - u, b - v, colour))
        return out


def hms(seconds):
    from .ownprint import hms as f
    return f(seconds)
