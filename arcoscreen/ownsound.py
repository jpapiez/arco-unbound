# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Sounds (mixin for ownpanel.OwnScreen): the panel buzzer's key click and signal tones (`beep <ms>`), the printer's
start chime (Klipper's _ARCO_STARTUP_BEEP on the mainboard buzzer), and the sound popup (page sound, display 0.6.4)
where each of them is switched on or off. Both buzzers have one pitch -- the patterns are rhythm only.
"""
import logging

from . import own_hmi

log = logging.getLogger('arcoscreen.ownsound')

PICS = own_hmi.PICTURES
SIGNALS = {                         # (beep ms, pause after in ms) -- the buzzer has one pitch, only rhythm
    'error': [(250, 250), (250, 250), (250, 0)],              # print error, Klipper stopped, AMS job failed
    'attention': [(60, 120), (60, 0)],                        # notice: print paused (M600 too), maintenance due
    'end': [(70, 70), (70, 70), (380, 0)],                    # print done: "ta-da-daa" (2026-11-14)
}
# the popup's rows (2026-11-14): (row key, settings key, default) -- errors and notices were one switch
# ("signals") until display 0.6.4, so they start from its value
SOUND_ROWS = (('start', 'snd_start', True), ('click', 'click', False), ('error', 'snd_error', None),
              ('end', 'snd_end', True), ('hint', 'snd_hint', None))
SIGNAL_ROW = {'error': 'error', 'attention': 'hint', 'end': 'end'}
STARTUP_MACRO = '_ARCO_STARTUP_BEEP'
STARTUP_SAMPLE = ('SET_PIN PIN=beeper VALUE=0.2\nG4 P25\nSET_PIN PIN=beeper VALUE=0\nG4 P100\n'
                  'SET_PIN PIN=beeper VALUE=0.1\nG4 P50\nSET_PIN PIN=beeper VALUE=0')
# the same rhythm on the panel buzzer: the preview while Klipper prints or works (startup_sample)
STARTUP_PANEL = [(25, 100), (50, 0)]
MSG = {
    'snd_start': ('Startton', 'Start chime', '开机提示音', '開機提示音', 'Son de démarrage', 'Sonido de inicio'),
    'snd_click': ('Tastenton', 'Key click', '按键音', '按鍵音', 'Bip touches', 'Clic teclas'),
    'snd_error': ('Fehler', 'Errors', '错误', '錯誤', 'Erreurs', 'Errores'),
    'snd_end': ('Druck fertig', 'Print done', '打印完成', '列印完成', 'Impression terminée', 'Impresión lista'),
    'snd_hint': ('Hinweise (Pause, Filamentwechsel, Wartung)', 'Notices (pause, filament change, maintenance)',
                 '提示（暂停、换料、维护）', '提示（暫停、換料、維護）', 'Avis (pause, changement de filament, entretien)',
                 'Avisos (pausa, cambio de filamento, mantenimiento)'),
}


class SoundMixin:
    def sound_on(self, row):
        for key, setting, default in SOUND_ROWS:
            if key == row:
                if default is None:
                    default = self.settings.get('signals', True)
                return bool(self.settings.get(setting, default))
        return False

    def render_sound(self):
        """the settings page: the lock switch; on a display before 0.6.4 also its two sound switches"""
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        if self.panel.exists('settings', 'p_click'):             # display 0.6.3 and older
            self.panel.set('settings.p_click.pic', check + (9 if self.sound_on('click') else 8))
            self.panel.set('settings.p_sig.pic', check + (9 if self.sound_on('error') else 8))
            self.panel.set('settings.t_click.txt', self.msg('s_click'))
            self.panel.set('settings.t_sig.txt', self.msg('s_sig'))
        self.panel.set('settings.p_lock.pic', check + (9 if self.settings.get('lock', False) else 8))
        self.panel.set('settings.t_lock.txt', self.msg('s_lock'))

    def render_sound_page(self):
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        for i, (row, _, _) in enumerate(SOUND_ROWS, 1):
            self.panel.set('sound.p_s%d.pic' % i, check + (9 if self.sound_on(row) else 8))
            self.panel.set('sound.t_s%d.txt' % i, self.msg('snd_' + row))

    def sound_event(self, action, arg):
        if action == 'open':
            self.render_sound_page()
        elif action == 'toggle':
            try:
                row, setting, _ = SOUND_ROWS[int(arg) - 1]
            except (ValueError, IndexError):
                return
            on = not self.sound_on(row)
            self.settings.set(setting, on)
            self.render_sound_page()
            if on:                                                # what it sounds like
                if row == 'start':
                    self.spawn(self.startup_sample())
                else:
                    pattern = {'error': 'error', 'end': 'end', 'hint': 'attention'}.get(row)
                    if pattern:
                        self.spawn(self.play(SIGNALS[pattern]))

    def signal(self, name):
        """play a signal pattern on the panel buzzer when its row is on (rhythm only, the buzzer has one pitch)"""
        if name in SIGNALS and self.sound_on(SIGNAL_ROW.get(name, name)):
            self.spawn(self.play(SIGNALS[name]))

    async def play(self, pattern):
        for ms, pause in pattern:
            self.panel.command('beep %d' % ms)
            await self.sleep((ms + pause) / 1000.)

    def startup_beep_allowed(self):
        return self.sound_on('start')

    async def startup_quiet(self):
        """start chime off: Klipper's own fallback (delayed_gcode startup_beep, 45 s after ready) must not sound
        either -- mark the macro as played before it comes"""
        if self.sound_on('start') or 'gcode_macro %s' % STARTUP_MACRO not in (getattr(self, 'objects', None) or ()):
            return
        try:
            await self.mr.call('printer.gcode.script', {'script': 'SET_GCODE_VARIABLE MACRO=%s VARIABLE=done VALUE=1'
                                                                  % STARTUP_MACRO}, timeout=10)
        except Exception as e:
            log.info('start chime off: %s', e)

    async def startup_sample(self):
        # (2026-12-14) not into a running print or another job: the sample's G4 lines wait for the moves in the
        # queue and then stand still -- the nozzle sat on one spot and left a blob. The panel plays its rhythm then.
        if getattr(self, 'printing', False) or (self.state.get('idle_timeout') or {}).get('state') == 'Printing':
            await self.play(STARTUP_PANEL)
            return
        if 'pwm_cycle_time beeper' not in (getattr(self, 'objects', None) or ()):
            return
        try:
            await self.mr.call('printer.gcode.script', {'script': STARTUP_SAMPLE}, timeout=10)
        except Exception as e:
            log.info('start chime sample: %s', e)
