# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""AMS page (mixin for ownpanel.OwnScreen): slots, load / unload, refill, through Klipper (arco_ams).
"""
import asyncio
import logging
import os
import re
import time

from . import own_hmi, textfit

log = logging.getLogger('arcoscreen.ownams')
clock = time.monotonic                  # the spool watch's clock (a module name, so tests can replace it)

PICS = own_hmi.PICTURES
# fail_*: the last failure of an arco_ams sequence (2026-11-27). fail_seq counts up with every failure (0 = none since
# Klipper started); key, slot (0 = none), the AMS's own code (ams_pause) and the command that failed.
FAIL_FIELDS = ['fail_seq', 'fail_key', 'fail_slot', 'fail_code', 'fail_cmd']
# print_max_z: ownprint.pr_layer_guess; loaded_unknown (2026-12-01): filament in the head from a slot not known
AMS_FIELDS = ['stage', 'connected', 'responsive', 'version', 'slots', 'loaded', 'loaded_unknown', 'filament_present',
              'refill', 'hot', 'filament_watch', 'print_max_z', 'change_owed'] + FAIL_FIELDS
# Keys with a sentence of their own (af_<key>); 'gcode' and 'other' show the driver's message instead
FAIL_KEYS = ('no_answer', 'port', 'ams_pause', 'no_feed', 'cut', 'unknown_slot', 'no_filament', 'cold', 'slot_empty',
             'not_homed', 'back')
FAIL_PAUSE = {'7': 'af_pause7', '8': 'af_pause8', 'e': 'af_pause_hot', 'f': 'af_pause_hot'}   # by the AMS's code
# A failed G-code call can come back before the status update with the new fail_seq: Klipper is asked at once,
# and only when that gave no answer the status is waited for this long (in steps, the loop runs on meanwhile)
FAIL_WAIT = 1.5
FAIL_STEP = 0.1
RE_FROM_AMS = re.compile(r'^(?:!!\s*)?arco_ams:\s*')
RE_FAIL_CMD = re.compile(r'^[A-Za-z0-9_+]+:\s+')                 # "P1: ", "ARCO_AMS_PARK: ", "+PAUSE: "
# where the result of a job stands: ams.t_job holds one line, the progress page's status line three
JOB_W = own_hmi.SIZES.get('ams', {}).get('t_job', (680, 34))[0] - 2
PROG_W = own_hmi.SIZES.get('progress', {}).get('t_st', (492, 90))[0] - 2
PROG_LINES = max(1, own_hmi.SIZES.get('progress', {}).get('t_st', (492, 90))[1] // 25)
# the confirm page's body (refusal_text): the same measure as ownprint.BODY_W / BODY_LINES
CONFIRM_W = own_hmi.SIZES.get('confirm', {}).get('t_body', (494, 150))[0] - 2
CONFIRM_LINES = max(1, own_hmi.SIZES.get('confirm', {}).get('t_body', (494, 150))[1] // 25)

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es) -- why a sequence of the AMS failed, and what to do
    'af_slot': ('Slot %d: %s', 'Slot %d: %s', '槽位 %d：%s', '槽位 %d：%s', 'Slot %d : %s', 'Slot %d: %s'),
    'af_no_answer': ('Das AMS hat nicht geantwortet. Kabel prüfen und ob es eingeschaltet ist.',
                     'The AMS did not answer. Check its cable and that it is switched on.',
                     'AMS 没有响应。请检查连接线以及 AMS 是否已开机。',
                     'AMS 沒有回應。請檢查連接線以及 AMS 是否已開機。',
                     "L'AMS n'a pas répondu. Vérifier son câble et qu'il est allumé.",
                     'El AMS no respondió. Comprueba el cable y que esté encendido.'),
    'af_port': ('Das AMS ist nicht verbunden oder für ein Update freigegeben. Kabel prüfen oder erst das Update '
                'beenden.',
                'The AMS is not connected, or it is released for an update. Check the cable, or finish the update '
                'first.',
                'AMS 未连接，或正用于更新。请检查连接线，或先完成更新。',
                'AMS 未連接，或正用於更新。請檢查連接線，或先完成更新。',
                "L'AMS n'est pas connecté ou il est libéré pour une mise à jour. Vérifier le câble ou terminer "
                "d'abord la mise à jour.",
                'El AMS no está conectado o está liberado para una actualización. Comprueba el cable o termina '
                'antes la actualización.'),
    'af_pause7': ('Das AMS hat gestoppt: sein Puffer ist voll, weil nichts das Filament abzieht. Den Weg zum '
                  'Druckkopf auf einen Stau prüfen.',
                  'The AMS stopped: its buffer is full because nothing draws the filament. Check the path to the '
                  'toolhead for a jam.',
                  'AMS 已停止：缓冲器已满，因为耗材没有被拉走。请检查通往打印头的路径是否堵塞。',
                  'AMS 已停止：緩衝器已滿，因為線材沒有被拉走。請檢查通往列印頭的路徑是否堵塞。',
                  "L'AMS s'est arrêté : son tampon est plein, rien ne tire le filament. Vérifier le chemin vers la "
                  "tête (bouchon).",
                  'El AMS se detuvo: su búfer está lleno porque nada tira del filamento. Revisa el camino hasta el '
                  'cabezal (atasco).'),
    'af_pause8': ('Das AMS hat gestoppt: der Cutter hat nicht geschnitten. Hebel und Klinge des Cutters prüfen.',
                  'The AMS stopped: the cutter did not cut. Check the cutter lever and its blade.',
                  'AMS 已停止：切刀没有切断耗材。请检查切刀拨杆和刀片。',
                  'AMS 已停止：切刀沒有切斷線材。請檢查切刀撥桿和刀片。',
                  "L'AMS s'est arrêté : le coupe-filament n'a pas coupé. Vérifier son levier et sa lame.",
                  'El AMS se detuvo: el cortador no cortó. Revisa la palanca y la cuchilla del cortador.'),
    'af_pause_hot': ('Das AMS ist über 45 °C warm (der Trockner war an). Abkühlen lassen.',
                     'The AMS is above 45 °C (the dryer was on). Let it cool down.',
                     'AMS 仍高于 45 °C（干燥器刚开过）。请等待其冷却。',
                     'AMS 仍高於 45 °C（乾燥器剛開過）。請等待其冷卻。',
                     "L'AMS dépasse 45 °C (le séchoir était allumé). Le laisser refroidir.",
                     'El AMS supera los 45 °C (el secador estaba encendido). Deja que se enfríe.'),
    'af_pause': ('Das AMS hat mit Code %s gestoppt. AMS und Filamentweg prüfen.',
                 'The AMS stopped with code %s. Check the AMS and the filament path.',
                 'AMS 已停止，代码 %s。请检查 AMS 和耗材路径。',
                 'AMS 已停止，代碼 %s。請檢查 AMS 和線材路徑。',
                 "L'AMS s'est arrêté avec le code %s. Vérifier l'AMS et le chemin du filament.",
                 'El AMS se detuvo con el código %s. Revisa el AMS y el camino del filamento.'),
    'af_no_feed': ('Das Filament ist nicht am Druckkopf angekommen. Prüfen, ob der vorige Slot noch im Schlauch zum '
                   'Kopf steckt, und Spule und Weg vom AMS auf einen Stau prüfen.',
                   'The filament did not reach the toolhead. Check whether the previous slot is still in the tube to '
                   'the head, and the spool and the path from the AMS for a jam.',
                   '耗材没有到达打印头。请检查上一个槽位的耗材是否仍在通往打印头的管中，并检查料卷和从 AMS 出来的路径是否堵塞。',
                   '線材沒有到達列印頭。請檢查上一個槽位的線材是否仍在通往列印頭的管中，並檢查料卷和從 AMS 出來的路徑是否堵塞。',
                   "Le filament n'est pas arrivé à la tête. Vérifier si le slot précédent est encore dans le tube vers "
                   "la tête, puis la bobine et le chemin depuis l'AMS (bouchon).",
                   'El filamento no llegó al cabezal. Revisa si el slot anterior sigue en el tubo hacia el cabezal, y '
                   'la bobina y el camino desde el AMS (atasco).'),
    'af_cut': ('Der Druckkopf sieht nach dem Schnitt noch Filament. Den Cutter prüfen.',
               'The toolhead still sees filament after the cut. Check the cutter.',
               '切断后打印头仍检测到耗材。请检查切刀。',
               '切斷後列印頭仍偵測到線材。請檢查切刀。',
               'La tête voit encore du filament après la coupe. Vérifier le coupe-filament.',
               'El cabezal aún detecta filamento tras el corte. Revisa el cortador.'),
    # (2026-12-01) arco_ams refuses every load and change while this filament is in the head
    'af_unknown_slot': ('Filament aus unbekanntem Slot im Kopf. Von Hand oder mit »Alle entladen« entladen, oder auf '
                        'der AMS-Seite seinen Slot nennen.',
                        'Filament from an unknown slot is in the head. Unload it by hand or with "Unload all", or name '
                        'its slot on the AMS page.',
                        '打印头中有未知槽位的耗材。请手动或用“全部退料”退料，或在 AMS 页面指明其槽位。',
                        '列印頭中有未知槽位的線材。請手動或用「全部退料」退料，或在 AMS 頁面指明其槽位。',
                        "Filament d'un slot inconnu dans la tête. Le retirer à la main ou avec « Tout retirer », ou "
                        'nommer son slot sur la page AMS.',
                        'Filamento de un slot desconocido en el cabezal. Retíralo a mano o con «Retirar todo», o '
                        'indica su slot en la página del AMS.'),
    'af_no_filament': ('Am Sensor des Druckkopfs ist kein Filament. Erst auf der AMS-Seite laden.',
                       'There is no filament at the toolhead sensor. Load it on the AMS page first.',
                       '打印头传感器处没有耗材。请先在 AMS 页面进料。',
                       '列印頭感測器處沒有線材。請先在 AMS 頁面進料。',
                       "Pas de filament au capteur de la tête. Le charger d'abord sur la page AMS.",
                       'No hay filamento en el sensor del cabezal. Cárgalo primero en la página del AMS.'),
    'af_cold': ('Die Düse ist zu kalt. Erst aufheizen.', 'The nozzle is too cold. Heat it first.',
                '喷嘴温度太低。请先加热。', '噴嘴溫度太低。請先加熱。',
                "La buse est trop froide. La chauffer d'abord.", 'La boquilla está demasiado fría. Caliéntala primero.'),
    'af_slot_empty': ('Am AMS leer. Eine neue Spule einlegen.', 'Empty at the AMS. Put a new spool in.',
                      '在 AMS 处为空。请放入新料卷。', '在 AMS 處為空。請放入新料卷。',
                      "Vide à l'AMS. Mettre une nouvelle bobine.", 'Vacío en el AMS. Pon una bobina nueva.'),
    'af_not_homed': ('Der Drucker ist nicht referenziert. Erst alle Achsen referenzieren.',
                     'The printer is not homed. Home all axes first.',
                     '打印机尚未归零。请先将所有轴归零。',
                     '印表機尚未歸零。請先將所有軸歸零。',
                     "L'imprimante n'a pas fait sa prise d'origine. La faire d'abord.",
                     'La impresora no tiene home. Haz home de todos los ejes primero.'),
    # (2026-12-14) arco_ams pauses a print when the AMS port opens again during it (lost power or its cable)
    'af_back': ('Das AMS war während des Drucks weg. Prüfen, ob das Filament am Druckkopf ankommt, dann fortsetzen.',
                'The AMS was gone during the print. Check that the filament reaches the toolhead, then resume.',
                '打印过程中 AMS 曾断开。请检查耗材是否到达打印头，然后继续。',
                '列印過程中 AMS 曾斷開。請檢查線材是否到達列印頭，然後繼續。',
                "L'AMS a été absent pendant l'impression. Vérifier que le filament arrive à la tête, puis reprendre.",
                'El AMS se desconectó durante la impresión. Comprueba que el filamento llega al cabezal y reanuda.'),
}

# asyncio.TimeoutError is the builtin TimeoutError only from Python 3.11 on: both count
TIMEOUTS = tuple({asyncio.TimeoutError, TimeoutError})


def timed_out(err):
    """the call ran into its time limit (Moonraker gone or slow, a step that takes longer): no refusal"""
    return isinstance(err, TIMEOUTS)


def from_ams(text):
    """an error raised by arco_ams itself ("arco_ams: P1: ...")"""
    return bool(RE_FROM_AMS.match((text or '').strip()))


def fail_message(text):
    """the driver's own message without "arco_ams: <command>:", then starting with a capital; others as they are"""
    t = (text or '').strip()
    m = RE_FROM_AMS.match(t)
    if not m:
        return t
    t = RE_FAIL_CMD.sub('', t[m.end():], count=1).strip()
    return t[:1].upper() + t[1:]


def refusal_text(err):
    """the body of a "Command refused" / "start failed" notice: the error without "arco_ams: <command>:", wrapped
    into the confirm page's body and cut with an ellipsis only when it needs more lines than it has. It was cut at
    120 characters (2026-12-13): "... check the cutt", and the sentence saying what to do was gone."""
    return textfit.clip(fail_message(str(err)), CONFIRM_W, textfit.DEFAULT_FONT, CONFIRM_LINES)


def one_line(text, w=JOB_W, font=textfit.DEFAULT_FONT):
    """a result for a one-line place: the text when it fits, else its first sentence, else cut with an ellipsis"""
    text = ' '.join(text.replace('\r', ' ').split())
    if textfit.width(font, text) <= w:
        return text
    m = re.search(r'\.(?=\s|$)|。', text)
    if m and textfit.width(font, text[:m.end()]) <= w:
        return text[:m.end()]
    return textfit.clip(text, w, font, 1)
AMS_SLOTS = 4
MIN_UNLOAD_TEMP = 170               # no unloading below this; we heat first instead
UNLOAD_HEAT = 220                   # target when the nozzle is cold and nothing else is set
AMS_TIMEOUT = 420                   # s for one load / unload (measured: load 34 s + purge, unload 75 s, P5 2026-11-07)
# Loading and unloading by hand heat to the material's processing temperature + 10 (2026-11-16): the
# printer cannot know what is in a slot, so the display asks -- three large buttons on the confirm page, not a
# list, no custom value -- and remembers the answer per slot for the unload. In a print the slicer's temperature
# is used, nothing here. ASA sits with ABS (it prints like ABS, 240-260 C).
TEMP_CHOICES = ((230, 'PLA · TPU'), (250, 'PETG'), (270, 'ABS · ASA · PA'))
# Too soft for the AMS's long feed path (2026-11-27): never offered for a slot. The filament page without an AMS
# keeps them, so the buttons stay one list in one file.
AMS_UNFIT = ('TPU',)
# The owner can change them in a file next to printer.cfg (2026-11-16) -- read every time the question
# opens, written with these defaults when it is missing. Three lines "<temperature> = <materials>".
TEMP_FILE = os.path.expanduser('~/printer_data/config/arcoscreen_filament.cfg')
TEMP_MIN, TEMP_MAX = 170, 300        # arco_ams heats at most to manual_temp_max (300)
TEMP_LABEL_MAX = 24                  # one line on the button in the large label font (Latin letters, digits, °, ·)
TEMP_FILE_TEXT = """\
# Arco Unbound display: temperatures for loading and unloading filament by hand (AMS and filament page).
# Three buttons, one line each:  <temperature in °C> = <materials>      (or in Mainsail / Fluidd: FILAMENT_TEMP)
# Load and unload heat to exactly this temperature -- about 10 °C above the usual printing temperature.
# Changes count the next time the display asks; no restart. Materials: Latin letters, digits, · and / only
# (the button font), at most 24 characters. Delete the file to get the defaults back.
# For an AMS slot the display leaves TPU out of a button: it does not feed through the AMS.
[buttons]
230 = PLA · TPU
250 = PETG
270 = ABS · ASA · PA
"""
# The spool watch (2026-11-23): the display asks for the material the moment a spool goes into an AMS slot,
# not when it is loaded, so the material of every slot is known before anything needs it. A slot that stays empty
# for SLOT_GONE_WAIT forgets its material; a shorter gap is a sensor flicker, not a new spool.
SLOT_GONE_WAIT = 5.0                 # s
# pages the question never covers: dialogs, jobs, the keyboard, set-up and printing pages
SLOT_ASK_NOT = frozenset(('confirm', 'progress', 'filtemp', 'kbd', 'boot', 'printing', 'tune', 'update', 'mcuflash',
                          'setup', 'job', 'wifipw', 'zpick', 'dialog', 'lang', 'country'))
SLOT_LABEL_W = 154                   # px: t_sl<n> is 156 wide (font 4); a material label wider than this is dropped


def temp_choices(path=None):
    """[(temperature, label)] from the owner's file (written with the defaults when missing); bad lines are skipped,
    nothing usable -> the defaults"""
    path = path or TEMP_FILE
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(TEMP_FILE_TEXT)
        except OSError as e:
            log.warning('%s: %s', path, e)
            return list(TEMP_CHOICES)
    # by line, not as an ini file (2026-12-25): two materials with the same temperature are the same key twice there,
    # and all three buttons went back to the defaults
    items, inside = [], False
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line.startswith('['):
                    inside = line == '[buttons]'
                elif inside and '=' in line and line[:1] not in ('#', ';'):
                    key, label = line.split('=', 1)
                    items.append((key, label))
    except (OSError, UnicodeDecodeError) as e:
        log.warning('%s: %s -- the defaults', path, e)
        return list(TEMP_CHOICES)
    out = []
    for key, label in items:
        try:
            t = int(float(key.replace('°C', '').strip()))
        except ValueError:
            log.warning('%s: "%s" is no temperature -- skipped', path, key)
            continue
        if not TEMP_MIN <= t <= TEMP_MAX:
            log.warning('%s: %d °C is outside %d..%d -- skipped', path, t, TEMP_MIN, TEMP_MAX)
            continue
        out.append((t, ' '.join(label.split())[:TEMP_LABEL_MAX]))
    return out[:3] or list(TEMP_CHOICES)


def ams_choices(choices):
    """the buttons as the question for an AMS slot shows them: without the materials the AMS cannot feed
    (AMS_UNFIT). A button that names nothing else keeps its text."""
    out = []
    for t, label in choices:
        parts = [p.strip() for p in label.replace('/', '·').split('·') if p.strip()]
        kept = [p for p in parts if p.upper() not in AMS_UNFIT]
        out.append((t, ' · '.join(kept) if kept and len(kept) < len(parts) else label))
    return out


class CallErrorMixin:
    """the body of a notice for a Moonraker call that raised, for every page (needs msg()). A timeout or a lost
    connection has no message of its own and left the body empty (2026-12-14)."""

    def call_error_text(self, err):
        """fitted into the confirm page's body like refusal_text: a timeout and a lost connection say what happened,
        any other error its own text, and one without any text that it had none, with the error's class name"""
        text = self.call_error_plain(err)
        return textfit.clip(text, CONFIRM_W, textfit.DEFAULT_FONT, CONFIRM_LINES)

    def call_error_plain(self, err):
        """call_error_text before the fit, for places of another size (the AMS page, the progress page)"""
        if timed_out(err):
            return self.msg('call_timeout_b')
        if isinstance(err, ConnectionError):
            return self.msg('call_lost_b')
        text = fail_message(str(err))
        return text or '%s\r%s' % (self.msg('call_nomsg_b'), type(err).__name__)


class AmsMixin(CallErrorMixin):
    def load_choices(self):
        """the owner's load buttons, each at least 10 C above the matching nozzle preset of the temperature page
        (first button PLA, second PETG, third ABS -- the order of both defaults; the owner's rule of 2026-11-29:
        loading is always hotter than printing), never above the heater's limit"""
        out = temp_choices(getattr(self, 'temp_file', None))
        presets = self.temp_presets('n') if hasattr(self, 'temp_presets') else ()
        return [(min(TEMP_MAX, max(t, presets[i] + 10)) if i < len(presets) else t, label)
                for i, (t, label) in enumerate(out)]

    def ams_connected(self):
        return bool(getattr(self, 'ams_obj', None) and self.state.get('arco_ams', {}).get('connected'))

    def ams_usable(self):
        """an AMS a print or a load can use: connected AND answering (2026-12-14). `connected` only says the port is
        open: an AMS switched off with its cable still in keeps it open, and the display offered slots, refused the
        filament page's load and showed "AMS on" for an AMS that never answers. The kit's print start takes such an
        AMS as none. responsive is True while a sequence runs, and False until the first status frame."""
        a = self.state.get('arco_ams', {}) if getattr(self, 'ams_obj', None) else {}
        return bool(self.ams_connected() and a.get('responsive'))

    def ams_mute_for(self):
        """seconds the AMS has been connected but not answering, 0 when it is not so (Home's hint, 2026-12-14). Counted
        only while Klipper is ready: after a restart a working AMS is silent until its first frame, and the time
        starts again then. Asked on every status update and every poll, so it counts on any page."""
        a = self.state.get('arco_ams', {}) if getattr(self, 'ams_obj', None) else {}
        mute = getattr(self, 'klippy', None) == 'ready' and a.get('connected') and not a.get('responsive')
        if not mute:
            self._ams_mute_since = None
            return 0.0
        if getattr(self, '_ams_mute_since', None) is None:
            self._ams_mute_since = clock()
        return clock() - self._ams_mute_since

    def render_ams(self):
        p, a = self.panel, self.state.get('arco_ams', {})
        slots = list(a.get('slots') or [])[:AMS_SLOTS]
        slots += [False] * (AMS_SLOTS - len(slots))
        loaded = a.get('loaded') or 0
        for i in range(AMS_SLOTS):
            mat = self.slot_mat_name(i + 1)
            if loaded == i + 1:
                st = self.msg('a_mat_loaded', mat) if mat else ''
                st = st if st and textfit.width(4, st) <= SLOT_LABEL_W else self.msg('a_loaded')
            elif slots[i]:
                st = self.msg('a_mat_ready', mat) if mat else ''
                st = st if st and textfit.width(4, st) <= SLOT_LABEL_W else self.msg('a_ready')
            else:
                st = self.msg('a_empty')
            p.set('ams.t_sl%d.txt' % (i + 1), st)
        if not self.ams_obj:
            conn = self.msg('a_no_driver')
        elif not a.get('connected'):
            conn = self.msg('a_conn_off')
        elif not a.get('responsive'):
            conn = self.msg('a_conn_mute')
        else:
            conn = self.msg('a_conn_ok', a.get('version') or '?')
        p.set('ams.t_conn.txt', conn)
        present = a.get('filament_present')
        if present:
            # (2026-12-01) no slot known for filament in the head (loaded_unknown, or nothing on record) is said as
            # such: arco_ams refuses loads and changes until it is named or the head is empty
            head = self.msg('a_head_slot', loaded) if loaded else self.msg('a_head_unknown')
        else:
            head = self.msg('a_head_no')
        p.set('ams.t_head.txt', head)
        p.set('ams.t_job.txt', self.ams_job or self.ams_last or self.msg('a_idle'))
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        p.set('ams.p_refill.pic', check + (9 if a.get('refill') else 8))
        p.set('ams.t_refill.txt', self.msg('a_refill'))
        if p.exists('ams', 'b_fil'):                   # display 0.6.8: to the plain filament page (the panel goes)
            p.set('ams.b_fil.txt', self.msg('a_fil_btn'))

    def ams_ready(self, paused_ok=False):
        """the common refusals; True when a job may start. paused_ok: loading and unloading a slot are allowed while
        a print is PAUSED -- after a failed colour change, a broken filament or a clog that is the way out (field
        report, 2026-11-26: it worked from Mainsail, the display refused it as "printing"); arco_ams keeps the AMS
        in the job's work mode then, so the resume draws the filament"""
        paused = self.state.get('print_stats', {}).get('state') == 'paused'
        if not self.ams_obj or not self.state.get('arco_ams', {}).get('connected'):
            self.confirm(self.msg('a_off_t'), self.msg('a_off_b'), yes=False)
        elif not self.ams_usable():
            # (2026-12-14) connected, not answering (switched off, cable in): refused here with the reason, not sent
            # to arco_ams to time out; the filament page loads and unloads without the AMS meanwhile
            self.confirm(self.msg('a_conn_mute'), self.msg('af_no_answer'), yes=False)
        elif paused_ok and paused and self.resume_on_way():
            # (2026-12-14) the print still reads paused while its Resume is on its way: a load or unload went out,
            # waited behind the RESUME and was then refused by arco_ams with its English line, the print running
            self.confirm(self.msg('pr_resuming'), self.msg('pr_busy_b'), yes=False)
        elif self.printing and not (paused_ok and paused):
            # "works while paused" only for the jobs that do (unloading all was refused in a pause with that text)
            self.confirm(self.msg('f_busy_t'), self.msg('a_print_b' if paused_ok else 'busy_print_b'), yes=False)
        elif self.ams_job:
            self.confirm(self.msg('a_busy_t'), self.msg('a_busy_b'), yes=False)
        else:
            return True
        self.confirm_back = 'ams'
        return False

    def resume_on_way(self):
        """a Resume of the print is out (the print pages, ownprint): its call is open or its flight not over"""
        method = 'printer.print.resume'
        on_way = getattr(self, 'pr_toggle_on_way', None)
        return method in (getattr(self, 'pr_sent', None) or ()) or bool(on_way and on_way() == method)

    def ams_event(self, action, arg):
        try:
            slot = int(arg)
        except ValueError:
            slot = 0
        if action == 'open':
            self.render_ams()
        elif action == 'refresh':
            self.spawn(self.ams_refresh())
        elif action == 'extruder':
            pass                                       # the panel opens `filament` itself (display 0.6.8)
        elif action == 'refill':
            if not self.ams_obj:
                self.confirm(self.msg('a_off_t'), self.msg('a_off_b'), yes=False)
                self.confirm_back = 'ams'
                return
            self.spawn(self.ams_refill(not self.state.get('arco_ams', {}).get('refill')))
        elif action in ('load', 'unload') and 1 <= slot <= AMS_SLOTS:
            if not self.ams_ready(paused_ok=True):
                return
            slots = self.state.get('arco_ams', {}).get('slots') or []
            if action == 'load':
                if not (slot <= len(slots) and slots[slot - 1]):
                    self.confirm(self.msg('a_empty_t', slot), self.msg('a_empty_b'), yes=False)
                    self.confirm_back = 'ams'
                    return
                if self.ams_head_unknown():
                    self.ams_ask_head(slot)                # filament in the head, its slot unknown: ask first
                    return
                self.ams_load_go(slot)
            elif self.ams_head_unknown():
                # (2026-12-01) P1 B<n> refuses an unknown slot: the same question first, Yes names the slot
                self.ams_ask_head(slot, 'unload')
            elif slot == self.ams_in_head():
                # the slot in the head: ask, with the box "only into the buffer" (2026-11-23)
                async def unload():
                    park = bool(self.settings.get('ams_park', False))
                    known = self.mat_known(slot)
                    if known:
                        await self.ams_unload(slot, known, park)
                    else:
                        self.mat_ask(slot, 'park' if park else 'unload')
                self.confirm(self.msg('a_unl_t', slot), self.msg('a_unl_b'), action=unload, worm='think',
                             option=('a_park_opt', 'ams_park', False),
                             guard=lambda: self.ams_ready(paused_ok=True))
                self.confirm_back = 'ams'
            else:
                known = self.mat_known(slot)
                if known:
                    self.spawn(self.ams_unload(slot, known))
                else:
                    self.mat_ask(slot, 'unload')
        elif action == 'unall':
            if not self.ams_ready():
                return

            async def unload_all():
                slot = self.state.get('arco_ams', {}).get('loaded') or 1
                known = self.mat_known(slot)
                if known:
                    await self.ams_run('P2 A2 S%d' % known, self.msg('a_unloading_all'), prog=('unall', slot, known))
                else:
                    self.mat_ask(slot, 'unall')

            self.confirm(self.msg('a_unall_t'), self.msg('a_unall_b'), action=unload_all, worm='think',
                         guard=self.ams_ready)
            self.confirm_back = 'ams'

    def ams_load_go(self, slot):
        """load a slot: with the material known straight away, else the material question first"""
        known = self.mat_known(slot)                   # asked when the spool went in (slot_watch)
        if known:
            self.spawn(self.ams_load(slot, known))
        else:
            self.mat_ask(slot, 'load')                 # which material? then P1 T<n> S<temp>

    def ams_head_unknown(self):
        """filament in the head and no slot known for it (arco_ams: loaded_unknown, or nothing on record)"""
        a = self.state.get('arco_ams', {})
        return bool(a.get('filament_present') and not a.get('loaded'))

    def ams_ask_head(self, slot, action='load'):
        """the head sensor sees filament but arco_ams does not know its slot (first install with filament in the
        head, a load by hand past the AMS, a cutter test). A wrong guess feeds the AMS into a full path and jams it,
        so arco_ams refuses every load and change then (2026-12-01). Ask once: is it from this slot? Yes names the
        slot (ARCO_AMS_SET_LOADED) and goes on with the load or unload (action), No points to "Unload all" and sends
        nothing."""
        async def same():
            if not await self.ams_set_head(slot):
                return
            if action == 'load':
                self.ams_load_go(slot)
                return
            known = self.mat_known(slot)
            if known:
                await self.ams_unload(slot, known)
            else:
                self.mat_ask(slot, 'unload')

        async def hint():
            self.confirm(self.msg('a_hq_other_t'), self.msg('a_hq_other_b' if action == 'load' else 'a_hq_other_ub'),
                         yes=False, worm='idea')
            self.confirm_back = 'ams'

        def other():
            # after this the confirm:no handler sends the page back; the notice comes on the next loop turn
            self.spawn(hint())

        self.confirm(self.msg('a_hq_t'), self.msg('a_hq_b', slot), action=same, no=other, worm='think',
                     yes_label=self.msg('a_hq_yes', slot), no_label=self.msg('a_hq_no'),
                     guard=lambda: self.ams_ready(paused_ok=True))
        self.confirm_back = 'ams'

    async def ams_set_head(self, slot):
        """ARCO_AMS_SET_LOADED SLOT=<n>: the owner says which slot the filament in the head is from (2026-12-01). It
        only sets arco_ams's record, nothing moves. False (and a notice) when it did not go through: then the load or
        unload behind it would only be refused."""
        try:
            await self.mr.call('printer.gcode.script', {'script': 'ARCO_AMS_SET_LOADED SLOT=%d' % slot}, timeout=10)
        except Exception as e:
            log.warning('naming AMS slot %d as loaded: %s', slot, e)
            # a timeout said "Error: ?" (2026-12-14)
            self.confirm(self.msg('a_hq_t'), self.msg('a_fail', self.call_error_plain(e)), yes=False)
            self.confirm_back = 'ams'
            return False
        a = self.state.setdefault('arco_ams', {})
        a['loaded'], a['loaded_unknown'] = slot, False       # until the next status update says the same
        return True

    def ams_in_head(self):
        """the slot whose filament is in the head (arco_ams knows it and the toolhead sensor sees it), else 0"""
        a = self.state.get('arco_ams', {})
        return int(a.get('loaded') or 0) if a.get('filament_present') else 0

    async def ams_load(self, slot, t):
        """P1 T<n>; with another slot in the head arco_ams does the change of a print (cut, back into the buffer,
        feed, purge) -- the display only names it so"""
        old = self.ams_in_head()
        if old and old != slot:
            await self.ams_run('P1 T%d S%d' % (slot, t), self.msg('a_swapping', old, slot), prog=('swap', slot, t))
        else:
            await self.ams_run('P1 T%d S%d' % (slot, t), self.msg('a_loading', slot), prog=('load', slot, t))

    async def ams_unload(self, slot, t, park=False):
        """P1 B<n> back onto the spool, or ARCO_AMS_PARK: only into the AMS buffer, the rest into the chute"""
        if park:
            # an extended command: KEY=VALUE ("ARCO_AMS_PARK S250" was refused as malformed, test printer 2026-11-23)
            await self.ams_run('ARCO_AMS_PARK S=%d' % t, self.msg('a_parking', slot), prog=('park', slot, t))
        else:
            await self.ams_run('P1 B%d S%d' % (slot, t), self.msg('a_unloading', slot), prog=('unload', slot, t))

    # ------------------------------------------------------------------ material (processing temperature + 10)
    def mat_known(self, slot):
        """the load temperature of the material in this slot (0 = the filament page), None when not known. The one the
        material's button has now: changed since the slot was asked (2026-12-25, FILAMENT_TEMP or the file), the new one
        counts; a material without a button any more keeps the temperature of its last load"""
        v = (self.settings.get('ams_mat') or {}).get(str(slot))
        if not v or not v[1]:
            return None
        name = self.slot_mat_name(slot)
        now = [t for t, label in self.load_choices() if name and label.split('·')[0].strip() == name]
        return int(now[0] if now else v[1])

    def slot_mat_name(self, slot):
        """the first material of the slot's answer ('PLA · TPU' -> 'PLA') for its label, None when not known"""
        v = (self.settings.get('ams_mat') or {}).get(str(slot))
        if not v or not v[1]:
            return None
        return str(v[0] or '').split('·')[0].strip() or None

    def mat_ask(self, slot, action):
        """ask for the temperature (three buttons) for action load|unload|unall (AMS slot) or fil_load|fil_unload
        (slot 0, the filament page)"""
        self.mat_req = (slot, action)
        self.mat_choices = self.load_choices()
        if slot:
            self.mat_choices = ams_choices(self.mat_choices)
        title = self.msg('l_material', slot) if slot else self.msg('l_material0')
        if self.panel_has('filtemp'):                  # display 0.6.6: a page of its own (2026-11-16)
            self.filtemp_show('mat', 'ams' if slot else 'filament', title)
            return
        choices = [('%d °C' % t, names) for t, names in self.mat_choices]

        async def chosen(i):
            await self.mat_chosen(self.mat_choices[i])

        self.confirm(title, '', yes=False, no_label=self.msg('cf_no'), choices=choices, on_choice=chosen)
        self.confirm_back = 'ams' if slot else 'filament'

    def filtemp_show(self, mode, back, title):
        """the temperature page with self.mat_choices: mode 'mat' (load / unload), 'zt' (the Z offset test asks
        for the material, ownpages.zt_material) or 'slot' (new spools, slot_ask) -- one page, so every question
        looks the same. Only 'slot' shows the slot check boxes (display 0.6.9)."""
        self.filtemp_mode, self.mat_back = mode, back
        p = self.panel
        p.set('filtemp.t_title.txt', title)
        for i in range(3):
            if i < len(self.mat_choices):
                t, names = self.mat_choices[i]
                p.set('filtemp.b_t%d.txt' % (i + 1), '%d °C · %s' % (t, names) if names else '%d °C' % t)
            p.vis('filtemp', 'b_t%d' % (i + 1), i < len(self.mat_choices))
        if self.filtemp_slots_native():
            # the page's preinit hides the row on every load, but the host's desired state is pushed again on
            # entry: a row once shown would come back on the next question unless it is hidden here as well
            self.slot_row(mode == 'slot')
        p.goto('filtemp')

    def filtemp_event(self, action, arg):
        """the temperature page (0.6.6): @filtemp:open|pick <n>|cancel, 0.6.9 also toggle <slot>"""
        mode = getattr(self, 'filtemp_mode', 'mat')
        if mode == 'slot':
            self.slot_event(action, arg)
            return
        if action == 'pick':
            try:
                i = int(arg) - 1
            except ValueError:
                return
            if mode == 'extrude':                      # the same page asks how far to extrude
                if 0 <= i < 3:
                    self.extrude_chosen(i)
                return
            if 0 <= i < len(getattr(self, 'mat_choices', [])):
                if mode == 'zt':
                    self.spawn(self.zt_mat_chosen(self.mat_choices[i]))
                else:
                    self.spawn(self.mat_chosen(self.mat_choices[i]))
        elif action == 'cancel':
            if mode == 'zt':
                self.zt_mat_cancel()
                return
            self.panel.goto(getattr(self, 'mat_back', 'ams'))

    async def mat_chosen(self, choice):
        slot, action = getattr(self, 'mat_req', (0, 'fil_load'))
        t, names = choice
        mats = dict(self.settings.get('ams_mat') or {})
        mats[str(slot)] = [names, t]
        self.settings.set('ams_mat', mats)
        if slot:
            self.slot_answered([slot])                 # answered here: no new-spool question for it any more
        log.info('temperature for %s %s: %d C (%s)', action, slot or 'filament page', t, names)
        # no page change here: the progress page opens right on the confirm page (a detour over the AMS page made the
        # panel's late page reports flip the host back and forth -- the progress page flickered, test printer 2026-11-16)
        if action.startswith('fil_'):
            await self.fil_start(action[4:], 'M109 S%d\n' % t, t)
            return
        if action == 'load':
            await self.ams_load(slot, t)
        elif action in ('unload', 'park'):
            await self.ams_unload(slot, t, park=action == 'park')
        elif action == 'unall':
            await self.ams_run('P2 A2 S%d' % t, self.msg('a_unloading_all'), prog=('unall', slot, t))

    # ------------------------------------------------------------------ the spool watch: ask when a spool goes in
    # A spool that goes into a slot (its sensor from empty to filament) is queued; the question opens as soon as
    # nothing else is going on, one page for every queued slot (display 0.6.9: a row of slot check boxes, one
    # material for all ticked slots), slot by slot on an older display. Cancel puts the question off: those slots
    # are asked at load time, as before. State: prev = the last view of the sensors (None = no baseline yet), queue
    # = slots waiting for the question, gone = {slot: time it went empty}, ticked = the slots a pick applies to,
    # open = the question is on the temperature page, back = where it returns to.
    def spools(self):
        sp = getattr(self, '_spools', None)
        if sp is None:
            sp = self._spools = {'prev': None, 'queue': [], 'gone': {}, 'ticked': set(), 'open': False,
                                 'back': 'home'}
        return sp

    def slot_view(self):
        """the four slot sensors while the AMS is connected and answering, else None: a lost AMS reports every slot
        empty, which says nothing about the spools"""
        a = (self.state.get('arco_ams') or {}) if getattr(self, 'ams_obj', None) else {}
        slots = a.get('slots')
        if not (a.get('connected') and a.get('responsive') and isinstance(slots, (list, tuple))):
            return None
        view = [bool(v) for v in list(slots)[:AMS_SLOTS]]
        return view + [False] * (AMS_SLOTS - len(view))

    def slot_watch(self):
        """every status update (OwnScreen.merge): new spools are queued, a slot empty for SLOT_GONE_WAIT forgets its
        material, then the question opens when nothing else is going on"""
        sp = self.spools()
        now = self.slot_view()
        if now is None:
            sp['prev'], sp['gone'] = None, {}         # the next view is a new baseline; nothing is forgotten
            self.slot_ask_stale()
            return
        prev, sp['prev'] = sp['prev'], now
        t = clock()
        changed = False
        if prev is not None and not self.ams_job:     # a load / unload moves filament past the sensors
            for i in range(AMS_SLOTS):
                n = i + 1
                if now[i] and not prev[i]:
                    # back within SLOT_GONE_WAIT with a known material: the sensor flickered, the spool is the same
                    flicker = n in sp['gone'] and self.mat_known(n)
                    sp['gone'].pop(n, None)
                    # (2026-12-08) A spool put in during a print (running or paused) is the same material as the
                    # one before in that slot: a spool that ran out is replaced with the same filament, and the
                    # question after the print asked for what was already known. Only a slot without a known
                    # material is asked about.
                    same = self.printing and self.mat_known(n) is not None
                    if same and not flicker:
                        log.info('spool changed in AMS slot %d during the print: it keeps %s', n,
                                 self.slot_mat_name(n) or '%d C' % self.mat_known(n))
                    elif not flicker and n not in sp['queue']:
                        sp['queue'] = sorted(sp['queue'] + [n])
                        log.info('new spool in AMS slot %d', n)
                        # Whatever was known for this slot belongs to the spool before (2026-11-27). It is
                        # forgotten when a slot stays empty, but a spool taken out while a load or unload ran
                        # was never seen leaving: the slot kept the old material, and a load before the
                        # question was answered heated the new spool to the old one's temperature.
                        if self.mat_known(n) is not None:
                            self.slot_drop_material(n)
                        if self.slot_asking() and self.filtemp_slots_native():
                            sp['ticked'].add(n)          # put in while the question is up: on the same page
                    changed = True
                elif prev[i] and not now[i]:
                    sp['gone'][n] = t
                    sp['ticked'].discard(n)
                    changed = True
        for n, since in list(sp['gone'].items()):
            if now[n - 1]:
                del sp['gone'][n]                       # back again (during a job): nothing to forget
            elif t - since >= SLOT_GONE_WAIT and not self.printing:
                # in a print the material is kept for the spool that comes next (2026-12-08); a slot still empty
                # when the print is over forgets it then
                del sp['gone'][n]
                self.slot_forget(n)
                changed = True
        if changed and self.slot_asking():
            self.slot_ask_refresh()
        self.slot_ask_tick(now)

    def slot_drop_material(self, n):
        """the material of slot n is no longer known, here and in Klipper; the slot stays in the queue"""
        mats = dict(self.settings.get('ams_mat') or {})
        if mats.pop(str(n), None) is not None:
            self.settings.set('ams_mat', mats)
        if self.klippy == 'ready':
            self.spawn(self.slot_save_temp([n], 0))

    def slot_forget(self, n):
        """the spool is out: its material is no longer known, here and in Klipper (arco_ams_temp<n> = 0)"""
        sp = self.spools()
        mats = dict(self.settings.get('ams_mat') or {})
        if mats.pop(str(n), None) is not None:
            self.settings.set('ams_mat', mats)
        if n in sp['queue']:
            sp['queue'].remove(n)
        log.info('AMS slot %d empty for %.0f s: its material is forgotten', n, SLOT_GONE_WAIT)
        if self.klippy == 'ready':
            self.spawn(self.slot_save_temp([n], 0))
        if self.panel.current_page == 'ams':
            self.render_ams()

    async def slot_save_temp(self, slots, t):
        """Klipper's memory of the slots (save_variables arco_ams_temp<n>, 0 = not known): the macros and the Z offset
        test read it"""
        for n in slots:
            try:
                await self.mr.call('printer.gcode.script',
                                   {'script': 'SAVE_VARIABLE VARIABLE=arco_ams_temp%d VALUE=%d' % (n, t)}, timeout=10)
            except Exception as e:
                log.warning('saving the temperature of AMS slot %d: %s', n, e)

    def slot_answered(self, slots):
        sp = self.spools()
        sp['queue'] = [n for n in sp['queue'] if n not in slots]
        sp['ticked'] -= set(slots)

    def slot_asking(self):
        """the question is on the panel, or under the screensaver or a host dialog (both go back to it)"""
        sp = self.spools()
        return bool(sp['open'] and getattr(self, 'filtemp_mode', None) == 'slot'
                    and self.panel.current_page in ('filtemp', 'saver', 'confirm'))

    def slot_ask_stale(self):
        """the page was left some other way (a dialog, another question, a print): the question is over; the queue
        stays, so it opens again when nothing else is going on"""
        if self.spools()['open'] and not self.slot_asking():
            self.slot_ask_end()

    def slot_ask_end(self):
        self.spools()['open'] = False
        if self.filtemp_slots_native():
            self.slot_row(False)

    def slot_busy(self):
        page = self.panel.current_page
        # A PAUSED print does not hold the question back (2026-11-27): a pause is when a spool is changed, and the
        # load that follows needs the material. Only a print that is running does.
        running = self.printing and not getattr(self, 'print_paused', False)
        return bool(running or self.ams_job or getattr(self, 'calib_job', None) or getattr(self, 'zt_run', False)
                    or getattr(self, 'fil_prog', None) or self.klippy != 'ready' or page is None
                    or page in SLOT_ASK_NOT)

    def slot_ask_tick(self, now):
        sp = self.spools()
        self.slot_ask_stale()
        if not sp['queue'] or self.slot_asking() or self.slot_busy():
            return
        ready = [n for n in sp['queue'] if now[n - 1]]
        if not ready:
            return                                      # only slots that went empty again: their forget is due
        back = self.panel.current_page
        if back == 'saver':
            self.wake_saver()
            back = 'home'
        self.slot_ask(ready, back)

    def slot_title(self, slots):
        return self.msg('sw_new_t1', slots[0]) if len(slots) == 1 else self.msg('sw_new_t')

    def slot_ask(self, ready, back):
        sp = self.spools()
        native = self.filtemp_slots_native()
        sp['back'], sp['ticked'] = back, set(ready) if native else {ready[0]}
        self.mat_choices = ams_choices(self.load_choices())
        title = self.slot_title(ready if native else ready[:1])
        if self.panel_has('filtemp'):
            sp['open'] = True
            self.filtemp_show('slot', back, title)
            return

        async def chosen(i):                            # display before 0.6.6: the buttons on the confirm page
            self.slot_mat_chosen(self.mat_choices[i])
        self.confirm(title, '', yes=False, no=lambda: self.slot_cancel(go=False), no_label=self.msg('cf_no'),
                     choices=[('%d °C' % t, names) for t, names in self.mat_choices], on_choice=chosen)
        self.confirm_back = back

    def slot_row(self, show):
        """the slot check boxes (display 0.6.9): ticked = the pick applies to it; a slot without a spool is greyed"""
        p, sp = self.panel, self.spools()
        now = self.slot_view() or [False] * AMS_SLOTS
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        for n in range(1, AMS_SLOTS + 1):
            if show:
                p.set('filtemp.t_c%d.txt' % n, str(n))
                p.set('filtemp.t_c%d.pco' % n, self.colour('text' if now[n - 1] else 'muted'))
                p.set('filtemp.p_c%d.pic' % n, check + (9 if n in sp['ticked'] else 8))
            p.vis('filtemp', 'p_c%d' % n, show)
            p.vis('filtemp', 't_c%d' % n, show)

    def slot_ask_refresh(self):
        """a slot changed while the question is up: the boxes and the title follow; nothing left to ask -> close"""
        sp = self.spools()
        now = self.slot_view() or [False] * AMS_SLOTS
        ready = [n for n in sp['queue'] if now[n - 1]]
        if not sp['ticked'] and not ready:
            self.slot_next()
        elif self.filtemp_slots_native():
            self.panel.set('filtemp.t_title.txt', self.slot_title(ready or sorted(sp['ticked'])))
            self.slot_row(True)
        elif not sp['ticked']:
            self.slot_next()                            # the slot asked about went empty: the next one

    def slot_event(self, action, arg):
        """@filtemp:toggle <slot>|pick <n>|cancel while the page asks for new spools"""
        sp = self.spools()
        if not sp['open']:
            if action in ('pick', 'cancel'):
                self.panel.goto(sp['back'] or 'home')
            return
        if action == 'toggle':
            try:
                n = int(arg)
            except ValueError:
                return
            now = self.slot_view() or [False] * AMS_SLOTS
            if self.filtemp_slots_native() and 1 <= n <= AMS_SLOTS and now[n - 1]:
                sp['ticked'] ^= {n}
                self.slot_row(True)
        elif action == 'pick':
            try:
                i = int(arg) - 1
            except ValueError:
                return
            if 0 <= i < len(getattr(self, 'mat_choices', [])):
                self.slot_mat_chosen(self.mat_choices[i])
        elif action == 'cancel':
            self.slot_cancel()

    def slot_mat_chosen(self, choice):
        """one material for every ticked slot, kept here and in Klipper; then the slots still waiting, or back"""
        sp = self.spools()
        t, names = choice
        slots = sorted(sp['ticked'])
        if not slots and self.filtemp_slots_native():
            return                                      # nothing ticked: the pick waits for a slot
        if slots:
            mats = dict(self.settings.get('ams_mat') or {})
            for n in slots:
                mats[str(n)] = [names, t]
            self.settings.set('ams_mat', mats)
            log.info('new spool in AMS slot %s: %s (load %d C)', ', '.join(map(str, slots)), names, t)
            self.spawn(self.slot_save_temp(slots, t))
            self.slot_answered(slots)
        self.slot_next()

    def slot_next(self):
        sp = self.spools()
        now = self.slot_view() or [False] * AMS_SLOTS
        ready = [n for n in sp['queue'] if now[n - 1]]
        if ready:
            self.slot_ask(ready, sp['back'])
            return
        self.slot_ask_end()
        self.panel.goto(sp['back'] or 'home')

    def slot_cancel(self, go=True):
        """Cancel: no question for these spools now; they stay unknown and are asked at load time"""
        sp = self.spools()
        if sp['queue']:
            log.info('new spool question put off for AMS slot %s', ', '.join(map(str, sp['queue'])))
        sp['queue'], sp['ticked'] = [], set()
        self.slot_ask_end()
        if go:
            self.panel.goto(sp['back'] or 'home')

    def heat_first(self):
        """unloading cuts and pulls the filament: only with a hot nozzle"""
        ex = self.state.get('extruder', {})
        if (ex.get('temperature') or 0) >= MIN_UNLOAD_TEMP:
            return ''
        target = ex.get('target') or 0
        return 'M109 S%d\n' % (target if target >= MIN_UNLOAD_TEMP else UNLOAD_HEAT)

    AMS_PAUSED_OK = ('load', 'swap', 'unload', 'park')     # the jobs of one slot: also while a print is paused

    async def ams_run(self, script, label, prog=None):
        """one AMS job; prog=(kind, slot, temperature) shows the progress page while it runs (job_show).

        The refusals of ams_ready are asked once more right here, where the command goes out: between the tap and
        this line a question may have stood (unload slot n?, which material?), and a print that was paused then can
        run again now -- P1 B<n> cut the filament in the running print (audit 2026-11-26)"""
        if not self.ams_ready(paused_ok=bool(prog) and prog[0] in self.AMS_PAUSED_OK):
            return
        self.ams_job, self.ams_last = label, None
        self.render_ams()
        if prog:
            self.job_begin(prog[0], prog[1], prog[2], back='ams')
        before = self.fail_seq_now()
        ok, line = True, None
        try:
            err = ''
            try:
                await self.mr.call('printer.gcode.script', {'script': script}, timeout=AMS_TIMEOUT)
            except Exception as e:
                log.warning('AMS job %r: %s', script, e)
                ok, err = False, str(e).strip()
                if not err or timed_out(e) or isinstance(e, ConnectionError):
                    err = ' '.join(self.call_error_plain(e).split())     # not "Error: ?" (2026-12-14)
            # the status after the job, asked once (the AMS page shows it): its failure says why. In a PAUSED print
            # a failed sequence pauses instead of raising (arco_ams), so the call came back fine and only the new
            # fail_seq of this command tells (2026-11-27)
            fail = await self.fail_after(before, wait=not ok and from_ams(err))
            if fail and ok and fail['cmd'] != script.split()[0]:
                fail = None                              # a late report of something else, not this job
            if fail or not ok:
                ok, line = False, self.fail_line(fail, err)
                self.fail_seen(fail)
                self.signal('error')
            self.ams_last = self.msg('a_done') if ok else one_line(line)
        finally:
            self.ams_job = None
            if prog:
                self.job_finish(ok, text=line)
        self.render_ams()

    # ------------------------------------------------------------------ progress of a load / unload
    # The phases come from the markers arco_ams prints anyway (+Zero homing, +P1Tn feed, "purge", +Cut, ...); while
    # the nozzle heats the bar follows its temperature. The filament page (no AMS, no markers) switches from heating
    # to moving when the nozzle is within JOB_NEAR of the target.
    JOB_MARKS = (('+Zero:0', 'home'), ('+Zero:1', 'heat'), ('+P1Tn:0', 'feed'), ('arco_ams: purge', 'purge'),
                 ('+Cut:0', 'cut'), ('+Cut:1', 'back'))
    JOB_SPAN = {'load': {'heat': (0.0, 0.35), 'home': (0.05, 0.05), 'feed': (0.4, 0.4), 'purge': (0.65, 0.65)},
                'unload': {'heat': (0.0, 0.4), 'home': (0.05, 0.05), 'cut': (0.5, 0.5), 'back': (0.7, 0.7)},
                # the change at idle (swap) and the park: cut first, then the purge at the chute
                'swap': {'heat': (0.0, 0.3), 'home': (0.05, 0.05), 'cut': (0.35, 0.35), 'back': (0.45, 0.45),
                         'feed': (0.55, 0.55), 'purge': (0.7, 0.7)},
                'park': {'heat': (0.0, 0.4), 'home': (0.05, 0.05), 'cut': (0.5, 0.5), 'back': (0.6, 0.6),
                         'purge': (0.8, 0.8)}}
    JOB_NEAR = 3

    def job_begin(self, kind, slot, target, back):
        ex = self.state.get('extruder', {})
        self.fil_prog = {'kind': kind, 'slot': slot, 'target': target, 'phase': 'heat',
                    'from': ex.get('temperature') or 0.0, 'back': back}
        self.prog_start()
        self.job_show()

    def job_title(self):
        j = self.fil_prog
        return self.msg('pj_%s_t' % j['kind'], j['slot']) if j['kind'] in ('load', 'unload', 'swap', 'park') else \
            self.msg('pj_%s_t' % j['kind'])

    def job_show(self, done=False, line=None):
        j = getattr(self, 'fil_prog', None)
        if not j:
            return
        span = self.JOB_SPAN[j['kind'] if j['kind'] in ('swap', 'park') else
                             'load' if j['kind'] in ('load', 'fil_load') else 'unload']
        phase = j['phase']
        if line is None:
            if phase == 'heat':
                now = self.state.get('extruder', {}).get('temperature') or 0.0
                line = self.msg('pj_heat', j['target'], now)
                lo, hi = span['heat']
                rng = max(1.0, j['target'] - j['from'])
                frac = lo + (hi - lo) * max(0.0, min(1.0, (now - j['from']) / rng))
            else:
                line = self.msg('pj_' + phase)
                frac = span.get(phase, (0.5, 0.5))[0]
        else:
            frac = 1.0 if done else None
        self.prog_show(self.job_title(), line, frac, back=j['back'], done=done)

    def job_response(self, text):
        j = getattr(self, 'fil_prog', None)
        if not j:
            return
        for mark, phase in self.JOB_MARKS:
            if text.startswith(mark) and phase != j['phase']:
                j['phase'] = phase
                self.job_show()
                return

    def job_temp(self):
        """the nozzle temperature changed: the heating line follows it; the filament page has no markers"""
        j = getattr(self, 'fil_prog', None)
        if not j or j['phase'] != 'heat':
            return
        now = self.state.get('extruder', {}).get('temperature') or 0.0
        if j['kind'].startswith('fil_') and now >= j['target'] - self.JOB_NEAR:
            j['phase'] = 'feed' if j['kind'] == 'fil_load' else 'back'
        self.job_show()

    def job_finish(self, ok, err='', text=None):
        """the end of a job on its progress page; text: the failure as it should stand (fail_line), else "Error: err".
        Wrapped into the status line's three lines, not cut at 60 characters (the advice came at the end)"""
        if not getattr(self, 'fil_prog', None):
            return
        line = self.msg('pj_done') if ok else textfit.clip(text or self.msg('a_fail', err), PROG_W,
                                                           textfit.DEFAULT_FONT, PROG_LINES)
        self.job_show(done=True, line=line)
        back = self.fil_prog['back']
        self.fil_prog = None
        self.prog_end(close_to=back if ok else None)       # "Done." closes by itself, an error stays

    async def ams_refill(self, on):
        try:
            await self.mr.call('printer.gcode.script', {'script': 'ARCO_AMS_REFILL ENABLE=%d' % int(on)})
            self.ams_last = self.msg('a_refill_on' if on else 'a_refill_off')
        except Exception as e:
            log.warning('auto refill: %s', e)
            self.ams_last = one_line(self.msg('a_fail', self.call_error_plain(e)))
        await self.ams_refresh()

    # ------------------------------------------------------------------ why a sequence failed (2026-11-27)
    # arco_ams reports its last failure in its status (FAIL_FIELDS); the display says it in a sentence of its own
    # with what to do, instead of the driver's English message cut at 60 characters.
    def fail_seq_now(self):
        try:
            return int((self.state.get('arco_ams') or {}).get('fail_seq') or 0)
        except (TypeError, ValueError):
            return 0

    def fail_new(self, seen):
        """the last failure when fail_seq is not `seen` any more (None: not known, nothing counts), else None"""
        a = self.state.get('arco_ams') or {}
        if seen is None or not getattr(self, 'ams_obj', None) or a.get('fail_seq') is None:
            return None
        seq = self.fail_seq_now()
        if seq == seen:
            return None
        try:
            slot = max(0, int(a.get('fail_slot') or 0))
        except (TypeError, ValueError):
            slot = 0
        return {'seq': seq, 'key': str(a.get('fail_key') or 'other'), 'slot': slot,
                'code': str(a.get('fail_code') or '').strip(), 'cmd': str(a.get('fail_cmd') or '').strip()}

    def fail_seen(self, fail=None):
        """the failure has been shown: the pause dialog of the print does not show it again (ownprint.pause_dialog)"""
        if getattr(self, 'ams_obj', None):
            self.pr_fail_seen = self.fail_seq_now()

    def fail_sentence(self, fail):
        """the translated sentence for a failure, with its slot; None for the keys without one (gcode, other)"""
        key = (fail or {}).get('key')
        if key not in FAIL_KEYS:
            return None
        if key == 'ams_pause':
            code = fail.get('code', '').lower()
            text = self.msg(FAIL_PAUSE[code]) if code in FAIL_PAUSE else self.msg('af_pause', code or '?')
        else:
            text = self.msg('af_' + key)
        return self.msg('af_slot', fail['slot'], text) if fail.get('slot') else text

    def fail_line(self, fail, err=''):
        """what a failed job shows: the sentence, else the driver's message without its "arco_ams: <cmd>:"
        (the last such line in the console when the call itself raised nothing)"""
        text = self.fail_sentence(fail)
        if text:
            return text
        if not err and fail:
            err = self.fail_console(fail)
        return self.msg('a_fail', fail_message(err) or '?')

    def fail_console(self, fail):
        """the console line arco_ams wrote for this failure ("!! arco_ams: T1: ..."), '' when there is none"""
        line = getattr(self, 'ams_fail_line', '') or ''
        cmd = (fail or {}).get('cmd')
        return line if cmd and fail_message(line) and ('arco_ams: %s:' % cmd) in line else ''

    async def fail_after(self, before, wait=False):
        """the failure a job brought (fail_seq moved on from `before`), None without one. Klipper is asked once; when
        that gives no fail_seq and wait is set (the error came from arco_ams), the status updates are waited for up
        to FAIL_WAIT -- in small sleeps, the event loop runs on"""
        if not getattr(self, 'ams_obj', None):
            return None
        answered = False
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {self.ams_obj: AMS_FIELDS}})
            status = (res or {}).get('status', {}) or {}
            answered = 'fail_seq' in (status.get(self.ams_obj) or {})
            self.merge(status)
        except Exception as e:
            log.warning('AMS status: %s', e)
        fail = self.fail_new(before)
        end = time.monotonic() + (FAIL_WAIT if wait and not answered else 0.0)
        while fail is None and time.monotonic() < end:
            await asyncio.sleep(FAIL_STEP)
            fail = self.fail_new(before)
        return fail

    async def ams_refresh(self):
        if self.ams_obj:
            try:
                res = await self.mr.call('printer.objects.query', {'objects': {self.ams_obj: AMS_FIELDS}})
                self.merge(res.get('status', {}))
            except Exception as e:
                log.warning('AMS status: %s', e)
        self.render_ams()
