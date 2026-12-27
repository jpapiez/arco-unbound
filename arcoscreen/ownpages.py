# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Host side of the pages added on 2026-11-09 (mixin for ownpanel.OwnScreen): move, temperatures, calibrate,
the plain filament page (no AMS), the no-AMS note on home and the privacy mode.

Events:
  @move:open|jog <x|y|z> <+1|-1>|step <n>|home <xy|all>|off|force
  @temps:open|set <n|b> <deg>|step <n|b> <+-5>|alloff
  @calib:open|mesh|shaper|screws|ztilt|pid|zoff <+1|-1>|zstep|zsave   (zoff -1 raises the nozzle; zstep: none)
  @calib:apos <cut|purge>|ajog x <+1|-1>|astep|asave     AMS positions card (cutter lever, purge chute)
  @calib:zinfo                         the Z offset explanation, with "Test print" (the Z offset test print)
  @fil:open|heat|cool|load|unload|extrude|retract
  @system:privacy                      privacy mode on (after a warning) / off
  @home:ams                            without an AMS the host turns to the plain filament page

Moving: an axis that is not homed refuses to jog unless "forced move" is ticked (after a warning). A forced jog
marks only that axis homed at the middle of its range (SET_KINEMATIC_POSITION ... SET_HOMED=<a>), moves
relatively and clears the homed flag again, so a real homing is still needed before printing. Forced steps are
capped at 10 mm. Nothing moves while a print runs (Z offset babysteps excepted).

Calibrate: a running calibration shows "running" on its tile; Z tilt and bed screws end with a result dialog.
The AMS positions card drives the head to the cutter or the chute (ARCO_AMS_GOTO, homing first after a question),
jogs it in small steps and saves the spot with ARCO_AMS_SET_CUT / ARCO_AMS_SET_PURGE (save_variables, no restart).
"""
import logging
import math
import os
import re
import time

from . import ownams, own_hmi, textfit, views
from .ownams import ams_choices, temp_choices
from .panel import Raw

log = logging.getLogger('arcoscreen.ownpages')

MSG = {   # key: (de, en, zh_hans, zh_hant, fr, es)
    'no_ams': ('Kein AMS – Einfarbdruck', 'No AMS – single-colour printing', '无 AMS – 单色打印', '無 AMS – 單色列印',
               "Pas d'AMS – impression monochrome", 'Sin AMS – impresión monocolor'),
    # (2026-12-14) the AMS connected but silent for HOME_MUTE_WAIT: in t_noams instead of grey circles
    'no_ams_mute': ('AMS antwortet nicht – aus? Drucken geht auch ohne.',
                    'AMS not answering – switched off? Printing works without it.',
                    'AMS 无响应 – 已关机？没有它也能打印。', 'AMS 無回應 – 已關機？沒有它也能列印。',
                    "L'AMS ne répond pas – éteint ? On imprime sans lui.",
                    'El AMS no responde – ¿apagado? Se imprime sin él.'),
    'mv_force': ('Bewegen ohne Referenzfahrt', 'Move without homing', '未归零也可移动', '未歸零也可移動',
                 'Déplacer sans origine', 'Mover sin home'),
    'mv_pos': ('X %s   Y %s   Z %s', 'X %s   Y %s   Z %s', 'X %s   Y %s   Z %s', 'X %s   Y %s   Z %s',
               'X %s   Y %s   Z %s', 'X %s   Y %s   Z %s'),
    'mv_nohome_t': ('Achse nicht referenziert', 'Axis not homed', '轴未归零', '軸未歸零', 'Axe sans origine', 'Eje sin home'),
    'mv_nohome_b': ('Zuerst »Alle Achsen« drücken oder »Bewegen ohne Referenzfahrt« ankreuzen.',
                    'Press "Home all" first or tick "Move without homing".',
                    '请先按“全部归零”，或勾选“未归零也可移动”。', '請先按「全部歸零」，或勾選「未歸零也可移動」。',
                    'Appuyer d\'abord sur "Origine" ou cocher "Déplacer sans origine".',
                    'Primero pulsar "Home ejes" o marcar "Mover sin home".'),
    'mv_force_t': ('Ohne Referenzfahrt bewegen?', 'Move without homing?', '未归零就移动？', '未歸零就移動？',
                   'Déplacer sans origine ?', '¿Mover sin home?'),
    'mv_force_b': ('Der Drucker kennt die Position nicht: keine Endlagen, keine Kollisionsprüfung. Nur in kleinen '
                   'Schritten und mit Blick auf Düse und Bett fahren. Vor dem Drucken neu referenzieren.',
                   'The printer does not know where it is: no end limits, no collision check. Move in small steps '
                   'and watch the nozzle and the bed. Home again before printing.',
                   '打印机不知道当前位置：没有行程限位，也没有碰撞检查。请小步移动并注意喷嘴和热床。打印前请重新归零。',
                   '印表機不知道目前位置：沒有行程限位，也沒有碰撞檢查。請小步移動並注意噴嘴和熱床。列印前請重新歸零。',
                   "L'imprimante ne connaît pas sa position : pas de limites, pas de contrôle de collision. Déplacer par petits pas en surveillant la buse et le plateau. Refaire l'origine avant d'imprimer.",
                   'La impresora no conoce su posición: sin límites de recorrido ni control de colisiones. Mover en pasos pequeños vigilando la boquilla y la cama. Hacer home de nuevo antes de imprimir.'),
    'busy_print_t': ('Druck läuft', 'Printing', '正在打印', '正在列印', 'Impression', 'Imprimiendo'),
    'busy_print_b': ('Das geht erst nach dem Druck.', 'Only after the print has finished.', '请在打印结束后再操作。',
                     '請在列印結束後再操作。', "Possible seulement après l'impression.", 'Disponible al terminar la impresión.'),
    'cold_t': ('Düse zu kalt', 'Nozzle too cold', '喷嘴温度过低', '噴嘴溫度過低', 'Buse trop froide', 'Boquilla muy fría'),
    'cold_b': ('Erst auf mindestens %d °C aufheizen.', 'Heat to at least %d °C first.', '请先加热到至少 %d °C。',
               '請先加熱到至少 %d °C。', "Chauffer d'abord à %d °C minimum.", 'Primero calentar a %d °C como mínimo.'),
    # load / unload on the plain page while an AMS is connected (2026-11-21): they only move the extruder,
    # the AMS neither feeds nor pulls back -- that is the AMS page's job
    'f_ams_t': ('Mit dem AMS laden', 'Load with the AMS', '请用 AMS 进退料', '請用 AMS 進退料', "Charger avec l'AMS",
                'Cargar con el AMS'),
    # 2026-11-22: say that these two buttons are for single colour without an AMS
    'f_ams_b': ('Laden und Entladen hier sind nur für Einfarbdruck ohne AMS. Mit AMS auf der AMS-Seite laden '
                'und entladen. Vorschieben und Zurück gehen auch hier.',
                'Load and unload here are only for single-colour printing without the AMS. With the AMS, load and '
                'unload on the AMS page. Extrude and retract work here too.',
                '此处的进料和退料仅用于无 AMS 的单色打印。使用 AMS 时请在 AMS 页面进料和退料。挤出和回抽在此处也可用。',
                '此處的進料和退料僅用於無 AMS 的單色列印。使用 AMS 時請在 AMS 頁面進料和退料。擠出和回抽在此處也可用。',
                "Charger et retirer ici servent uniquement à l'impression monochrome sans AMS. Avec l'AMS, "
                "charger et retirer sur la page AMS. Extruder et rétracter fonctionnent aussi ici.",
                'Cargar y retirar aquí solo sirven para imprimir en un color sin AMS. Con el AMS, cargar y retirar '
                'en la página AMS. Extruir y retraer también funcionan aquí.'),
    # extrude: how far, and with an AMS it feeds along (ARCO_AMS_EXTRUDE, 2026-11-21)
    'f_ext_btn': ('Vorschieben …', 'Extrude …', '挤出 …', '擠出 …', 'Extruder …', 'Extruir …'),
    'f_ext_t': ('Wie weit vorschieben?', 'How far to extrude?', '挤出多少？', '擠出多少？',
                'Quelle longueur extruder ?', '¿Cuánto extruir?'),
    'f_ext_ams': ('Das AMS schiebt mit.', 'The AMS feeds along.', 'AMS 同步送料。', 'AMS 同步送料。',
                  "L'AMS alimente en même temps.", 'El AMS alimenta a la vez.'),
    'f_ext_t_ams': ('Vorschieben, AMS schiebt mit', 'Extrude, the AMS feeds along', '挤出（AMS 同步送料）',
                    '擠出（AMS 同步送料）', "Extruder, l'AMS alimente", 'Extruir, el AMS alimenta'),
    'f_ext_fail': ('Vorschieben fehlgeschlagen', 'Extrude failed', '挤出失败', '擠出失敗', "Échec de l'extrusion",
                   'Extrusión fallida'),
    'temp_pair': ('%d / %d °C', '%d / %d °C', '%d / %d °C', '%d / %d °C', '%d / %d °C', '%d / %d °C'),
    'temp_one': ('%d °C', '%d °C', '%d °C', '%d °C', '%d °C', '%d °C'),
    'c_done': ('Fertig: %s', 'Done: %s', '完成：%s', '完成：%s', 'Terminé : %s', 'Hecho: %s'),
    'c_fail': ('Fehler: %s', 'Error: %s', '错误：%s', '錯誤：%s', 'Erreur : %s', 'Error: %s'),
    'c_mesh_t': ('Bed Mesh messen?', 'Probe the bed mesh?', '测量热床网格？', '測量熱床網格？',
                 'Mesurer le maillage ?', '¿Medir la malla?'),
    'c_mesh_b': ('Referenzfahrt, dann tastet der Drucker das Bett ab (einige Minuten).',
                 'The printer homes, then probes the bed (a few minutes).', '打印机先归零，然后探测热床（几分钟）。',
                 '印表機先歸零，然後探測熱床（幾分鐘）。',
                 "Mise à l'origine, puis palpage du plateau (quelques minutes).",
                 'La impresora hace home y luego sondea la cama (unos minutos).'),
    'c_heat': (' Vorher heizt er das Bett auf %d °C und die Düse auf %d °C (so misst er wie beim Drucken).',
               ' First the bed heats to %d °C and the nozzle to %d °C (it measures as when printing).',
               '开始前热床加热到 %d °C、喷嘴加热到 %d °C（与打印时相同的状态下测量）。',
               '開始前熱床加熱到 %d °C、噴嘴加熱到 %d °C（與列印時相同的狀態下測量）。',
               " D'abord le plateau chauffe à %d °C et la buse à %d °C (mesure comme à l'impression).",
               ' Antes calienta la cama a %d °C y la boquilla a %d °C (mide como al imprimir).'),
    'c_bw': ('Belt-Warmup vorher', 'Belt warm-up first', '先进行皮带预热', '先進行皮帶預熱',
             'Échauffement des courroies avant', 'Calentar correas antes'),
    'c_shaper_t': ('Input Shaper messen?', 'Measure the input shaper?', '测量输入整形？', '測量輸入整形？',
                   "Mesurer l'Input Shaper ?", '¿Medir el input shaper?'),
    'c_shaper_b': ('Der Drucker schüttelt X und Y durch (laut, einige Minuten).',
                   'The printer shakes X and Y (loud, a few minutes).', '打印机会振动 X 和 Y 轴（声音较大，几分钟）。',
                   '印表機會振動 X 和 Y 軸（聲音較大，幾分鐘）。',
                   "L'imprimante secoue X et Y (bruyant, quelques minutes).",
                   'La impresora hace vibrar X e Y (ruido, unos minutos).'),
    # end of the first-run setup (2026-11-14): the shaper is needed before the first print
    'sh_first_t': ('Input Shaper kalibrieren', 'Calibrate the input shaper', '校准输入整形', '校正輸入整形',
                   "Calibrer l'Input Shaper", 'Calibrar el input shaper'),
    'sh_first_b': ('Vor dem ersten Druck muss der Input Shaper kalibriert werden. Ohne ihn fährt der Drucker '
                   'ungedämpft und Drucke zeigen Wellen an den Kanten. Der Drucker schüttelt dafür X und Y (laut, '
                   'einige Minuten). Jetzt kalibrieren?',
                   'The input shaper has to be calibrated before the first print. Without it the printer moves '
                   'undamped and prints show ripples after edges. The printer shakes X and Y for it (loud, a few '
                   'minutes). Calibrate now?',
                   '首次打印前必须校准输入整形。否则打印机运动没有减振，打印件边缘后会出现波纹。校准时打印机会振动 X 和 Y '
                   '轴（声音较大，几分钟）。现在校准？',
                   '首次列印前必須校正輸入整形。否則印表機運動沒有減振，列印件邊緣後會出現波紋。校正時印表機會振動 X 和 Y '
                   '軸（聲音較大，幾分鐘）。現在校正？',
                   "L'Input Shaper doit être calibré avant la première impression. Sans lui l'imprimante bouge sans "
                   "amortissement et les impressions montrent des ondulations après les arêtes. L'imprimante secoue "
                   "X et Y pour cela (bruyant, quelques minutes). Calibrer maintenant ?",
                   'El input shaper debe calibrarse antes de la primera impresión. Sin él la impresora se mueve sin '
                   'amortiguación y las piezas muestran ondulaciones tras las aristas. La impresora hace vibrar X e Y '
                   '(ruido, unos minutos). ¿Calibrar ahora?'),
    'sh_now': ('Jetzt kalibrieren', 'Calibrate now', '现在校准', '現在校正', 'Calibrer', 'Calibrar ahora'),
    'sh_later': ('Später', 'Later', '稍后', '稍後', 'Plus tard', 'Más tarde'),
    'sh_later_t': ('Input Shaper später', 'Input shaper later', '稍后校准输入整形', '稍後校正輸入整形',
                   'Input Shaper plus tard', 'Input shaper más tarde'),
    'sh_later_b': ('Bitte vor dem ersten Druck nachholen: Kalibrieren → Input Shaper.',
                   'Please do it before the first print: Calibrate → Input shaper.',
                   '请在首次打印前完成：校准 → 输入整形。', '請在首次列印前完成：校正 → 輸入整形。',
                   "À faire avant la première impression : Calibrer → Input Shaper.",
                   'Hazlo antes de la primera impresión: Calibrar → Input shaper.'),
    'c_screws_t': ('Bettschrauben prüfen?', 'Check the bed screws?', '检查热床螺丝？', '檢查熱床螺絲？',
                   'Vérifier les vis du plateau ?', '¿Revisar tornillos?'),
    'c_screws_b': ('Referenzfahrt, dann misst der Drucker an jeder Schraube. Danach zeigt das Display, wie weit '
                   'jede Schraube zu drehen ist.', 'The printer homes and probes at every screw, then shows how far to '
                   'turn each one.', '打印机归零后在每个螺丝处测量，随后显示每个螺丝需要转动的角度。',
                   '印表機歸零後在每個螺絲處測量，隨後顯示每個螺絲需要轉動的角度。',
                   "L'imprimante fait l'origine et palpe chaque vis, puis indique de combien tourner chacune.",
                   'La impresora hace home y mide en cada tornillo; luego indica cuánto girar cada uno.'),
    'c_ztilt_t': ('Z-Achse ausrichten?', 'Level the Z gantry?', '调平 Z 轴？', '調平 Z 軸？',
                  "Aligner l'axe Z ?", '¿Nivelar el eje Z?'),
    'c_ztilt_b': ('Die beiden Z-Motoren werden gegeneinander ausgeglichen (Z_TILT_ADJUST). Danach erscheint das '
                  'Ergebnis.', 'The two Z motors are evened out (Z_TILT_ADJUST). The result follows.',
                  '两个 Z 电机将相互校平（Z_TILT_ADJUST），随后显示结果。', '兩個 Z 馬達將互相校平（Z_TILT_ADJUST），隨後顯示結果。',
                  'Les deux moteurs Z sont équilibrés (Z_TILT_ADJUST). Le résultat suit.',
                  'Los dos motores Z se igualan (Z_TILT_ADJUST). Después se muestra el resultado.'),
    'c_pid_t': ('PID der Düse kalibrieren?', 'Calibrate the nozzle PID?', '校准喷嘴 PID？', '校正噴嘴 PID？',
                'Calibrer le PID de la buse ?', '¿Calibrar PID de boquilla?'),
    'c_pid_b': ('Referenzfahrt wenn nötig, dann steht die Düse mittig über dem Bett und heizt mehrmals auf %d °C '
                '(einige Minuten, Bett und Lüfter laufen mit). Danach fragt das Display, ob gespeichert werden soll.',
                'Homes if needed, then the nozzle waits over the bed centre and heats to %d °C several times (a few '
                'minutes, bed and fan on). Then the display asks whether to save.',
                '必要时先归零，喷嘴移到热床中央上方，多次加热到 %d °C（几分钟，热床和风扇同时运行），随后询问是否保存。',
                '必要時先歸零，噴嘴移到熱床中央上方，多次加熱到 %d °C（幾分鐘，熱床和風扇同時運行），隨後詢問是否儲存。',
                "Prise d'origine si besoin, puis la buse se place au centre du plateau et chauffe plusieurs fois à "
                "%d °C (quelques minutes, plateau et ventilateur en marche). L'écran propose ensuite d'enregistrer.",
                'Hace home si hace falta, la boquilla se sitúa sobre el centro de la cama y se calienta varias veces a '
                '%d °C (unos minutos, cama y ventilador encendidos). Luego la pantalla pregunta si guardar.'),
    'c_save_t': ('Ergebnis speichern?', 'Save the result?', '保存结果？', '儲存結果？',
                 'Enregistrer le résultat ?', '¿Guardar resultado?'),
    # plain words, no command or file names (U12, 2026-11-27): SAVE_CONFIG writes printer.cfg and restarts Klipper
    'c_save_b': ('Das Ergebnis wird in der Druckerkonfiguration gespeichert. Klipper startet dafür kurz neu (etwa '
                 'eine halbe Minute).',
                 'The result is saved in the printer configuration. Klipper restarts briefly for it (about half a '
                 'minute).',
                 '结果将保存到打印机配置中。为此 Klipper 会短暂重启（约半分钟）。',
                 '結果將儲存到印表機設定中。為此 Klipper 會短暫重新啟動（約半分鐘）。',
                 "Le résultat est enregistré dans la configuration de l'imprimante. Klipper redémarre brièvement "
                 "pour cela (environ une demi-minute).",
                 'El resultado se guarda en la configuración de la impresora. Klipper se reinicia un momento para '
                 'ello (medio minuto aprox.).'),
    # progress page of a SAVE_CONFIG (save_config)
    'sv_t': ('Wird gespeichert', 'Saving', '正在保存', '正在儲存', 'Enregistrement', 'Guardando'),
    'sv_write': ('Schreibt printer.cfg …', 'Writing printer.cfg …', '正在写入 printer.cfg …', '正在寫入 printer.cfg …',
                 'Écriture de printer.cfg …', 'Escribiendo printer.cfg …'),
    'sv_restart': ('Klipper startet neu …', 'Klipper is restarting …', 'Klipper 正在重启 …', 'Klipper 正在重新啟動 …',
                   'Klipper redémarre …', 'Klipper se reinicia …'),
    'sv_done': ('Gespeichert.', 'Saved.', '已保存。', '已儲存。', 'Enregistré.', 'Guardado.'),
    'sv_fail': ('Nicht gespeichert: %s', 'Not saved: %s', '未保存：%s', '未儲存：%s', 'Non enregistré : %s',
                'No guardado: %s'),
    # the display counts in [probe] z_offset terms (as the test print's dialog does): minus = more negative =
    # nozzle further from the bed (owner, 2026-11-23)
    'c_zhint': ('-  Düse höher\r+  Düse tiefer', '-  nozzle higher\r+  nozzle lower',
                '-  喷嘴升高\r+  喷嘴降低', '-  噴嘴升高\r+  噴嘴降低',
                '-  buse plus haute\r+  buse plus basse',
                '-  boquilla más alta\r+  boquilla más baja'),
    'c_zinfo_t': ('Z-Offset mit Wägezelle', 'Z offset with a load cell', '称重传感器的 Z 偏移', '秤重感測器的 Z 偏移',
                  'Décalage Z (cellule de charge)', 'Offset Z con celda de carga'),
    # the - / + as words on a line of their own: a bare "- bringt ..." at the start of a line read like a list dash
    # (audit 2026-11-12)
    # no typical range here: none is backed by measurements (owner, 2026-11-23)
    'c_zinfo_b': ('Die Wägezelle findet das Bett selbst (Berührung ist Null). Der Offset ist eine kleine Korrektur: '
                  'schon 0,02 mm sieht man in der ersten Schicht.\rMinus: Düse höher · Plus: Düse tiefer.\r'
                  '"Speichern" macht ihn dauerhaft.',
                  'The load cell finds the bed itself (touch is zero). The offset is a small correction: 0.02 mm '
                  'already shows in the first layer.\rMinus: nozzle higher · Plus: nozzle lower.\r"Save" keeps it.',
                  '称重传感器自动找到热床（接触即零点）。偏移是很小的修正：0.02 mm 的差别在第一层就能看出来。\r'
                  '按 - 喷嘴升高，按 + 喷嘴降低。\r保存后永久生效。',
                  '秤重感測器自動找到熱床（接觸即零點）。偏移是很小的修正：0.02 mm 的差別在第一層就看得出來。\r'
                  '按 - 噴嘴升高，按 + 噴嘴降低。\r儲存後永久生效。',
                  'La cellule de charge trouve le plateau seule (le contact est zéro). Le décalage est une petite '
                  'correction : 0,02 mm se voit déjà sur la première couche.\rMoins : buse plus haute · Plus : buse '
                  'plus basse.\r"Enregistrer" le rend permanent.',
                  'La celda de carga detecta la cama por sí sola (el contacto es cero). El offset es una pequeña '
                  'corrección: 0,02 mm ya se notan en la primera capa.\rMenos: boquilla más alta · Más: boquilla '
                  'más baja.\r"Guardar" lo hace permanente.'),
    'c_zsave_t': ('Z-Offset speichern?', 'Save the Z offset?', '保存 Z 偏移？', '儲存 Z 偏移？',
                  'Enregistrer le décalage Z ?', '¿Guardar el offset Z?'),
    # the value that Z_OFFSET_APPLY_PROBE writes (stored z_offset - babystep), as the card shows it; saving it is
    # Z_OFFSET_APPLY_PROBE + SAVE_CONFIG, said in plain words (U12, 2026-11-27)
    'c_zsave_b': ('Der Z-Offset %+.3f mm wird in den Einstellungen der Sonde gespeichert. Klipper startet dafür kurz '
                  'neu (etwa eine halbe Minute).',
                  'The Z offset %+.3f mm is saved in the probe settings. Klipper restarts briefly for it (about half '
                  'a minute).',
                  'Z 偏移 %+.3f mm 将保存到探针设置中。为此 Klipper 会短暂重启（约半分钟）。',
                  'Z 偏移 %+.3f mm 將儲存到探針設定中。為此 Klipper 會短暫重新啟動（約半分鐘）。',
                  'Le décalage Z %+.3f mm est enregistré dans les réglages du palpeur. Klipper redémarre brièvement '
                  'pour cela (environ une demi-minute).',
                  'El offset Z %+.3f mm se guarda en los ajustes de la sonda. Klipper se reinicia un momento para '
                  'ello (medio minuto aprox.).'),
    # the stored z_offset could not be read: only the change is certain
    'c_zsave_b0': ('Der Z-Offset der Sonde ändert sich um %+.3f mm und wird gespeichert. Klipper startet dafür kurz '
                   'neu (etwa eine halbe Minute).',
                   'The Z offset in the probe changes by %+.3f mm and is saved. Klipper restarts briefly for it '
                   '(about half a minute).',
                   '探针的 Z 偏移将改变 %+.3f mm 并保存。为此 Klipper 会短暂重启（约半分钟）。',
                   '探針的 Z 偏移將改變 %+.3f mm 並儲存。為此 Klipper 會短暫重新啟動（約半分鐘）。',
                   'Le décalage Z du palpeur change de %+.3f mm et est enregistré. Klipper redémarre brièvement pour '
                   'cela (environ une demi-minute).',
                   'El offset Z de la sonda cambia %+.3f mm y se guarda. Klipper se reinicia un momento para ello '
                   '(medio minuto aprox.).'),
    # the Z offset test print (UNBOUND_Z_OFFSET_TEST): the (i) popup of the Z offset card leads to it
    'zt_hint': ('Den passenden Wert findet der Testdruck.', 'The test print finds the right value.',
                '测试打印可找出合适的数值。', '測試列印可找出合適的數值。', "L'impression test trouve la bonne valeur.",
                'La impresión de prueba encuentra el valor correcto.'),
    'zt_btn': ('Testdruck', 'Test print', '测试打印', '測試列印', 'Impression test', 'Imprimir prueba'),
    'zt_t': ('Z-Offset-Test', 'Z offset test', 'Z 偏移测试', 'Z 偏移測試', 'Test du décalage Z', 'Prueba de offset Z'),
    'zt_start_b': ('Druckt in der Mitte der Platte eine Reihe kleiner Felder, jedes mit einem anderen Z-Offset (etwa '
                   '15 Minuten). Die Platte muss leer und sauber sein, Filament muss geladen sein. Jetzt starten?',
                   'Prints a row of small fields in the middle of the plate, each at another Z offset (about 15 '
                   'minutes). The plate must be empty and clean, and filament must be loaded. Start now?',
                   '在打印板上打印一排小方块，每块使用不同的 Z 偏移（约 15 分钟）。打印板必须空置且干净，并且已装入耗材。'
                   '现在开始？',
                   '在列印板上列印一排小方塊，每塊使用不同的 Z 偏移（約 15 分鐘）。列印板必須淨空且乾淨，並且已裝入線材。'
                   '現在開始？',
                   "Imprime une rangée de petits carrés au milieu du plateau, chacun avec un autre décalage Z "
                   "(environ 15 minutes). Le plateau doit être vide et propre, le filament chargé. Démarrer ?",
                   'Imprime una fila de campos pequeños en el centro de la placa, cada uno con otro offset '
                   'Z (unos 15 minutos). La placa debe estar vacía y limpia, y el filamento cargado. ¿Empezar?'),
    'zt_go': ('Starten', 'Start', '开始', '開始', 'Démarrer', 'Empezar'),
    # the flow the fields are printed with, before the run; "Change" opens the keyboard (digits)
    'zt_flow_t': ('Fluss', 'Flow', '流量', '流量', 'Débit', 'Flujo'),
    'zt_flow_b': ('Der Test druckt mit Fluss %d %%.\rNimm den Wert aus dem Slicer-Profil dieses Filaments, '
                  'in Prozent: 0,95 wird 95.',
                  "The test prints at flow %d %%.\rUse the value from this filament's slicer profile, in percent: 0.95 becomes 95.",
                  '测试以 %d %% 的流量打印。\r请使用切片软件中该耗材的数值，按百分比输入：0.95 输入为 95。',
                  '測試以 %d %% 的流量列印。\r請使用切片軟體中該線材的數值，以百分比輸入：0.95 輸入為 95。',
                  'Le test imprime avec un débit de %d %%.\rPrendre la valeur du profil de ce filament dans le '
                  'slicer, en pour cent : 0,95 devient 95.',
                  'La prueba imprime con flujo %d %%.\rUsa el valor del perfil de este filamento en el slicer, '
                  'en porcentaje: 0,95 pasa a ser 95.'),
    'zt_flow_chg': ('Ändern', 'Change', '更改', '更改', 'Modifier', 'Cambiar'),
    'zt_flow_bad': ('Der Fluss muss zwischen %d und %d liegen.', 'The flow must be between %d and %d.',
                    '流量必须在 %d 到 %d 之间。', '流量必須在 %d 到 %d 之間。',
                    'Le débit doit être entre %d et %d.', 'El flujo debe estar entre %d y %d.'),
    # no filament to print with: said before the start question (the macro refuses the same, see zt_ask)
    'zt_load_ams': ('Bitte zuerst einen Filament-Slot laden.', 'Please load a filament slot first.',
                    '请先为一个槽位进料。', '請先為一個槽位進料。',
                    "Veuillez d'abord charger un slot de filament.", 'Primero carga un slot de filamento.'),
    'zt_load_fil': ('Bitte zuerst Filament laden.', 'Please load filament first.', '请先装入耗材。', '請先裝入線材。',
                    "Veuillez d'abord charger le filament.", 'Primero carga el filamento.'),
    'zt_to_ams': ('Zum AMS', 'Open AMS', '打开 AMS', '開啟 AMS', 'Ouvrir AMS', 'Abrir AMS'),
    'zt_run0': ('Heizen, Bed Mesh, dann die Felder …', 'Heating, bed mesh, then the fields …',
                '加热、测量热床网格，然后打印方块 …', '加熱、量測熱床網格，然後列印方塊 …',
                'Chauffe, maillage, puis les carrés …', 'Calentando, malla y luego los campos …'),
    'zt_run': ('Heizen, Bed Mesh, dann die Felder …\rDüse %d °C · Bett %d °C',
               'Heating, bed mesh, then the fields …\rnozzle %d °C · bed %d °C',
               '加热、测量热床网格，然后打印方块 …\r喷嘴 %d °C · 热床 %d °C',
               '加熱、量測熱床網格，然後列印方塊 …\r噴嘴 %d °C · 熱床 %d °C',
               'Chauffe, maillage, puis les carrés …\rbuse %d °C · plateau %d °C',
               'Calentando, malla y luego los campos …\rboquilla %d °C · cama %d °C'),
    # the progress page follows the macro's `phase` lines (2026-11-23: the page showed no progress)
    'zt_ph_warm': ('Bett heizt · %d / %d °C', 'Heating the bed · %d / %d °C', '热床加热中 · %d / %d °C',
                   '熱床加熱中 · %d / %d °C', 'Chauffe du plateau · %d / %d °C', 'Calentando la cama · %d / %d °C'),
    'zt_ph_home': ('Referenzfahrt …', 'Homing …', '归零中 …', '歸零中 …', "Prise d'origine …", 'Haciendo home …'),
    'zt_ph_mesh': ('Bett wird vermessen …', 'Measuring the bed …', '测量热床中 …', '量測熱床中 …',
                   'Mesure du plateau …', 'Midiendo la cama …'),
    'zt_ph_heat': ('Düse heizt · %d / %d °C', 'Heating the nozzle · %d / %d °C', '喷嘴加热中 · %d / %d °C',
                   '噴嘴加熱中 · %d / %d °C', 'Chauffe de la buse · %d / %d °C', 'Calentando la boquilla · %d / %d °C'),
    'zt_ph_field': ('Feld %d von %d wird gedruckt …', 'Printing field %d of %d …', '正在打印第 %d / %d 个方块 …',
                    '正在列印第 %d / %d 個方塊 …', 'Impression du carré %d sur %d …', 'Imprimiendo el campo %d de %d …'),
    'zt_ph_finish': ('Gedruckt – gleich kommt die Auswahl …', 'Printed – the choice comes next …',
                     '打印完成 – 接下来选择方块 …', '列印完成 – 接下來選擇方塊 …', 'Imprimé – le choix arrive …',
                     'Impreso – enseguida la elección …'),
    'zt_temps': ('Düse %d °C · Bett %d °C', 'nozzle %d °C · bed %d °C', '喷嘴 %d °C · 热床 %d °C',
                 '噴嘴 %d °C · 熱床 %d °C', 'buse %d °C · plateau %d °C', 'boquilla %d °C · cama %d °C'),
    'zt_pick_t': ('Glattestes Feld wählen', 'Pick the smoothest field', '选择最平整的方块', '選擇最平整的方塊',
                  'Choisir le carré le plus lisse', 'Elegir el campo más liso'),
    'zt_pick_b': ('Das glatteste Feld wählen: ohne Lücken zwischen den Bahnen und ohne Wülste.\rFeld 1 ist links. '
                  'Wülste oder durchscheinend: zu nah. Einzelne runde Bahnen: zu weit weg.',
                  'Pick the smoothest field: no gaps between the lines and no ridges.\rField 1 is on the left. '
                  'Ridges or see-through: too close. Separate round lines: too far.',
                  '选择最平整的方块：线条之间没有缝隙，也没有凸棱。\r方块 1 在最左边。有凸棱或透光：太近。'
                  '线条分开且呈圆形：太远。',
                  '選擇最平整的方塊：線條之間沒有縫隙，也沒有凸稜。\r方塊 1 在最左邊。有凸稜或透光：太近。'
                  '線條分開且呈圓形：太遠。',
                  'Choisir le carré le plus lisse : sans espaces entre les lignes et sans bourrelets.\rLe carré 1 '
                  'est à gauche. Bourrelets ou transparent : trop près. Lignes rondes séparées : trop loin.',
                  'Elegir el campo más liso: sin huecos entre las líneas y sin crestas.\rEl campo 1 está a la '
                  'izquierda. Crestas o transparente: muy cerca. Líneas redondas separadas: muy lejos.'),
    'zt_pick_go': ('Feld wählen', 'Choose field', '选择方块', '選擇方塊', 'Choisir', 'Elegir campo'),
    'zt_field_t': ('Glattestes Feld? (1 ist links)', 'Smoothest field? (1 is left)', '最平整的方块？（1 在左）',
                   '最平整的方塊？（1 在左）', 'Carré le plus lisse ? (1 à gauche)', '¿Campo más liso? (1 a la izq.)'),
    'zt_save_b': ('Feld %s: Z-Offset %s mm. Speichern und neu starten?', 'Field %s: Z offset %s mm. Save and restart?',
                  '方块 %s：Z 偏移 %s mm。保存并重启？', '方塊 %s：Z 偏移 %s mm。儲存並重新啟動？',
                  'Carré %s : décalage Z %s mm. Enregistrer et redémarrer ?',
                  'Campo %s: offset Z %s mm. ¿Guardar y reiniciar?'),
    # the field the printer already runs on: the macro changes nothing (2026-11-23: no save came, no word)
    'zt_same_t': ('Z-Offset passt', 'Z offset is right', 'Z 偏移合适', 'Z 偏移合適', 'Décalage Z correct',
                  'Offset Z correcto'),
    'zt_same_b': ('Feld %s ist dein aktueller Wert (%s mm). Nichts zu speichern.',
                  'Field %s is your current value (%s mm). Nothing to save.',
                  '方块 %s 就是当前值（%s mm）。无需保存。', '方塊 %s 就是目前的值（%s mm）。無需儲存。',
                  'Le carré %s est votre valeur actuelle (%s mm). Rien à enregistrer.',
                  'El campo %s es tu valor actual (%s mm). Nada que guardar.'),
    # Z tilt (2026-11-12): the worm page during the levelling, with the measured value and the side that is
    # high, and the value also at the end (it said only "Level" when within tolerance)
    'lvl_now': ('Abweichung links/rechts %.3f mm\rToleranz %.3f mm · Wiederholung %s\r%s',
                'Left/right difference %.3f mm\rtolerance %.3f mm · retry %s\r%s',
                '左右差 %.3f 毫米\r公差 %.3f 毫米 · 重试 %s\r%s', '左右差 %.3f 公釐\r公差 %.3f 公釐 · 重試 %s\r%s',
                'Écart gauche/droite %.3f mm\rtolérance %.3f mm · reprise %s\r%s',
                'Diferencia izq./der. %.3f mm\rtolerancia %.3f mm · reintento %s\r%s'),
    'lvl_left': ('Links steht höher', 'The left side is high', '左侧偏高', '左側偏高', 'Le côté gauche est haut',
                 'El lado izquierdo está alto'),
    'lvl_right': ('Rechts steht höher', 'The right side is high', '右侧偏高', '右側偏高', 'Le côté droit est haut',
                  'El lado derecho está alto'),
    'lvl_flat': ('Innerhalb der Toleranz', 'Within tolerance', '在公差范围内', '在公差範圍內', 'Dans la tolérance',
                 'Dentro de la tolerancia'),
    'lvl_run_t': ('Z wird ausgerichtet', 'Levelling the Z gantry', '正在调平 Z 轴', '正在調平 Z 軸',
                  'Alignement Z en cours', 'Nivelando Z'),
    'lvl_wait': ('Heizen und Referenzfahrt …\rDann misst die Wägezelle links und rechts.',
                 'Heating and homing …\rThen the load cell probes left and right.',
                 '加热并归零中 …\r然后称重传感器测量左右两侧。', '加熱並歸零中 …\r然後秤重感測器量測左右兩側。',
                 'Chauffe et prise d\'origine …\rPuis la cellule palpe à gauche et à droite.',
                 'Calentando y haciendo home …\rLuego la celda mide izquierda y derecha.'),
    'lvl_hide': ('Ausblenden', 'Hide', '隐藏', '隱藏', 'Masquer', 'Ocultar'),
    'lvl_ok': ('Ausgerichtet', 'Level', '已调平', '已調平', 'Aligné', 'Nivelado'),
    'lvl_off': ('Nicht innerhalb der Toleranz', 'Not within tolerance', '超出公差范围', '超出公差範圍',
                'Hors tolérance', 'Fuera de tolerancia'),
    'lvl_none': ('Keine Werte gemeldet', 'No values reported', '未报告数值', '未回報數值',
                 'Aucune valeur reçue', 'Sin valores'),
    'c_busy': ('Läuft …', 'Running …', '运行中 …', '執行中 …', 'En cours …', 'En curso …'),
    'j_mesh': ('Bed Mesh', 'Bed mesh', '热床网格', '熱床網格', 'Maillage', 'Malla'),
    'j_shaper': ('Input Shaper', 'Input shaper', '输入整形', '輸入整形', 'Input Shaper', 'Input shaper'),
    'j_screws': ('Bettschrauben', 'Bed screws', '热床螺丝', '熱床螺絲', 'Vis plateau', 'Tornillos'),
    'j_ztilt': ('Z ausrichten', 'Z gantry levelling', 'Z 轴调平', 'Z 軸調平', 'Alignement Z', 'Nivelar Z'),
    'j_pid': ('PID', 'PID', 'PID', 'PID', 'PID', 'PID'),
    'j_zsave': ('Z-Offset', 'Z offset', 'Z 偏移', 'Z 偏移', 'Décalage Z', 'Offset Z'),
    'ap_cut': ('Cutter', 'Cutter', '切刀', '切刀', 'Coupe-fil', 'Cortador'),
    'ap_purge': ('Rutsche', 'Chute', '废料槽', '廢料槽', 'Goulotte', 'Rampa'),
    'ap_pick': ('Ziel wählen, dann fein einstellen', 'Pick a target, then fine-tune', '选择目标，然后微调',
                '選擇目標，然後微調', 'Choisir une cible, puis ajuster', 'Elegir destino, luego afinar'),
    'ap_pos': ('%s: X %s', '%s: X %s', '%s：X %s', '%s：X %s', '%s : X %s', '%s: X %s'),
    'ap_noams': ('Kein AMS angeschlossen', 'No AMS connected', '未连接 AMS', '未連接 AMS',
                 'Aucun AMS connecté', 'Sin AMS conectado'),
    'ap_home_t': ('Erst referenzieren?', 'Home first?', '先归零？', '先歸零？', "Origine d'abord ?", '¿Hacer home?'),
    'ap_home_b': ('Der Drucker fährt alle Achsen auf Referenz und dann zum Ziel (%s).',
                  'The printer homes all axes, then moves to the target (%s).', '打印机先将所有轴归零，然后移动到目标（%s）。',
                  '印表機先將所有軸歸零，然後移動到目標（%s）。',
                  "L'imprimante fait l'origine de tous les axes, puis va à la cible (%s).",
                  'La impresora hace home en todos los ejes y luego va al destino (%s).'),
    'ap_first_t': ('Kein Ziel gewählt', 'No target picked', '未选择目标', '未選擇目標',
                   'Aucune cible choisie', 'Sin destino elegido'),
    'ap_first_b': ('Erst »Cutter« oder »Rutsche« drücken: der Kopf fährt hin, dann fein einstellen und speichern.',
                   'Press "Cutter" or "Chute" first: the head moves there, then fine-tune and save.',
                   '请先按“切刀”或“废料槽”：打印头移动过去后再微调并保存。', '請先按「切刀」或「廢料槽」：列印頭移動過去後再微調並儲存。',
                   'Appuyer d\'abord sur "Coupe-fil" ou "Goulotte" : la tête s\'y rend, puis ajuster et enregistrer.',
                   'Primero pulsar "Cortador" o "Rampa": el cabezal va allí; luego afinar y guardar.'),
    'ap_save_t': ('Position speichern: %s?', 'Save the position: %s?', '保存位置：%s？', '儲存位置：%s？',
                  'Enregistrer la position %s ?', '¿Guardar posición: %s?'),
    'ap_save_b': ('X %.2f wird gespeichert und gilt ab dem nächsten Farbwechsel, ohne Neustart.',
                  'X %.2f is saved and used from the next colour change on, no restart.',
                  '将保存 X %.2f，从下一次换色起生效，无需重启。', '將儲存 X %.2f，從下一次換色起生效，無需重新啟動。',
                  'X %.2f est enregistré et utilisé dès le prochain changement de couleur, sans redémarrage.',
                  'X %.2f se guarda y se usa desde el próximo cambio de color, sin reinicio.'),
    'ap_saved': ('Gespeichert: %s', 'Saved: %s', '已保存：%s', '已儲存：%s', 'Enregistré : %s', 'Guardado: %s'),
    'ap_info_t': ('AMS-Positionen einstellen', 'Setting the AMS positions', '设置 AMS 位置', '設定 AMS 位置',
                  'Réglage des positions AMS', 'Ajustar posiciones AMS'),
    'ap_info_b': ('1. »Cutter« oder »Rutsche« tippen: der Kopf fährt hin.\r'
                  '2. Mit X- / X+ fahren, bis die Endposition am Block erreicht ist. Nicht weiter!\r'
                  '3. »Speichern«.',
                  '1. Tap "Cutter" or "Chute": the head moves there.\r'
                  '2. Jog with X- / X+ until the end position at the block is reached. No further!\r'
                  '3. Tap "Save".',
                  '1. 点击“切刀”或“废料槽”：打印头移动过去。\r2. 用 X- / X+ 移动，直到到达挡块的终点位置。不要再往前！\r3. 点击“保存”。',
                  '1. 點擊「切刀」或「廢料槽」：列印頭移動過去。\r2. 用 X- / X+ 移動，直到到達擋塊的終點位置。不要再往前！\r3. 點擊「儲存」。',
                  '1. Toucher "Coupe-fil" ou "Goulotte" : la tête y va.\r2. Déplacer avec X- / X+ jusqu\'à la position finale au bloc. Pas plus loin !\r3. Enregistrer.',
                  '1. Tocar "Cortador" o "Rampa": el cabezal va allí.\r2. Mover con X- / X+ hasta llegar al tope del bloque. ¡No más allá!\r3. "Guardar".'),
    'ap_busy_t': ('AMS beschäftigt', 'AMS busy', 'AMS 忙碌中', 'AMS 忙碌中', 'AMS occupé', 'AMS ocupado'),
    'screw_line': ('%s: %s', '%s: %s', '%s：%s', '%s：%s', '%s : %s', '%s: %s'),
    'screw_base': ('Bezug', 'reference', '基准', '基準', 'référence', 'referencia'),
    'f_sens_yes': ('Filamentsensor: Filament da', 'Filament sensor: filament in', '耗材传感器：有耗材',
                   '線材感測器：有線材', 'Capteur de filament : présent', 'Sensor de filamento: detectado'),
    'f_sens_no': ('Filamentsensor: kein Filament', 'Filament sensor: no filament', '耗材传感器：无耗材',
                  '線材感測器：無線材', 'Capteur de filament : absent', 'Sensor de filamento: vacío'),
    'f_sens_none': ('Kein Filamentsensor gefunden', 'No filament sensor found', '未找到耗材传感器',
                    '未找到線材感測器', 'Aucun capteur de filament', 'Sin sensor de filamento'),
    'f_run': ('%s …', '%s …', '%s …', '%s …', '%s …', '%s …'),
    'priv_on_t': ('Privatmodus einschalten?', 'Switch on the privacy mode?', '开启隐私模式？', '開啟隱私模式？',
                  'Activer le mode privé ?', '¿Activar el modo privado?'),
    'priv_on_b': ('Alle Netzwerke gehen aus: WLAN, LAN und jeder später eingesteckte USB-LAN-Adapter. Gedruckt '
                  'werden kann nur, was auf dem Drucker oder einem USB-Stick liegt; Mainsail ist nicht erreichbar, '
                  'bis der Modus hier wieder ausgeschaltet wird.',
                  'Every network goes off: Wi-Fi, LAN and any USB LAN adapter plugged in later. Only files on the '
                  'printer or a USB stick can be printed; Mainsail is unreachable until the mode is switched off '
                  'here again.', '所有网络将关闭：无线网络、有线网络以及之后插入的任何 USB 网卡。只能打印打印机或 U 盘上的文件；'
                  '在此处关闭该模式之前无法访问 Mainsail。', '所有網路將關閉：無線網路、有線網路以及之後插入的任何 USB 網路卡。'
                  '只能列印印表機或 USB 隨身碟上的檔案；在此處關閉該模式之前無法存取 Mainsail。',
                  "Tous les réseaux sont coupés : Wi-Fi, LAN et tout adaptateur LAN USB branché plus tard. Seuls les fichiers sur l'imprimante ou une clé USB sont imprimables ; Mainsail reste inaccessible jusqu'à la désactivation du mode ici.",
                  'Se apagan todas las redes: Wi-Fi, LAN y cualquier adaptador LAN USB conectado después. Solo se pueden imprimir archivos de la impresora o de una memoria USB; Mainsail no estará accesible hasta desactivar aquí el modo.'),
    'priv_off_t': ('Privatmodus ausschalten?', 'Switch off the privacy mode?', '关闭隐私模式？', '關閉隱私模式？',
                   'Désactiver le mode privé ?', '¿Desactivar el modo privado?'),
    'priv_off_b': ('WLAN und LAN gehen wieder an; Mainsail ist danach wieder erreichbar.',
                   'Wi-Fi and LAN come back; Mainsail is reachable again.', '无线网络和有线网络将恢复；随后可再次访问 Mainsail。',
                   '無線網路和有線網路將恢復；隨後可再次存取 Mainsail。',
                   'Le Wi-Fi et le LAN reviennent ; Mainsail est de nouveau accessible.',
                   'Wi-Fi y LAN vuelven a activarse; Mainsail vuelve a estar accesible.'),
    'priv_fail_t': ('Privatmodus nicht umgeschaltet', 'Privacy mode not switched', '隐私模式未切换', '隱私模式未切換',
                    'Mode privé non modifié', 'Modo privado no cambiado'),
    'priv_fail_b': ('Das Hilfsprogramm fehlt oder ist nicht freigegeben (Unbound-Installer neu ausführen).',
                    'The helper is missing or not allowed (run the Unbound installer again).',
                    '辅助程序缺失或未获授权（请重新运行 Unbound 安装程序）。', '輔助程式缺失或未獲授權（請重新執行 Unbound 安裝程式）。',
                    "L'outil d'aide manque ou n'est pas autorisé (relancer l'installateur Unbound).",
                    'Falta el programa auxiliar o no tiene permiso (volver a ejecutar el instalador de Unbound).'),
    # the helper refused (exit 3) because an update over the network is running right now
    'priv_busy_b': ('Gerade läuft ein Update. Bitte später noch einmal versuchen.',
                    'An update is running right now. Please try again later.',
                    '正在进行更新。请稍后再试。', '正在進行更新。請稍後再試。',
                    'Une mise à jour est en cours. Réessayer plus tard.',
                    'Hay una actualización en curso. Vuelve a intentarlo más tarde.'),
    # the helper ran and failed (exit 1, 2, a timeout): it takes its own changes back
    'priv_err_b': ('Das Umschalten ist fehlgeschlagen. Bitte noch einmal versuchen.',
                   'Switching failed. Please try again.',
                   '切换失败。请再试一次。', '切換失敗。請再試一次。',
                   'Le changement a échoué. Réessayer.',
                   'No se pudo cambiar. Vuelve a intentarlo.'),
}

STEPS = (1.0, 10.0, 50.0, 100.0)     # mm per jog (2026-11-10: 0.1 / 1 / 10 / 50 was too small; fine Z is the
                                     # calibrate page's babystep)
FORCE_MAX = 10.0                     # mm per forced jog
FEED = {'x': 6000, 'y': 6000, 'z': 600}
TEMP_MAX = {'n': 300, 'b': 110}
# The temperature page of display 0.6.x DRAWS its nozzle presets as PLA 215 / PETG 240 / ABS 255, but the buttons
# SEND 200 / 220 / 250 (two tables in the display project that drifted apart; 2026-11-29: PETG heated to 220 under
# a "240°"). A button number is mapped to what that button shows. A number typed on the keyboard is taken as typed.
PANEL_NOZZLE_PRESETS = {200: 215, 220: 240, 250: 255}
# Display 0.6.11: the presets are the owner's. The buttons carry no number; the host labels them and heats to the
# stored value. "Edit" on the page switches an edit mode in which a preset button opens the keyboard (into the
# global target field t_nv) instead of heating. Stored in the panel settings (ownpanel.json), so a kit update
# keeps them. A nozzle preset stays 10 C under the hottest the heater allows: loading by hand heats at least
# 10 C above the matching preset (ownams.AmsMixin.load_choices, the owner's rule of 2026-11-29).
PRESET_SINCE = (0, 6, 11)
PRESET_NAMES = ('PLA', 'PETG', 'ABS')
PRESET_DEFAULTS = {'n': (220, 240, 260), 'b': (60, 80, 100)}
PRESET_RANGE = {'n': (150, 290), 'b': (30, 110)}
MSG.update({   # the edit button of the temperature page (0.6.11): de, en, zh_hans, zh_hant, fr, es
    't_edit': ('Vorgaben ändern', 'Edit presets', '编辑预设', '編輯預設', 'Modifier préréglages', 'Editar valores'),
    't_done': ('Fertig', 'Done', '完成', '完成', 'Terminé', 'Listo'),
    # the heat soak switch in the bed card (display 0.6.12): M190 lets the bed settle before homing and measuring
    't_soak_on': ('Heat-Soak %d min', 'Heat soak %d min', '热床稳定 %d 分钟', '熱床穩定 %d 分鐘',
                  'Stabilisation %d min', 'Estabilizar %d min'),
    't_soak_off': ('Heat-Soak aus', 'Heat soak off', '热床稳定：关', '熱床穩定：關', 'Stabilisation : non',
                   'Estabilizar: no'),
})
SOAK_SINCE = (0, 6, 12)                 # display 0.6.12: p_soak / t_soak on the temperature page
SOAK_DEFAULT = 0                        # s, _UNBOUND_BED_SOAK's variable_seconds when nothing is saved
                                        # (off by default since 2026-12-02)
HEATER = {'n': 'extruder', 'b': 'heater_bed'}
# Z offset - / + on the Calibrate card and the Tune page: always 0.01 mm (owner, 2026-11-23: no step choice, no
# typed value -- 0.02 mm already shows in the first layer). Minus raises the nozzle (Z_ADJUST=+step).
Z_FINE = 0.01
PID_TEMP = 220
# The nozzle PID from the display (2026-11-18: it started wherever the head stood, and showed nothing until the
# result). PID_NOZZLE (AddOn pid_tune) homes when needed, parks the nozzle 10 mm over the bed centre, heats the bed
# and runs the part fan; without the macro the same by hand. Klipper's autotune ends after 12 temperature peaks and
# reports none of them, so the progress page counts them from the nozzle temperature: heating first (PID_HEAT_SHARE
# of the bar), then one step per peak, a turn counting once the temperature has gone PID_HYST back from its extreme
# (the swing is 5 C at least: Klipper switches between target and target - 5).
PID_SCRIPT_FALLBACK = '%s\nG90\nG1 Z10 F900\nM140 S60\nM106 S102\nPID_CALIBRATE HEATER=extruder TARGET=%d\nM106 S0\nM140 S0'
PID_PEAKS, PID_HEAT_SHARE, PID_HYST = 12, 0.3, 1.5
# probing calibrations run warm, as a print does (2026-11-10): the bed at a PLA temperature, the nozzle
# warm enough to soften any residue on the tip (the nozzle is the probe) but too cool to ooze
CALIB_BED, CALIB_NOZZLE = 60, 150
HEAT_JOBS = ('mesh', 'screws', 'ztilt', 'pid')
LOAD_TEMP = 220
FIL_SCRIPTS = {'load': ('M83\nG1 E60 F300\nG1 E15 F150', 'load'), 'unload': ('M83\nG1 E5 F300\nG1 E-80 F1800', 'unload'),
               'extrude': ('M83\nG1 E10 F300', 'extrude'), 'retract': ('M83\nG1 E-10 F1800', 'retract')}
# The filament page in a PAUSED print (2026-11-27): a runout without the AMS pauses and its dialog sends the owner
# here ("Load new filament, then resume"), but every button refused as "printing". These only heat and move the
# extruder in place (no homing, no X/Y/Z), and RESUME restores the G-code state (E position, M82/M83) that PAUSE
# kept. Cooling stays refused: a cold nozzle cannot resume. ARCO_AMS_EXTRUDE refuses in any print, so extruding
# with the AMS feeding along stays refused too (fil_paused_ok).
FIL_PAUSED_OK = ('load', 'unload', 'heat', 'extrude', 'retract')
MIN_EXTRUDE = 170
# (2026-12-14) Home says "AMS not answering" only after the AMS has been connected and silent this long: arco_ams
# takes up to about 16 s (three unanswered polls of 5 s) to call a running AMS silent, and after a Klipper start a
# working AMS is silent until its first status frame -- the hint must not flash up on a printer with a working AMS
HOME_MUTE_WAIT = 30.0                # s
PAUSE_NOZZLE = 'gcode_macro _UNBOUND_PAUSE_NOZZLE'   # holds the nozzle target a long pause switched off (unbound_macro.cfg)
EXTRUDE_MM = (10, 50, 100)           # the choice behind "Extrude …" (2026-11-21: 100 mm too)
EXTRUDE_F = 300
PRIVACY_HELPER = ['sudo', '-n', '/usr/local/sbin/arco-privacy']   # root-owned copy of scripts/arco-privacy.sh
                                                                  # (installed with its sudoers rule by
                                                                  # scripts/optimize-boot.sh)
PRIVACY_BUSY = 3                     # the helper's exit code when it refuses: an update is running
PRIVACY_PATH = PRIVACY_HELPER[-1]
PRIVACY_STATUS = [PRIVACY_PATH, 'status']   # straight, no sudo: the helper answers "status" before its root check
PRIVACY_STATUS_WAIT = 10             # s for that answer
APOS_STEP = 1.0                      # mm per jog on the AMS positions card: fixed (2026-11-14: no choice of
                                     # steps there; the step button b_ast shows "1 mm" and takes no touch)
# (2026-12-26) after the save the head leaves the place: a jog on the move page would run it into the block. Cutter: 20 mm
# left, off the lever; chute: right off the scraper and out of the back row (ARCO_AMS_GOTO knows that way)
APOS_LEAVE = {'cut': 'G91\nG1 X-20 F3000\nG90', 'purge': 'ARCO_AMS_GOTO WHAT=wait'}
APOS_FEED = 1200                     # mm/min: slow, the head is next to the cutter lever or the chute
LABEL = ' \r \r \r \r'                  # prefix of a calibrate tile label (as its preinit sets it: 4 lines)
SHAPER_MACROS = ('CALIBRATE_SHAPER_NEW', 'SHAPER_CALIBRATE')
SHAPER_OFFER_DELAY, SHAPER_OFFER_RETRY, SHAPER_OFFER_TRIES = 5.0, 60.0, 60   # the delayed offer (after an MCU flash)
CALIB_TILES = ('mesh', 'shaper', 'screws', 'ztilt', 'pid')
VIEW_JOBS = ('mesh', 'shaper', 'pid', 'screws')     # results shown on the view page (ownviews.py)
SAVE_GONE_WAIT, SAVE_ERR_WAIT, SAVE_STEP = 15.0, 3.0, 0.5   # s: after SAVE_CONFIG, how long a restart may take to
                                                            # begin (answered / cut off) before it counts as none
# the Z offset test print: heating, a small mesh and the fields hold the G-code call for 10 to 25 minutes
ZT_TIMEOUT, ZT_PICK_TIMEOUT = 2700, 120
ZT_FIELDS = (3, 5, 7, 9)              # also the order of zpick's page pictures (zpick.va_n = index)
ZT_FLOW, ZT_FLOW_MIN, ZT_FLOW_MAX = 95, 80, 120    # percent: the test's flow when none was typed, and its limits
KBD_DIGITS = 2                        # the keyboard page's layer with the digits (kbd.va_layer; 0 and 1: letters)
ZPICK_PLACES = 9                      # display 0.6.9: field places on the zpick page
# where each `phase` of the test puts the progress bar (from, to); warm and heat move with the temperature
# (bed, then nozzle), the fields with their count. Rough shares of a run on the test printer (~15 min from cold).
ZT_SPAN = {'warm': (0.02, 0.25), 'home': (0.27, 0.27), 'mesh': (0.32, 0.32), 'heat': (0.42, 0.50),
           'field': (0.50, 0.98), 'finish': (0.98, 0.98)}
ZT_MAX_MATERIALS = 4
# one material of the "material" line: the name becomes a choice label (Latin font) and a G-code parameter value
RE_ZT_MAT = re.compile(r'^([A-Za-z0-9_+-]{1,10}):(\d{2,3}):(\d{1,3})$')

RE_ADJ = re.compile(r'Making the following Z adjustments:\s*(.*)', re.I)
RE_STEPPER = re.compile(r'(stepper_z\d*)\s*=\s*(-?[\d.]+)')
RE_RANGE = re.compile(r'Retries:\s*(\d+)/(\d+)\s*Probed points range:\s*([\d.]+)\s*tolerance:\s*([\d.]+)', re.I)
RE_SCREW = re.compile(r'^\s*(.+?)\s*(\(base\))?\s*:\s*x=.*?z=(-?[\d.]+)(?:\s*:\s*adjust\s+(CW|CCW)\s+(\d\d:\d\d))?',
                      re.I)
# Klipper's resonance_tester while SHAPER_CALIBRATE runs (klippy/extras/resonance_tester.py): one line per axis, one
# per whole Hz of the sweep, then the calculation per axis -- the progress bar of the shaper page follows them
RE_SH_AXIS = re.compile(r'^Testing axis (\w+)', re.I)
RE_SH_FREQ = re.compile(r'^Testing frequency (\d+) Hz', re.I)
RE_SH_CALC = re.compile(r'^Calculating the best input shaper parameters for (\w+) axis', re.I)
# BELT_WARMUP (AddOn) before the shaper: one line per cycle -- the first part of the bar (2026-11-19)
RE_WARM = re.compile(r'^(?:echo:\s*)?Belt warmup: cycle (\d+)/(\d+)', re.I)
WARM_SHARE = 0.2                         # of the shaper bar when the warm-up runs first
# mesh and bed screws: one 'probe: at x,y bed will contact at z=..' per sample (Klipper v0.13; older 'probe at')
RE_PROBE_AT = re.compile(r'^probe:? at -?[\d.]+,\s*-?[\d.]+', re.I)
PROBE_JOBS = ('mesh', 'screws')                     # their progress page counts the probe samples
PROBE_HEAT_SHARE = 0.25                            # of the bar: heating (and homing meanwhile), then the points
PROBE_DEFAULT = {'mesh': 36, 'screws': 4}          # points when the config does not say (6 x 6 mesh, 4 screws)
SHAPER_RANGE = {'CALIBRATE_SHAPER_NEW': (30, 130), 'SHAPER_CALIBRATE': (30, 150)}   # FREQ_START/END they use
SHAPER_SWEEP = 0.9                       # share of the bar for the sweeps; the calculations fill the rest


def zt_numbers(args, n):
    """exactly n finite numbers, else None (a malformed trigger line is ignored)"""
    if len(args) != n:
        return None
    try:
        vals = [float(a) for a in args]
    except ValueError:
        return None
    return vals if all(math.isfinite(v) for v in vals) else None


def zt_materials(args):
    """the items of a "material" line -> [(NAME, nozzle, bed)]; None unless all 1 to 4 items are well-formed"""
    found = [RE_ZT_MAT.match(a) for a in args]
    if not 1 <= len(found) <= ZT_MAX_MATERIALS or not all(found):
        return None
    return [(m.group(1), int(m.group(2)), int(m.group(3))) for m in found]


def zt_heat(load_temp):
    """a load temperature (processing + 10: what the load page offers and arco_ams saves per slot) -> (nozzle, bed)
    for the test print -- the macro's rule for an AMS slot: bed 60 below 230 C, 80 below 250 C, else 100"""
    nozzle = int(round(load_temp)) - 10
    return nozzle, 60 if nozzle < 230 else (80 if nozzle < 250 else 100)


class PagesMixin(object):
    """needs from OwnScreen: panel, mr, state, settings, msg(), confirm(), spawn(), printing, theme, PICS"""
    Z_FINE = Z_FINE
    HEATER = HEATER

    # ------------------------------------------------------------------ shared
    def init_pages(self):
        self.mv_step = 1                       # index into STEPS (10 mm)
        self.mv_force = False
        self.mv_inflight = 0                   # the move page's own G-code calls on their way (jog, home, motors off)
        self.gcode_jobs = 0                    # every other G-code call of the display on its way (gcode())
        self.probe_z = None                    # [probe] z_offset as Klipper loaded it (load_probe_z), None = not known
        self.calib_job = None                 # job key of the running calibration (mesh, shaper, screws, ztilt, pid)
        self.apos = None                       # AMS positions card: 'cut' / 'purge' after driving there
        self.tilt = None                       # (difference mm, range, tolerance, try) of the last Z_TILT_ADJUST
        self.screws = []                       # lines of the last SCREWS_TILT_CALCULATE
        self.fil_job = None
        self.calib_save = False                # the last calibration wants a SAVE_CONFIG question
        self.zt_open = None                    # Z offset test: which of its dialogs is up ('mat', 'pick', 'chosen')
        self.zt_seq = None                     # confirm_seq of that dialog
        self.zt_back = None                    # where the user was when the flow began
        self.zt_run = False                    # our own UNBOUND_Z_OFFSET_TEST call is running
        self.zt_temps = None                   # (nozzle, bed) of the "start" line
        self.privacy_start()                   # the privacy setting after the system's real state

    # ------------------------------------------------------------------ Z offset, in z_offset terms
    # The display shows the value that saving would store: Z_OFFSET_APPLY_PROBE writes z_offset - homing_origin.z.
    # The stored z_offset changes only with a Klipper restart (configfile settings are read at start), so one
    # query per Klipper ready is enough (subscribe() calls load_probe_z before it subscribes).
    async def load_probe_z(self):
        self.probe_z = None                    # a restart may have saved another value: unknown until read again
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {'configfile': ['settings']}})
            probe = (res.get('status', {}).get('configfile', {}).get('settings', {}) or {}).get('probe') or {}
            z = probe.get('z_offset')
            self.probe_z = float(z) if z is not None else None
        except Exception as e:
            log.warning('probe z_offset: %s', e)
        if self.probe_z is None:
            log.info('probe z_offset not known: the Z offset fields show "–"')

    def z_babystep(self):
        return (self.state.get('gcode_move', {}).get('homing_origin') or [0, 0, 0])[2]

    def z_offset_now(self):
        """the z_offset that saving would store, None while the stored one is not known"""
        z = getattr(self, 'probe_z', None)
        return None if z is None else z - self.z_babystep()

    def z_adjust(self, arg):
        """- / + in z_offset terms: minus = a more negative z_offset = the nozzle higher = Z_ADJUST positive"""
        return Z_FINE * (1 if arg.startswith('-') else -1)

    def refuse_printing(self, back, paused_ok=False):
        """True (and the notice shown) while a print runs or is paused; paused_ok: a paused print is no reason"""
        if self.printing and not (paused_ok and self.print_paused):
            self.confirm(self.msg('busy_print_t'), self.msg('busy_print_b'), yes=False)
            self.confirm_back = back
            return True
        return False

    # The locks of the pages as functions: asked when a question opens and again when its answer comes (confirm's
    # guard=) -- a print can start while the question stands.
    def calib_free(self):
        """the calibrate page: no print (said), no other calibration (silent, the page shows it running)"""
        return not (self.refuse_printing('calib') or self.calib_job)

    def apos_free(self):
        """moving to / saving the AMS positions: the calibrate page's lock, and no AMS job"""
        if not self.calib_free():
            return False
        if getattr(self, 'ams_job', None):
            self.info(self.msg('ap_busy_t'), self.ams_job)
            return False
        return True

    def job_running(self):
        """a job or script the display started is under way: a calibration, the Z offset test, an AMS or filament
        job, or any other G-code call of the display (the move page's own jogs not counted)"""
        return bool(self.calib_job or self.zt_run or getattr(self, 'ams_job', None) or self.fil_job
                    or getattr(self, 'gcode_jobs', 0))

    def refuse_job(self, back):
        """True (and the notice shown) while job_running. (2026-12-14) Klipper runs G-code one script at a time:
        a jog, home or motors-off tapped during a calibration or an AMS job waited behind it and ran minutes
        later, as many times as it was tapped on a page that seemed dead"""
        if not self.job_running():
            return False
        self.confirm(self.msg('busy_t'), self.msg('a_busy_b'), yes=False)
        self.confirm_back = back
        return True

    async def gcode(self, script, timeout=600, counted=True):
        # counted (2026-12-14): the move page refuses while one is on its way (refuse_job); its own calls are not
        # counted, so a jog may follow a jog
        if not counted:
            await self.mr.call('printer.gcode.script', {'script': script}, timeout=timeout)
            return
        self.gcode_jobs = getattr(self, 'gcode_jobs', 0) + 1
        try:
            await self.mr.call('printer.gcode.script', {'script': script}, timeout=timeout)
        finally:
            self.gcode_jobs -= 1

    async def move_gcode(self, script, timeout=600):
        """a call of the move page: counted on its own (mv_inflight), see jog"""
        self.mv_inflight = getattr(self, 'mv_inflight', 0) + 1
        try:
            await self.gcode(script, timeout=timeout, counted=False)
        finally:
            self.mv_inflight -= 1

    def colour(self, key):
        return self.pal()[key]

    def mark_chosen(self, page, obj, on):
        """the chosen one of a row of buttons shows its pressed picture for good (picc = picc2); a lighter label on
        the normal button looked greyed out, like a disabled button (audit 2026-11-12). The label on it: white on
        Unleashed's blue, near-black on Graphit's light amber (white was hard to read there)"""
        p = self.panel
        p.set('%s.%s.picc' % (page, obj), Raw('%s.picc2' % obj if on else '%s.pic' % page))
        lit = 'bar' if self.PICS['themes'][self.theme] == 'graphit' else 'on'
        p.set('%s.%s.pco' % (page, obj), self.colour(lit if on else 'text'))

    # ------------------------------------------------------------------ home: AMS slot lights
    def home_ams_look(self):
        """what the AMS tile on Home shows (2026-12-14): 'slots' = the slot circles in their colours, 'none' = the
        "No AMS" hint, 'unknown' = grey circles without a hint (an empty tile where there is no arco_ams object).
        [arco_ams] stays in printer.cfg on every printer, so the object exists with or without an AMS: the driver's
        `connected` (its port is open) decides, not the object -- four red circles for good on a printer without an
        AMS read as four empty slots. Not known is neither: no object list read yet, Klipper not ready (the status
        held here is stale then, and a shutdown closes the port, which would read as "no AMS"), the port open but no
        status frame yet (the slots would all read empty). So the hint does not flash up on a printer with an AMS.
        'mute' (2026-12-14): connected and silent for HOME_MUTE_WAIT -- an AMS switched off with its cable in kept the
        grey circles for good, with nothing to say why; it gets its own hint instead (no_ams_mute)"""
        if not getattr(self, 'ams_obj', None):
            return 'none' if getattr(self, 'objects', None) else 'unknown'
        a = self.state.get('arco_ams') or {}
        mute = self.ams_mute_for()               # asked first: it also resets the count when Klipper is not ready
        if getattr(self, 'klippy', None) != 'ready':
            # (2026-12-14) "No AMS" seen while Klipper was ready stays through an error or a restart: the stale
            # status is not read, but a printer without an AMS showed four grey circles as if it had one, until the
            # first status after ready (a change of Klipper's state alone does not redraw Home)
            return 'none' if getattr(self, '_home_look', None) == 'none' else 'unknown'
        if 'connected' not in a:
            look = 'unknown'
        elif not a.get('connected'):
            look = 'none'
        elif a.get('responsive'):
            look = 'slots'
        else:
            look = 'mute' if mute >= HOME_MUTE_WAIT else 'unknown'
        self._home_look = look
        return look

    def render_ams_lights(self, force=True):
        """the four slot circles on Home (2026-11-09): green = filament ready, red = no filament,
        green with an X = this slot's filament is in the head; grey with the number = not known (2026-12-14).
        Host-drawn over the page picture (cirs, line, xstr)"""
        if self.panel.current_page != 'home':
            return
        look = self.home_ams_look()
        # the hint first: it lies over the circles, and hiding it repaints the page picture there (2026-12-14 --
        # until then only a page entry set it, so a status change left it standing or never showed it)
        self.render_noams()
        if not getattr(self, 'ams_obj', None) or look in ('none', 'mute'):
            self._ams_lights = None              # the hint covers them: drawn again when it goes
            return
        known = look == 'slots'
        a = self.state.get('arco_ams', {}) if known else {}
        slots = list(a.get('slots') or [])[:4]
        slots += [False] * (4 - len(slots))
        loaded = a.get('loaded') or 0
        key = (look, tuple(bool(s) for s in slots), loaded, self.theme)
        if not force and key == getattr(self, '_ams_lights', None):
            return
        self._ams_lights = key
        col = self.colour
        cmds = []
        for k in range(4):
            cx, cy = 112 + k * 64, 428
            if not known:
                fill = col('dim')
            else:
                fill = col('ok') if (slots[k] or loaded == k + 1) else col('danger')
            cmds += ['cirs %d,%d,24,%d' % (cx, cy, col('card')), 'cirs %d,%d,22,%d' % (cx, cy, fill)]
            if loaded == k + 1:
                for d in (-1, 0, 1):                       # a 3 px wide white X
                    cmds += ['line %d,%d,%d,%d,%d' % (cx - 9 + d, cy - 9, cx + 9 + d, cy + 9, col('on')),
                             'line %d,%d,%d,%d,%d' % (cx + 9 + d, cy - 9, cx - 9 + d, cy + 9, col('on'))]
            else:
                cmds.append(views.xstr(cx - 20, cy - 14, 40, 28, k + 1, col('on'), font=16))
        for c in cmds:
            self.panel.command(c)

    # ------------------------------------------------------------------ home without an AMS
    def render_noams(self):
        # by the look, not by the object (2026-12-14): the object is there on every printer. A silent AMS gets its
        # own sentence in the same place (2026-12-14)
        look = self.home_ams_look()
        hint = look in ('none', 'mute')
        self.panel.vis('home', 't_noams', hint)
        if hint:
            self.panel.set('home.t_noams.txt', self.msg('no_ams_mute' if look == 'mute' else 'no_ams'))

    # ------------------------------------------------------------------ move
    def homed(self, axis):
        return axis in (self.state.get('toolhead', {}).get('homed_axes') or '')

    def motion_queued(self):
        """something may run in Klipper before a call sent now: a move page call on its way, a display job, or
        Klipper busy by itself (idle_timeout 'Printing': moves, homing, heating, a macro from the console or the
        web page)"""
        return bool(getattr(self, 'mv_inflight', 0) or self.job_running()
                    or (self.state.get('idle_timeout') or {}).get('state') == 'Printing')

    def render_move(self):
        th = self.state.get('toolhead', {})
        pos = self.state.get('gcode_move', {}).get('gcode_position') or th.get('position') or [0, 0, 0]
        vals = ['%.1f' % pos[i] if self.homed(a) and len(pos) > i else '?' for i, a in enumerate('xyz')]
        p = self.panel
        p.set('move.t_pos.txt', self.msg('mv_pos', *vals))
        for i, step in enumerate(STEPS):
            p.set('move.b_st%d.txt' % (i + 1), ('%g' % step))
            self.mark_chosen('move', 'b_st%d' % (i + 1), i == self.mv_step)
        check = self.PICS['maint_base'] + self.picset * self.PICS['maint_stride']
        p.set('move.p_force.pic', check + (9 if self.mv_force else 8))
        p.set('move.t_force.txt', self.msg('mv_force'))

    def move_event(self, action, arg):
        args = arg.split()
        if action == 'open':
            self.render_move()
        elif action == 'step' and args and args[0].isdigit():
            self.mv_step = max(0, min(len(STEPS) - 1, int(args[0]) - 1))
            self.render_move()
        elif action == 'force':
            if self.mv_force:
                self.mv_force = False
                self.render_move()
                return

            async def force_on():
                self.mv_force = True
                self.panel.goto('move')
                self.render_move()

            self.confirm(self.msg('mv_force_t'), self.msg('mv_force_b'), action=force_on, worm=True)
            self.confirm_back = 'move'
        elif self.refuse_printing('move') or self.refuse_job('move'):
            return
        elif action == 'jog' and len(args) == 2:
            self.spawn(self.jog(args[0].lower(), -1 if args[1].startswith('-') else 1))
        elif action == 'home':
            self.spawn(self.move_gcode('G28 X Y' if args and args[0] == 'xy' else 'G28'))
        elif action == 'off':
            self.spawn(self.move_gcode('M84'))

    def jog_script(self, axis, direction):
        """None when the move is refused (not homed, no force)"""
        dist = STEPS[self.mv_step] * direction
        move = 'G91\nG1 %s%g F%d\nG90' % (axis.upper(), dist, FEED[axis])
        if self.homed(axis):
            return move
        if not self.mv_force:
            return None
        dist = max(-FORCE_MAX, min(FORCE_MAX, dist))
        th = self.state.get('toolhead', {})
        lo = (th.get('axis_minimum') or [0, 0, 0, 0])['xyz'.index(axis)]
        hi = (th.get('axis_maximum') or [300, 300, 300, 0])['xyz'.index(axis)]
        mid = (lo + hi) / 2.0
        # SET_KINEMATIC_POSITION without SET_HOMED marks X, Y and Z homed (force_move.py on the Arco, read
        # 2026-11-09): the last line names the axes that were homed before, so only those stay homed
        before = ''.join(a for a in (th.get('homed_axes') or '').lower() if a in 'xyz' and a != axis).upper()
        return ('SET_KINEMATIC_POSITION %s=%.1f SET_HOMED=%s\nG91\nG1 %s%g F%d\nG90\n'
                'SET_KINEMATIC_POSITION SET_HOMED=%s CLEAR_HOMED=%s' % (axis.upper(), mid, axis.upper(), axis.upper(),
                                                                         dist, FEED[axis], before or 'NONE',
                                                                         axis.upper()))

    async def jog(self, axis, direction):
        if axis not in 'xyz':
            return
        script = self.jog_script(axis, direction)
        if script is None:
            self.confirm(self.msg('mv_nohome_t'), self.msg('mv_nohome_b'), yes=False)
            self.confirm_back = 'move'
            return
        if not self.homed(axis) and self.motion_queued():
            # (2026-12-14) the forced jog is built for "not homed" at the tap, but runs when Klipper gets to it: a
            # home still on its way makes the axis homed by then, and SET_KINEMATIC_POSITION <mid> + a 10 mm move
            # down drove the nozzle into the bed. Forced only with nothing ahead of it.
            self.confirm(self.msg('busy_t'), self.msg('a_busy_b'), yes=False)
            self.confirm_back = 'move'
            return
        try:
            await self.move_gcode(script, timeout=60)
        except Exception as e:
            log.warning('jog %s: %s', axis, e)

    # ------------------------------------------------------------------ temperatures
    def temp_text(self, obj):
        d = self.state.get(obj, {})
        if d.get('temperature') is None:
            return '-'
        if 'target' in d:
            return self.msg('temp_pair', round(d['temperature']), round(d.get('target') or 0))
        return self.msg('temp_one', round(d['temperature']))

    def soak_seconds(self):
        """the heat soak M190 waits, in s: the owner's saved value (UNBOUND_HEAT_SOAK), else the macro's default"""
        saved = (self.state.get('save_variables') or {}).get('variables') or {}
        if 'unbound_heat_soak_s' in saved:
            try:
                return max(0, int(saved['unbound_heat_soak_s']))
            except (TypeError, ValueError):
                pass
        try:
            return int((self.state.get('gcode_macro _UNBOUND_BED_SOAK') or {}).get('seconds', SOAK_DEFAULT))
        except (TypeError, ValueError):
            return SOAK_DEFAULT

    def render_soak(self):
        """display 0.6.12: the heat soak check box and its label in the bed card (2026-11-30)"""
        if not self.panel_fw_at_least(SOAK_SINCE):
            return
        secs = self.soak_seconds()
        check = self.PICS['maint_base'] + self.picset * self.PICS['maint_stride']
        self.panel.set('temps.p_soak.pic', check + (9 if secs > 0 else 8))
        self.panel.set('temps.t_soak.txt', self.msg('t_soak_on', max(1, secs // 60)) if secs > 0
                       else self.msg('t_soak_off'))

    def render_temps(self):
        self.render_presets()
        self.render_soak()
        self.render_preset_on()
        self.panel.set('temps.t_tn.txt', self.temp_text('extruder'))
        self.panel.set('temps.t_tb.txt', self.temp_text('heater_bed'))
        for key, obj in (('n', 'extruder'), ('b', 'heater_bed')):        # target fields (tap: keyboard)
            self.panel.set('temps.t_%sv.txt' % key, '%d°' % round(self.state.get(obj, {}).get('target') or 0))
        ch = getattr(self, 'chamber', None)
        self.panel.set('temps.t_tc.txt', self.temp_text(ch) if ch else '-')

    def temp_presets(self, k):
        """the owner's three presets of heater k (n|b), each checked; anything unusable -> its default"""
        got = self.settings.get('presets_' + k) or ()
        lo, hi = PRESET_RANGE[k]
        out = []
        for i, default in enumerate(PRESET_DEFAULTS[k]):
            try:
                v = int(got[i])
            except (IndexError, TypeError, ValueError):
                v = default
            out.append(v if lo <= v <= hi else default)
        return tuple(out)

    def render_presets(self):
        """display 0.6.11: preset labels (material over nozzle temperature, the bed temperature) and the edit button;
        in the edit mode the edit button keeps its pressed look"""
        if not self.panel_fw_at_least(PRESET_SINCE):
            return
        for i, (name, t) in enumerate(zip(PRESET_NAMES, self.temp_presets('n')), 1):
            self.panel.set('temps.b_n%d.txt' % i, '%s\r%d°' % (name, t))
        for i, t in enumerate(self.temp_presets('b'), 1):
            self.panel.set('temps.b_b%d.txt' % i, '%d°' % t)
        editing = getattr(self, 'temps_editing', False)
        self.panel.set('temps.b_edit.txt', self.msg('t_done' if editing else 't_edit'))
        self.panel.set('temps.b_edit.picc', Raw('b_edit.picc2' if editing else 'temps.pic'))

    def render_preset_on(self):
        """the preset a heater is set to is lit (2026-12-26: it looked like all the others)"""
        if not self.panel_fw_at_least(PRESET_SINCE):
            return
        for k, obj in (('n', 'extruder'), ('b', 'heater_bed')):
            target = round(self.state.get(obj, {}).get('target') or 0)
            for i, t in enumerate(self.temp_presets(k), 1):
                self.mark_chosen('temps', 'b_%s%d' % (k, i), target > 0 and t == target)

    def preset_typed(self, what, value):
        """back from the keyboard in the edit mode: what = 'n1' .. 'b3'; a value outside the range is dropped"""
        k, i = what[0], int(what[1])
        lo, hi = PRESET_RANGE[k]
        if not lo <= value <= hi:
            log.info('preset %s%d: %d is outside %d..%d -- kept', k, i, value, lo, hi)
            return
        vals = list(self.temp_presets(k))
        vals[i - 1] = value
        self.settings.set('presets_' + k, vals)

    def temps_event(self, action, arg, typed=False):
        args = arg.split()
        if action == 'open':
            self.render_temps()
        elif action == 'edit':
            self.temps_editing = not getattr(self, 'temps_editing', False)
            self.render_presets()
        elif action == 'preset' and len(args) == 2 and args[0] in HEATER and args[1] in ('1', '2', '3'):
            k, i = args[0], int(args[1])
            value = self.temp_presets(k)[i - 1]
            if getattr(self, 'temps_editing', False):
                # the keyboard on the digits layer, writing into the global target field t_nv, back to temps
                for c in ('kbd.va_pg.val=%d' % own_hmi.PAGES['temps'], 'kbd.va_cmp.val=temps.t_nv.id',
                          'kbd.va_layer.val=%d' % KBD_DIGITS, 'kbd.t_in.txt="%d"' % value, 'kbd.t_in.pw=0',
                          'page kbd'):
                    self.panel.command(c)
                self.num_pending = ('temps', 'p%s%d' % (k, i), time.monotonic())
            else:
                self.temps_event('set', '%s %d' % (k, value), typed=True)
        elif action in ('set', 'step') and len(args) == 2 and args[0] in HEATER:
            k = args[0]
            try:
                val = int(args[1])
            except ValueError:
                return
            if action == 'step':
                val += int(self.state.get(HEATER[k], {}).get('target') or 0)
            elif k == 'n' and not typed:
                val = PANEL_NOZZLE_PRESETS.get(val, val)
            val = max(0, min(TEMP_MAX[k], val))
            self.spawn(self.gcode('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%d' % (HEATER[k], val), timeout=10))
        elif action == 'soak':
            # on / off for good (save_variables); switched on again it is 6 minutes, MINUTES= in Mainsail sets
            # another length (2026-11-30)
            on = self.soak_seconds() <= 0
            self.spawn(self.gcode('UNBOUND_HEAT_SOAK ENABLE=%d' % int(on), timeout=10))
        elif action == 'alloff':
            if self.refuse_printing('temps'):         # it cut the heaters of a running print (audit 2026-11-26);
                return                                # single targets above stay settable while printing
            self.spawn(self.gcode('TURN_OFF_HEATERS', timeout=10))

    # ------------------------------------------------------------------ calibrate
    def render_calib(self):
        p = self.panel
        off = self.z_offset_now()
        # the z_offset saving would store; not known -> a dash (the babystep alone has the other sign and would
        # read like a z_offset). Three decimals, as the test print's dialog shows them.
        p.set('calib.b_zv.txt', '–' if off is None else '%+.3f' % off)
        p.set('calib.t_zoff.txt', self.msg('c_zhint'))
        if self.calib_job in CALIB_TILES:
            p.set('calib.b_%s.txt' % self.calib_job, LABEL + self.msg('c_busy'))
        self.render_apos()

    def render_apos(self):
        p = self.panel
        for key in ('cut', 'purge'):
            p.set('calib.b_a%s.txt' % key, self.msg('ap_' + key))      # the buttons carry no text of their own
            p.set('calib.b_a%s.pco' % key, self.colour('accent_hi' if self.apos == key else 'text'))
        # fixed 1 mm steps, nothing to choose: the step field says so (hidden, it left an empty frame on the card,
        # which read like a fault -- 2026-11-23); its touch is off (calib:open)
        p.set('calib.b_ast.txt', '1 mm')
        p.set('calib.b_ast.vis', 1)
        if not getattr(self, 'ams_obj', None):
            line = self.msg('ap_noams')
        elif not self.apos:
            line = self.msg('ap_pick')
        else:
            pos = self.state.get('toolhead', {}).get('position') or [0, 0, 0]
            x = '%.1f' % pos[0] if self.homed('x') and pos else '?'
            line = self.msg('ap_pos', self.msg('ap_' + self.apos), x)
        p.set('calib.t_apos.txt', line)

    def calib_event(self, action, arg):
        if action == 'open':
            # no typed Z offset any more (owner, 2026-11-23): a touch on the value field would open the keyboard
            # (the panel's own release event), so the field's touch is switched off. A page load switches it on
            # again, and every load sends @calib:open (its preinit).
            self.panel.command('tsw b_zv,0')
            self.panel.command('tsw b_ast,0')                 # the AMS step field only shows its fixed 1 mm
            self.render_calib()
            return
        if action in ('zstep', 'astep'):                      # no step choice: Z 0.01 mm, AMS positions 1 mm
            return
        if action == 'zoff':                                   # always 0.01 mm here (2026-11-09)
            # babystep, also printing; minus raises the nozzle (z_offset terms, see z_adjust)
            self.spawn(self.gcode('SET_GCODE_OFFSET Z_ADJUST=%+.3f MOVE=1' % self.z_adjust(arg), timeout=30))
            return
        if action == 'zinfo':                                  # load cell: what the offset is (also while printing)
            # the card has no room for another button: the test print starts from its explanation
            self.confirm(self.msg('c_zinfo_t'), self.msg('c_zinfo_b') + '\r' + self.msg('zt_hint'),
                         action=self.zt_ask, worm='idea', yes_label=self.msg('zt_btn'), no_label=self.msg('pr_close'))
            self.confirm_back = 'calib'
            return
        if action == 'ainfo':                                  # how to set the positions (also while printing)
            self.info(self.msg('ap_info_t'), self.msg('ap_info_b'), worm='idea')
            return
        if not self.calib_free():
            return
        if action in ('apos', 'ajog', 'asave'):
            self.apos_event(action, arg.split())
        elif action == 'zsave':
            off = self.z_offset_now()
            body = self.msg('c_zsave_b0', 0.0 - self.z_babystep()) if off is None else self.msg('c_zsave_b', off)
            self.ask_calib(self.msg('c_zsave_t'), body, 'Z_OFFSET_APPLY_PROBE', 'zsave', save=True, direct_save=True)
        elif action == 'mesh':
            self.ask_calib(self.msg('c_mesh_t'), self.msg('c_mesh_b') + self.heat_note(),
                           self.heated(self.home_cmd(clean=True) + '\nBED_MESH_CALIBRATE'), 'mesh', save=True)
        elif action == 'shaper':
            self.shaper_calib()
        elif action == 'screws':
            self.ask_calib(self.msg('c_screws_t'), self.msg('c_screws_b') + self.heat_note(),
                           self.heated(self.home_cmd() + '\nSCREWS_TILT_CALCULATE'), 'screws')
        elif action == 'ztilt':
            self.ask_calib(self.msg('c_ztilt_t'), self.msg('c_ztilt_b') + self.heat_note(),
                           self.heated(self.home_cmd(clean=True) + '\nZ_TILT_ADJUST'), 'ztilt')
        elif action == 'pid':
            if self.has_macro('PID_NOZZLE'):
                script = 'PID_NOZZLE TEMP=%d' % PID_TEMP
            else:
                script = PID_SCRIPT_FALLBACK % (self.home_cmd(), PID_TEMP)
            self.ask_calib(self.msg('c_pid_t'), self.msg('c_pid_b', PID_TEMP), script, 'pid', save=True)

    def shaper_calib(self, ask=True):
        """the input shaper measurement; ask=False: started at once (the first-run offer already asked)"""
        macro = next((m for m in SHAPER_MACROS if self.has_macro(m)), 'SHAPER_CALIBRATE')
        self.shaper_range = SHAPER_RANGE.get(macro, (30, 150))
        warmup = self.has_macro('BELT_WARMUP')         # AddOn feature belt_warmup; no box without it

        def script():
            # one homing first, and only when needed (2026-11-19: homed by hand, then the shaper homed
            # again); the warm-up marks X/Y unhomed at its end on purpose (lost steps), the shaper macro homes them
            warm = 'BELT_WARMUP\n' if self.shaper_warmup() else ''
            return self.home_cmd() + '\n' + warm + macro
        self.ask_calib(self.msg('c_shaper_t'), self.msg('c_shaper_b'), script, 'shaper', save=True,
                       option=('c_bw', 'belt_warmup', False) if warmup else None, ask=ask)

    def home_cmd(self, clean=False):
        """homing before a calibration: only what is not homed yet (2026-11-20); with a Beacon there is no
        unbound-homing.cfg, then a full G28. The Home buttons, the print start keep G28.
        clean: bed mesh and Z tilt -- with the switch clean_before_mesh on, a full homing with the hot clean (2026-12-25)"""
        if clean and self.has_macro('_UNBOUND_HOME_CALIB'):
            return '_UNBOUND_HOME_CALIB'
        return 'UNBOUND_HOME_IF_NEEDED' if self.has_macro('UNBOUND_HOME_IF_NEEDED') else 'G28'

    def shaper_warmup(self):
        return self.has_macro('BELT_WARMUP') and bool(self.settings.get('belt_warmup', False))

    # ------------------------------------------------------------------ the shaper at the end of the first start
    # A fresh install has no input shaper (the template's section has no frequencies), and it is needed before the
    # first print (2026-11-14). first_setup_done leaves the marker shaper-offer; on a quiet Klipper ready --
    # after an MCU flash and its power-cycle, too -- the display offers the measurement once.
    SHAPER_OFFER = 'shaper-offer'

    def shaper_offer_soon(self):
        if not os.path.exists(self.fw_path(self.SHAPER_OFFER)):
            return
        task = getattr(self, 'shaper_offer_task', None)
        if task is None or task.done():
            self.shaper_offer_task = self.spawn(self.shaper_offer())

    async def shaper_calibrated(self):
        """True / False, None when Moonraker does not say"""
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {'configfile': ['settings']}})
            sh = res.get('status', {}).get('configfile', {}).get('settings', {}).get('input_shaper') or {}
        except Exception as e:
            log.warning('input shaper settings: %s', e)
            return None
        return bool(float(sh.get('shaper_freq_x') or 0) > 0 and float(sh.get('shaper_freq_y') or 0) > 0)

    async def shaper_offer(self):
        """the delayed offer: only where the end of the setup could not ask -- an MCU flash came first and Klipper
        was not ready then. 2026-11-19: at the end of the setup ONE question, and Yes starts the shaper;
        a second, delayed one looked like a timer starting it by itself (setup_finale asks now)."""
        await self.sleep(SHAPER_OFFER_DELAY)
        for _ in range(SHAPER_OFFER_TRIES):            # a print, an MCU question, a starting Klipper: wait for quiet
            if not os.path.exists(self.fw_path(self.SHAPER_OFFER)):
                return
            if not getattr(self, 'setup_finale_due', False) and not self.mcu_old_busy():
                break
            await self.sleep(SHAPER_OFFER_RETRY)
        else:
            return
        done = await self.shaper_calibrated()
        if done is None or self.mcu_old_busy():
            return
        self.shaper_ask(done)

    def shaper_ask(self, done):
        """the question itself (done: the shaper is calibrated already -> nothing to ask); asked once"""
        try:
            os.remove(self.fw_path(self.SHAPER_OFFER))
        except OSError:
            pass
        if done:
            return

        async def now():
            self.shaper_calib(ask=False)

        def later():
            self.spawn(self.shaper_later_note())

        self.confirm(self.msg('sh_first_t'), self.msg('sh_first_b'), action=now, no=later, worm='idea',
                     yes_label=self.msg('sh_now'), no_label=self.msg('sh_later'))

    async def shaper_later_note(self):
        await self.sleep(0.3)                          # after the confirm page went back
        self.info(self.msg('sh_later_t'), self.msg('sh_later_b'), back='home', worm='idea')

    def heat_note(self):
        return self.msg('c_heat', CALIB_BED, CALIB_NOZZLE)

    @staticmethod
    def heated(script):
        """start both heaters, home while they heat, wait for them, run, switch them off again"""
        return ('M140 S%d\nM104 S%d\n%s' % (CALIB_BED, CALIB_NOZZLE, script.split('\n', 1)[0])
                + '\nM190 S%d\nM109 S%d\n' % (CALIB_BED, CALIB_NOZZLE)
                + (script.split('\n', 1)[1] if '\n' in script else '') + '\nTURN_OFF_HEATERS')

    def has_macro(self, name):
        return ('gcode_macro %s' % name) in (getattr(self, 'objects', None) or ())

    def info(self, title, body, back='calib', worm=False):
        self.confirm(title, body, yes=False, worm=worm)
        self.confirm_back = back

    def ask_calib(self, title, body, script, job, save=False, direct_save=False, option=None, ask=True):
        async def run():
            self.panel.goto('calib')
            self.calib_job = job
            if job == 'screws':
                self.screws = []
            elif job == 'ztilt':
                self.tilt = None
            self.reset_results(job)
            self.render_calib()
            if job == 'shaper':
                self.shaper_begin()
            if job == 'pid':
                self.pid_begin()
            if job in PROBE_JOBS:
                self.probe_begin(job)
            if job == 'ztilt':
                self.tilt_live = True
                self.tilt_show()
            ok, err = True, None
            try:
                await self.gcode(script() if callable(script) else script, timeout=1800)
            except Exception as e:
                ok, err = False, self.call_error_text(e)       # a timeout left the body empty (2026-12-14)
                log.warning('calibration %s: %s', job, e)
                self.signal('error')
                if job in HEAT_JOBS:                     # it stopped before its own TURN_OFF_HEATERS
                    self.spawn(self.gcode('TURN_OFF_HEATERS\nM106 S0' if job == 'pid' else 'TURN_OFF_HEATERS'))
            finally:
                self.calib_job = None
                self.tilt_live = False
                if job in CALIB_TILES:                    # let go of the "running" label, or every later entry of
                    self.panel.forget('calib.b_%s.txt' % job)   # the page puts it back (2026-11-18)
                if job == 'shaper':
                    self.shaper_prog = None
                    self.prog_end()
                if job == 'pid':
                    self.pid_prog = None
                    self.prog_end()
                if job in PROBE_JOBS:
                    self.probe_prog = None
                    self.prog_end()
            if self.panel.current_page == 'calib':
                self.panel.goto('calib')                  # reload: the tile gets its label back
            name = self.msg('j_' + job)
            if not ok:
                self.info(self.msg('c_fail', name), err, worm=True)
            elif save and direct_save:
                self.spawn(self.save_config('calib'))
            elif job in VIEW_JOBS and 'view' in self.panel.pages:
                self.open_view(job)                          # the result page shows it, Save is there
            elif save:
                self.confirm(self.msg('c_save_t'), self.msg('c_save_b'), action=self.save_config_action('calib'),
                             worm='think')
                self.confirm_back = 'calib'
            elif job in ('ztilt', 'screws'):
                self.info(self.msg('c_done', name), self.calib_result(job),
                          worm=('level', self.tilt_sprite()) if job == 'ztilt' else False)

        if not ask:                                   # the first-run offer asked already -- minutes ago, maybe
            if self.calib_free():
                self.spawn(run())
            return
        self.confirm(title, body, action=run, worm='think', option=option, guard=self.calib_free)
        self.confirm_back = 'calib'

    def tilt_values(self):
        """the measured difference, tolerance, retry and which side is high, as the lines of the worm page"""
        diff, rng, tol, tries = self.tilt
        side = self.msg('lvl_flat') if rng <= tol or not diff else self.msg('lvl_left' if diff > 0 else 'lvl_right')
        return self.msg('lvl_now', rng, tol, tries, side)

    def tilt_show(self):
        """while Z_TILT_ADJUST runs: the spirit level worm, tilted the way the gantry is, and the last measurement
        (each retry updates it). "Hide" goes back to the calibrate page; the result still comes at the end"""
        if not getattr(self, 'tilt_live', False):
            return

        def hide():
            self.tilt_live = False
        body = self.tilt_values() if self.tilt else self.msg('lvl_wait')
        self.confirm(self.msg('lvl_run_t'), body, yes=False, no=hide, no_label=self.msg('lvl_hide'),
                     worm=('level', self.tilt_sprite()))
        self.confirm_back = 'calib'

    def tilt_sprite(self):
        """0..4 for the spirit level worm: 2 within tolerance; else the high side, steep beyond 3x the tolerance.
        stepper_z sits on the right (z_positions x 365), stepper_z1 on the left: a positive difference
        (z - z1 adjustment) raises the right side, so the right is low and the left high"""
        if not self.tilt:
            return 2
        diff, rng, tol, _ = self.tilt
        if rng <= tol or not diff:
            return 2
        steep = tol > 0 and rng > 3 * tol
        if diff > 0:
            return 0 if steep else 1
        return 4 if steep else 3

    def save_config_action(self, back):
        """Confirm -> SAVE_CONFIG; afterwards back where the result came from (the result page's own back page)"""
        async def save():
            await self.save_config(getattr(self, 'view_back', 'calib') if back == 'view' else back)
        return save

    # SAVE_CONFIG restarts Klipper. The result page stood there through the restart with Save still lit
    # (2026-11-17): now a progress page says what happens -- written, Klipper restarting, saved -- and
    # goes back to `to` by itself once Klipper is ready again (klippy_back -> save_finish).
    # script: a macro that ends in SAVE_CONFIG (the Z offset test's _UNBOUND_Z_OFFSET_SAVE) restarts the same way
    async def save_config(self, to='calib', script='SAVE_CONFIG'):
        if self.refuse_printing(to):                  # it restarts Klipper: never with a print running or paused,
            return                                    # however long the "Save?" question stood (audit 2026-11-26)
        self.prog_start()
        sw = self.save_wait = {'to': to, 'gone': False}
        self.prog_show(self.msg('sv_t'), self.msg('sv_write'), 0.2, back=to)
        err = None
        try:
            await self.gcode(script, timeout=60)
        except Exception as e:                   # also the restart itself can cut the answer off
            err = ' '.join(self.call_error_plain(e).split())          # never empty (2026-12-14)
        waited = 0.0
        limit = SAVE_ERR_WAIT if err else SAVE_GONE_WAIT
        while self.save_wait is sw and not sw['gone'] and waited < limit:
            await self.sleep(SAVE_STEP)
            waited += SAVE_STEP
        if self.save_wait is not sw or sw['gone']:
            return                               # Klipper went down: its ready again finishes the page
        self.save_wait = None
        if not err:                              # nothing to save: Klipper answers without a restart
            self.save_show_done(to)
            return
        log.warning('SAVE_CONFIG: %s', err)
        self.signal('error')
        # fitted into the status line with an ellipsis, not cut at 120 characters (2026-12-14): the timeout sentence
        # is longer, and it ended in the middle of a word
        line = textfit.clip(self.msg('sv_fail', err), ownams.PROG_W, textfit.DEFAULT_FONT, ownams.PROG_LINES)
        self.prog_show(self.msg('sv_t'), line, None, back=to, done=True)
        self.prog_end()

    def save_gone(self):
        """Klipper disconnected while a SAVE_CONFIG waits: that is the restart"""
        sw = getattr(self, 'save_wait', None)
        if sw and not sw['gone']:
            sw['gone'] = True
            self.prog_show(self.msg('sv_t'), self.msg('sv_restart'), 0.6, back=sw['to'])

    def save_finish(self):
        """Klipper is ready again after the SAVE_CONFIG restart"""
        sw = getattr(self, 'save_wait', None)
        if sw and sw['gone']:
            self.save_wait = None
            self.save_show_done(sw['to'])

    def save_abort(self):
        """Klipper came back in trouble: its dialog takes over; Close there returns to where the save started"""
        sw, self.save_wait = getattr(self, 'save_wait', None), None
        if sw:
            self.prog_end()
            self.confirm_back = sw['to']

    def save_show_done(self, to):
        self.prog_show(self.msg('sv_t'), self.msg('sv_done'), 1.0, back=to, done=True)
        self.prog_end(close_to=to)

    # ------------------------------------------------------------------ Z offset test print
    # UNBOUND_Z_OFFSET_TEST (kit macro) prints a row of single-layer fields, each at another Z offset; the user
    # picks the smoothest and UNBOUND_Z_OFFSET_PICK FIELD=<n> applies it. The macro says where it stands with
    # RESPOND PREFIX=arcoscreen-zoffset: "material <NAME>:<nozzle>:<bed> ..." (a material must be chosen, the run
    # did not start), "start <nozzle> <bed>", "pick <fields> <base> <step> <center>", "chosen <field> <offset>",
    # "end" (closed elsewhere). It can be started from Mainsail too, so the questions come from these lines, not
    # from our own call, and each closes when the other side answered. Malformed lines are ignored.
    ZT_TRIGGER = 'arcoscreen-zoffset '

    def zt_command(self, what):
        parts = what.split()
        if not parts:
            return
        kind, args = parts[0], parts[1:]
        if kind == 'end':
            self.zt_close()
        elif kind == 'start':
            temps = zt_numbers(args, 2)
            self.zt_temps = tuple(int(round(t)) for t in temps) if temps else None
            if self.zt_open == 'mat':                # the material was chosen elsewhere
                self.zt_close()
            self.zt_progress()
        elif kind == 'phase':
            self.zt_set_phase(args)
        elif self.printing:                          # the macro refuses during a print; never cover the print pages
            return
        elif kind == 'material':
            # the macro's own list is for Mainsail; the display asks with the buttons of its load page
            if zt_materials(args):
                self.zt_material()
        elif kind == 'pick':
            vals = zt_numbers(args, 4)
            if vals and vals[0] in ZT_FIELDS:
                self.zt_pick(int(vals[0]))
        elif kind == 'chosen':
            vals = zt_numbers(args, 2)
            # half fields exist (FIELD=4.5, the value between two fields, picked in Mainsail): the save question
            # must follow those too, or the display would stay on its own field buttons
            if vals and vals[0] * 2 == int(vals[0] * 2) and 1 <= vals[0] <= max(ZT_FIELDS):
                self.zt_chosen('%g' % vals[0], vals[1])
        elif kind == 'same':
            vals = zt_numbers(args, 2)
            if vals:
                self.zt_same('%g' % vals[0], vals[1])

    def zt_where(self):
        """the page to return to from a dialog of the flow"""
        page = self.panel.current_page
        if page == 'confirm' and self.zt_open and self.zt_seq == getattr(self, 'confirm_seq', None):
            return self.zt_back or 'home'                    # one of ours replaces the other
        if self.zt_run:
            return self.zt_back or 'calib'
        if page == 'confirm':
            page = self.confirm_back
        elif page == 'filtemp':
            page = getattr(self, 'mat_back', None)
        elif page == 'zpick':                                # our field page (only ours uses it)
            page = self.zt_back
        return 'home' if page in (None, 'confirm', 'progress', 'saver', 'kbd', 'boot', 'num') else page

    def zt_show(self, stage, title, body, **kw):
        back = self.zt_where()
        self.wake_saver()
        self.confirm(title, body, **kw)
        self.confirm_back = self.zt_back = back
        self.zt_open, self.zt_seq = stage, self.confirm_seq

    def zt_close(self):
        """close our open dialog of the flow (answered or closed elsewhere, Klipper gone) and go back"""
        stage, self.zt_open = self.zt_open, None
        if stage == 'pick' and self.panel.current_page == 'zpick':
            self.panel.goto(self.zt_back or 'home')          # the field page (display 0.6.9)
            return
        if stage == 'mat' and self.panel.current_page == 'filtemp' and getattr(self, 'filtemp_mode', None) == 'zt':
            self.panel.goto(self.zt_back or 'home')          # the material question on the temperature page
            return
        if not stage or self.panel.current_page != 'confirm' or self.confirm_seq != self.zt_seq:
            return
        self.panel.drop('confirm')
        self.pending = self.pending_no = None
        self.confirm_choices = None
        self.panel.goto(self.zt_back or 'home')

    def zt_later(self):
        """Cancel / Later: the macro closes its Mainsail dialog too"""
        self.zt_open = None
        self.spawn(self.gcode('_UNBOUND_Z_OFFSET_CLOSE'))

    async def zt_ask(self):
        """"Test print" in the (i) popup: what happens, then start"""
        if self.refuse_printing('calib'):
            return
        if self.calib_job:                               # another calibration runs: nothing to start
            self.panel.goto('calib')
            return
        self.zt_back = 'calib'
        if self.zt_needs_load():
            return
        self.confirm(self.msg('zt_t'), self.msg('zt_start_b'), action=self.zt_begin, worm='think',
                     yes_label=self.msg('zt_go'), guard=self.calib_free)
        self.confirm_back = 'calib'

    def zt_slot(self):
        """the AMS slot the test prints from (AMS connected and responsive, a slot loaded), else 0"""
        a = self.state.get('arco_ams', {}) if getattr(self, 'ams_obj', None) else {}
        if self.ams_connected() and a.get('responsive') and a.get('filament_present'):
            return int(a.get('loaded') or 0)
        return 0

    async def zt_slot_temp(self, slot):
        """the load temperature known for an AMS slot: Klipper's arco_ams_temp<n> (every load that heats for a
        material writes it, from Mainsail too), else what this display remembered (ams_mat); None = not known"""
        t = 0
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {'save_variables': ['variables']}})
            saved = ((res or {}).get('status', {}).get('save_variables') or {}).get('variables') or {}
            t = float(saved.get('arco_ams_temp%d' % slot) or 0)
        except Exception as e:
            log.warning('saved AMS temperatures: %s', e)
        if t > 0:
            return int(round(t))
        return self.mat_known(slot)

    async def zt_begin(self):
        """"Start": a loaded AMS slot whose material is known prints at its temperatures; otherwise the material
        question first (always without an AMS: what is in the head is not known)"""
        slot = self.zt_slot()
        t = await self.zt_slot_temp(slot) if slot else None
        if t:
            self.zt_flow_ask(zt_heat(t))
        else:
            self.zt_material()

    def zt_needs_load(self):
        """No filament to print with: say how to load instead of the start question. The same conditions as the
        macro's refusals (an AMS = connected and responsive; then a slot must be loaded), so the display never
        refuses what the macro would run. Without an AMS only a sensor reading of "empty" counts (None = unknown:
        the macro decides, and its refusal shows in the error dialog of zt_go)."""
        a = self.state.get('arco_ams', {}) if getattr(self, 'ams_obj', None) else {}
        if self.ams_connected() and a.get('responsive'):
            if a.get('filament_present') and a.get('loaded'):
                return False

            async def open_ams():
                self.panel.goto('ams')
                self.render_ams()
            self.confirm(self.msg('zt_t'), self.msg('zt_load_ams'), action=open_ams, worm='idea',
                         yes_label=self.msg('zt_to_ams'), no_label=self.msg('pr_close'))
            self.confirm_back = 'calib'
            return True
        if a.get('filament_present') is False:
            self.info(self.msg('zt_t'), self.msg('zt_load_fil'), back='calib', worm='idea')
            return True
        return False

    # ---- the flow the fields are printed with (2026-11-28)
    # A field that is too full looks "too close" at the right height, and the answer lands too far from the bed.
    # So the test prints with the flow ratio the filament has in the slicer. It is asked before the run, in
    # percent like the flow on the tune page; "Change" opens the panel's keyboard on its digits layer. The
    # keyboard writes into Calibrate's Z offset field -- the one global field of that page -- and goes back
    # there; the host then reads the field (ownlist.num_return), draws the real Z offset again and asks anew.
    def zt_flow_pct(self):
        try:
            v = int(self.settings.get('zt_flow') or ZT_FLOW)
        except (TypeError, ValueError):
            v = ZT_FLOW
        return v if ZT_FLOW_MIN <= v <= ZT_FLOW_MAX else ZT_FLOW

    def zt_flow_ask(self, heat, note=None):
        self.zt_flow_heat = heat

        async def start():
            await self.zt_go(heat)
        body = self.msg('zt_flow_b', self.zt_flow_pct())
        self.zt_show('flow', self.msg('zt_flow_t'), (note + '\r' + body) if note else body, action=start,
                     no=self.zt_flow_edit, worm='think', yes_label=self.msg('zt_go'),
                     no_label=self.msg('zt_flow_chg'), guard=self.calib_free)

    def zt_flow_edit(self):
        """"Change" (the dialog's No): the page the dialog goes back to is the keyboard"""
        self.zt_open = None
        for c in ('kbd.va_pg.val=%d' % own_hmi.PAGES['calib'], 'kbd.va_cmp.val=calib.b_zv.id',
                  'kbd.va_layer.val=%d' % KBD_DIGITS, 'kbd.t_in.txt="%d"' % self.zt_flow_pct(), 'kbd.t_in.pw=0'):
            self.panel.command(c)
        self.num_pending = ('calib', 'flow', time.monotonic())
        self.confirm_back = 'kbd'

    def zt_flow_typed(self, text, shown=''):
        """back from the keyboard: `text` is what the field holds now, `shown` what it showed before. Unchanged =
        the keyboard was closed. A number up to 2 is a ratio (0.95), above that percent (95)."""
        heat = getattr(self, 'zt_flow_heat', None)
        if heat is None or self.refuse_printing('calib'):
            return
        text = str(text).strip()
        m = re.fullmatch(r'(\d*)(?:[.,](\d+))?', text)           # 95, 0.95, 0,95 and .95
        if text == str(shown).strip('"').strip() or not m or not (m.group(1) or m.group(2)):
            self.zt_flow_ask(heat)
            return
        v = float('%s.%s' % (m.group(1) or '0', m.group(2) or '0'))
        v = int(round(v * 100)) if v <= 2. else int(round(v))
        if ZT_FLOW_MIN <= v <= ZT_FLOW_MAX:
            self.settings.set('zt_flow', v)
            self.zt_flow_ask(heat)
        else:
            self.zt_flow_ask(heat, note=self.msg('zt_flow_bad', ZT_FLOW_MIN, ZT_FLOW_MAX))

    async def zt_go(self, heat=None):
        """our own run, heat = (nozzle, bed) or None (the macro decides): the progress page while the macro heats,
        meshes and prints; its lines bring the questions"""
        back = self.zt_back or 'calib'
        self.zt_open, self.zt_temps, self.zt_run, self.zt_phase = None, None, True, None
        self.calib_job = 'ztest'                         # no other calibration meanwhile
        self.prog_start()
        self.prog_show(self.msg('zt_t'), self.msg('zt_run0'), None, back=back)
        script = ('UNBOUND_Z_OFFSET_TEST' + (' TEMP=%d BED=%d' % tuple(heat) if heat else '')
                  + ' FLOW=%.2f' % (self.zt_flow_pct() / 100.))
        err = None
        try:
            await self.gcode(script, timeout=ZT_TIMEOUT)
        except Exception as e:
            err = self.call_error_text(e)       # whole, not cut at 120 characters (2026-12-14)
            log.warning('Z offset test: %s', e)
        finally:
            self.zt_run = False
            self.calib_job = None
        if err:
            self.prog_end()
            self.signal('error')
            self.info(self.msg('c_fail', self.msg('zt_t')), err, back=back, worm=True)
            return
        # a question that came meanwhile replaced the progress page; else the page closes by itself
        self.prog_end(close_to=back)

    def zt_set_phase(self, args):
        """a `phase` line: warm | home | mesh | heat | field <n> <fields> | finish; anything else is ignored"""
        if not args or args[0] not in ZT_SPAN:
            return
        ph = {'name': args[0]}
        if ph['name'] == 'field':
            vals = zt_numbers(args[1:], 2)
            if not vals or vals[1] not in ZT_FIELDS or vals[0] != int(vals[0]) or not 1 <= vals[0] <= vals[1]:
                return
            ph['n'], ph['of'] = int(vals[0]), int(vals[1])
        elif ph['name'] in ('warm', 'heat'):             # the bar runs from where the temperature is now
            obj = 'heater_bed' if ph['name'] == 'warm' else 'extruder'
            ph['from'] = self.state.get(obj, {}).get('temperature') or 0.0
        self.zt_phase = ph
        self.zt_progress()

    def zt_temp(self):
        """a temperature changed: while the bed or the nozzle heats, the bar and the line follow it"""
        ph = getattr(self, 'zt_phase', None)
        if ph and ph['name'] in ('warm', 'heat') and getattr(self, 'zt_run', False):
            self.zt_progress()

    def zt_progress(self):
        """our progress page (a Mainsail run shows no page): the phase the macro reported, with a bar"""
        if not self.zt_run or not getattr(self, 'prog_shown', False):
            return
        ph, temps, frac = getattr(self, 'zt_phase', None), self.zt_temps, None
        if not ph:
            line = self.msg('zt_run', *temps) if temps else self.msg('zt_run0')
        else:
            name = ph['name']
            lo, hi = ZT_SPAN[name]
            soak = self.soak_rest() if name in ('warm', 'heat') else None
            if soak:                         # the bed is there and settles (M190's heat soak, 2026-11-30)
                frac, line = lo + (hi - lo) * soak[1], soak[0]
            elif name in ('warm', 'heat'):
                d = self.state.get('heater_bed' if name == 'warm' else 'extruder', {})
                now = d.get('temperature') or 0.0
                target = d.get('target') or (temps[1 if name == 'warm' else 0] if temps else 0)
                share = max(0.0, min(1.0, (now - ph['from']) / max(1.0, target - ph['from'])))
                frac = lo + (hi - lo) * share
                line = self.msg('zt_ph_' + name, round(now), round(target))
            else:
                frac = lo + (hi - lo) * (ph['n'] - 1) / ph['of'] if name == 'field' else lo
                line = self.msg('zt_ph_field', ph['n'], ph['of']) if name == 'field' else self.msg('zt_ph_' + name)
                if temps:
                    line += '\r' + self.msg('zt_temps', *temps)
        self.prog_show(self.msg('zt_t'), line, frac, back=self.zt_back or 'calib')

    def zt_material(self):
        """which material: the page a load by hand asks on, with its buttons (the owner's file, load temperatures =
        processing + 10). The answer becomes the slot's material, as a load would save it, so the next test, an
        unload and the macro's own AMS path know it without asking again (2026-11-23)."""
        slot = self.zt_slot()
        self.zt_mat_slot = slot
        self.mat_choices = self.load_choices()
        if slot:
            self.mat_choices = ams_choices(self.mat_choices)
        title = self.msg('l_material', slot) if slot else self.msg('l_material0')
        if self.panel_has('filtemp'):
            back = self.zt_where()
            self.wake_saver()
            self.filtemp_show('zt', back, title)
            self.zt_back, self.zt_open = back, 'mat'
            return

        async def chosen(i):                             # display before 0.6.6: the same buttons on the confirm page
            await self.zt_mat_chosen(self.mat_choices[i])
        self.zt_show('mat', title, '', yes=False, no=self.zt_later, no_label=self.msg('cf_no'),
                     choices=[('%d °C' % t, names) for t, names in self.mat_choices], on_choice=chosen)

    async def zt_mat_chosen(self, choice):
        if self.refuse_printing(self.zt_back or 'calib'):    # the material page can stand for long: a print may
            return                                            # run now, and the test print must not start into it
        t, names = choice
        slot = getattr(self, 'zt_mat_slot', 0)
        self.zt_open = None
        if slot:
            mats = dict(self.settings.get('ams_mat') or {})
            mats[str(slot)] = [names, t]
            self.settings.set('ams_mat', mats)
            self.slot_answered([slot])                   # a new-spool question for it is answered too
            try:
                await self.gcode('SAVE_VARIABLE VARIABLE=arco_ams_temp%d VALUE=%d' % (slot, t), timeout=10)
            except Exception as e:
                log.warning('Z offset test: saving the material of slot %d: %s', slot, e)
        log.info('Z offset test: %s (load %d C), slot %s', names, t, slot or '-')
        self.zt_flow_ask(zt_heat(t))

    def zt_mat_cancel(self):
        """Cancel on the temperature page: back, and the macro closes its Mainsail dialog (if it asked there)"""
        self.panel.goto(self.zt_back or 'calib')
        self.zt_later()

    def zt_pick(self, fields):
        """display 0.6.9: one page with the description above the field buttons (zpick). Before that: what a good
        field looks like first, because the host-drawn field buttons cover the body text"""
        if self.panel_has('zpick'):
            self.zt_zpick(fields)
            return

        async def choose():
            self.zt_fields(fields)
        self.zt_show('pick', self.msg('zt_pick_t'), self.msg('zt_pick_b'), action=choose, no=self.zt_later,
                     worm='idea', yes_label=self.msg('zt_pick_go'), no_label=self.msg('sh_later'))

    def zt_zpick(self, fields):
        """the field page: nine places in a row, a row of n fields uses the middle n (field 1 left, as on the plate);
        zpick.va_n picks the page picture for that row length and must be set before the page opens (its preinit)"""
        back = self.zt_where()
        self.wake_saver()
        p = self.panel
        half, mid = (fields - 1) // 2, (ZPICK_PLACES + 1) // 2
        self.zt_places = {place: i + 1 for i, place in enumerate(range(mid - half, mid + half + 1))}
        p.set('zpick.va_n.val', ZT_FIELDS.index(fields))
        p.set('zpick.t_title.txt', self.msg('zt_pick_t'))
        p.set('zpick.t_body.txt', self.msg('zt_pick_b'))
        p.set('zpick.b_later.txt', self.msg('sh_later'))
        for place in range(1, ZPICK_PLACES + 1):
            field = self.zt_places.get(place)
            if field:
                p.set('zpick.b_s%d.txt' % place, '%d' % field)
            p.vis('zpick', 'b_s%d' % place, bool(field))
        p.goto('zpick')
        self.zt_back, self.zt_open = back, 'pick'

    def zpick_event(self, action, arg):
        """the field page (0.6.9): @zpick:open|pick <place>|later"""
        if action == 'pick':
            try:
                field = getattr(self, 'zt_places', {}).get(int(arg))
            except ValueError:
                return
            if field:
                self.spawn(self.zt_pick_field(field))
        elif action == 'later':
            self.zt_open = None
            self.panel.goto(self.zt_back or 'calib')
            self.zt_later()

    async def zt_pick_field(self, field):
        self.zt_open = None
        back = self.zt_back or 'calib'
        self.panel.goto(back)                            # the "chosen" line brings the save question
        try:
            await self.gcode('UNBOUND_Z_OFFSET_PICK FIELD=%d' % field, timeout=ZT_PICK_TIMEOUT)
        except Exception as e:
            log.warning('Z offset pick: %s', e)
            self.signal('error')
            self.info(self.msg('c_fail', self.msg('zt_t')), self.call_error_text(e), back=back, worm=True)

    def zt_fields(self, fields):
        """display before 0.6.9: the field buttons drawn by the host on the confirm page"""
        async def chosen(i):
            await self.zt_pick_field(i + 1)
        self.zt_show('pick', self.msg('zt_field_t'), '', yes=False, no=self.zt_later, no_label=self.msg('sh_later'),
                     choices=[('%d' % (i + 1), '') for i in range(fields)], on_choice=chosen)

    def zt_chosen(self, field, offset):
        async def save():
            self.zt_open = None
            await self.save_config(self.zt_back or 'calib', script='_UNBOUND_Z_OFFSET_SAVE')
        self.zt_show('chosen', self.msg('c_zsave_t'), self.msg('zt_save_b', field, '%+.3f' % offset), action=save,
                     no=self.zt_later, worm='think')

    def zt_same(self, field, offset):
        """the field the printer already runs on: say so (the `end` that follows finds nothing open)"""
        back = self.zt_back or 'calib'
        self.zt_close()                                  # the field page, when it was picked in Mainsail
        self.wake_saver()
        self.info(self.msg('zt_same_t'), self.msg('zt_same_b', field, '%+.3f' % offset), back=back, worm='idea')

    def calib_result(self, job):
        lines = []
        if job == 'ztilt' and self.tilt:
            rng, tol = self.tilt[1:3]
            lines.append(self.msg('lvl_ok') if rng <= tol else self.msg('lvl_off'))
            lines.append(self.tilt_values())                  # the value also at the end (2026-11-12)
        elif job == 'screws':
            lines += self.screws[:6]
        return '\r'.join(lines) or self.msg('lvl_none')

    # ------------------------------------------------------------------ AMS positions (cutter lever, purge chute)
    def apos_event(self, action, args):
        if not getattr(self, 'ams_obj', None):
            self.info(self.msg('ap_noams'), self.msg('ap_first_b'), worm='idea')
            return
        if getattr(self, 'ams_job', None):
            self.info(self.msg('ap_busy_t'), self.ams_job)
            return
        if action == 'apos' and args and args[0] in ('cut', 'purge'):
            target = args[0]
            script = 'ARCO_AMS_GOTO WHAT=%s' % target
            if all(self.homed(a) for a in 'xyz'):
                self.apos = target
                self.render_apos()
                self.spawn(self.apos_run(script))
                return

            async def home_and_go():
                self.apos = target
                self.panel.goto('calib')
                self.render_apos()
                await self.apos_run(self.home_cmd() + '\n' + script)    # only the axes that are missing

            self.confirm(self.msg('ap_home_t'), self.msg('ap_home_b', self.msg('ap_' + target)), action=home_and_go,
                         worm='think', guard=self.apos_free)
            self.confirm_back = 'calib'
            return
        if not self.apos or not all(self.homed(a) for a in 'xy'):
            self.info(self.msg('ap_first_t'), self.msg('ap_first_b'), worm='idea')
            return
        if action == 'ajog' and len(args) == 2 and args[0] == 'x':        # only X (2026-11-09)
            dist = APOS_STEP * (-1 if args[1].startswith('-') else 1)
            self.spawn(self.apos_run('G91\nG1 %s%g F%d\nG90' % (args[0].upper(), dist, APOS_FEED)))
        elif action == 'asave':
            pos = self.state.get('toolhead', {}).get('position') or [0, 0, 0]
            x = pos[0]
            name = self.msg('ap_' + self.apos)
            # X only: SET_CUT keeps its Y, SET_PURGE takes the head's Y (the stored one, GOTO drove there)
            target = self.apos
            cmd = 'ARCO_AMS_SET_%s X=%.2f' % ('CUT' if target == 'cut' else 'PURGE', x)

            async def save():
                if await self.apos_run(cmd):
                    self.info(self.msg('ap_saved', name), cmd)
                    # no target any more: the head is not there now, a second save would store the wrong place
                    self.apos = None
                    self.render_apos()
                    await self.apos_run(APOS_LEAVE[target], target)

            self.confirm(self.msg('ap_save_t', name), self.msg('ap_save_b', x), action=save, worm='think',
                         guard=self.apos_free)
            self.confirm_back = 'calib'

    async def apos_run(self, script, target=None):
        """True when the G-code went through; an error (out of range, not homed) opens a dialog"""
        try:
            await self.gcode(script, timeout=180)
            return True
        except Exception as e:
            log.warning('AMS position %r: %s', script, e)
            self.info(self.msg('c_fail', self.msg('ap_' + (target or self.apos or 'cut'))), self.call_error_text(e), worm=True)
            return False

    # ------------------------------------------------------------------ the shaper's progress page
    def shaper_begin(self):
        """the "please wait" page of the input shaper, with a bar that follows the sweep (2026-11-16)"""
        self.shaper_prog = {'axis': 0, 'axes': 2, 'seen': [], 'base': WARM_SHARE if self.shaper_warmup() else 0.0}
        self.prog_start()
        self.prog_show(self.msg('pj_shaper_t'), self.msg('pj_shaper_prep'), 0.0, back='calib')

    # ------------------------------------------------------------------ mesh and bed screws: progress page
    # Both heat first (bed and nozzle, homing meanwhile), then probe: one response line per sample, so the bar
    # counts them against points x samples from Klipper's config (2026-11-18: nothing showed until the result).
    # A sample retried for tolerance counts too; the bar stops short of full until the result is there.
    def probe_begin(self, job):
        self.probe_prog = {'job': job, 'points': PROBE_DEFAULT[job], 'samples': 1, 'n': 0, 'probing': False,
                           'shown': None}
        self.prog_start()
        self.prog_show(self.msg('pj_%s_t' % job), self.msg('pj_home'), 0.0, back='calib')
        self.spawn(self.probe_counts())

    async def probe_counts(self):
        """points and samples of the running job, from Klipper's config"""
        pp = getattr(self, 'probe_prog', None)
        try:
            res = await self.mr.call('printer.objects.query', {'objects': {'configfile': ['settings']}})
            cfg = res.get('status', {}).get('configfile', {}).get('settings', {}) or {}
        except Exception as e:
            log.warning('probe counts: %s', e)
            return
        if pp is not getattr(self, 'probe_prog', None) or not pp:
            return
        pp['samples'] = max(1, int((cfg.get('probe') or {}).get('samples') or 1))
        if pp['job'] == 'mesh':
            cnt = (cfg.get('bed_mesh') or {}).get('probe_count')
            if isinstance(cnt, (list, tuple)) and cnt:
                pp['points'] = int(cnt[0]) * int(cnt[-1])
        else:
            screws = [k for k in (cfg.get('screws_tilt_adjust') or {}) if re.match(r'^screw\d+$', k)]
            if screws:
                pp['points'] = len(screws)

    def probe_temp(self):
        """bed / nozzle readings while a probing job heats"""
        pp = getattr(self, 'probe_prog', None)
        if not pp or pp['probing']:
            return
        soak = self.soak_rest()
        if soak:                             # heated, now the bed settles (M190's heat soak) before it probes
            self.probe_show(soak[0], PROBE_HEAT_SHARE * (0.6 + 0.4 * soak[1]))
            return
        bed = self.state.get('heater_bed', {}).get('temperature') or 0.0
        noz = self.state.get('extruder', {}).get('temperature') or 0.0
        part = min(max(0.0, min(1.0, bed / CALIB_BED)), max(0.0, min(1.0, noz / CALIB_NOZZLE)))
        self.probe_show(self.msg('pj_calib_heat', bed, CALIB_BED, noz, CALIB_NOZZLE), PROBE_HEAT_SHARE * 0.6 * part)

    def probe_response(self, text):
        pp = getattr(self, 'probe_prog', None)
        if not pp or not RE_PROBE_AT.match(text):
            return
        pp['probing'] = True
        pp['n'] += 1
        total = pp['points'] * pp['samples']
        point = min((pp['n'] - 1) // pp['samples'] + 1, pp['points'])
        frac = PROBE_HEAT_SHARE + (1 - PROBE_HEAT_SHARE) * 0.98 * min(pp['n'], total) / float(total)
        self.probe_show(self.msg('pj_probe_pt', point, pp['points']), frac)

    def probe_show(self, line, frac):
        pp = self.probe_prog
        shown = (line, int(frac * 100))
        if shown != pp['shown']:
            pp['shown'] = shown
            self.prog_show(self.msg('pj_%s_t' % pp['job']), line, frac, back='calib')

    # ------------------------------------------------------------------ the nozzle PID's progress page
    def pid_begin(self):
        self.pid_prog = {'target': float(PID_TEMP), 'heated': False, 'peaks': 0, 'dir': 1, 'ext': None,
                         'shown': None}
        self.prog_start()
        self.prog_show(self.msg('pj_pid_t'), self.msg('pj_pid_prep'), 0.0, back='calib')

    def pid_temp(self):
        """the nozzle temperature changed while the PID runs: heating, then the peaks of Klipper's swing"""
        pp = getattr(self, 'pid_prog', None)
        if not pp:
            return
        now = self.state.get('extruder', {}).get('temperature')
        if now is None:
            return
        target = pp['target']
        if not pp['heated']:
            if (self.state.get('extruder', {}).get('target') or 0) < target - 1:
                return                                   # still homing / parking: the heater is not on yet
            if now >= target - 0.5:
                pp['heated'], pp['ext'] = True, now      # Klipper's first switch: from here it swings
            frac = PID_HEAT_SHARE * max(0.0, min(1.0, now / target))
            line = self.msg('pj_heat', int(target), now)
        else:
            if pp['dir'] > 0:
                if now > pp['ext']:
                    pp['ext'] = now
                elif now < pp['ext'] - PID_HYST:         # it turned: that was a top
                    pp['peaks'], pp['dir'], pp['ext'] = pp['peaks'] + 1, -1, now
            else:
                if now < pp['ext']:
                    pp['ext'] = now
                elif now > pp['ext'] + PID_HYST:         # and a bottom
                    pp['peaks'], pp['dir'], pp['ext'] = pp['peaks'] + 1, 1, now
            done = min(pp['peaks'], PID_PEAKS)
            frac = PID_HEAT_SHARE + (1 - PID_HEAT_SHARE) * 0.98 * done / PID_PEAKS
            line = self.msg('pj_pid_cycle', min(done // 2 + 1, PID_PEAKS // 2), PID_PEAKS // 2)
        shown = (line, int(frac * 100))
        if shown != pp['shown']:                         # a new line or a whole percent: not every reading
            pp['shown'] = shown
            self.prog_show(self.msg('pj_pid_t'), line, frac, back='calib')

    def shaper_response(self, text):
        sp = getattr(self, 'shaper_prog', None)
        if not sp:
            return
        f0, f1 = getattr(self, 'shaper_range', (30, 150))
        base = sp.get('base', 0.0)
        m = RE_WARM.match(text)
        if m:
            n, total = int(m.group(1)), max(1, int(m.group(2)))
            self.prog_show(self.msg('pj_shaper_t'), self.msg('pj_warm', n, total), base * (n - 1) / total,
                           back='calib')
            return
        m = RE_SH_AXIS.match(text)
        if m:
            sp['seen'].append(m.group(1).upper())
            sp['axis'] = len(sp['seen']) - 1
            sp['axes'] = max(sp['axes'], len(sp['seen']))
            return
        m = RE_SH_FREQ.match(text)
        if m:
            f = int(m.group(1))
            axis = sp['seen'][-1] if sp['seen'] else 'X'
            frac = (sp['axis'] + max(0.0, min(1.0, (f - f0) / float(f1 - f0)))) / sp['axes'] * SHAPER_SWEEP
            frac = base + (1 - base) * frac
            self.prog_show(self.msg('pj_shaper_t'), self.msg('pj_shaper_axis', axis, f, f1), frac, back='calib')
            return
        m = RE_SH_CALC.match(text)
        if m:
            axis = m.group(1).upper()
            done = sp.setdefault('calc', [])
            done.append(axis)
            frac = SHAPER_SWEEP + (1 - SHAPER_SWEEP) * (len(done) - 0.5) / sp['axes']
            frac = base + (1 - base) * frac
            self.prog_show(self.msg('pj_shaper_t'), self.msg('pj_shaper_calc', axis), frac, back='calib')

    def calib_response(self, line):
        """Z_TILT_ADJUST and SCREWS_TILT_CALCULATE results from the G-code responses"""
        text = line.lstrip('/ ').strip()
        self.shaper_response(text)
        self.probe_response(text)
        changed = False
        m = RE_ADJ.search(text)
        if m:
            self.tilt_adj = {}
            text_adj = text[m.start():]
        else:
            text_adj = text if getattr(self, 'tilt_adj', None) is not None and RE_STEPPER.match(text) else ''
        if text_adj:
            # the steppers follow on their own lines ("Making the following Z adjustments:\nstepper_z = 0.027463\n
            # stepper_z1 = 0.043880", test printer 2026-11-12) -- in one response or one line each: collect until both came
            self.tilt_adj.update((k, float(v)) for k, v in RE_STEPPER.findall(text_adj))
            adj = self.tilt_adj
            if 'stepper_z' in adj and 'stepper_z1' in adj:
                diff = adj['stepper_z'] - adj['stepper_z1']
                rng, tol, tries = self.tilt[1:] if self.tilt else (abs(diff), 0.0, '-')
                self.tilt = (diff, rng, tol, tries)
                self.tilt_adj = None
                changed = True
        m = RE_RANGE.search(text)
        if m:
            tries = '%s/%s' % (m.group(1), m.group(2))
            diff = self.tilt[0] if self.tilt else 0.0
            self.tilt = (diff, float(m.group(3)), float(m.group(4)), tries)
            if float(m.group(3)) <= float(m.group(4)):
                self.tilt = (0.0, float(m.group(3)), float(m.group(4)), tries)
            changed = True
        if changed and self.calib_job == 'ztilt':
            self.tilt_show()                                   # the worm page follows every measurement
        m = RE_SCREW.match(text)
        if m and self.calib_job == 'screws':
            name, base, adjust, when = m.group(1), m.group(2), m.group(4), m.group(5)
            self.screws.append(self.msg('screw_line', name, self.msg('screw_base') if base else
                                        '%s %s' % (adjust or '', when or '')))

    # ------------------------------------------------------------------ filament without an AMS
    def sensor_state(self):
        for obj, d in self.state.items():
            if obj.startswith(('filament_switch_sensor', 'filament_motion_sensor')) and 'filament_detected' in d:
                return d['filament_detected']
        return None

    def ams_feeds(self):
        """an AMS that can feed along: connected and answering (ams_usable, 2026-12-14: a silent AMS feeds nothing),
        and arco_ams drives it (stage motion)"""
        return self.ams_usable() and self.state.get('arco_ams', {}).get('stage') == 'motion'

    def render_filament(self):
        self.panel.set('filament.t_fnoz.txt', self.temp_text('extruder'))
        self.panel.set('filament.b_fext.txt', self.msg('f_ext_btn'))
        det = self.sensor_state()
        line = self.msg('f_sens_none' if det is None else 'f_sens_yes' if det else 'f_sens_no')
        if self.fil_job:
            line = self.msg('f_run', self.fil_job) + '\r' + line
        self.panel.set('filament.t_fsens.txt', line)

    def fil_event(self, action, arg):
        if action == 'open':
            self.render_filament()
            return
        if action in ('cool', 'heat') and self.refuse_printing('filament', paused_ok=self.fil_paused_ok(action)):
            return                                    # M104 S0 / S<load temp> into a running print (audit 2026-11-26)
        if action == 'cool':
            self.spawn(self.gcode('M104 S0', timeout=10))
            return
        if action == 'heat':
            self.spawn(self.fil_heat())
            return
        if not self.fil_free(action):
            return
        hot = (self.state.get('extruder', {}).get('temperature') or 0) >= MIN_EXTRUDE
        # (2026-12-14) only an AMS that answers takes load and unload over: one switched off with its cable in made
        # the page refuse both, and nothing else could load the printer then
        if action in ('load', 'unload') and self.ams_usable():
            self.confirm(self.msg('f_ams_t'), self.msg('f_ams_b'), yes=False)
            self.confirm_back = 'filament'
            return
        if action == 'load':                               # material + 10 C, like the AMS page (list 'material')
            self.mat_ask(0, 'fil_load')
            return
        if action == 'unload':
            known = self.mat_known(0)
            if known:
                self.spawn(self.fil_start('unload', 'M109 S%d\n' % known, known))
            else:
                self.mat_ask(0, 'fil_unload')
            return
        if action not in FIL_SCRIPTS:
            return
        if not hot:
            self.confirm(self.msg('cold_t'), self.msg('cold_b', MIN_EXTRUDE), yes=False)
            self.confirm_back = 'filament'
            return
        if action == 'extrude':
            self.extrude_ask()
            return
        self.spawn(self.fil_start(action, ''))

    def extrude_ask(self):
        """10 / 50 / 100 mm on the choice page of the load temperature (display 0.6.6: title, three buttons,
        cancel; 2026-11-22: the host-drawn choice dialog looked poor and stayed open after a pick). With a
        connected AMS it feeds along (ARCO_AMS_EXTRUDE), else the extruder alone."""
        fed = self.ams_feeds()
        if self.panel_has('filtemp'):
            p = self.panel
            self.filtemp_mode, self.mat_back = 'extrude', 'filament'
            p.set('filtemp.t_title.txt', self.msg('f_ext_t_ams' if fed else 'f_ext_t'))
            for i, mm in enumerate(EXTRUDE_MM):
                p.set('filtemp.b_t%d.txt' % (i + 1), '%d mm' % mm)
                p.vis('filtemp', 'b_t%d' % (i + 1), True)
            p.goto('filtemp')
            return

        async def chosen(i):                           # an older panel: the confirm page's drawn choices
            self.extrude_chosen(i)

        self.confirm(self.msg('f_ext_t'), self.msg('f_ext_ams') if fed else '', yes=False,
                     no_label=self.msg('cf_no'), choices=[('%d mm' % mm, '') for mm in EXTRUDE_MM], on_choice=chosen)
        self.confirm_back = 'filament'

    async def fil_heat(self):
        """Heat on the filament page. At idle: the load temperature of the filament in the head (2026-12-08: it was
        always LOAD_TEMP, 220 C, with PETG or ABS loaded too) -- the AMS slot in the head (Klipper's saved
        temperature, else the one this display remembered), without one what the filament page's last load or
        unload used; LOAD_TEMP when nothing is known. In a paused print the print's own temperature
        (2026-11-27), because RESUME prints on with whatever is set: the target the nozzle still has, else the one
        the long pause kept when it switched the nozzle off (the kit's _UNBOUND_PAUSE_NOZZLE). LOAD_TEMP only when
        neither is known."""
        temp = LOAD_TEMP
        if not self.print_paused:
            slot = self.ams_in_head() if self.ams_connected() else 0
            known = await self.zt_slot_temp(slot) if slot else self.mat_known(0)
            if known and known >= MIN_EXTRUDE:
                temp = known
        else:
            target = self.state.get('extruder', {}).get('target') or 0
            if target >= MIN_EXTRUDE:
                temp = target
            else:
                try:
                    res = await self.mr.call('printer.objects.query', {'objects': {PAUSE_NOZZLE: ['target']}})
                    kept = float(((res or {}).get('status') or {}).get(PAUSE_NOZZLE, {}).get('target') or 0)
                except Exception as e:
                    log.warning('the nozzle temperature kept for the pause: %s', e)
                    kept = 0.
                if kept >= MIN_EXTRUDE:
                    temp = kept
        await self.gcode('M104 S%d' % round(temp), timeout=10)

    def fil_paused_ok(self, action):
        """may `action` run while the print is paused (FIL_PAUSED_OK)? Not the extrude the AMS feeds along"""
        return action in FIL_PAUSED_OK and not (action == 'extrude' and self.ams_feeds())

    def fil_free(self, action=None):
        """the filament page's lock: no print (said; a paused one only for FIL_PAUSED_OK), no other filament job
        (silent). Asked at the tap and again where a job starts -- the material and the length are asked on a page
        of their own in between, and the print may have been resumed from elsewhere meanwhile"""
        return not (self.refuse_printing('filament', paused_ok=self.fil_paused_ok(action)) or self.fil_job)

    def extrude_chosen(self, i):
        """back to the filament page at once (its status line says it runs), then extrude"""
        if not self.fil_free('extrude'):
            return
        mm, fed = EXTRUDE_MM[i], self.ams_feeds()
        script = 'ARCO_AMS_EXTRUDE E=%d F=%d' % (mm, EXTRUDE_F) if fed else 'M83\nG1 E%d F%d' % (mm, EXTRUDE_F)
        self.panel.goto('filament')

        async def go():
            ok, err = await self.fil_run(script, 'extrude')
            if not ok:
                w, h = own_hmi.SIZES['confirm']['t_body']
                self.confirm(self.msg('f_ext_fail'), textfit.clip(err, w - 2, textfit.DEFAULT_FONT, h // 25), yes=False)
                self.confirm_back = 'filament'
        self.spawn(go())

    async def fil_start(self, action, heat, target=None):
        if not self.fil_free(action):
            return
        script, label = FIL_SCRIPTS[action]
        if heat and self.print_paused:
            # In a paused print the nozzle goes back to the target it had before (2026-11-27): the print's own, or
            # off after a long pause, which RESUME heats back. Left at the load temperature, RESUME would take
            # that for "heated by hand" and print the rest of the job with it.
            was = self.state.get('extruder', {}).get('target') or 0
            script += '\nM104 S%d' % round(was)
        await self.fil_run(heat + script, label, prog=('fil_' + action, 0, target) if target else None)

    async def fil_run(self, script, label, prog=None):
        self.fil_job = label
        self.render_filament()
        if prog:                                       # load / unload: the progress page (ownams.job_begin)
            self.job_begin(prog[0], prog[1], prog[2], back='filament')
        before = self.fail_seq_now()
        ok, err = True, ''
        try:
            try:
                await self.gcode(script, timeout=600)
            except Exception as e:
                log.warning('filament %s: %s', label, e)
                ok, err = False, str(e).strip()
            if not ok:
                # the whole message, not 60 characters of it; an arco_ams sequence (the fed extrusion) says why in
                # its own sentence when the driver reports the failure (2026-11-27)
                fail = await self.fail_after(before, wait=ownams.from_ams(err)) if 'ARCO_AMS' in script else None
                err = self.fail_sentence(fail) or ownams.fail_message(err)
                self.fail_seen(fail)
        finally:
            self.fil_job = None
            if prog:
                self.job_finish(ok, err)
        self.render_filament()
        return ok, err

    # ------------------------------------------------------------------ privacy mode
    # The remembered setting 'privacy' follows the helper's own state: the mode can also be switched off without
    # the display (arco-privacy-off.txt on a USB stick, system/arco-usb-mount). The helper's "status" needs no root
    # and no sudo; without the helper (or without a clear answer) the setting stays what it was.
    def privacy_start(self):
        """at the service start: read the real state once"""
        if os.path.isfile(PRIVACY_PATH):
            self.spawn(self.privacy_sync())

    async def privacy_actual(self):
        """True / False as the helper reports it, None without the helper or without a clear answer"""
        if not os.path.isfile(PRIVACY_PATH):
            return None
        try:
            rc, out, err = await self.cmd(PRIVACY_STATUS, timeout=PRIVACY_STATUS_WAIT)
        except Exception as e:
            log.warning('privacy status: %s', e)
            return None
        word = (out or '').strip()
        if rc != 0 or word not in ('on', 'off'):
            log.warning('privacy status: rc %s %s', rc, ((out or '') + (err or ''))[-200:])
            return None
        return word == 'on'

    async def privacy_sync(self):
        """the remembered setting (and with it the System button and the top bar) after the real state; the state,
        None when it could not be read"""
        real = await self.privacy_actual()
        if real is None:
            return None
        if real != bool(self.settings.get('privacy', False)):
            log.warning('privacy mode is %s, the display had it %s: following the system', 'on' if real else 'off',
                        'off' if real else 'on')
            self.settings.set('privacy', real)
            if self.panel.current_page == 'system':
                self.panel.goto('system')       # the button and the bar drawn again from the new setting
            self.render_status(force=True)
        return real

    def privacy_event(self):
        if os.path.isfile(PRIVACY_PATH):        # ask about the real state, not an old remembered one
            async def ask():
                await self.privacy_sync()
                self.privacy_ask()
            self.spawn(ask())
        else:
            self.privacy_ask()

    def privacy_ask(self):
        on = self.settings.get('privacy', False)

        async def switch():
            why = await self.run_privacy('off' if on else 'on')
            if why is None:
                self.settings.set('privacy', not on)
                self.panel.goto('system')
                self.render_status(force=True)
            else:
                await self.privacy_sync()       # a failed switch leaves the setting at what the system has
                body = {'busy': 'priv_busy_b', 'missing': 'priv_fail_b'}.get(why, 'priv_err_b')
                self.confirm(self.msg('priv_fail_t'), self.msg(body), yes=False, worm=True)
                self.confirm_back = 'system'

        if on:
            self.confirm(self.msg('priv_off_t'), self.msg('priv_off_b'), action=switch, worm='think')
        else:
            self.confirm(self.msg('priv_on_t'), self.msg('priv_on_b'), action=switch, worm=True)
        self.confirm_back = 'system'

    async def run_privacy(self, mode):
        """None when switched; else why not: 'busy' (the helper refused, an update is running), 'missing' (no sudo,
        no helper, or sudo does not allow it -- sudo's own complaint starts with 'sudo:' or 'Sorry, user'), 'failed'
        (the helper ran and failed)"""
        try:
            rc, out, err = await self.cmd(PRIVACY_HELPER + [mode])
        except Exception as e:
            log.warning('privacy %s: %s', mode, e)
            return 'missing' if isinstance(e, OSError) else 'failed'
        if rc == 0:
            return None
        log.warning('privacy %s: rc %s %s', mode, rc, ((out or '') + (err or ''))[-200:])
        if rc == PRIVACY_BUSY:
            return 'busy'
        if rc in (126, 127) or any(line.lstrip().startswith(('sudo:', 'Sorry, user'))
                                   for line in (err or '').splitlines()):
            return 'missing'
        return 'failed'
