# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Host side of the result page `view` (mixin for ownpanel.OwnScreen): one page, drawn by the host, for the
results of the calibrations -- bed mesh heatmap, input shaper graphs for X and Y, bed screws from above, PID values.

Events:
  @view:open|a|b|back                  a: save (SAVE_CONFIG after a question) or measure again (screws); b / back: close

The calibrate page opens it when a run ends (ownpages.ask_calib). Results come from Klipper's G-code responses
(`view_response`): "Recommended shaper_type_x = mzv, shaper_freq_x = 53.8 Hz", "Fitted shaper 'mzv' frequency = ...
(vibrations = 2.1%, smoothing ~= 0.067)", "suggested max_accel <= 6500", "... written to /tmp/calibration_data_x_...
.csv", "PID parameters: pid_Kp=... pid_Ki=... pid_Kd=...", the SCREWS_TILT_CALCULATE lines with x / y; the mesh
from the `bed_mesh` object.
"""
import asyncio
import logging
import os
import re

from . import views

log = logging.getLogger('arcoscreen.ownviews')

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'v_mesh': ('Bed Mesh', 'Bed mesh', '热床网格', '熱床網格', 'Maillage', 'Malla'),
    'v_shaper': ('Input Shaper', 'Input shaper', '输入整形', '輸入整形', 'Input Shaper', 'Input shaper'),
    'v_pid': ('PID der Düse', 'Nozzle PID', '喷嘴 PID', '噴嘴 PID', 'PID buse', 'PID boquilla'),
    'v_screws': ('Bettschrauben', 'Bed screws', '热床螺丝', '熱床螺絲', 'Vis plateau', 'Tornillos'),
    'v_save': ('Speichern', 'Save', '保存', '儲存', 'Enreg.', 'Guardar'),
    'v_close': ('Schließen', 'Close', '关闭', '關閉', 'Fermer', 'Cerrar'),
    'v_again': ('Neu messen', 'Measure again', '重新测量', '重新測量', 'Remesurer', 'Medir de nuevo'),
    'v_mesh_info': ('Spanne %.3f mm\rmin %+.3f · max %+.3f', 'Range %.3f mm\rmin %+.3f · max %+.3f',
                    '范围 %.3f 毫米\r最小 %+.3f · 最大 %+.3f', '範圍 %.3f 公釐\r最小 %+.3f · 最大 %+.3f',
                    'Écart %.3f mm\rmin %+.3f · max %+.3f', 'Rango %.3f mm\rmín %+.3f · máx %+.3f'),
    'v_mesh_none': ('Kein Bed Mesh geladen', 'No bed mesh loaded', '未加载热床网格', '未載入熱床網格',
                    'Aucun maillage chargé', 'Sin malla cargada'),
    'v_axis': ('%s: %s %.1f Hz · Vibrationen %.1f %% · max. Beschl. %d mm/s²',
               '%s: %s %.1f Hz · vibrations %.1f %% · max accel %d mm/s²',
               '%s：%s %.1f Hz · 振动 %.1f %% · 最大加速度 %d mm/s²',
               '%s：%s %.1f Hz · 振動 %.1f %% · 最大加速度 %d mm/s²',
               '%s : %s %.1f Hz · vibrations %.1f %% · accél. max %d mm/s²',
               '%s: %s %.1f Hz · vibraciones %.1f %% · acel. máx. %d mm/s²'),
    'v_axis_short': ('%s: %s %.1f Hz', '%s: %s %.1f Hz', '%s：%s %.1f Hz', '%s：%s %.1f Hz',
                     '%s : %s %.1f Hz', '%s: %s %.1f Hz'),
    'v_no_csv': ('Keine Messkurve gefunden', 'No measurement curve found', '未找到测量曲线', '未找到測量曲線',
                 'Aucune courbe de mesure', 'Sin curva de medición'),
    'v_shaper_info': ('Spitze: Resonanz\rGrün: mit Shaper · Rot: Frequenz',
                      'Peak: resonance\rgreen: with the shaper · red: frequency',
                      '峰值：共振\r绿色：整形后 · 红色：频率', '峰值：共振\r綠色：整形後 · 紅色：頻率',
                      'Pic : résonance\rvert : avec shaper · rouge : fréquence',
                      'Pico: resonancia\rverde: con shaper · rojo: frecuencia'),
    'v_pid_vals': ('Kp %.3f\rKi %.3f\rKd %.3f', 'Kp %.3f\rKi %.3f\rKd %.3f', 'Kp %.3f\rKi %.3f\rKd %.3f',
                   'Kp %.3f\rKi %.3f\rKd %.3f', 'Kp %.3f\rKi %.3f\rKd %.3f', 'Kp %.3f\rKi %.3f\rKd %.3f'),
    'v_pid_info': ('Speichern: SAVE_CONFIG\rKlipper startet danach neu',
                   'Save: SAVE_CONFIG\rKlipper restarts afterwards',
                   '保存：SAVE_CONFIG\r之后 Klipper 将重启', '儲存：SAVE_CONFIG\r之後 Klipper 將重新啟動',
                   'Enreg. : SAVE_CONFIG\rKlipper redémarre ensuite',
                   'Guardar: SAVE_CONFIG\rKlipper se reinicia luego'),
    'v_none': ('Keine Werte gemeldet', 'No values reported', '未报告数值', '未回報數值', 'Aucune valeur reçue', 'Sin valores'),
    'v_screws_info': ('grün passt · gelb etwas · rot viel\rCW = rechts herum, 01:00 = 1 Umdrehung',
                      'green fine · yellow a little · red a lot\rCW = clockwise, 01:00 = one turn',
                      '绿色合适 · 黄色稍调 · 红色多调\rCW = 顺时针，01:00 = 一圈',
                      '綠色合適 · 黃色稍調 · 紅色多調\rCW = 順時針，01:00 = 一圈',
                      'vert OK · jaune un peu · rouge beaucoup\rCW = sens horaire, 01:00 = 1 tour',
                      'verde bien · amarillo poco · rojo mucho\rCW = horario, 01:00 = una vuelta'),
    'v_base': ('Bezug', 'reference', '基准', '基準', 'référence', 'referencia'),
}

RE_FITTED = re.compile(r"Fitted shaper '(\w+)' frequency = ([\d.]+) Hz \(vibrations = ([\d.]+)%, smoothing ~= ([\d.]+)\)")
RE_ACCEL = re.compile(r"smoothing with '(\w+)', suggested max_accel <= (\d+)")
RE_RECOMMEND = re.compile(r'Recommended shaper_type_([xy]) = (\w+), shaper_freq_\1 = ([\d.]+) Hz')
RE_CSV = re.compile(r'(\S+calibration_data_([xy])_\S*\.csv)')
RE_PID = re.compile(r'PID parameters: pid_Kp=([\d.]+) pid_Ki=([\d.]+) pid_Kd=([\d.]+)')
RE_SCREW_XY = re.compile(r'^\s*(.+?)\s*(\(base\))?\s*:\s*x=\s*(-?[\d.]+),\s*y=\s*(-?[\d.]+),\s*z=\s*(-?[\d.]+)'
                         r'(?:\s*:\s*adjust\s+(CW|CCW)\s+(\d\d:\d\d))?', re.I)
CANVAS = (80, 60, 704, 324)                 # drawing area of the view page (inside its card)
CHUNK = 12
CHUNK_BYTES = 1500                                   # and no more than this many characters (0.13 s on the wire)


class ViewMixin(object):
    """needs from OwnScreen: panel, mr, state, msg(), confirm(), spawn(), colour(), gcode()"""

    def init_views(self):
        self.view_kind = None
        self.view_back = 'calib'
        self.view_task = None
        self.shaper = {}                       # axis -> {'type', 'freq', 'vib', 'smooth', 'accel', 'csv'}
        self.shaper_fit = {}                   # shaper type -> (freq, vib, smooth, accel) until the next recommendation
        self.shaper_csv = {}                   # axis -> path
        self.pid_vals = None
        self.screw_items = []

    # ------------------------------------------------------------------ responses
    def view_response(self, line):
        text = line.lstrip('/ ').strip()
        m = RE_FITTED.search(text)
        if m:
            self.shaper_fit[m.group(1)] = [float(m.group(2)), float(m.group(3)), float(m.group(4)), 0]
        m = RE_ACCEL.search(text)
        if m and m.group(1) in self.shaper_fit:
            self.shaper_fit[m.group(1)][3] = int(m.group(2))
        m = RE_CSV.search(text)
        if m:
            self.shaper_csv[m.group(2)] = m.group(1)
        m = RE_RECOMMEND.search(text)
        if m:
            axis, kind, freq = m.group(1), m.group(2), float(m.group(3))
            fit = self.shaper_fit.get(kind, [freq, 0.0, 0.0, 0])
            self.shaper[axis] = {'type': kind, 'freq': freq, 'vib': fit[1], 'smooth': fit[2], 'accel': fit[3],
                                 'csv': self.shaper_csv.get(axis)}
            self.shaper_fit = {}
        m = RE_PID.search(text)
        if m:
            self.pid_vals = tuple(float(v) for v in m.groups())
        m = RE_SCREW_XY.match(text)
        if m and getattr(self, 'calib_job', None) == 'screws':
            base = bool(m.group(2))
            turn = '%s %s' % (m.group(6), m.group(7)) if m.group(6) else ''
            self.screw_items.append({'name': m.group(1), 'x': float(m.group(3)), 'y': float(m.group(4)),
                                     'base': base, 'turn': turn,
                                     'label': self.msg('v_base') if base else (turn or 'OK')})

    def reset_results(self, job):
        if job == 'shaper':
            self.shaper, self.shaper_fit, self.shaper_csv = {}, {}, {}
        elif job == 'pid':
            self.pid_vals = None
        elif job == 'screws':
            self.screw_items = []

    # ------------------------------------------------------------------ page
    def open_view(self, kind, back='calib'):
        self.view_kind, self.view_back = kind, back
        self.panel.goto('view')

    def view_event(self, action, arg):
        if action == 'open':
            self.spawn(self.render_view())
        elif action == 'a':
            if self.view_kind == 'screws':
                self.calib_event('screws', '')
            elif self.view_kind in ('mesh', 'shaper', 'pid'):
                self.confirm(self.msg('c_save_t'), self.msg('c_save_b'), action=self.save_config_action('view'),
                             worm='think')
                self.confirm_back = 'view'
        elif action in ('b', 'back'):
            self.panel.goto(self.view_back)

    async def render_view(self):
        kind = self.view_kind
        p = self.panel
        p.set('view.t_vtitle.txt', self.msg('v_' + kind) if kind else '')
        self.top_bar_again('view')
        p.set('view.b_va.txt', self.msg('v_again' if kind == 'screws' else 'v_save'))
        p.set('view.b_vb.txt', self.msg('v_close'))
        try:
            info, cmds = await getattr(self, 'view_' + kind)()
        except Exception as e:                         # a broken file must not stop the page
            log.warning('view %s: %s', kind, e)
            info, cmds = self.msg('v_none'), []
        # "Save" only with a result to save (audit 2026-11-12: it stood lit over an empty mesh); "measure again"
        # for the screws always
        p.vis('view', 'b_va', kind == 'screws' or (kind in ('mesh', 'shaper', 'pid') and bool(cmds)))
        self.cover_hidden_buttons()
        p.set('view.t_vinfo.txt', info)
        if self.view_task and not self.view_task.done():
            self.view_task.cancel()
        self.view_task = self.spawn(self.send_cmds(cmds, 'view'))

    async def send_cmds(self, cmds, page):
        cmds, i = list(cmds), 0
        while i < len(cmds):
            if self.panel.current_page != page:
                return
            size = 0
            for c in cmds[i:i + CHUNK]:                  # few enough that a tap is not answered late
                self.panel.command(c)
                i, size = i + 1, size + len(c)
                if size > CHUNK_BYTES:
                    break
            if getattr(self, 'writer_running', False):
                waited = 0.0
                while self.panel.queue.qsize() > 2 and waited < 2.0:
                    await asyncio.sleep(0.02)
                    waited += 0.02
            else:
                await asyncio.sleep(0)

    # ------------------------------------------------------------------ the four views
    async def view_mesh(self):
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {'bed_mesh': ['probed_matrix',
                                                                                         'profile_name']}})
            mesh = (res.get('status') or {}).get('bed_mesh') or {}
        except Exception as e:
            log.info('bed_mesh query: %s', e)
            mesh = {}
        matrix = mesh.get('probed_matrix') or []
        st = views.mesh_stats(matrix)
        if not st:
            return self.msg('v_mesh_none'), []
        x, y, w, h = CANVAS
        return self.msg('v_mesh_info', st[2], st[0], st[1]), views.heatmap(matrix, x, y, w, h, self.pal()['on'])

    async def view_shaper(self):
        x, y, w, h = CANVAS
        pal = self.pal()
        cmds, lines = [], []
        axes = [a for a in ('x', 'y') if a in self.shaper] or ['x', 'y']
        gh = h // len(axes)
        for k, axis in enumerate(axes):
            r = self.shaper.get(axis)
            title = axis.upper()
            if r:
                lines.append(axis)
                title = (self.msg('v_axis', axis.upper(), r['type'].upper(), r['freq'], r['vib'], r['accel'])
                         if r.get('accel') else self.msg('v_axis_short', axis.upper(), r['type'].upper(), r['freq']))
            path = (r or {}).get('csv') or views.newest_csv(axis, getattr(self, 'shaper_dir', '/tmp'))
            gy = y + k * gh
            if path and os.path.exists(path):
                data = views.parse_shaper_csv(path)
                cmds += views.shaper_graph(data, (r or {}).get('type'), (r or {}).get('freq'), x, gy, w, gh - 6, pal,
                                           title)
            else:
                cmds.append(views.xstr(x, gy, w, gh - 6, '%s: %s' % (axis.upper(), self.msg('v_no_csv')), pal['muted']))
        return (self.msg('v_shaper_info') if lines else self.msg('v_none')), cmds

    async def view_pid(self):
        x, y, w, h = CANVAS
        pal = self.pal()
        if not self.pid_vals:
            return self.msg('v_none'), []
        vals = self.msg('v_pid_vals', *self.pid_vals).split('\r')
        cmds = [views.xstr(x, y + 40 + i * 80, w, 70, v, pal['text'], font=0) for i, v in enumerate(vals)]
        return self.msg('v_pid_info'), cmds

    async def view_screws(self):
        x, y, w, h = CANVAS
        if not self.screw_items:
            return self.msg('v_none'), []
        th = self.state.get('toolhead', {})
        lo = th.get('axis_minimum') or [0, 0]
        hi = th.get('axis_maximum') or [300, 300]
        xs = [s['x'] for s in self.screw_items]
        ys = [s['y'] for s in self.screw_items]
        bed = (min(lo[0], min(xs) - 10), min(lo[1], min(ys) - 10), max(hi[0], max(xs) + 10), max(hi[1], max(ys) + 10))
        return self.msg('v_screws_info'), views.screws(self.screw_items, bed, x + 10, y + 10, w - 20, h - 20,
                                                       self.pal())
