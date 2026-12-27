# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Flashing the MCUs from the display (mixin for ownpanel.OwnScreen), pages `mcuflash` and `mcuhelp` (display 0.6.2).

2026-11-13: the MCU flash runs after the display, is started on the display, and everything the owner does by
hand is shown there -- above all the one-time Katapult bootloader on the toolhead (open the toolhead, hold BOOT, tap
RESET, let go). One MCU after the other, never two at once; the SSH menu (`unbound` -> 1) stays the other way in.

The work is scripts/flash_mcus.sh in its display mode (`--ui display`): this mixin starts it, reads its "::" lines
(start / step / result / ask / katapult / powercycle / finished / fail) and answers its questions with "yes" / "no" on
stdin. The page `mcuflash` lists the three MCUs (main board F407, toolhead F103, host MCU) with the version on the MCU
and Klipper's, ticks those that do not match, and shows the running step; `mcuhelp` is the page for the owner's
hands: the toolhead photo (the host plays the button sequence on it) with the steps, or the steps alone.

What outlives a power-cycle is kept in <state dir>/mcuflash.json:
  opening     the toolhead has to be opened first (power off): after the power-on the page comes back with the same
              selection and installs Katapult on the way (--install-katapult)
  powercycle  written, waiting for the power-cycle: after it the page checks every MCU against Klipper and shows
              the result; the stage stays until that check succeeds (a new boot alone does not end it)
  running     a flash in its own scope (SCOPE) is under way: the selection, the results and whether the toolhead
              was opened, as far as the "::" lines have told; read by a display service started meanwhile
Beside it, <state dir>/f103-flash.state (the scripts' own): the toolhead was erased and has no firmware yet; the
start offers the toolhead flash again, since no power-cycle brings it back.

Where it comes from: Klipper's trouble dialog when its message is an MCU one (not while a fresh install's first start
still runs: display flash and setup come first), and the power list (More -> Power -> MCU firmware).

Events:  @mcuflash:open (the page's preinit) | @mcu:row <n> | all | go | back      @mcuhelp:open | yes | no
"""
import asyncio
import json
import logging
import os
import re

from . import own_hmi, ownsystem
from .settings import sync_dir

log = logging.getLogger('arcoscreen.ownmcu')

PICS = own_hmi.PICTURES
ROWS = PICS.get('mcuflash_rows', 3)
KIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(KIT_DIR, 'scripts', 'flash_mcus.sh')
# a kit release that wants the MCUs flashed after the update writes a new id here (docs/MCU-FLASH.md, "Releases")
REQUEST_FILE = os.path.join(KIT_DIR, 'firmware', 'mcu', 'FLASH-REQUEST')
# written by scripts/install-katapult.sh before the toolhead's mass erase, removed by flash_mcus.sh once the Klipper
# firmware is on it: an empty toolhead, which only the toolhead flash brings back (2026-11-30)
F103_STATE = 'f103-flash.state'
# the three MCUs in the order the script flashes them; the Klipper object names of the kit's printer_MCU.cfg
MCUS = (('f407', ('mcu',)), ('f103', ('mcu MKS_THR',)), ('host', ('mcu rpi', 'mcu host')))
# Klipper's words for "the MCU firmware does not fit" (or is not there at all, e.g. the factory firmware of a fresh
# install, which never answers Klipper)
MCU_TROUBLE = re.compile(r"Unable to connect|Command format mismatch|MCU Protocol error|mcu '[^']*':.*version|"
                         r"older version of the firmware|recompiling and flashing", re.I)
VERIFY_WAIT = 120                    # s after the power-on for Klipper to come up before the MCUs are checked
OLD_DELAY, OLD_RETRY, OLD_TRIES = 30.0, 60.0, 30   # older MCUs: first look 30 s after ready, then wait up to 30 min
                                                   # for a quiet moment (no print, no dialog, no screensaver)
ANIM = ((0, 1.2), (1, 0.8), (2, 0.6), (3, 1.4))   # button sequence: (frame after the board photo, seconds)
# share of an MCU's bar for each step the script reports
# The flash runs in a transient scope of the user manager, not in arcoscreen.service's cgroup: a stop or restart of
# the display service (KillMode=control-group) would otherwise SIGTERM the script and dfu-util / flashtool /
# stm32flash in the middle of writing an MCU. In its own scope the write in progress finishes; with the display gone
# the script ends at its next "::" line (SIGPIPE, its trap) -- between steps, never inside a write. Needs the user
# D-Bus (systemd-run --user); without it the flash starts as before, as a plain child.
# The scope has a fixed name: a display service started while a flash still runs finds it there
# (`systemctl --user is-active`), says so on the panel and waits for its end (mcu_bg_watch). The flash writes
# stage "running" with what it has heard so far into mcuflash.json; that is all a new service knows of it.
SCOPE_UNIT = 'arco-mcuflash.scope'
SCOPE = ['systemd-run', '--user', '--scope', '--quiet', '--collect', '--unit=arco-mcuflash',
         '--description=Arco Unbound MCU flash']
SCOPE_POLL = 5.0                     # s between two looks at a flash found running at the start
SCOPE_FREE = (10, 0.3)               # after the test run with `true`: looks (s apart) until that scope is gone
STEP_SHARE = {'probe': 0.0, 'build': 0.1, 'katapult-build': 0.3, 'katapult-erase': 0.45, 'katapult-write': 0.55,
              'flash': 0.6}
# The one lock every MCU flash holds for its whole run (flash_mcus.sh, install-katapult.sh, the way back to Buster), in
# the order the scripts try them. Looked at so that a flash started over SSH, or one still running in its scope after a
# restart of this service, keeps the display from rebooting, shutting down or flashing under it (2026-12-14).
MCU_LOCKS = ('/run/lock/arco-mcuflash.lock', '/tmp/arco-mcuflash.lock')
# "result <mcu> fail <why>" lines whose why has a sentence of its own (mcu_fail_<why>), shown after the run or on the
# power-cycle page (2026-12-14: build and partial added)
WHY_NOTES = {'f407': ('unreachable', 'ambiguous', 'build', 'write'), 'f103': ('partial', 'build'), 'host': ('build',)}
# a why whose sentence belongs to one MCU only: the main board's failed write may be half done (2026-12-14); the
# toolhead's "fail write" means Katapult never took the connection and has no sentence
WHY_KEY = {('f407', 'write'): 'mcu_fail_f407-write'}
# the notes that say "flash this board again before switching off" (2026-12-14): first on the power-cycle page, under
# a title of their own, and after a run that wrote nothing else they are shown at once -- the script leaves Klipper
# stopped then, and waiting for it only delayed the notice by two minutes. mcu_partial_info is the toolhead's record
# of an earlier run's broken-off write (the script's last lines put it first as well).
REFLASH_KEYS = ('mcu_fail_f407-write', 'mcu_fail_partial', 'mcu_partial_info')
# "::fail <reason>" lines whose own sentence already says the toolhead is empty: no second note for it
TOOLHEAD_SAID = ('katapult-erase', 'katapult-write', 'katapult-silent')
# the script's questions -> the help page shown for them; reset-twice since 2026-12-14 (flash_mcus.sh, F103 write)
HELP_KIND = {'katapult-open': 'open', 'katapult-buttons': 'buttons', 'reset-once': 'reset', 'reset-twice': 'reset2'}


def mcu_lock_held(paths=None):
    """True while a process holds the MCU flash lock. The file is opened read-only, as the scripts open one that is
    not theirs (fs.protected_regular), and only a shared lock is tried and dropped again at once: it fails exactly
    while a flash holds its exclusive one. No file, no flock here (not Linux), any other error: False."""
    try:
        import fcntl
    except ImportError:
        return False
    for path in paths or MCU_LOCKS:
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            continue
        finally:
            os.close(fd)                     # closing drops a lock taken here as well
    return False

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'mcu_f407': ('Hauptplatine (F407)', 'Main board (F407)', '主板 (F407)', '主機板 (F407)', 'Carte mère (F407)',
                 'Placa base (F407)'),
    'mcu_f103': ('Werkzeugkopf (F103)', 'Toolhead (F103)', '打印头 (F103)', '列印頭 (F103)', 'Tête (F103)',
                 'Cabezal (F103)'),
    'mcu_host': ('Host-MCU (Linux)', 'Host MCU (Linux)', '主机 MCU (Linux)', '主機 MCU (Linux)', 'MCU hôte (Linux)',
                 'MCU host (Linux)'),
    'mcu_st_ok': ('passt zu Klipper', 'matches Klipper', '与 Klipper 一致', '與 Klipper 一致', 'conforme à Klipper',
                  'coincide con Klipper'),
    # another version from v0.13 on: works, an update is recommended (no warning colour)
    'mcu_st_old': ('andere Version', 'other version', '版本不同', '版本不同', 'autre version', 'otra versión'),
    # below v0.13: has to be flashed
    'mcu_st_too_old': ('zu alt', 'too old', '版本过旧', '版本過舊', 'trop ancien', 'demasiado antiguo'),
    'mcu_st_unknown': ('nicht erreichbar', 'not reachable', '无法连接', '無法連線', 'injoignable', 'no accesible'),
    'mcu_r_wait': ('wartet', 'waiting', '等待中', '等待中', 'en attente', 'en espera'),
    'mcu_r_probe': ('Bootloader prüfen …', 'checking bootloader …', '检查引导程序 …', '檢查開機程式 …',
                    'test du bootloader …', 'comprobando bootloader …'),
    'mcu_r_build': ('wird gebaut …', 'building …', '正在编译 …', '正在編譯 …', 'compilation …', 'compilando …'),
    'mcu_r_katapult': ('Bootloader …', 'bootloader …', '引导程序 …', '開機程式 …', 'bootloader …', 'bootloader …'),
    'mcu_r_flash': ('wird geschrieben …', 'writing …', '正在写入 …', '正在寫入 …', 'écriture …', 'escribiendo …'),
    'mcu_r_ok': ('geschrieben', 'written', '已写入', '已寫入', 'écrit', 'escrito'),
    'mcu_r_fail': ('Fehler', 'failed', '失败', '失敗', 'échec', 'error'),
    'mcu_r_open': ('Kopf öffnen', 'open the head', '需打开打印头', '需打開列印頭', 'ouvrir la tête', 'abrir cabezal'),
    'mcu_r_done': ('fertig', 'done', '完成', '完成', 'terminé', 'listo'),     # cjk24 has no check mark
    'mcu_r_bad': ('passt nicht', 'does not match', '不一致', '不一致', 'non conforme', 'no coincide'),
    'mcu_hint': ('%d ausgewählt · wird nacheinander geflasht', '%d selected · flashed one after the other',
                 '已选 %d 项 · 依次刷写', '已選 %d 項 · 依序燒錄', "%d choisi(s) · flashés l'un après l'autre",
                 '%d elegido(s) · se flashean uno tras otro'),
    'mcu_all_ok': ('Alle MCUs passen zu Klipper %s.', 'All MCUs match Klipper %s.', '所有 MCU 均与 Klipper %s 一致。',
                   '所有 MCU 均與 Klipper %s 一致。', 'Tous les MCU sont conformes à Klipper %s.',
                   'Todos los MCU coinciden con Klipper %s.'),
    'mcu_differs': ('Der Drucker läuft. Aktualisieren auf Klipper %s wird empfohlen.',
                    'The printer works. Updating to Klipper %s is recommended.',
                    '打印机可正常运行。建议更新到 Klipper %s。', '印表機可正常運作。建議更新到 Klipper %s。',
                    "L'imprimante fonctionne. Mise à jour vers Klipper %s recommandée.",
                    'La impresora funciona. Se recomienda actualizar a Klipper %s.'),
    'mcu_klipper': ('Klipper %s', 'Klipper %s', 'Klipper %s', 'Klipper %s', 'Klipper %s', 'Klipper %s'),
    'mcu_says': ('Klipper meldet: %s', 'Klipper says: %s', 'Klipper 提示：%s', 'Klipper 提示：%s', 'Klipper indique : %s',
                 'Klipper indica: %s'),
    'mcu_opened': ('Werkzeugkopf offen? Dann auf Flashen tippen – der Bootloader kommt mit.',
                   'Toolhead open? Then tap "Flash" -- the bootloader is installed on the way.',
                   '打印头已打开？点按“刷写”，引导程序会一并安装。', '列印頭已打開？點按「燒錄」，開機程式會一併安裝。',
                   "Tête ouverte ? Touchez « Flasher » : le bootloader est installé au passage.",
                   '¿Cabezal abierto? Toca «Flashear»: el bootloader se instala de paso.'),
    'mcu_wait_klipper': ('Warte auf Klipper …', 'Waiting for Klipper …', '等待 Klipper …', '等待 Klipper …',
                         'Attente de Klipper …', 'Esperando a Klipper …'),
    'mcu_result_ok': ('Geschafft: alle geflashten MCUs laufen mit Klipper %s.',
                      'Done: every flashed MCU runs Klipper %s.', '完成：所有已刷写的 MCU 均运行 Klipper %s。',
                      '完成：所有已燒錄的 MCU 均執行 Klipper %s。', 'Terminé : chaque MCU flashé tourne avec Klipper %s.',
                      'Listo: cada MCU flasheado funciona con Klipper %s.'),
    'mcu_result_bad': ('Nicht alles passt. Log: printer_data/logs/arco-mcuflash.log · per SSH: unbound → 1',
                       'Not everything matches. Log: printer_data/logs/arco-mcuflash.log · over SSH: unbound → 1',
                       '仍有不一致。日志：printer_data/logs/arco-mcuflash.log · SSH：unbound → 1',
                       '仍有不一致。記錄：printer_data/logs/arco-mcuflash.log · SSH：unbound → 1',
                       'Tout ne concorde pas. Journal : printer_data/logs/arco-mcuflash.log · SSH : unbound → 1',
                       'No todo coincide. Registro: printer_data/logs/arco-mcuflash.log · SSH: unbound → 1'),
    'mcu_none_t': ('Nichts ausgewählt', 'Nothing selected', '未选择任何项', '未選擇任何項', 'Rien de sélectionné',
                   'Nada seleccionado'),
    'mcu_none_b': ('Tippe eine Zeile an, um sie auszuwählen.', 'Tap a row to select it.', '点按一行即可选择。',
                   '點按一列即可選擇。', 'Touchez une ligne pour la choisir.', 'Toca una fila para elegirla.'),
    'mcu_ask_t': ('MCUs nacheinander flashen?', 'Flash the MCUs one after the other?', '依次刷写 MCU？',
                  '依序燒錄 MCU？', "Flasher les MCU l'un après l'autre ?", '¿Flashear los MCU uno tras otro?'),
    'mcu_ask_b': ('Klipper wird dafür angehalten. Danach den Drucker\raus- und wieder einschalten.',
                  'Klipper is stopped for it. Afterwards switch the\rprinter off and on again.',
                  '期间 Klipper 会停止。完成后请将打印机\r关机再开机。', '期間 Klipper 會停止。完成後請將印表機\r關機再開機。',
                  "Klipper est arrêté pendant ce temps. Ensuite,\réteindre puis rallumer l'imprimante.",
                  'Klipper se detiene mientras tanto. Después,\rapaga y enciende la impresora.'),
    'mcu_need_t': ('MCU-Firmware passt nicht', 'MCU firmware does not match', 'MCU 固件不一致', 'MCU 韌體不一致',
                   'Firmware MCU non conforme', 'Firmware MCU no coincide'),
    'mcu_need_q': ('Jetzt über das Display flashen?', 'Flash it from the display now?', '现在通过屏幕刷写？',
                   '現在透過螢幕燒錄？', "Flasher maintenant depuis l'écran ?", '¿Flashear ahora desde la pantalla?'),
    'mcu_go': ('Zum Flashen', 'Go to flashing', '前往刷写', '前往燒錄', 'Vers le flash', 'Ir a flashear'),
    # the kit asks for an MCU flash (FLASH-REQUEST), Klipper is ready: an MCU below v0.13 has to be flashed ...
    'mcu_old_t': ('MCU-Firmware zu alt', 'MCU firmware too old', 'MCU 固件过旧', 'MCU 韌體過舊',
                  'Firmware MCU trop ancien', 'Firmware MCU demasiado antiguo'),
    'mcu_old_b': ('Klipper %s, auf den MCUs %s. Firmware vor v0.13 ist zu alt und muss neu geflasht werden. '
                  'Jetzt über das Display flashen?',
                  'Klipper %s, on the MCUs %s. Firmware before v0.13 is too old and has to be flashed. '
                  'Flash them from the display now?',
                  'Klipper %s，MCU 上为 %s。v0.13 之前的固件过旧，必须重新刷写。现在通过屏幕刷写？',
                  'Klipper %s，MCU 上為 %s。v0.13 之前的韌體過舊，必須重新燒錄。現在透過螢幕燒錄？',
                  "Klipper %s, sur les MCU %s. Un firmware antérieur à v0.13 est trop ancien et doit être flashé. "
                  "Les flasher maintenant depuis l'écran ?",
                  'Klipper %s, en los MCU %s. Un firmware anterior a v0.13 es demasiado antiguo y hay que flashearlo. '
                  '¿Flashearlos ahora desde la pantalla?'),
    # ... another version from v0.13 on works: only a recommendation
    'mcu_rec_t': ('MCU-Update empfohlen', 'MCU update recommended', '建议更新 MCU', '建議更新 MCU',
                  'Mise à jour MCU conseillée', 'Se recomienda actualizar MCU'),
    'mcu_rec_b': ('Klipper %s, auf den MCUs %s. Der Drucker läuft damit, Aktualisieren wird empfohlen. '
                  'Jetzt über das Display flashen?',
                  'Klipper %s, on the MCUs %s. The printer works with it; updating is recommended. '
                  'Flash them from the display now?',
                  'Klipper %s，MCU 上为 %s。打印机可以正常运行，建议更新。现在通过屏幕刷写？',
                  'Klipper %s，MCU 上為 %s。印表機可以正常運作，建議更新。現在透過螢幕燒錄？',
                  "Klipper %s, sur les MCU %s. L'imprimante fonctionne ainsi ; la mise à jour est conseillée. "
                  "Les flasher maintenant depuis l'écran ?",
                  'Klipper %s, en los MCU %s. La impresora funciona así; se recomienda actualizar. '
                  '¿Flashearlos ahora desde la pantalla?'),
    'mcu_later': ('Später', 'Later', '稍后', '稍後', 'Plus tard', 'Más tarde'),
    'mcu_fail_t': ('MCU-Flash abgebrochen', 'MCU flash stopped', 'MCU 刷写已中止', 'MCU 燒錄已中止',
                   'Flash MCU interrompu', 'Flash MCU detenido'),
    'mcu_fail_root-helper': ('Der Root-Helfer fehlt noch.\rEinmal aus- und einschalten (er wird beim Start\r'
                             'eingerichtet) oder per SSH: unbound → 1.',
                             'The root helper is not set up yet.\rSwitch off and on once (it is set up at the '
                             'start)\ror over SSH: unbound → 1.',
                             '尚未设置 root 辅助程序。\r请关机再开机一次（开机时会自动设置），\r或通过 SSH：unbound → 1。',
                             '尚未設定 root 輔助程式。\r請關機再開機一次（開機時會自動設定），\r或透過 SSH：unbound → 1。',
                             "L'assistant root manque encore.\rÉteindre et rallumer une fois (il s'installe au\r"
                             "démarrage), ou en SSH : unbound → 1.",
                             'Falta el asistente root.\rApaga y enciende una vez (se instala al arrancar)\r'
                             'o por SSH: unbound → 1.'),
    'mcu_fail_busy': ('Ein anderer MCU-Flash läuft gerade (SSH?).', 'Another MCU flash is running (SSH?).',
                      '另一个 MCU 刷写正在进行（SSH？）。', '另一個 MCU 燒錄正在進行（SSH？）。',
                      'Un autre flash MCU est en cours (SSH ?).', 'Otro flash MCU está en curso (¿SSH?).'),
    # flash_mcus.sh: "::fail printing" (a print runs, nothing was touched), "::fail aborted" (it ended early and
    # started Klipper again)
    'mcu_fail_printing': ('Ein Druck läuft. Der MCU-Flash hält Klipper an\rund geht erst nach dem Druck.',
                          'A print is running. The MCU flash stops Klipper\rand is only possible after the print.',
                          '正在打印。MCU 刷写会停止 Klipper，\r请在打印结束后再刷写。',
                          '正在列印。MCU 燒錄會停止 Klipper，\r請在列印結束後再燒錄。',
                          "Une impression est en cours. Le flash MCU arrête\rKlipper : possible après l'impression.",
                          'Hay una impresión en curso. El flash MCU detiene\rKlipper: posible al terminar la impresión.'),
    'mcu_fail_aborted': ('Der MCU-Flash wurde vorzeitig beendet.\rKlipper wurde wieder gestartet.\r'
                         'Log: printer_data/logs/arco-mcuflash.log',
                         'The MCU flash ended early.\rKlipper was started again.\r'
                         'Log: printer_data/logs/arco-mcuflash.log',
                         'MCU 刷写提前结束。\rKlipper 已重新启动。\r日志：printer_data/logs/arco-mcuflash.log',
                         'MCU 燒錄提前結束。\rKlipper 已重新啟動。\r記錄：printer_data/logs/arco-mcuflash.log',
                         "Le flash MCU s'est arrêté avant la fin.\rKlipper a été redémarré.\r"
                         'Journal : printer_data/logs/arco-mcuflash.log',
                         'El flash MCU terminó antes de tiempo.\rKlipper se ha reiniciado.\r'
                         'Registro: printer_data/logs/arco-mcuflash.log'),
    'mcu_fail_other': ('%s\rLog: printer_data/logs/arco-mcuflash.log', '%s\rLog: printer_data/logs/arco-mcuflash.log',
                       '%s\r日志：printer_data/logs/arco-mcuflash.log', '%s\r記錄：printer_data/logs/arco-mcuflash.log',
                       '%s\rJournal : printer_data/logs/arco-mcuflash.log',
                       '%s\rRegistro: printer_data/logs/arco-mcuflash.log'),
    # flash_mcus.sh: "result f407 fail unreachable" -- neither a Klipper serial nor the loader mode (DFU) is there.
    # The main board is put into its loader mode by software and has no buttons for it: the text points to the
    # guide and names none. Shown after the run, or on the power-cycle page when other MCUs were written.
    'mcu_unreach_t': ('Hauptplatine antwortet nicht', 'Main board not answering', '主板无响应', '主機板無回應',
                      'La carte mère ne répond pas', 'La placa base no responde'),
    'mcu_fail_unreachable': ('Die Hauptplatine (F407) antwortet weder mit Klipper noch im Lademodus und wurde nicht '
                             'geschrieben. Noch einmal flashen; hilft das nicht, per SSH nach docs/MCU-FLASH.md, '
                             '»When an MCU no longer answers«.',
                             'The main board (F407) answers neither with Klipper nor in its loader mode and was not '
                             'written. Flash again; if that does not help, over SSH by docs/MCU-FLASH.md, '
                             '“When an MCU no longer answers”.',
                             '主板 (F407) 既没有以 Klipper 响应，也没有进入下载模式，未写入。请再刷写一次；仍不行时，'
                             '通过 SSH 按 docs/MCU-FLASH.md 中“When an MCU no longer answers”操作。',
                             '主機板 (F407) 既沒有以 Klipper 回應，也沒有進入下載模式，未寫入。請再燒錄一次；仍不行時，'
                             '透過 SSH 依 docs/MCU-FLASH.md 中「When an MCU no longer answers」操作。',
                             "La carte mère (F407) ne répond ni avec Klipper ni en mode de chargement ; rien n'a été "
                             'écrit. Flasher à nouveau ; sinon, en SSH selon docs/MCU-FLASH.md, '
                             '« When an MCU no longer answers ».',
                             'La placa base (F407) no responde ni con Klipper ni en modo de carga; no se escribió '
                             'nada. Flashea otra vez; si no basta, por SSH según docs/MCU-FLASH.md, '
                             '«When an MCU no longer answers».'),
    # the other "::fail <reason>" lines of flash_mcus.sh and install-katapult.sh (the toolhead's Katapult step)
    'mcu_fail_klipper-running': ('Klipper ließ sich nicht anhalten. Nichts wurde geschrieben.\r'
                                 'Log: printer_data/logs/arco-mcuflash.log',
                                 'Klipper could not be stopped. Nothing was written.\r'
                                 'Log: printer_data/logs/arco-mcuflash.log',
                                 '无法停止 Klipper。未写入任何内容。\r日志：printer_data/logs/arco-mcuflash.log',
                                 '無法停止 Klipper。未寫入任何內容。\r記錄：printer_data/logs/arco-mcuflash.log',
                                 "Impossible d'arrêter Klipper. Rien n'a été écrit.\r"
                                 'Journal : printer_data/logs/arco-mcuflash.log',
                                 'No se pudo detener Klipper. No se escribió nada.\r'
                                 'Registro: printer_data/logs/arco-mcuflash.log'),
    'mcu_fail_nothing-selected': ('Keine MCU ausgewählt. Nichts wurde geschrieben.',
                                  'No MCU selected. Nothing was written.', '未选择 MCU。未写入任何内容。',
                                  '未選擇 MCU。未寫入任何內容。', "Aucun MCU choisi. Rien n'a été écrit.",
                                  'Ningún MCU elegido. No se escribió nada.'),
    'mcu_fail_katapult-tools': ('Für Katapult fehlen Programme (stm32flash, python3, git, make). Am Werkzeugkopf '
                                'wurde nichts geschrieben.\rLog: printer_data/logs/arco-mcuflash.log',
                                'Katapult needs programs that are missing (stm32flash, python3, git, make). Nothing '
                                'was written to the toolhead.\rLog: printer_data/logs/arco-mcuflash.log',
                                'Katapult 所需的程序缺失（stm32flash、python3、git、make）。打印头未写入任何内容。\r'
                                '日志：printer_data/logs/arco-mcuflash.log',
                                'Katapult 所需的程式缺失（stm32flash、python3、git、make）。列印頭未寫入任何內容。\r'
                                '記錄：printer_data/logs/arco-mcuflash.log',
                                'Il manque des programmes pour Katapult (stm32flash, python3, git, make). Rien '
                                "n'a été écrit sur la tête.\rJournal : printer_data/logs/arco-mcuflash.log",
                                'Faltan programas para Katapult (stm32flash, python3, git, make). No se escribió '
                                'nada en el cabezal.\rRegistro: printer_data/logs/arco-mcuflash.log'),
    'mcu_fail_katapult-clone': ('Katapult liegt nicht auf dem Drucker und ließ sich nicht herunterladen (dafür ist '
                                'Internet nötig). Am Werkzeugkopf wurde nichts geschrieben.',
                                'Katapult is not on the printer and could not be downloaded (that needs the '
                                'internet). Nothing was written to the toolhead.',
                                '打印机上没有 Katapult，也无法下载（需要互联网）。打印头未写入任何内容。',
                                '印表機上沒有 Katapult，也無法下載（需要網際網路）。列印頭未寫入任何內容。',
                                "Katapult n'est pas sur l'imprimante et n'a pas pu être téléchargé (il faut "
                                "Internet). Rien n'a été écrit sur la tête.",
                                'Katapult no está en la impresora y no se pudo descargar (hace falta internet). '
                                'No se escribió nada en el cabezal.'),
    'mcu_fail_katapult-config': ('Die Katapult-Einstellungen passen nicht zu diesem Werkzeugkopf. Am Werkzeugkopf '
                                 'wurde nichts geschrieben. Einrichten per SSH: unbound → 1.',
                                 'The Katapult settings do not fit this toolhead. Nothing was written to the '
                                 'toolhead. Set it up over SSH: unbound → 1.',
                                 'Katapult 设置与此打印头不符。打印头未写入任何内容。请通过 SSH 设置：unbound → 1。',
                                 'Katapult 設定與此列印頭不符。列印頭未寫入任何內容。請透過 SSH 設定：unbound → 1。',
                                 'Les réglages Katapult ne conviennent pas à cette tête. Rien n\'a été écrit sur la '
                                 'tête. À régler en SSH : unbound → 1.',
                                 'Los ajustes de Katapult no encajan con este cabezal. No se escribió nada en el '
                                 'cabezal. Ajustar por SSH: unbound → 1.'),
    'mcu_fail_katapult-erase': ('Der Werkzeugkopf hat das Löschen nicht angenommen und kann jetzt leer sein. Noch '
                                'einmal flashen, dabei am Werkzeugkopf BOOT halten, RESET tippen, BOOT loslassen.',
                                'The toolhead did not take the erase and may be empty now. Flash again, and on the '
                                'toolhead hold BOOT, tap RESET, let go of BOOT.',
                                '打印头未接受擦除，现在可能为空。请再刷写一次，并在打印头上按住 BOOT、短按 RESET、'
                                '松开 BOOT。',
                                '列印頭未接受抹除，現在可能為空。請再燒錄一次，並在列印頭上按住 BOOT、短按 RESET、'
                                '鬆開 BOOT。',
                                "La tête n'a pas accepté l'effacement et peut être vide. Flasher à nouveau en "
                                'maintenant BOOT sur la tête, appuyer sur RESET, relâcher BOOT.',
                                'El cabezal no aceptó el borrado y puede estar vacío. Flashea otra vez: en el '
                                'cabezal mantén BOOT, pulsa RESET, suelta BOOT.'),
    'mcu_fail_katapult-write': ('Der Werkzeugkopf ist gelöscht, Katapult wurde nicht geschrieben: der Kopf ist jetzt '
                                'leer. Noch einmal flashen, dabei am Werkzeugkopf BOOT halten, RESET tippen, BOOT '
                                'loslassen.',
                                'The toolhead is erased and Katapult was not written: the head is empty now. Flash '
                                'again, and on the toolhead hold BOOT, tap RESET, let go of BOOT.',
                                '打印头已擦除，Katapult 未写入：打印头现在为空。请再刷写一次，并在打印头上按住 BOOT、'
                                '短按 RESET、松开 BOOT。',
                                '列印頭已抹除，Katapult 未寫入：列印頭現在為空。請再燒錄一次，並在列印頭上按住 BOOT、'
                                '短按 RESET、鬆開 BOOT。',
                                "La tête est effacée et Katapult n'a pas été écrit : la tête est vide. Flasher à "
                                'nouveau en maintenant BOOT sur la tête, appuyer sur RESET, relâcher BOOT.',
                                'El cabezal está borrado y Katapult no se escribió: el cabezal está vacío. Flashea '
                                'otra vez: en el cabezal mantén BOOT, pulsa RESET, suelta BOOT.'),
    # install-katapult.sh: Katapult is written but stays silent after the RESET tap (2026-11-30: no success any more)
    'mcu_fail_katapult-silent': ('Katapult ist auf dem Werkzeugkopf, antwortet aber nicht; der Kopf hat jetzt keine '
                                 'Firmware. Noch einmal flashen, dabei am Werkzeugkopf BOOT halten, RESET tippen, '
                                 'BOOT loslassen.',
                                 'Katapult is on the toolhead but does not answer; the head has no firmware now. Flash '
                                 'again, and on the toolhead hold BOOT, tap RESET, let go of BOOT.',
                                 'Katapult 已写入打印头但没有响应；打印头现在没有固件。请再刷写一次，并在打印头上按住 '
                                 'BOOT、短按 RESET、松开 BOOT。',
                                 'Katapult 已寫入列印頭但沒有回應；列印頭現在沒有韌體。請再燒錄一次，並在列印頭上按住 '
                                 'BOOT、短按 RESET、鬆開 BOOT。',
                                 "Katapult est sur la tête mais ne répond pas ; la tête n'a plus de firmware. Flasher à "
                                 'nouveau en maintenant BOOT sur la tête, appuyer sur RESET, relâcher BOOT.',
                                 'Katapult está en el cabezal pero no responde; el cabezal ya no tiene firmware. '
                                 'Flashea otra vez: en el cabezal mantén BOOT, pulsa RESET, suelta BOOT.'),
    # install-katapult.sh (2026-12-14): the ROM bootloader did not answer before the erase -- nothing erased
    'mcu_fail_katapult-noboot': ('Der Werkzeugkopf hat sich nicht im Bootloader gemeldet: BOOT wurde wohl beim RESET '
                                 'nicht gehalten. Nichts wurde gelöscht oder geschrieben. Noch einmal flashen: BOOT '
                                 'halten, RESET tippen, BOOT loslassen.',
                                 'The toolhead did not answer in its bootloader: BOOT was probably not held during '
                                 'RESET. Nothing was erased or written. Flash again: hold BOOT, tap RESET, let go of '
                                 'BOOT.',
                                 '打印头没有在引导程序中响应：按 RESET 时可能没有按住 BOOT。未擦除也未写入任何内容。'
                                 '请再刷写一次：按住 BOOT、短按 RESET、松开 BOOT。',
                                 '列印頭沒有在開機程式中回應：按 RESET 時可能沒有按住 BOOT。未抹除也未寫入任何內容。'
                                 '請再燒錄一次：按住 BOOT、短按 RESET、鬆開 BOOT。',
                                 "La tête n'a pas répondu dans son bootloader : BOOT n'était sans doute pas maintenu "
                                 "pendant RESET. Rien n'a été effacé ni écrit. Flasher à nouveau : maintenir BOOT, "
                                 'appuyer sur RESET, relâcher BOOT.',
                                 'El cabezal no respondió en su bootloader: probablemente BOOT no estaba pulsado '
                                 'durante RESET. No se borró ni escribió nada. Flashea otra vez: mantén BOOT, pulsa '
                                 'RESET, suelta BOOT.'),
    # flash_mcus.sh (2026-12-14): ended early after an MCU was written -- Klipper stays down for the power-cycle
    'mcu_fail_aborted-written': ('Der MCU-Flash wurde vorzeitig beendet, nachdem eine MCU geschrieben war. Klipper '
                                 'bleibt bis zum Aus- und Einschalten angehalten.',
                                 'The MCU flash ended early, after an MCU was written. Klipper stays stopped until '
                                 'the printer is switched off and on.',
                                 'MCU 刷写在写入一个 MCU 后提前结束。Klipper 会保持停止，直到打印机关机再开机。',
                                 'MCU 燒錄在寫入一個 MCU 後提前結束。Klipper 會保持停止，直到印表機關機再開機。',
                                 "Le flash MCU s'est arrêté avant la fin, après l'écriture d'un MCU. Klipper reste "
                                 "arrêté jusqu'à ce que l'imprimante soit éteinte puis rallumée.",
                                 'El flash MCU terminó antes de tiempo, tras escribir un MCU. Klipper sigue detenido '
                                 'hasta apagar y encender la impresora.'),
    # flash_mcus.sh "result <mcu> fail build" (2026-12-14): make failed, nothing was put into a bootloader or erased
    'mcu_fail_build': ('Die Firmware ließ sich nicht bauen, nichts wurde geschrieben.\r'
                       'Log: printer_data/logs/arco-mcuflash.log · per SSH: unbound → 1',
                       'The firmware could not be built; nothing was written.\r'
                       'Log: printer_data/logs/arco-mcuflash.log · over SSH: unbound → 1',
                       '固件无法编译，未写入任何内容。\r日志：printer_data/logs/arco-mcuflash.log · SSH：unbound → 1',
                       '韌體無法編譯，未寫入任何內容。\r記錄：printer_data/logs/arco-mcuflash.log · SSH：unbound → 1',
                       "Le firmware n'a pas pu être compilé ; rien n'a été écrit.\r"
                       'Journal : printer_data/logs/arco-mcuflash.log · SSH : unbound → 1',
                       'No se pudo compilar el firmware; no se escribió nada.\r'
                       'Registro: printer_data/logs/arco-mcuflash.log · SSH: unbound → 1'),
    # flash_mcus.sh "result f103 fail partial" (2026-12-14): Katapult took the connection and the write broke off.
    # Katapult still waits; written again before the power goes, the toolhead heals (f103-flash.state "partial").
    'mcu_fail_partial': ('Das Schreiben am Werkzeugkopf brach ab: seine Firmware kann unvollständig sein. Den Drucker '
                         'nicht ausschalten und den Werkzeugkopf gleich noch einmal flashen.',
                         'The write to the toolhead broke off: its firmware may be incomplete. Do not switch the '
                         'printer off; flash the toolhead again right now.',
                         '打印头写入中断：其固件可能不完整。请勿关闭打印机，立即重新刷写打印头。',
                         '列印頭寫入中斷：其韌體可能不完整。請勿關閉印表機，立即重新燒錄列印頭。',
                         "L'écriture sur la tête s'est interrompue : son firmware peut être incomplet. Ne pas éteindre "
                         "l'imprimante ; reflasher la tête tout de suite.",
                         'La escritura en el cabezal se interrumpió: su firmware puede estar incompleto. No apagues '
                         'la impresora; flashea el cabezal otra vez ahora.'),
    'mcu_partial_t': ('Werkzeugkopf unvollständig', 'Toolhead incomplete', '打印头固件不完整', '列印頭韌體不完整',
                      'Tête incomplète', 'Cabezal incompleto'),
    'mcu_partial_b': ('Das letzte Schreiben am Werkzeugkopf brach ab,\rseine Firmware kann unvollständig sein: noch '
                      'einmal flashen.\rKlipper wird dafür angehalten.',
                      'The last write to the toolhead broke off,\rits firmware may be incomplete: flash it again.\r'
                      'Klipper is stopped for it.',
                      '上次写入打印头时中断，\r其固件可能不完整：请重新刷写。\r期间 Klipper 会停止。',
                      '上次寫入列印頭時中斷，\r其韌體可能不完整：請重新燒錄。\r期間 Klipper 會停止。',
                      "La dernière écriture sur la tête s'est interrompue,\rson firmware peut être incomplet : la "
                      "flasher à nouveau.\rKlipper est arrêté pendant ce temps.",
                      'La última escritura en el cabezal se interrumpió,\rsu firmware puede estar incompleto: '
                      'flashéalo otra vez.\rKlipper se detiene mientras tanto.'),
    'mcu_partial_info': ('Die Firmware des Werkzeugkopfs kann unvollständig sein (Schreiben brach ab). Noch einmal '
                         'flashen.',
                         "The toolhead's firmware may be incomplete (the write broke off). Flash it again.",
                         '打印头固件可能不完整（写入中断）。请重新刷写。', '列印頭韌體可能不完整（寫入中斷）。請重新燒錄。',
                         'Le firmware de la tête peut être incomplet (écriture interrompue). La flasher à nouveau.',
                         'El firmware del cabezal puede estar incompleto (se interrumpió la escritura). Flashéalo '
                         'otra vez.'),
    # flash_mcus.sh "result f407 fail write" (2026-12-14): the DFU download stopped part-way. The main board has no
    # boot button: it waits in DFU until the power goes, and only there can it be written again.
    'mcu_fail_f407-write': ('Das Schreiben der Hauptplatine (F407) brach ab: ihre Firmware kann teilweise geschrieben '
                            'sein. Den Drucker nicht ausschalten und die Hauptplatine gleich noch einmal flashen.',
                            'The write to the main board (F407) broke off: its firmware may be partly written. Do not '
                            'switch the printer off; flash the main board again right now.',
                            '主板 (F407) 写入中断：其固件可能只写入了一部分。请勿关闭打印机，立即重新刷写主板。',
                            '主機板 (F407) 寫入中斷：其韌體可能只寫入了一部分。請勿關閉印表機，立即重新燒錄主機板。',
                            "L'écriture sur la carte mère (F407) s'est interrompue : son firmware peut être écrit en "
                            "partie. Ne pas éteindre l'imprimante ; reflasher la carte mère tout de suite.",
                            'La escritura en la placa base (F407) se interrumpió: su firmware puede estar escrito en '
                            'parte. No apagues la impresora; flashea la placa base otra vez ahora.'),
    # flash_mcus.sh "::fail aborted-reflash" (2026-12-14): ended early after a write broke off; Klipper stays stopped.
    # Shown only when the run's own note (REFLASH_KEYS) is not known here.
    'mcu_fail_aborted-reflash': ('Der MCU-Flash wurde vorzeitig beendet, nachdem ein Schreiben abbrach. Klipper bleibt '
                                 'angehalten. Den Drucker nicht ausschalten und die MCUs gleich noch einmal flashen.',
                                 'The MCU flash ended early after a write broke off. Klipper stays stopped. Do not '
                                 'switch the printer off; flash the MCUs again right now.',
                                 'MCU 刷写在一次写入中断后提前结束。Klipper 保持停止。请勿关闭打印机，立即重新刷写 MCU。',
                                 'MCU 燒錄在一次寫入中斷後提前結束。Klipper 保持停止。請勿關閉印表機，立即重新燒錄 MCU。',
                                 "Le flash MCU s'est arrêté avant la fin, après une écriture interrompue. Klipper reste "
                                 "arrêté. Ne pas éteindre l'imprimante ; reflasher les MCU tout de suite.",
                                 'El flash MCU terminó antes de tiempo tras una escritura interrumpida. Klipper sigue '
                                 'detenido. No apagues la impresora; flashea los MCU otra vez ahora.'),
    # the power-cycle page's title while a board has to be flashed again first (REFLASH_KEYS)
    'mh_reflash_t': ('Zuerst noch einmal flashen', 'First flash again', '先重新刷写', '先重新燒錄',
                     "D'abord reflasher", 'Primero flashear otra vez'),
    # flash_mcus.sh "result f407 fail ambiguous": several F407 on the USB, none of them the configured one
    'mcu_fail_ambiguous': ('Mehrere Hauptplatinen (F407) sind angeschlossen, keine steht in printer_MCU.cfg: die '
                           'Hauptplatine wurde nicht geschrieben. Die fremde Platine abstecken und noch einmal flashen.',
                           'Several main boards (F407) are connected and none is the one in printer_MCU.cfg: the main '
                           'board was not written. Unplug the other board and flash again.',
                           '连接了多块主板 (F407)，且都不是 printer_MCU.cfg 中的那块：主板未写入。请拔下另一块主板后再刷写一次。',
                           '連接了多塊主機板 (F407)，且都不是 printer_MCU.cfg 中的那塊：主機板未寫入。請拔下另一塊主機板後再燒錄一次。',
                           "Plusieurs cartes mères (F407) sont branchées, aucune n'est celle de printer_MCU.cfg : la "
                           "carte mère n'a pas été écrite. Débrancher l'autre carte et flasher à nouveau.",
                           'Hay varias placas base (F407) conectadas y ninguna es la de printer_MCU.cfg: la placa base '
                           'no se escribió. Desconecta la otra placa y flashea otra vez.'),
    # <state dir>/f103-flash.state (install-katapult.sh): the toolhead was erased and has no firmware; a power-cycle
    # does not bring it back, the toolhead flash does (2026-11-30)
    'mcu_empty_t': ('Werkzeugkopf ist leer', 'Toolhead is empty', '打印头为空', '列印頭為空', 'La tête est vide',
                    'El cabezal está vacío'),
    'mcu_empty_b': ('Der Werkzeugkopf wurde gelöscht und hat keine Firmware.\rAus- und Einschalten hilft nicht: '
                    'noch einmal flashen.\rKlipper wird dafür angehalten.',
                    'The toolhead was erased and has no firmware.\rSwitching off and on does not help: flash it '
                    'again.\rKlipper is stopped for it.',
                    '打印头已被擦除，没有固件。\r关机再开机无济于事：请重新刷写。\r期间 Klipper 会停止。',
                    '列印頭已被抹除，沒有韌體。\r關機再開機無濟於事：請重新燒錄。\r期間 Klipper 會停止。',
                    "La tête a été effacée et n'a plus de firmware.\rÉteindre et rallumer n'y change rien : la "
                    "flasher à nouveau.\rKlipper est arrêté pendant ce temps.",
                    'El cabezal se borró y no tiene firmware.\rApagar y encender no sirve: flashéalo otra vez.\r'
                    'Klipper se detiene mientras tanto.'),
    'mcu_empty_go': ('Kopf flashen', 'Flash toolhead', '刷写打印头', '燒錄列印頭', 'Flasher la tête', 'Flashear cabezal'),
    'mcu_empty_info': ('Der Werkzeugkopf hat keine Firmware (gelöscht). Noch einmal flashen; Aus- und Einschalten '
                       'hilft nicht.',
                       'The toolhead has no firmware (erased). Flash it again; switching off and on does not help.',
                       '打印头没有固件（已擦除）。请重新刷写；关机再开机无济于事。',
                       '列印頭沒有韌體（已抹除）。請重新燒錄；關機再開機無濟於事。',
                       "La tête n'a pas de firmware (effacée). La flasher à nouveau ; éteindre et rallumer n'y "
                       "change rien.",
                       'El cabezal no tiene firmware (borrado). Flashéalo otra vez; apagar y encender no sirve.'),
    # the check after the power-cycle failed: the request stays, and the next step is said under the rows
    'mcu_check_again': ('Noch nicht fertig: aus- und einschalten oder neu flashen.',
                        'Not done yet: switch off and on, or flash again.', '尚未完成：请关机再开机，或重新刷写。',
                        '尚未完成：請關機再開機，或重新燒錄。', 'Pas encore fini : éteindre et rallumer, ou reflasher.',
                        'Aún no está listo: apaga y enciende, o flashea otra vez.'),
    'mcu_later_t': ('Werkzeugkopf öffnen', 'Open the toolhead', '打开打印头', '打開列印頭', 'Ouvrir la tête',
                    'Abrir el cabezal'),
    'mcu_later_b': ('Noch nichts geflasht. Drucker ausschalten, Werkzeugkopf\röffnen und einschalten – das Display '
                    'macht dann\rhier weiter.',
                    'Nothing flashed yet. Switch the printer off, open the\rtoolhead and switch it on -- the display '
                    'carries on\rhere then.',
                    '尚未刷写。请关闭打印机，打开打印头后再开机，\r屏幕会在此继续。',
                    '尚未燒錄。請關閉印表機，打開列印頭後再開機，\r螢幕會在此繼續。',
                    "Rien n'est flashé. Éteindre l'imprimante, ouvrir la tête\ret rallumer : l'écran reprend ici.",
                    'Aún no se ha flasheado nada. Apaga la impresora, abre\rel cabezal y enciéndela: la pantalla '
                    'sigue aquí.'),
    # the help page
    'mh_open_t': ('Werkzeugkopf öffnen', 'Open the toolhead', '打开打印头', '打開列印頭', 'Ouvrir la tête',
                  'Abrir el cabezal'),
    'mh_open_b': ('Der Werkzeugkopf braucht einmalig den Bootloader Katapult. Dafür müssen zwei Abdeckungen ab:\r'
                  '1. Noch ist nichts geflasht: Drucker ausschalten, Netzstecker ziehen.\r'
                  '2. Vordere Abdeckung ab, den Lüfter abstecken.\r'
                  '3. Hintere Abdeckung: 4 Schrauben. Die oberen zwei fallen nach hinten in den Spülschacht – '
                  'festhalten.\r'
                  '4. Drucker einschalten und warten: Die Flash-Seite kommt von selbst. Flashen tippen.',
                  'The toolhead needs the Katapult bootloader once. Two covers have to come off for it:\r'
                  '1. Nothing is flashed yet: switch the printer off and unplug it.\r'
                  '2. Take the front cover off, unplug its fan.\r'
                  '3. Back cover: 4 screws. The top two drop backwards into the purge chute -- hold them.\r'
                  '4. Switch the printer on and wait: the flash page opens by itself. Tap Flash there.',
                  '打印头需要一次性安装 Katapult 引导程序，需拆下两个外壳：\r'
                  '1. 尚未刷写任何内容：关闭打印机并拔下电源。\r'
                  '2. 拆下前盖，拔下风扇插头。\r'
                  '3. 后盖：4 颗螺丝。上方两颗会向后掉进吐料槽，请扶住。\r'
                  '4. 打开打印机并等待：刷写页面会自动打开，然后点按“刷写”。',
                  '列印頭需要一次性安裝 Katapult 開機程式，需拆下兩個外殼：\r'
                  '1. 尚未燒錄任何內容：關閉印表機並拔下電源。\r'
                  '2. 拆下前蓋，拔下風扇插頭。\r'
                  '3. 後蓋：4 顆螺絲。上方兩顆會向後掉進吐料槽，請扶住。\r'
                  '4. 打開印表機並等待：燒錄頁面會自動開啟，然後點按「燒錄」。',
                  "La tête a besoin une fois du bootloader Katapult. Deux capots doivent être retirés :\r"
                  "1. Rien n'est encore flashé : éteindre l'imprimante, débrancher.\r"
                  "2. Retirer le capot avant, débrancher son ventilateur.\r"
                  "3. Capot arrière : 4 vis. Les deux du haut tombent dans la goulotte de purge – les tenir.\r"
                  "4. Rallumer et attendre : la page de flash s'ouvre seule. Y toucher « Flasher ».",
                  'El cabezal necesita una vez el bootloader Katapult. Hay que quitar dos tapas:\r'
                  '1. Aún no se ha flasheado nada: apaga la impresora y desenchúfala.\r'
                  '2. Quita la tapa frontal y desconecta su ventilador.\r'
                  '3. Tapa trasera: 4 tornillos. Los dos de arriba caen al canal de purga: sujétalos.\r'
                  '4. Enciéndela y espera: la página de flasheo se abre sola. Toca allí «Flashear».'),
    'mh_open_no': ('Später', 'Later', '稍后', '稍後', 'Plus tard', 'Más tarde'),
    'mh_open_yes': ('Ist schon offen', 'Already open', '已打开', '已打開', 'Déjà ouverte', 'Ya abierto'),
    'mh_btn_t': ('Bootloader-Taster', 'Bootloader buttons', '引导按键', '開機按鍵', 'Boutons bootloader',
                 'Botones bootloader'),
    'mh_btn_b': ('Platine hinten im Werkzeugkopf, der Drucker bleibt an:\r'
                 '1. BOOT (rechts) drücken und halten\r'
                 '2. RESET (links) kurz drücken\r'
                 '3. BOOT loslassen\r'
                 'Keine Eile: der Chip bleibt danach im Bootloader.',
                 'Board at the back of the toolhead, the printer stays on:\r'
                 '1. Press and hold BOOT (right)\r'
                 '2. Tap RESET (left)\r'
                 '3. Let go of BOOT\r'
                 'No hurry: the chip stays in the bootloader.',
                 '打印头背面的电路板，打印机保持开机：\r'
                 '1. 按住 BOOT（右）\r'
                 '2. 短按 RESET（左）\r'
                 '3. 松开 BOOT\r'
                 '不用着急：芯片会停留在引导程序中。',
                 '列印頭背面的電路板，印表機保持開機：\r'
                 '1. 按住 BOOT（右）\r'
                 '2. 短按 RESET（左）\r'
                 '3. 放開 BOOT\r'
                 '不用著急：晶片會停留在開機程式中。',
                 "Carte au dos de la tête, l'imprimante reste allumée :\r"
                 "1. Appuyer sur BOOT (droite) et maintenir\r"
                 "2. Appuyer brièvement sur RESET (gauche)\r"
                 "3. Relâcher BOOT\r"
                 "Pas d'urgence : la puce reste dans le bootloader.",
                 'Placa en la parte trasera del cabezal, la impresora sigue encendida:\r'
                 '1. Mantén pulsado BOOT (derecha)\r'
                 '2. Pulsa RESET (izquierda)\r'
                 '3. Suelta BOOT\r'
                 'Sin prisa: el chip se queda en el bootloader.'),
    'mh_done': ('Erledigt', 'Done', '完成', '完成', 'Fait', 'Hecho'),
    'mh_cancel': ('Abbrechen', 'Cancel', '取消', '取消', 'Annuler', 'Cancelar'),
    'mh_reset_t': ('RESET einmal drücken', 'Tap RESET once', '按一次 RESET', '按一次 RESET', 'Appuyer une fois sur RESET',
                   'Pulsa RESET una vez'),
    'mh_reset_b': ('Der Bootloader hat sich nicht gemeldet.\rRESET (links) einmal kurz drücken – diesmal ohne BOOT.',
                   'The bootloader did not answer.\rTap RESET (left) once -- without BOOT this time.',
                   '引导程序没有响应。\r短按一次 RESET（左），这次不要按 BOOT。', '開機程式沒有回應。\r短按一次 RESET（左），這次不要按 BOOT。',
                   "Le bootloader n'a pas répondu.\rAppuyer une fois sur RESET (gauche), cette fois sans BOOT.",
                   'El bootloader no respondió.\rPulsa RESET (izquierda) una vez, esta vez sin BOOT.'),
    # flash_mcus.sh "ask reset-twice" (2026-12-14): the firmware write did not take, twice, and the Katapult on the
    # toolhead was built with double-reset detection, which keeps it in the bootloader also when a firmware is there
    # (a single tap starts that firmware). Built without it, the script asks "reset-once" and requests Katapult after.
    'mh_reset2_t': ('RESET zweimal drücken', 'Tap RESET twice', '连按两次 RESET', '連按兩次 RESET',
                    'Appuyer deux fois sur RESET', 'Pulsa RESET dos veces'),
    'mh_reset2_b': ('Katapult hat sich nicht gemeldet.\rRESET (links) zweimal schnell hintereinander drücken – ohne '
                    'BOOT. Die Platine sitzt hinter der hinteren Abdeckung des Werkzeugkopfs.',
                    "Katapult did not answer.\rTap RESET (left) twice, quickly -- without BOOT. The board sits behind "
                    "the toolhead's back cover.",
                    'Katapult 没有响应。\r快速连按两次 RESET（左），不要按 BOOT。电路板位于打印头后盖内。',
                    'Katapult 沒有回應。\r快速連按兩次 RESET（左），不要按 BOOT。電路板位於列印頭後蓋內。',
                    "Katapult n'a pas répondu.\rAppuyer deux fois rapidement sur RESET (gauche), sans BOOT. La carte "
                    'est derrière le capot arrière de la tête.',
                    'Katapult no respondió.\rPulsa RESET (izquierda) dos veces seguidas, sin BOOT. La placa está tras '
                    'la tapa trasera del cabezal.'),
    'mh_cycle_t': ('Aus- und einschalten', 'Switch off and on', '关机再开机', '關機再開機', 'Éteindre et rallumer',
                   'Apagar y encender'),
    'mh_cycle_b': ('Geschrieben. Die MCUs starten die neue Firmware erst nach einem echten Stromausfall:\r'
                   '1. Drucker ausschalten, 10 Sekunden warten.\r'
                   '2. Wieder einschalten. Das Display prüft danach jede MCU.',
                   'Written. The MCUs start the new firmware only after a real power cut:\r'
                   '1. Switch the printer off, wait 10 seconds.\r'
                   '2. Switch it on again. The display then checks every MCU.',
                   '已写入。MCU 只有在真正断电后才会启动新固件：\r1. 关闭打印机，等待 10 秒。\r2. 重新开机，屏幕随后会检查每个 MCU。',
                   '已寫入。MCU 只有在真正斷電後才會啟動新韌體：\r1. 關閉印表機，等待 10 秒。\r2. 重新開機，螢幕隨後會檢查每個 MCU。',
                   "Écrit. Les MCU ne démarrent le nouveau firmware qu'après une vraie coupure :\r"
                   "1. Éteindre l'imprimante, attendre 10 secondes.\r"
                   "2. Rallumer. L'écran vérifie ensuite chaque MCU.",
                   'Escrito. Los MCU solo arrancan el nuevo firmware tras un corte real de corriente:\r'
                   '1. Apaga la impresora y espera 10 segundos.\r'
                   '2. Enciéndela de nuevo. La pantalla comprueba luego cada MCU.'),
    'mh_cycle_close': ('Werkzeugkopf schließen: Drucker ausschalten, Netzstecker ziehen, den Lüfter wieder '
                       'anstecken, beide Abdeckungen anschrauben (die oberen zwei Schrauben gut festhalten, damit '
                       'sie nicht in den Spülschacht fallen). Dann einschalten – das Display prüft danach jede MCU.',
                       'Close the toolhead: switch the printer off, unplug it, plug the fan back in, screw both '
                       'covers on (hold the top two screws tight to avoid them falling into the purge chute). '
                       'Then switch on -- the display checks every MCU afterwards.',
                       '装回打印头：关闭打印机并拔下电源，重新插上风扇，装回两个外壳（扶紧上方两颗螺丝，以免掉进吐料槽）。'
                       '然后开机，屏幕随后会检查每个 MCU。',
                       '裝回列印頭：關閉印表機並拔下電源，重新插上風扇，裝回兩個外殼（扶緊上方兩顆螺絲，以免掉進吐料槽）。'
                       '然後開機，螢幕隨後會檢查每個 MCU。',
                       "Refermer la tête : éteindre, débrancher, rebrancher le ventilateur, revisser les deux "
                       "capots (bien tenir les deux vis du haut pour qu'elles ne tombent pas dans la goulotte de "
                       "purge). Puis rallumer : l'écran vérifie ensuite chaque MCU.",
                       'Cerrar el cabezal: apaga y desenchufa, vuelve a conectar el ventilador, atornilla ambas '
                       'tapas (sujeta bien los dos tornillos de arriba para que no caigan al canal de purga). '
                       'Luego enciende: la pantalla comprueba cada MCU.'),
    # the power-cycle page when a selected MCU was NOT written (a failed Katapult step or write) while another one
    # was: the line names the failed ones, then the power-cycle steps without "Written."
    'mh_cycle_fail': ('Nicht geschrieben: %s (Log: printer_data/logs/arco-mcuflash.log).',
                      'Not written: %s (log: printer_data/logs/arco-mcuflash.log).',
                      '未写入：%s（日志：printer_data/logs/arco-mcuflash.log）。',
                      '未寫入：%s（記錄：printer_data/logs/arco-mcuflash.log）。',
                      'Non écrit : %s (journal : printer_data/logs/arco-mcuflash.log).',
                      'No escrito: %s (registro: printer_data/logs/arco-mcuflash.log).'),
    'mh_cycle_rest': ('Die übrigen MCUs starten die neue Firmware erst nach einem echten Stromausfall:\r'
                      '1. Drucker ausschalten, 10 Sekunden warten.\r'
                      '2. Wieder einschalten. Das Display prüft danach jede MCU.',
                      'The others start the new firmware only after a real power cut:\r'
                      '1. Switch the printer off, wait 10 seconds.\r'
                      '2. Switch it on again. The display then checks every MCU.',
                      '其余 MCU 只有在真正断电后才会启动新固件：\r1. 关闭打印机，等待 10 秒。\r2. 重新开机，屏幕随后会检查每个 MCU。',
                      '其餘 MCU 只有在真正斷電後才會啟動新韌體：\r1. 關閉印表機，等待 10 秒。\r2. 重新開機，螢幕隨後會檢查每個 MCU。',
                      "Les autres MCU ne démarrent le nouveau firmware qu'après une vraie coupure :\r"
                      "1. Éteindre l'imprimante, attendre 10 secondes.\r"
                      "2. Rallumer. L'écran vérifie ensuite chaque MCU.",
                      'Los demás MCU solo arrancan el nuevo firmware tras un corte real de corriente:\r'
                      '1. Apaga la impresora y espera 10 segundos.\r'
                      '2. Enciéndela de nuevo. La pantalla comprueba luego cada MCU.'),
    'mh_ok': ('OK', 'OK', '确定', '確定', 'OK', 'OK'),
    # the display service started while a flash from the display still ran in its own scope (a restart of the
    # service, not of the printer): a notice without buttons until the scope has ended
    'mcu_bg_t': ('MCU-Firmware wird geschrieben', 'MCU firmware is being written', '正在写入 MCU 固件',
                 '正在寫入 MCU 韌體', 'Écriture du firmware MCU', 'Escribiendo el firmware MCU'),
    'mcu_bg_b': ('Bitte warten und den Drucker nicht ausschalten.\rDas Display macht weiter, sobald der Flash '
                 'beendet ist.',
                 'Please wait and do not switch the printer off.\rThe display carries on as soon as the flash has '
                 'ended.',
                 '请稍候，不要关闭打印机。\r刷写结束后屏幕会继续。',
                 '請稍候，不要關閉印表機。\r燒錄結束後螢幕會繼續。',
                 "Veuillez patienter et ne pas éteindre l'imprimante.\rL'écran reprend dès la fin du flash.",
                 'Espera y no apagues la impresora.\rLa pantalla sigue en cuanto termine el flash.'),
    # ... it has ended, and the state file does not say enough (its "::" lines went to the old service)
    'mcu_bg_lost': ('Der Flash lief während eines Neustarts des Displays weiter. Bitte den Drucker aus- und '
                    'einschalten; das Display prüft danach jede MCU.',
                    'The flash went on while the display restarted. Please switch the printer off and on; the '
                    'display then checks every MCU.',
                    '屏幕重新启动期间刷写仍在继续。请将打印机关机再开机，屏幕随后会检查每个 MCU。',
                    '螢幕重新啟動期間燒錄仍在繼續。請將印表機關機再開機，螢幕隨後會檢查每個 MCU。',
                    "Le flash a continué pendant un redémarrage de l'écran. Veuillez éteindre puis rallumer "
                    "l'imprimante ; l'écran vérifie ensuite chaque MCU.",
                    'El flash siguió durante un reinicio de la pantalla. Apaga y enciende la impresora; la '
                    'pantalla comprueba luego cada MCU.'),
}


def base_version(v):
    """'v0.13.0-699-gc707dd19-dirty' -> 'v0.13.0-699-gc707dd19': the kit's Klipper tree is dirty by design (the
    extras are copies), and the MCU firmware built from it says so as well -- or does not, when it was built
    elsewhere; the commit is what has to match"""
    v = (v or '').strip()
    return v[:-6] if v.endswith('-dirty') else v


MCU_MIN = (0, 13)                    # MCU firmware from this Klipper release on works with the kit's Klipper
RE_RELEASE = re.compile(r'^v?(\d+)\.(\d+)')


RE_MCU_LINE = re.compile(r'^(\S+): Current version (\S+)$', re.M)


def versions_in(message):
    """{Klipper object name: version} out of Klipper's "MCU Protocol error" text ("mcu: Current version v0.11.0-122-...").
    With firmware that does not fit Klipper answers no question about its MCUs, but it did read their versions: the page
    said "not reachable" for three boards that were there (first start after the factory system, 2026-12-26)"""
    return {name if name == 'mcu' else 'mcu ' + name: v for name, v in RE_MCU_LINE.findall(message or '')}


def mcu_status(have, want):
    """the one rule for the MCU firmware (the console menu uses the same): 'ok' Klipper's version, 'differs' another
    one from v0.13 on (works, an update is recommended), 'old' below v0.13 or not a version (has to be flashed),
    'unknown' not readable"""
    if not have:
        return 'unknown'
    if want and base_version(have) == base_version(want):
        return 'ok'
    m = RE_RELEASE.match(have.strip())
    return 'differs' if m and (int(m.group(1)), int(m.group(2))) >= MCU_MIN else 'old'


class McuMixin:
    def init_mcu(self):
        self.mcu_rows = []               # [{'id', 'obj', 'have', 'status'}] in flash order
        self.mcu_sel = set()
        self.mcu_want = ''               # Klipper's own version
        self.mcu_info = ''               # t_info: Klipper's word or the result
        self.mcu_note = ''               # t_step outside a run
        self.mcu_run = None              # while flashing: {'sel', 'cur', 'step', 'res': {id: ok|fail|needs-open}}
        self.mcu_proc = None
        self.mcu_starting = False        # mcu_flash between its checks and mcu_run (the scope probe): no second run
        self.mcu_help = None             # the help page shown: 'open' | 'buttons' | 'reset' | 'cycle'
        self.mcu_katapult_ok = False     # the toolhead was opened for Katapult (state 'opening' found at the start)
        self.mcu_resume_checked = False
        self.mcu_bg_checked = False      # looked once for a flash still running in its scope (mcu_bg_watch)
        self.mcu_bg = False              # such a flash runs: no Klipper question, no second flash
        self.mcu_verified = {}           # after the power-cycle: id -> True / False
        self.mcu_write_failed = set()    # ... of those, the ones whose write itself failed (row: "failed")
        self.mcu_done = {}               # the last run's results until the power-cycle (id -> ok|fail|needs-open)
        self.mcu_anim = None
        self.mcu_exec = asyncio.create_subprocess_exec     # tests put a fake process here
        self.mcu_old_task = None

    # ------------------------------------------------------------------ state across the power-cycle
    def mcu_state_path(self):
        return self.fw_path('mcuflash.json')

    # ------------------------------------------------------------------ older MCUs while Klipper is ready
    # Klipper runs with MCU firmware of another version as long as the protocol fits -- the test printer after the image with the
    # new Klipper: host v0.13.0-827, all three MCUs v0.13.0-699, "Printer is ready" -- so the trouble dialog never
    # comes. Asked ONLY when the kit asks for it with a new id in firmware/mcu/FLASH-REQUEST (2026-11-14:
    # "only when I say so") -- after a kit update, or after the first-run setup when the image ships a request.
    # Never on its own. (A Klipper that STOPS on an MCU error is another matter: its trouble dialog offers the flash.)
    def mcu_request(self):
        """the kit's current flash request id ('' when the kit asks for nothing): first line that is not a comment"""
        try:
            with open(REQUEST_FILE, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#'):
                        return line
        except OSError:
            pass
        return ''

    def mcu_request_check_soon(self):
        """Klipper is ready: a flash request of the kit this printer has not answered yet?"""
        req = self.mcu_request()
        if req and req != self.settings.get('mcu_request_seen'):
            self.mcu_old_check_soon(request=req)

    def mcu_old_check_soon(self, request=None):
        if self.mcu_old_task is None or self.mcu_old_task.done():
            self.mcu_old_task = self.spawn(self.mcu_old_check(request=request))

    def mcu_old_busy(self):
        return (self.klippy != 'ready' or self.mcu_run or self.mcu_defer() or self.printing or self.saver
                or getattr(self, 'klippy_dialog', None) or self.mcu_state_load().get('stage')
                or self.panel.current_page in ('confirm', 'kbd', 'mcuflash', 'mcuhelp', 'update', 'saver', 'boot'))

    async def mcu_old_check(self, request=None):
        """request: the kit's flash request id; without one nothing is asked"""
        if not request:
            return
        await self.sleep(OLD_DELAY)
        for n in range(OLD_TRIES):                   # Klipper may still be starting, a print may run: wait for quiet
            if not self.mcu_old_busy():
                break
            await self.sleep(OLD_RETRY)
        else:
            return
        want, have, _ = await self.mcu_versions()
        if not want or self.mcu_old_busy():
            return
        def answered():
            self.settings.set('mcu_request_seen', request)

        status = {m: mcu_status(have[m], want) for m, _ in MCUS}
        old = [m for m, _ in MCUS if status[m] in ('old', 'differs')]
        if not old:
            answered()                               # the MCUs already match: nothing to ask
            return
        # below v0.13: has to be flashed; only other versions from v0.13 on: a recommendation, same Later
        must = any(status[m] == 'old' for m in old)
        versions = sorted({base_version(have[m]) for m in old})
        log.info('MCU firmware %s, Klipper %s: asking (kit request %s)', ', '.join(versions), base_version(want),
                 request)

        async def flash():
            answered()
            await self.mcu_open(sel=old)

        title, body = ('mcu_old_t', 'mcu_old_b') if must else ('mcu_rec_t', 'mcu_rec_b')
        self.confirm(self.msg(title), self.msg(body, base_version(want), ', '.join(versions)),
                     action=flash, no=answered, worm='idea',
                     yes_label=self.msg('mcu_go'), no_label=self.msg('mcu_later'))

    def mcu_state_load(self):
        try:
            with open(self.mcu_state_path()) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def mcu_state_save(self, **data):
        path = self.mcu_state_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + '.tmp', 'w') as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(path + '.tmp', path)
            sync_dir(path)
        except OSError as e:
            log.warning('mcu flash state: %s', e)

    def mcu_save_cycle(self, sel, opened, res):
        """stage "powercycle", with the id of this boot: a restart of the display service alone (same boot) must not
        take the check that belongs after the power-cycle (audit 2026-11-26)"""
        self.mcu_state_save(stage='powercycle', sel=sel, opened=opened, res=res, boot=ownsystem.boot_id())

    async def mcu_disk_sync(self):
        """everything written so far onto the eMMC, the scripts' own markers too (F103_STATE), before the page asks for
        the power to be cut. Without it the power cut brought the stage "running" back, and the display asked for
        one more power-cycle after the owner had just done it (test printer, 2026-12-26)"""
        if not hasattr(os, 'sync'):
            return
        try:
            await asyncio.wait_for(asyncio.get_event_loop().run_in_executor(None, os.sync), 20)
        except Exception as e:                       # noqa: BLE001 -- slow or refused: the page comes anyway
            log.warning('sync before the power-cycle: %r', e)

    def mcu_state_clear(self):
        try:
            os.remove(self.mcu_state_path())
            sync_dir(self.mcu_state_path())
        except OSError:
            pass

    def mcu_toolhead_empty(self):
        """the toolhead was erased, or its firmware write broke off, and its Klipper firmware is not written yet
        (the record of install-katapult.sh / flash_mcus.sh)"""
        return os.path.exists(self.fw_path(F103_STATE))

    def mcu_toolhead_partial(self):
        """the record says "partial" (flash_mcus.sh, 2026-12-14): Katapult is there, the firmware write broke off --
        not an erased toolhead, and the texts say so"""
        try:
            with open(self.fw_path(F103_STATE), encoding='utf-8', errors='replace') as f:
                return f.read().split()[:1] == ['partial']
        except OSError:
            return False

    def mcu_toolhead_info(self):
        """the text key for the toolhead's record under the rows"""
        return 'mcu_partial_info' if self.mcu_toolhead_partial() else 'mcu_empty_info'

    def mcu_toolhead_offer(self):
        """an empty toolhead at the start: no power-cycle helps, the toolhead flash does -- offered as that"""
        info = self.mcu_toolhead_info()

        async def flash():
            await self.mcu_open(sel=['f103'], info=self.msg(info))
            await self.mcu_flash(['f103'])

        partial = info == 'mcu_partial_info'
        log.warning('MCU flash: the toolhead is %s (%s) -- offering the toolhead flash',
                    'incomplete' if partial else 'erased', F103_STATE)
        self.confirm(self.msg('mcu_partial_t' if partial else 'mcu_empty_t'),
                     self.msg('mcu_partial_b' if partial else 'mcu_empty_b'), action=flash, worm='work',
                     yes_label=self.msg('mcu_empty_go'), no_label=self.msg('mcu_later'), guard=self.update_free)
        self.confirm_back = 'home'

    # ------------------------------------------------------------------ when to offer it
    def mcu_defer(self):
        """a fresh install's first start comes first: the display flash, then the setup on the display"""
        return any(os.path.exists(self.fw_path(n)) for n in ('first-setup', 'display-flash.hold')) \
            or getattr(self, 'fw_flashing', False) or getattr(self, 'mcu_bg', False)

    def mcu_flash_running(self):
        """an MCU flash is under way: this service's own (from the Yes to its end), one it found still running in its
        scope after a restart, or any other that holds the scripts' lock (SSH, the terminal menu)"""
        return bool(getattr(self, 'mcu_run', None) or getattr(self, 'mcu_starting', False)
                    or getattr(self, 'mcu_bg', False) or mcu_lock_held())

    def mcu_flash_refused(self):
        """True, with the notice, while an MCU flash runs: a reboot, a shutdown, a Klipper or firmware restart, an
        update or another flash would cut it off in the middle of a write (2026-12-14). Only Power -> MCU firmware,
        which shows the run, stays open."""
        if not self.mcu_flash_running():
            return False
        log.warning('refused: an MCU flash is running')
        self.confirm(self.msg('busy_t'), self.msg('busy_mcu_b'), yes=False, worm=True)
        return True

    def mcu_trouble(self, message):
        """Klipper's message names an MCU that does not answer or does not fit: the flash is the cure"""
        return bool(message and MCU_TROUBLE.search(message))

    def mcu_resume_check(self):
        """on the first Home after the start: a flash waiting for the opened toolhead or for its power-cycle --
        or one still running in its scope, started by the display service before a restart of it"""
        if self.mcu_resume_checked or self.mcu_run or not getattr(self, 'fw_settled', True):
            return
        st = self.mcu_state_load()
        # stage "running" is written before a flash in its scope starts: without it no such flash can run
        if st.get('stage') == 'running' and not self.mcu_bg_checked:
            self.mcu_bg_checked = True
            self.spawn(self.mcu_bg_watch())          # comes back here when no flash runs (any more)
            return
        if self.mcu_defer():
            return
        self.mcu_resume_checked = True
        if st.get('stage') in ('opening', 'powercycle'):
            self.spawn(self.mcu_resume(st))
        elif st.get('stage') == 'running':           # the scope has ended before this service came up
            self.spawn(self.mcu_bg_end(st))
        elif self.mcu_toolhead_empty() and not self.printing:
            self.mcu_toolhead_offer()

    # ------------------------------------------------------------------ a flash that outlived the display service
    async def mcu_scope_active(self):
        """True while the flash's scope (SCOPE_UNIT) exists; False when it does not or nobody can tell"""
        try:
            _, out, _ = await self.cmd(['systemctl', '--user', 'is-active', SCOPE_UNIT], timeout=10)
        except Exception as e:
            log.warning('MCU flash scope: %s', e)
            return False
        return (out or '').strip() in ('active', 'activating', 'deactivating', 'reloading')

    async def mcu_bg_watch(self):
        """at the start: a flash still writing in its scope gets a notice and is waited for; then the normal
        resume check, which reads what the flash left in mcuflash.json"""
        if await self.mcu_scope_active():
            self.mcu_bg = True                       # mcu_defer: no Klipper question, Klipper is stopped on purpose
            log.warning('MCU flash: %s still runs (started before this display service) -- waiting for it',
                        SCOPE_UNIT)
            try:
                self.mcu_bg_show()
                while await self.mcu_scope_active():
                    await self.sleep(SCOPE_POLL)
                    if self.panel.current_page != 'confirm':  # the screensaver or a page tap took it away
                        self.mcu_bg_show()
            finally:
                self.mcu_bg = False
            log.warning('MCU flash: %s has ended', SCOPE_UNIT)
            if self.mcu_state_load().get('stage') != 'running' and self.panel.current_page == 'confirm' \
                    and getattr(self, 'confirm_seq', None) == getattr(self, 'mcu_bg_seq', None):
                self.panel.goto('home')              # nothing to report: the notice goes
        self.mcu_resume_check()

    def mcu_bg_show(self):
        self.confirm(self.msg('mcu_bg_t'), self.msg('mcu_bg_b'), buttons=False, worm=True)
        self.confirm_back = 'home'
        self.mcu_bg_seq = self.confirm_seq

    async def mcu_bg_end(self, st):
        """the scope has ended; its last "::" lines went to the old service. Only what mcuflash.json holds counts:
        a written F407 / F103 needs the power-cycle, a toolhead without Katapult has to be opened, everything known
        and nothing to power-cycle is checked right away -- and when the file does not say how it ended, the
        owner is asked for the power-cycle after which the page checks every MCU."""
        sel = [m for m, _ in MCUS if m in (st.get('sel') or [])]
        res = {m: r for m, r in (st.get('res') or {}).items() if m in sel}
        opened = bool(st.get('opened'))
        heard = {'sel': sel, 'res': res, 'why': {m: w for m, w in (st.get('why') or {}).items() if m in sel},
                 'fail': None}
        reflash = self.mcu_reflash_keys(heard)       # a write broke off: said first, Klipper is not waited for
        log.warning('MCU flash ended while the display was away: selected %s, known results %s', sel, res)
        if not sel:
            self.mcu_state_clear()
            return
        if res.get('f103') == 'needs-open':          # as at the end of a run here
            self.mcu_state_save(stage='opening', sel=sel)
            self.confirm(self.msg('mcu_later_t'), self.msg('mcu_later_b'), yes=False, worm='idea')
            self.confirm_back = 'home'
            return
        boot = st.get('boot')
        if boot and boot != ownsystem.boot_id() and not reflash:
            # The printer has started anew since (2026-12-26): the power-cycle that would be asked for below has
            # happened, or the power was cut in the middle of the flash. Either way every MCU is asked for its version
            # now; the request stays until all of them match.
            self.mcu_state_save(stage='powercycle', sel=sel, opened=opened, res=res, boot=boot)
            await self.mcu_open(sel=sel, verify=True, res=res, pending=True)
            return
        if any(res.get(m) == 'ok' for m in ('f407', 'f103')):
            # written: the script leaves Klipper stopped for the power-cycle (its abort handler as well)
            self.mcu_save_cycle(sel, opened, res)
            await self.mcu_read(sel)                 # the rows of the run page behind the help page's "OK"
            notes = self.mcu_notes(heard)
            self.mcu_done = dict(res)
            self.mcu_info = self.msg('mh_reflash_t' if any(k in REFLASH_KEYS for k in notes) else 'mh_cycle_t')
            failed = [m for m in sel if m in res and res[m] != 'ok']     # only those known to have failed
            self.mcu_help_show('cycle', opened=opened, failed=failed, notes=notes)
            return
        if all(m in res for m in sel):               # every result known, none needs the power-cycle
            self.mcu_state_clear()
            await self.mcu_open(sel=sel, verify=True, res=res, wait=not reflash)
            if reflash:
                self.confirm(self.msg('mcu_fail_t'), self.msg(reflash[0]), yes=False, worm=True)
                self.confirm_back = 'mcuflash'
            return
        self.mcu_save_cycle(sel, opened, res)
        self.confirm(self.msg('mh_cycle_t'), self.msg('mcu_bg_lost'), yes=False, worm=True)
        self.confirm_back = 'home'

    async def mcu_resume(self, st):
        sel = [m for m in st.get('sel', []) if m in dict(MCUS)]
        if st['stage'] == 'opening':
            self.mcu_state_clear()                       # asked once: a No does not come back on every start
            self.mcu_katapult_ok = True
            await self.mcu_open(sel=sel, info=self.msg('mcu_opened'))
            return
        boot = st.get('boot')
        if boot and boot == ownsystem.boot_id():
            # the same boot: only the display service was restarted, the power-cycle is still to come. The state
            # stays for it and the page says so again (a state without a boot id is checked as before)
            log.warning('MCU flash: still waiting for the power-cycle (display service restarted, same boot)')
            if self.printing:
                return
            res = {m: r for m, r in (st.get('res') or {}).items() if m in sel}
            await self.mcu_read(sel)
            self.mcu_done, self.mcu_info = dict(res), self.msg('mh_cycle_t')
            self.mcu_help_show('cycle', opened=bool(st.get('opened')),
                               failed=[m for m in sel if res.get(m) != 'ok'])
            return
        # A new boot alone is no reason to drop the request (2026-11-30): it was cleared here before the check, and
        # a main board still unreachable after a Linux reboot left neither the request nor a hint. mcu_verify ends
        # it when every MCU checks out and keeps it, with the next step, when not.
        await self.mcu_open(sel=sel, verify=True, res=st.get('res'), pending=True)

    # ------------------------------------------------------------------ versions
    async def mcu_versions(self):
        """(Klipper's version, {id: version on the MCU or ''}, Klipper's message when it is not ready)"""
        want, have, message = '', {m: '' for m, _ in MCUS}, ''
        try:
            info = await self.mr.call('printer.info')
            want = info.get('software_version') or ''
            if info.get('state') != 'ready':
                message = (info.get('state_message') or '').strip()
        except Exception as e:
            log.warning('printer.info: %s', e)
        if self.klippy == 'ready':
            objs = {o: ['mcu_version'] for _, names in MCUS for o in names}
            try:
                res = await self.mr.call('printer.objects.query', {'objects': objs})
                status = res.get('status', {})
                for m, names in MCUS:
                    for o in names:
                        if status.get(o, {}).get('mcu_version'):
                            have[m] = status[o]['mcu_version']
            except Exception as e:
                log.warning('mcu versions: %s', e)
        elif message:
            told = versions_in(message)
            for m, names in MCUS:
                have[m] = next((told[o] for o in names if o in told), '')
        return want, have, message

    async def mcu_read(self, sel=None):
        want, have, message = await self.mcu_versions()
        self.mcu_want = want
        rows = []
        for m, names in MCUS:
            v = have[m]
            status = mcu_status(v, want)
            rows.append({'id': m, 'have': v, 'status': status})
        self.mcu_rows = rows
        self.mcu_sel = set(sel) if sel else {r['id'] for r in rows if r['status'] != 'ok'}
        if message:
            self.mcu_info = self.msg('mcu_says', message.splitlines()[0][:150])
        elif want and all(r['status'] == 'ok' for r in rows):
            self.mcu_info = self.msg('mcu_all_ok', base_version(want))
        elif want and all(r['status'] in ('ok', 'differs') for r in rows):
            self.mcu_info = self.msg('mcu_differs', base_version(want))     # works: a hint, no warning
        else:
            self.mcu_info = self.msg('mcu_klipper', base_version(want)) if want else ''

    # ------------------------------------------------------------------ the page
    async def mcu_open(self, sel=None, info=None, verify=False, res=None, pending=False, wait=True):
        if self.mcu_run:
            self.mcu_show()
            return
        self.mcu_note, self.mcu_verified = self.msg('l_loading'), {}
        self.panel.goto('mcuflash')
        if verify:
            await self.mcu_verify(sel or [], res=res, pending=pending, wait=wait)
            return
        await self.mcu_read(sel)
        self.mcu_note = ''
        if info:
            self.mcu_info = info
        self.mcu_render()

    def mcu_help_pending(self):
        """a question of the script waits for its answer (mcu_help_ask)"""
        fut = getattr(self, 'mcu_help_fut', None)
        return fut is not None and not fut.done()

    def mcu_help_again(self):
        """While the script waits for an answer, its question is the page to show (2026-12-14): a panel that restarted,
        or another page pushed in front, left the help page, and More -> Power -> MCU firmware then showed the run page
        without buttons -- the script waited on with Klipper stopped and the lock held until the display service was
        restarted. True when the question was shown again."""
        if not self.mcu_help_pending():
            return False
        self.mcu_help_show(getattr(self, 'mcu_help_asking', None) or 'reset')
        return True

    def mcu_show(self):
        if self.mcu_help_again():
            return
        if self.panel.current_page != 'mcuflash':
            self.panel.goto('mcuflash')          # its preinit sends @mcu:open, which renders
        self.mcu_render()

    def mcu_event(self, action, arg):
        if action == 'open':
            if self.mcu_help_again():
                return
            self.mcu_render()
        elif self.mcu_run:                       # nothing to choose while it flashes
            return
        elif action == 'back':
            self.panel.goto('home')
        elif action == 'row':
            try:
                m = self.mcu_rows[int(arg) - 1]['id']
            except (ValueError, IndexError):
                return
            self.mcu_sel ^= {m}
            self.mcu_render()
        elif action == 'all':
            ids = {r['id'] for r in self.mcu_rows}
            self.mcu_sel = set() if ids and ids <= self.mcu_sel else ids
            self.mcu_render()
        elif action == 'go':
            self.mcu_ask()

    def mcu_row_state(self, row):
        """(text, palette key) on the right of a row"""
        m, run = row['id'], self.mcu_run
        if self.mcu_verified and m in self.mcu_verified:
            if self.mcu_verified[m]:
                return self.msg('mcu_r_done'), 'ok'
            # a failed write says "failed", not "does not match": its version may well match (the old one runs)
            return self.msg('mcu_r_fail' if m in self.mcu_write_failed else 'mcu_r_bad'), 'danger_hi'
        res = run['res'].get(m) if run else self.mcu_done.get(m)
        if res or (run and m in run['sel']):
            if res == 'ok':
                return self.msg('mcu_r_ok'), 'ok'
            if res == 'needs-open':
                return self.msg('mcu_r_open'), 'accent_hi'
            if res:
                return self.msg('mcu_r_fail'), 'danger_hi'
            if run['cur'] == m:
                step = run.get('step') or 'build'
                key = 'mcu_r_' + ('probe' if step == 'probe' else 'katapult' if step.startswith('katapult')
                                  else 'flash' if step == 'flash' else 'build')
                return self.msg(key), 'accent_hi'
            return self.msg('mcu_r_wait'), 'muted'
        key, colour = {'ok': ('mcu_st_ok', 'ok'), 'differs': ('mcu_st_old', 'text'),
                       'old': ('mcu_st_too_old', 'accent_hi')}.get(
            row['status'], ('mcu_st_unknown', 'muted'))
        return self.msg(key), ('muted' if run else colour)

    def mcu_percent(self):
        run = self.mcu_run
        if not run or not run['sel']:
            return 0
        done = 0.0
        for m in run['sel']:
            if m in run['res']:
                done += 1
            elif run['cur'] == m:
                done += STEP_SHARE.get(run.get('step') or 'build', 0.1)
        return int(done * 100 / len(run['sel'])) // 10 * 10

    def mcu_render(self):
        if self.panel.current_page != 'mcuflash':
            return
        p, run = self.panel, self.mcu_run
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        for n in range(1, ROWS + 1):
            row = self.mcu_rows[n - 1] if n <= len(self.mcu_rows) else None
            p.vis('mcuflash', 'p_chk%d' % n, row is not None)
            if row is None:
                for name in ('t_nm', 't_ver', 't_st'):
                    p.set('mcuflash.%s%d.txt' % (name, n), '')
                continue
            ticked = row['id'] in (run['sel'] if run else self.mcu_sel)
            state, colour = self.mcu_row_state(row)
            name = self.msg('mcu_' + row['id'])
            p.set('mcuflash.p_chk%d.pic' % n, check + (9 if ticked else 8))
            p.set('mcuflash.t_nm%d.font' % n, 8 if all(ord(ch) < 0x180 for ch in name) else 4)
            p.set('mcuflash.t_nm%d.txt' % n, name)
            p.set('mcuflash.t_ver%d.txt' % n, '%s → %s' % (base_version(row['have']) or '–',
                                                          base_version(self.mcu_want) or '?'))
            p.set('mcuflash.t_st%d.pco' % n, self.colour(colour))
            p.set('mcuflash.t_st%d.txt' % n, state)
        p.set('mcuflash.t_info.txt', self.mcu_info)
        if run:
            sel = run['sel']
            cur = run['cur'] if run['cur'] in sel else sel[0]
            percent = self.mcu_percent()
            p.set('mcuflash.t_step.pco', self.colour('text'))
            p.set('mcuflash.t_step.txt', '%d / %d · %s' % (sel.index(cur) + 1, len(sel), self.msg('mcu_' + cur)))
            p.set('mcuflash.t_pct.txt', '%d %%' % percent)
            p.set('mcuflash.j_prog.val', percent)
        else:
            p.set('mcuflash.t_step.pco', self.colour('muted'))
            p.set('mcuflash.t_step.txt', self.mcu_note or self.msg('mcu_hint', len(self.mcu_sel)))
            p.set('mcuflash.t_pct.txt', '')
        p.vis('mcuflash', 'j_prog', bool(run))
        for name, box in (('b_all', (70, 410, 174, 64)), ('b_go', (520, 410, 274, 64))):
            p.vis('mcuflash', name, not run)
            if run:                              # the shapes stay in the page picture: paint the page over them
                p.command('fill %d,%d,%d,%d,%d' % (box + (self.colour('bg'),)))

    # ------------------------------------------------------------------ question and run
    def mcu_ask(self):
        if self.mcu_run or self.mcu_starting:    # one is on its way: its page shows it
            return
        if self.printing:
            self.confirm(self.msg('busy_t'), self.msg('busy_b'), yes=False, worm=True)
            return
        sel = [m for m, _ in MCUS if m in self.mcu_sel]
        if not sel:
            self.confirm(self.msg('mcu_none_t'), self.msg('mcu_none_b'), yes=False, worm='idea')
            return
        lines = ['%d. %s' % (n, self.msg('mcu_' + m)) for n, m in enumerate(sel, 1)]
        self.confirm(self.msg('mcu_ask_t'), '\r'.join(lines + [self.msg('mcu_ask_b')]),
                     action=lambda: self.mcu_flash(sel), worm='think', guard=self.update_free)
        self.confirm_back = 'mcuflash'

    async def mcu_flash(self, sel):
        if self.printing or self.mcu_run or self.mcu_starting:
            return
        if self.mcu_bg:                          # the one started before a restart of this service still runs
            self.confirm(self.msg('mcu_fail_t'), self.msg('mcu_fail_busy'), yes=False, worm=True)
            return
        args = ['bash', SCRIPT, '--ui', 'display'] + (['--install-katapult'] if self.mcu_katapult_ok else []) + sel
        # the scope probe takes seconds: a second Yes meanwhile started another run, which ended at the script's
        # lock and cleared mcu_run / mcu_proc under the first one (review 2026-11-27) -- held from here on
        self.mcu_starting = True
        try:
            scope = await self.mcu_scope()
        finally:
            self.mcu_starting = False
        if self.printing:                        # a print started while the probe ran: nothing is stopped
            log.warning('MCU flash: a print started meanwhile -- not started')
            return
        log.warning('MCU flash from the display: %s', ' '.join(args[2:]))
        args = scope + args
        self.mcu_run = {'sel': list(sel), 'cur': None, 'step': None, 'res': {}, 'cycle': False, 'opened': False,
                        'scoped': bool(scope), 'why': {}, 'fail': None}
        self.mcu_run_save()
        self.mcu_verified, self.mcu_info, self.mcu_done = {}, '', {}
        self.mcu_show()
        fail = None
        try:
            self.mcu_proc = await self.mcu_exec(*args, stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            while True:
                line = await self.mcu_proc.stdout.readline()
                if not line:
                    break
                line = line.decode('utf-8', 'replace').strip()
                if line.startswith('::'):
                    fail = await self.mcu_line(line[2:].split()) or fail
            rc = await self.mcu_proc.wait()
            if rc and not fail:
                fail = 'rc=%s' % rc
        except Exception as e:
            log.error('MCU flash: %r', e)
            fail = str(e)
        finally:
            self.mcu_proc = None
            self.mcu_anim_stop()
        run, self.mcu_run = self.mcu_run, None
        self.mcu_katapult_ok = False
        if self.mcu_state_load().get('stage') == 'running':
            self.mcu_state_clear()               # heard to the end here: what follows saves its own stage
        if run['res'].get('f103') == 'needs-open':
            self.mcu_state_save(stage='opening', sel=run['sel'])
            self.confirm(self.msg('mcu_later_t'), self.msg('mcu_later_b'), yes=False, worm='idea')
            self.confirm_back = 'home'
            return
        reflash = self.mcu_reflash_keys(run)
        if run['cycle']:                         # written: the help page says power-cycle, the state waits for it
            first = reflash or [k for k in self.mcu_notes(run) if k in REFLASH_KEYS]
            self.mcu_done = dict(run['res'])
            self.mcu_info = self.msg('mh_reflash_t' if first else 'mh_cycle_t')
            if self.panel.current_page == 'mcuflash':
                self.mcu_render()
            return
        if fail:
            log.error('MCU flash stopped: %s', fail)
            key = 'mcu_fail_' + fail
            if reflash and fail.startswith('aborted'):
                key = reflash[0]                 # which board to flash again says more than "ended early"
            body = self.msg(key) if key in MSG else self.msg('mcu_fail_other', fail[:80])
            self.confirm(self.msg('mcu_fail_t'), body, yes=False, worm=True)
            self.confirm_back = 'mcuflash'
            await self.mcu_read()
            return
        # only the host MCU (no power-cycle): Klipper is started again. The whole run was heard here, so an MCU
        # without "result ok" was not written, whatever version it shows (2026-11-30)
        # A write that broke off (2026-12-14): the script leaves Klipper stopped, so the check does not wait the two
        # minutes for it -- the notice to flash again comes at once.
        await self.mcu_verify(run['sel'], res={m: run['res'].get(m, 'missing') for m in run['sel']},
                              wait=not reflash)
        keys = self.mcu_why_keys(run)
        if keys:                                 # the run went on without it: say why it is not written
            # a broken-off write first: it is the one that must not wait for a power-off (2026-12-14)
            key = reflash[0] if reflash else keys[0]
            self.confirm(self.msg('mcu_unreach_t' if key == 'mcu_fail_unreachable' else 'mcu_fail_t'),
                         self.msg(key), yes=False, worm=True)
            self.confirm_back = 'mcuflash'

    async def mcu_scope(self):
        """SCOPE when systemd-run can start a user scope here (tried with `true`), else [] (the plain child)"""
        try:
            rc, _, err = await self.cmd(SCOPE + ['true'], timeout=15)
        except Exception as e:
            rc, err = None, str(e)
        if rc == 0:
            # the test run used the same unit name: the real one fails while that scope is still being collected
            looks, pause = SCOPE_FREE
            for _ in range(looks):
                if not await self.mcu_scope_active():
                    return list(SCOPE)
                await self.sleep(pause)
            rc, err = 'busy', '%s still there' % SCOPE_UNIT
        log.warning('MCU flash: no own scope (systemd-run: rc %s %s) -- it runs inside the display service',
                    rc, (err or '').strip()[-120:])
        return []

    def mcu_run_save(self):
        """stage "running" for a flash in its own scope: what a display service started meanwhile can know"""
        run = self.mcu_run
        if run and run.get('scoped') and not run['cycle']:
            extra = {'why': dict(run['why'])} if run.get('why') else {}     # a broken-off write (mcu_bg_end)
            self.mcu_state_save(stage='running', sel=run['sel'], opened=run['opened'], res=run['res'],
                                boot=ownsystem.boot_id(), **extra)

    async def mcu_line(self, words):
        """one '::' line of the script; returns the reason when it gave up"""
        if not words:
            return None
        kind, rest = words[0], words[1:]
        run = self.mcu_run
        log.info('mcu flash: %s', ' '.join(words))
        if kind == 'start' and rest:
            run['cur'], run['step'] = rest[0], 'build'
        elif kind == 'step' and len(rest) >= 2:
            run['cur'], run['step'] = rest[0], rest[1]
        elif kind == 'result' and len(rest) >= 2:
            run['res'][rest[0]] = rest[1] if rest[1] in ('ok', 'needs-open') else 'fail'
            if run['res'][rest[0]] == 'fail' and len(rest) >= 3:
                run.setdefault('why', {})[rest[0]] = rest[2]      # "result f407 fail unreachable"
            self.mcu_run_save()
        elif kind == 'ask' and rest:
            run['opened'] = run['opened'] or rest[0] in ('katapult-open', 'katapult-buttons')
            opening = rest[0] == 'katapult-open'
            if opening:
                # The page tells the owner to switch off, open the toolhead and switch on, and that the display carries
                # on here. Stage "opening" used to be saved only after "Later": a plain power-off left "running", and
                # after the power-on the display said the flash had gone on while it restarted and asked for one more
                # power-cycle, though nothing had been written -- the script asks this before anything is (2026-12-14).
                # So it is saved now, before the owner can switch off, with or without the scope; the answer "already
                # open" takes it back below.
                self.mcu_state_save(stage='opening', sel=run['sel'])
            else:
                self.mcu_run_save()
            answer = await self.mcu_help_ask(rest[0])
            if opening and answer and self.mcu_state_load().get('stage') == 'opening':
                if run.get('scoped'):
                    self.mcu_run_save()          # the run goes on: "running" again, for a restart of this service
                else:
                    self.mcu_state_clear()       # a plain child ends with this service: nothing to resume from
            if self.mcu_proc and self.mcu_proc.stdin:
                self.mcu_proc.stdin.write(b'yes\n' if answer else b'no\n')
                await self.mcu_proc.stdin.drain()
            self.mcu_show()
            return None
        elif kind == 'powercycle':
            run['cycle'] = True
            self.mcu_save_cycle(run['sel'], run['opened'], run['res'])
            await self.mcu_disk_sync()               # the next words ask for the power to be cut
            # the script sends "powercycle" when at least one MCU was written; a selected one without "result ok"
            # (its Katapult step or its write failed) must not be shown as written
            failed = [m for m, _ in MCUS if m in run['sel'] and run['res'].get(m) != 'ok']
            self.mcu_help_show('cycle', opened=run['opened'] or self.mcu_katapult_ok, failed=failed,
                               notes=self.mcu_notes(run))
            return None
        elif kind == 'fail':
            if rest and rest[0] == 'katapult-cancelled':     # the owner's own "Cancel": no error notice for it
                return None
            run['fail'] = rest[0] if rest else 'failed'
            return run['fail']
        if self.panel.current_page == 'mcuflash':
            self.mcu_render()
        return None

    def mcu_notes(self, run):
        """text keys for what the run said went wrong, as far as there is a text for it: the power-cycle page shows
        them under its own words (there is no error notice after a run that wrote an MCU)"""
        keys = []
        for key in self.mcu_why_keys(run):
            if key not in keys:
                keys.append(key)
        fail = run.get('fail')
        if fail and 'mcu_fail_' + fail in MSG and fail != 'aborted':
            if 'mcu_fail_' + fail not in keys:
                keys.append('mcu_fail_' + fail)
        # Beside a fail reason, not instead of it (2026-12-14): "aborted-written" left the erased toolhead unsaid. Only
        # the Katapult step's own sentences already say the head is empty.
        if 'f103' in run['sel'] and run['res'].get('f103') != 'ok' and self.mcu_toolhead_empty() \
                and 'mcu_fail_partial' not in keys and fail not in TOOLHEAD_SAID:
            keys.append(self.mcu_toolhead_info())    # erased by this run or an earlier one: not fixed by the cycle
        return keys

    def mcu_why_keys(self, run):
        """the text keys of the "result <mcu> fail <why>" lines that have a sentence of their own, in MCU order
        (2026-12-14: besides the main board's unreachable / ambiguous, a failed build and a broken-off toolhead
        write)"""
        whys = run.get('why') or {}
        keys = []
        for m, _ in MCUS:
            why = whys.get(m)
            if why in WHY_NOTES.get(m, ()):
                keys.append(WHY_KEY.get((m, why), 'mcu_fail_' + why))
        return keys

    def mcu_reflash_keys(self, run):
        """the run's "flash this board again before switching off" notes (REFLASH_KEYS), in MCU order"""
        return [k for k in self.mcu_why_keys(run) if k in REFLASH_KEYS]

    # ------------------------------------------------------------------ the help page
    async def mcu_help_ask(self, what):
        """show the page for the owner's hands and wait for its answer: True on the right-hand button"""
        fut = asyncio.get_event_loop().create_future()
        self.mcu_help_fut = fut
        self.mcu_help_asking = HELP_KIND.get(what, 'reset')     # mcu_show brings it back while unanswered
        self.mcu_help_show(self.mcu_help_asking)
        try:
            return await fut
        finally:
            self.mcu_help_fut = None
            self.mcu_anim_stop()

    def mcu_help_show(self, kind, opened=False, failed=(), notes=()):
        self.mcu_help = kind
        self.mcu_help_opened = opened
        self.mcu_help_failed = list(failed)      # 'cycle': the selected MCUs that were not written
        self.mcu_help_notes = list(notes)        # 'cycle': text keys of why (mcu_notes)
        if self.panel.current_page != 'mcuhelp':
            self.panel.goto('mcuhelp')           # its preinit sends @mcuhelp:open, which renders
        self.mcu_help_render()

    def mcu_help_render(self):
        if self.panel.current_page != 'mcuhelp' or not self.mcu_help:
            return
        p, kind = self.panel, self.mcu_help
        texts = {'open': ('mh_open_t', 'mh_open_b', 'mh_open_no', 'mh_open_yes'),
                 'buttons': ('mh_btn_t', 'mh_btn_b', 'mh_cancel', 'mh_done'),
                 'reset': ('mh_reset_t', 'mh_reset_b', 'mh_cancel', 'mh_done'),
                 'reset2': ('mh_reset2_t', 'mh_reset2_b', 'mh_cancel', 'mh_done'),
                 'cycle': ('mh_cycle_t', 'mh_cycle_close' if getattr(self, 'mcu_help_opened', False)
                           else 'mh_cycle_b', None, 'mh_ok')}[kind]
        photo = kind in ('buttons', 'reset', 'reset2')
        notes = list(getattr(self, 'mcu_help_notes', None) or ()) if kind == 'cycle' else []
        # A board to flash again first (2026-12-14): its note comes before the switch-off steps, under its own title --
        # it said "do not switch off" below a title and steps that said "switch off and on".
        first = [k for k in notes if k in REFLASH_KEYS]
        title = 'mh_reflash_t' if first else texts[0]
        # an empty text still paints its piece of the page picture: the unused one goes away, or t_wide would
        # cover the photo
        p.vis('mcuhelp', 't_wide' if photo else 't_body', False)
        p.vis('mcuhelp', 'p_photo', photo)
        p.vis('mcuhelp', 't_body' if photo else 't_wide', True)
        p.set('mcuhelp.t_title.x', 396 if photo else 36)      # beside the photo, or over the wide text; after the photo's place
        p.set('mcuhelp.t_title.txt', self.msg(title))
        body = self.msg(texts[1])
        failed = getattr(self, 'mcu_help_failed', None) if kind == 'cycle' else None
        if failed:
            body = '\r'.join((self.msg('mh_cycle_fail', ', '.join(self.msg('mcu_' + m) for m in failed)),
                               self.msg(texts[1] if self.mcu_help_opened else 'mh_cycle_rest')))
        if kind == 'cycle':
            body = '\r'.join([self.msg(k) for k in first] + [body] + [self.msg(k) for k in notes if k not in first])
        p.set('mcuhelp.t_body.txt', body if photo else '')
        p.set('mcuhelp.t_wide.txt', '' if photo else body)
        if photo:
            p.set('mcuhelp.p_photo.pic', PICS['mcu_photo_base'])
        p.vis('mcuhelp', 'b_no', texts[2] is not None)
        if texts[2]:
            p.set('mcuhelp.b_no.txt', self.msg(texts[2]))
        p.set('mcuhelp.b_yes.txt', self.msg(texts[3]))
        self.cover_hidden_buttons()              # "switch off and on" has one button: no empty shape beside it
        if kind == 'buttons':
            self.mcu_anim_start()

    def mcu_help_event(self, action):
        if action == 'open':
            self.mcu_help_render()
            return
        fut = getattr(self, 'mcu_help_fut', None)
        kind, self.mcu_help = self.mcu_help, None
        if fut and not fut.done():
            fut.set_result(action == 'yes')
            self.mcu_show()
        elif kind == 'cycle':                    # "OK": the run page, which says the same until the power-cycle
            self.mcu_show()
        else:
            self.panel.goto('home')

    def mcu_anim_start(self):
        self.mcu_anim_stop()
        self.mcu_anim = self.spawn(self.mcu_anim_loop())

    def mcu_anim_stop(self):
        if self.mcu_anim:
            self.mcu_anim.cancel()
            self.mcu_anim = None

    async def mcu_anim_loop(self):
        """the button sequence on the board, frame by frame, until the owner answers"""
        base = PICS['mcu_photo_base']
        await self.sleep(1.5)                    # the board with both buttons marked first
        while self.panel.current_page == 'mcuhelp' and self.mcu_help == 'buttons':
            for frame, secs in ANIM:
                self.panel.set('mcuhelp.p_photo.pic', base + 1 + frame)
                await self.sleep(secs)
            self.panel.set('mcuhelp.p_photo.pic', base)
            await self.sleep(1.5)

    # ------------------------------------------------------------------ after the power-cycle
    async def mcu_verify(self, sel, res=None, pending=False, wait=True):
        """Klipper up again: does every flashed MCU run Klipper's version?

        res: the write results ({id: ok|fail|...}). Since 2026-11-30 a selected MCU counts only with a written result
        AND Klipper's version read afterwards: a failed host MCU install left the old host MCU running, its version
        matched, and the page said "done". A result missing from res is judged by the version alone (a state from
        before, or a run whose end the display did not hear) -- the caller that heard the whole run fills it in.
        pending: the power-cycle request in mcuflash.json; it ends only when this check succeeds.
        wait=False: no wait for Klipper -- the script left it stopped (a write broke off, 2026-12-14)."""
        self.mcu_note = self.msg('mcu_wait_klipper')
        self.mcu_render()
        waited = 0 if wait else VERIFY_WAIT
        while self.klippy != 'ready' and waited < VERIFY_WAIT:
            await self.sleep(3)
            waited += 3
        await self.mcu_read(sel)
        self.mcu_note = ''
        res = res or {}
        self.mcu_write_failed = {m for m in sel if m in res and res[m] != 'ok'}
        self.mcu_verified = {r['id']: r['status'] == 'ok' and r['id'] not in self.mcu_write_failed
                             for r in self.mcu_rows if r['id'] in sel}
        self.mcu_done = {}
        good = bool(self.mcu_verified) and all(self.mcu_verified.values())
        if good:
            self.mcu_info = self.msg('mcu_result_ok', base_version(self.mcu_want))
            self.mcu_sel = set()
            if pending:
                self.mcu_state_clear()
        else:
            if self.klippy == 'ready':           # else Klipper's own word (mcu_read) says more than ours
                self.mcu_info = self.msg('mcu_result_bad')
            self.mcu_sel = {m for m, ok in self.mcu_verified.items() if not ok}
            if pending:                          # the request stays for the next start, the next step is said
                self.mcu_note = self.msg('mcu_check_again')
            if 'f103' in sel and self.mcu_toolhead_empty():
                self.mcu_info = self.msg(self.mcu_toolhead_info())      # no power-cycle helps here: the way out
        log.info('MCU flash checked: %s (write failed: %s)', self.mcu_verified, sorted(self.mcu_write_failed))
        self.mcu_render()
