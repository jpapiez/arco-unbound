// Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
// The words of the Theme Painter: English -> [German, Chinese simplified, Chinese traditional, French, Spanish], and
// the language Mainsail or Fluidd is set to (both keep it in Moonraker's database). Anything else is English.
(function (root) {
  'use strict';
  var LANGS = ['de', 'zh_hans', 'zh_hant', 'fr', 'es'], now = 'en';
  var W = {
    'Theme': ['Design', '主题', '主題', 'Thème', 'Tema'],
    'Page': ['Seite', '页面', '頁面', 'Page', 'Página'],
    'Preview': ['Vorschau', '预览', '預覽', 'Aperçu', 'Vista previa'],
    'Picture of the display': ['Bild des Displays', '屏幕画面', '螢幕畫面', 'Image de l’écran', 'Imagen de la pantalla'],
    'Close': ['Schließen', '关闭', '關閉', 'Fermer', 'Cerrar'],
    'Click anything in the picture to change its colours. The emergency stop and Stop are always red.': [
      'Klicke im Bild an, was eine andere Farbe bekommen soll. Not-Aus und Stopp bleiben immer rot.',
      '点击画面中的任意位置即可更改其颜色。急停和停止键始终为红色。', '點按畫面中的任意位置即可變更其顏色。急停和停止鍵一律為紅色。',
      'Cliquez sur un élément de l’image pour changer ses couleurs. L’arrêt d’urgence et Stop restent toujours rouges.',
      'Haz clic en cualquier parte de la imagen para cambiar sus colores. La parada de emergencia y Detener son siempre rojas.'],
    'its own colours': ['eigene Farben', '单独的颜色', '個別的顏色', 'ses propres couleurs', 'colores propios'],
    'All colours': ['Alle Farben', '所有颜色', '所有顏色', 'Toutes les couleurs', 'Todos los colores'],
    'Look': ['Aussehen', '外观', '外觀', 'Apparence', 'Aspecto'],
    'Start from': ['Vorlage', '从预设开始', '從預設開始', 'Partir de', 'Partir de'],
    'Text on keys': ['Schrift auf Tasten', '按键文字', '按鍵文字', 'Texte des touches', 'Texto de las teclas'],
    'temperature bars on the home page': ['Temperaturbalken auf der Startseite', '主页显示温度条', '首頁顯示溫度條',
      'barres de température sur l’accueil', 'barras de temperatura en el inicio'],
    'Save to the printer': ['Auf dem Drucker speichern', '保存到打印机', '儲存到印表機', 'Enregistrer sur l’imprimante', 'Guardar en la impresora'],
    'Show this theme on the display': ['Dieses Design am Display zeigen', '在屏幕上使用此主题', '在螢幕上使用此主題', 'Afficher ce thème sur l’écran', 'Mostrar este tema en la pantalla'],
    'Undo': ['Rückgängig', '撤销', '復原', 'Annuler', 'Deshacer'],
    'Load from the printer': ['Vom Drucker laden', '从打印机读取', '從印表機讀取', 'Charger depuis l’imprimante', 'Cargar de la impresora'],
    'Save as file': ['Als Datei speichern', '另存为文件', '另存為檔案', 'Enregistrer en fichier', 'Guardar como archivo'],
    'Open file': ['Datei öffnen', '打开文件', '開啟檔案', 'Ouvrir un fichier', 'Abrir archivo'],

    'Home': ['Start', '主页', '首頁', 'Accueil', 'Inicio'],
    'Printing': ['Druck', '打印', '列印', 'Impression', 'Impresión'],
    'Temperatures': ['Temperaturen', '温度', '溫度', 'Températures', 'Temperaturas'],
    'AMS': ['AMS', 'AMS', 'AMS', 'AMS', 'AMS'],
    'More': ['Mehr', '更多', '更多', 'Plus', 'Más'],
    'Settings': ['Einstellungen', '设置', '設定', 'Réglages', 'Ajustes'],
    'System': ['System', '系统', '系統', 'Système', 'Sistema'],
    'Calibrate': ['Kalibrieren', '校准', '校正', 'Calibrer', 'Calibrar'],
    'small': ['klein', '小', '小', 'petit', 'pequeño'],
    'normal': ['normal', '正常', '正常', 'normal', 'normal'],
    'large': ['groß', '大', '大', 'grand', 'grande'],
    'Lime': ['Limette', '青柠', '萊姆', 'Citron vert', 'Lima'],
    'Bright': ['Hell', '明亮', '明亮', 'Clair', 'Claro'],
    'Steel': ['Stahl', '钢蓝', '鋼藍', 'Acier', 'Acero'],
    'Plain': ['Schlicht', '简洁', '簡潔', 'Sobre', 'Sencillo'],
    'Blue': ['Blau', '蓝色', '藍色', 'Bleu', 'Azul'],
    'Graphite': ['Graphit', '石墨', '石墨', 'Graphite', 'Grafito'],
    'Petrol': ['Petrol', '青绿', '青綠', 'Pétrole', 'Petróleo'],
    'Grey': ['Grau', '灰色', '灰色', 'Gris', 'Gris'],
    'Colourful': ['Bunt', '多彩', '多彩', 'Coloré', 'Colorido'],

    'Background': ['Hintergrund', '背景', '背景', 'Fond', 'Fondo'],
    'Behind everything': ['Hinter allem', '位于所有内容之后', '位於所有內容之後', 'Derrière tout le reste', 'Detrás de todo'],
    'Bars': ['Leisten', '边栏', '邊欄', 'Bandeaux', 'Franjas'],
    'Top bar and the strip with the side keys': ['Kopfzeile und der Streifen mit den Seitentasten', '顶栏和侧边按键区', '頂欄和側邊按鍵區',
      'Bandeau du haut et bande des touches latérales', 'Franja superior y la de las teclas laterales'],
    'Card': ['Karte', '卡片', '卡片', 'Carte', 'Tarjeta'],
    'Fields that show something': ['Felder, die etwas anzeigen', '显示信息的区域', '顯示資訊的區域', 'Zones qui affichent une information', 'Campos que muestran información'],
    'The fields of the start page and the print page': ['Die Felder der Startseite und der Druckseite', '主页和打印页上的区域', '首頁和列印頁上的區域', 'Les zones de la page d’accueil et de la page d’impression', 'Los campos de la página de inicio y de la página de impresión'],
    'Common key': ['Normale Taste', '普通按键', '一般按鍵', 'Touche normale', 'Tecla normal'],
    'All keys without colours of their own': ['Alle Tasten ohne eigene Farben', '所有没有单独颜色的按键', '所有沒有個別顏色的按鍵', 'Toutes les touches sans couleurs propres', 'Todas las teclas sin colores propios'],
    'Main key': ['Haupttaste', '主按键', '主按鍵', 'Touche principale', 'Tecla principal'],
    'The key that matters most: Print, Next, Yes. Also the progress bar': ['Die wichtigste Taste: Drucken, Weiter, Ja. Auch der Fortschrittsbalken',
      '最重要的按键：打印、下一步、是。也用于进度条', '最重要的按鍵：列印、下一步、是。也用於進度條',
      'La touche la plus importante : Imprimer, Suivant, Oui. Aussi la barre de progression', 'La tecla más importante: Imprimir, Siguiente, Sí. También la barra de progreso'],
    'The key that matters most: Print, Next, Yes. Also the loaded spool and the layers on the print page': ['Die wichtigste Taste: Drucken, Weiter, Ja. Auch die geladene Spule und die Schichten auf der Druckseite', '最重要的按键：打印、下一步、是。也用于已进料的料盘和打印页上的层', '最重要的按鍵：列印、下一步、是。也用於已進料的料盤和列印頁上的層', 'La touche la plus importante : Imprimer, Suivant, Oui. Aussi la bobine chargée et les couches de la page d’impression', 'La tecla más importante: Imprimir, Siguiente, Sí. También la bobina cargada y las capas de la página de impresión'],
    'Pressed key': ['Gedrückte Taste', '按下的按键', '按下的按鍵', 'Touche appuyée', 'Tecla pulsada'],
    'A key while the finger is on it': ['Eine Taste, solange der Finger darauf liegt', '手指按住时的按键', '手指按住時的按鍵', 'Une touche pendant l’appui', 'Una tecla mientras se pulsa'],
    'A key while the finger is on it, and the chosen one of several': ['Eine Taste, solange der Finger darauf liegt, und die gewählte von mehreren',
      '手指按住时的按键，以及多个选项中已选中的按键', '手指按住時的按鍵，以及多個選項中已選取的按鍵', 'Une touche pendant l’appui, et celle choisie parmi plusieurs', 'Una tecla mientras se pulsa y la elegida entre varias'],
    'Off': ['Aus', '关闭状态', '關閉狀態', 'Inactif', 'Apagado'],
    'Symbols of what is off': ['Symbole von allem, was aus ist', '已关闭项目的图标', '已關閉項目的圖示', 'Symboles de ce qui est inactif', 'Símbolos de lo que está apagado'],
    'Print bed': ['Druckbett', '热床', '熱床', 'Plateau', 'Cama'],
    'On the start page, the temperature page and under the print': ['Auf der Startseite, der Temperaturseite und unter dem Druck', '显示在主页、温度页和打印件下方',
      '顯示在首頁、溫度頁和列印件下方', 'Sur l’accueil, la page des températures et sous l’impression', 'En el inicio, la página de temperaturas y bajo la impresión'],
    'Heated': ['Beheizt', '加热中', '加熱中', 'Chauffé', 'Caliente'],
    'Nozzle and edge of the bed while they are heated, and the layer being printed': ['Düse und Bettrand, solange sie heizen oder heiß sind, und die Schicht, die gerade gedruckt wird',
      '加热时的喷嘴和热床边缘，以及正在打印的层', '加熱時的噴嘴和熱床邊緣，以及正在列印的層', 'Buse et bord du plateau quand ils chauffent, et la couche en cours', 'Boquilla y borde de la cama cuando se calientan, y la capa que se imprime'],
    'Print head': ['Druckkopf', '打印头', '列印頭', 'Tête', 'Cabezal'],
    'Cold parts have the colour called Cold': ['Kalte Teile haben die Farbe „Kalt“', '冷却的部件使用“冷却”颜色', '冷卻的部件使用「冷卻」顏色', 'Les parties froides ont la couleur « Froid »', 'Las partes frías tienen el color «Frío»'],
    'Spools': ['Spulen', '料盘', '料盤', 'Bobines', 'Bobinas'],
    'The spools of the AMS: ready and in use': ['Die Spulen des AMS: bereit und in Gebrauch', 'AMS 料盘：就绪和使用中', 'AMS 料盤：就緒和使用中', 'Les bobines de l’AMS : prêtes et en service', 'Las bobinas del AMS: listas y en uso'],
    'Tubes': ['Schläuche', '料管', '料管', 'Tubes', 'Tubos'],
    'From the spools to the print head': ['Von den Spulen zum Druckkopf', '从料盘到打印头', '從料盤到列印頭', 'Des bobines à la tête', 'De las bobinas al cabezal'],
    'Nozzle': ['Düse', '喷嘴', '噴嘴', 'Buse', 'Boquilla'],
    'Bed': ['Bett', '热床', '熱床', 'Plateau', 'Cama'],
    'Chamber': ['Kammer', '腔体', '腔體', 'Chambre', 'Cámara'],
    'Everything that belongs to the nozzle temperature': ['Alles, was zur Düsentemperatur gehört', '与喷嘴温度相关的所有内容', '與噴嘴溫度相關的所有內容', 'Tout ce qui concerne la température de la buse', 'Todo lo relativo a la temperatura de la boquilla'],
    'Everything that belongs to the bed temperature': ['Alles, was zur Betttemperatur gehört', '与热床温度相关的所有内容', '與熱床溫度相關的所有內容', 'Tout ce qui concerne la température du plateau', 'Todo lo relativo a la temperatura de la cama'],
    'Everything that belongs to the chamber temperature': ['Alles, was zur Kammertemperatur gehört', '与腔体温度相关的所有内容', '與腔體溫度相關的所有內容', 'Tout ce qui concerne la température de la chambre', 'Todo lo relativo a la temperatura de la cámara'],
    'First ground': ['Erster Grund', '第一底色', '第一底色', 'Premier fond', 'Primer fondo'],
    'Start page, print page, reading pages and the side keys': ['Startseite, Druckseite, Leseseiten und die Seitentasten', '主页、打印页、阅读页面和侧边按键', '首頁、列印頁、閱讀頁面和側邊按鍵', 'Page d’accueil, page d’impression, pages de lecture et touches latérales', 'Página de inicio, página de impresión, páginas de lectura y teclas laterales'],
    'Second ground': ['Zweiter Grund', '第二底色', '第二底色', 'Second fond', 'Segundo fondo'],
    'Behind the keys of all other pages': ['Hinter den Tasten aller anderen Seiten', '其他所有页面的按键背后', '其他所有頁面的按鍵背後', 'Derrière les touches de toutes les autres pages', 'Detrás de las teclas de todas las demás páginas'],
    'Nozzle bar': ['Düsenbalken', '喷嘴温度条', '噴嘴溫度條', 'Barre de la buse', 'Barra de la boquilla'],
    'Bed bar': ['Bettbalken', '热床温度条', '熱床溫度條', 'Barre du plateau', 'Barra de la cama'],
    'Chamber bar': ['Kammerbalken', '腔体温度条', '腔體溫度條', 'Barre de la chambre', 'Barra de la cámara'],
    'Its text has the text colour of the first ground': ['Die Schrift hat die Schriftfarbe des ersten Grunds', '文字使用第一底色的文字颜色', '文字使用第一底色的文字顏色', 'Son texte a la couleur de texte du premier fond', 'Su texto tiene el color de texto del primer fondo'],
    'Keys on dark pages': ['Tasten auf dunklen Seiten', '深色页面上的按键', '深色頁面上的按鍵', 'Touches des pages sombres', 'Teclas en páginas oscuras'],
    'Pause, Tune and others while printing': ['Pause, Tune und andere beim Druck', '打印时的暂停、调整等', '列印時的暫停、調整等', 'Pause, Régler et autres pendant l’impression', 'Pausa, Ajustar y otras durante la impresión'],

    'Ground': ['Fläche', '底色', '底色', 'Fond', 'Fondo'],
    'Text': ['Schrift', '文字', '文字', 'Texte', 'Texto'],
    'Quiet text': ['Leise Schrift', '次要文字', '次要文字', 'Texte discret', 'Texto discreto'],
    'Text (all pages)': ['Schrift (alle Seiten)', '文字（所有页面）', '文字（所有頁面）', 'Texte (toutes les pages)', 'Texto (todas las páginas)'],
    'Quiet text (all pages)': ['Leise Schrift (alle Seiten)', '次要文字（所有页面）', '次要文字（所有頁面）', 'Texte discret (toutes les pages)', 'Texto discreto (todas las páginas)'],
    'Line around it': ['Rahmenlinie', '边框线', '邊框線', 'Contour', 'Contorno'],
    'Symbol': ['Symbol', '图标', '圖示', 'Symbole', 'Símbolo'],
    'Text and symbol': ['Schrift und Symbol', '文字和图标', '文字和圖示', 'Texte et symbole', 'Texto y símbolo'],
    'Symbol and line': ['Symbol und Linie', '图标和线条', '圖示和線條', 'Symbole et trait', 'Símbolo y línea'],
    'Colour': ['Farbe', '颜色', '顏色', 'Couleur', 'Color'],
    'Grid': ['Gitter', '网格', '網格', 'Grille', 'Cuadrícula'],
    'Edge': ['Rand', '边缘', '邊緣', 'Bord', 'Borde'],
    'Head': ['Kopf', '打印头', '列印頭', 'Tête', 'Cabezal'],
    'Fan': ['Lüfter', '风扇', '風扇', 'Ventilateur', 'Ventilador'],
    'Cold': ['Kalt', '冷却', '冷卻', 'Froid', 'Frío'],
    'Rail': ['Schiene', '导轨', '導軌', 'Rail', 'Riel'],
    'Spool': ['Spule', '料盘', '料盤', 'Bobine', 'Bobina'],
    'Spool in use': ['Spule in Gebrauch', '使用中的料盘', '使用中的料盤', 'Bobine en service', 'Bobina en uso'],
    'Tube': ['Schlauch', '料管', '料管', 'Tube', 'Tubo'],
    'Tube in use': ['Schlauch in Gebrauch', '使用中的料管', '使用中的料管', 'Tube en service', 'Tubo en uso'],
    'Bar': ['Balken', '温度条', '溫度條', 'Barre', 'Barra'],
    'Mark of the target': ['Marke des Ziels', '目标标记', '目標標記', 'Repère de la cible', 'Marca del objetivo'],

    'Key: %s': ['Taste: %s', '按键：%s', '按鍵：%s', 'Touche : %s', 'Tecla: %s'],
    'It has colours of its own. Untick to go back.': ['Sie hat eigene Farben. Haken weg: zurück zum Standard.', '此按键有单独的颜色。取消勾选可恢复。', '此按鍵有個別的顏色。取消勾選可還原。',
      'Elle a ses propres couleurs. Décochez pour revenir en arrière.', 'Tiene colores propios. Desmarca para volver atrás.'],
    'It has its built-in colours. A change here is only for this key.': ['Sie hat ihre mitgelieferten Farben. Eine Änderung gilt nur für diese Taste.', '使用自带的颜色。此处的更改仅用于该按键。', '使用內建的顏色。此處的變更僅用於該按鍵。',
      'Elle a ses couleurs d’origine. Un changement ne vaut que pour cette touche.', 'Tiene sus colores de origen. Un cambio aquí solo vale para esta tecla.'],
    'Fields, and what the keys lie on': ['Felder und der Grund, auf dem die Tasten liegen', '区域，以及按键所在的底面', '區域，以及按鍵所在的底面', 'Zones, et le fond sur lequel sont posées les touches', 'Campos y el fondo sobre el que están las teclas'],
    'Lines': ['Linien', '线条', '線條', 'Lignes', 'Líneas'],
    'Keys and key strips that lie on a card': ['Tasten und Tastenleisten, die auf einer Karte liegen', '卡片上的按键和按键条', '卡片上的按鍵和按鍵列', 'Touches et rangées de touches posées sur une carte', 'Teclas y filas de teclas que están sobre una tarjeta'],
    'It lies on a card and has its colour. A change here is only for this key.': ['Sie liegt auf einer Karte und hat deren Farbe. Eine Änderung gilt nur für diese Taste.', '它位于卡片上，使用卡片的颜色。此处的更改仅用于该按键。', '它位於卡片上，使用卡片的顏色。此處的變更僅用於該按鍵。', 'Elle est posée sur une carte et en a la couleur. Un changement ici ne concerne que cette touche.', 'Está sobre una tarjeta y tiene su color. Un cambio aquí es solo para esta tecla.'],
    'It has the colours of the common key. A change here is only for this key.': ['Sie hat die Farben der normalen Taste. Eine Änderung gilt nur für diese Taste.', '使用普通按键的颜色。此处的更改仅用于该按键。', '使用一般按鍵的顏色。此處的變更僅用於該按鍵。',
      'Elle a les couleurs de la touche normale. Un changement ne vaut que pour cette touche.', 'Tiene los colores de la tecla normal. Un cambio aquí solo vale para esta tecla.'],
    'It has the colours of the main key. A change here is only for this key.': ['Sie hat die Farben der Haupttaste. Eine Änderung gilt nur für diese Taste.', '使用主按键的颜色。此处的更改仅用于该按键。', '使用主按鍵的顏色。此處的變更僅用於該按鍵。',
      'Elle a les couleurs de la touche principale. Un changement ne vaut que pour cette touche.', 'Tiene los colores de la tecla principal. Un cambio aquí solo vale para esta tecla.'],
    'Hard to read: %s (contrast %s, at least %s).': ['Schwer lesbar: %s (Kontrast %s, mindestens %s).', '难以辨认：%s（对比度 %s，至少 %s）。', '難以辨認：%s（對比度 %s，至少 %s）。',
      'Difficile à lire : %s (contraste %s, minimum %s).', 'Difícil de leer: %s (contraste %s, mínimo %s).'],
    'Choose a readable colour': ['Lesbare Farbe wählen', '选择易读的颜色', '選擇易讀的顏色', 'Choisir une couleur lisible', 'Elegir un color legible'],
    'Texts that are hard to read: %s, marked with ! in the list. The display would not take the file.': ['Schwer lesbare Texte: %s, in der Liste mit ! markiert. Das Display würde die Datei nicht annehmen.',
      '难以辨认的文字：%s 处，在列表中以 ! 标出。屏幕不会接受此文件。', '難以辨認的文字：%s 處，在清單中以 ! 標出。螢幕不會接受此檔案。',
      'Textes difficiles à lire : %s, marqués d’un ! dans la liste. L’écran refuserait le fichier.', 'Textos difíciles de leer: %s, marcados con ! en la lista. La pantalla no aceptaría el archivo.'],
    'Every text is easy to read.': ['Alle Texte sind gut lesbar.', '所有文字都易于辨认。', '所有文字都易於辨認。', 'Tous les textes sont bien lisibles.', 'Todos los textos se leen bien.'],
    'has changes that are not saved': ['hat Änderungen, die nicht gespeichert sind', '有未保存的更改', '有未儲存的變更', 'a des changements non enregistrés', 'tiene cambios sin guardar'],

    'Loading …': ['Lade …', '正在读取…', '正在讀取…', 'Chargement…', 'Cargando…'],
    'Lines with a mistake in the file on the printer, left out here: %s. The first: %s': ['Fehlerhafte Zeilen in der Datei auf dem Drucker, hier weggelassen: %s. Die erste: %s',
      '打印机上的文件中有错误的行，已忽略：%s 行。第一行：%s', '印表機上的檔案中有錯誤的行，已略過：%s 行。第一行：%s',
      'Lignes erronées dans le fichier de l’imprimante, ignorées ici : %s. La première : %s', 'Líneas con errores en el archivo de la impresora, omitidas aquí: %s. La primera: %s'],
    'No colour file on the printer yet: these are the built-in colours.': ['Noch keine Farbdatei auf dem Drucker: Das sind die mitgelieferten Farben.', '打印机上还没有颜色文件：这些是自带的颜色。', '印表機上還沒有顏色檔案：這些是內建的顏色。',
      'Pas encore de fichier de couleurs sur l’imprimante : voici les couleurs d’origine.', 'Aún no hay archivo de colores en la impresora: estos son los colores de origen.'],
    'Colours of the printer.': ['Farben des Druckers.', '打印机上的颜色。', '印表機上的顏色。', 'Couleurs de l’imprimante.', 'Colores de la impresora.'],
    'Not loaded: %s.': ['Nicht geladen: %s.', '未读取：%s。', '未讀取：%s。', 'Non chargé : %s.', 'No cargado: %s.'],
    'Saving …': ['Speichere …', '正在保存…', '正在儲存…', 'Enregistrement…', 'Guardando…'],
    'The colour file on the printer was changed by someone else since this page read it. Replace it?': ['Die Farbdatei auf dem Drucker wurde geändert, seit diese Seite sie gelesen hat. Ersetzen?',
      '自此页面读取后，打印机上的颜色文件已被更改。要替换吗？', '自此頁面讀取後，印表機上的顏色檔案已被變更。要取代嗎？',
      'Le fichier de couleurs de l’imprimante a changé depuis sa lecture. Le remplacer ?', 'El archivo de colores de la impresora ha cambiado desde que se leyó. ¿Reemplazarlo?'],
    'kept the file on the printer': ['die Datei auf dem Drucker bleibt, wie sie ist', '保留了打印机上的文件', '保留了印表機上的檔案', 'le fichier de l’imprimante est conservé', 'se conserva el archivo de la impresora'],
    'Saved. When this theme is on the display, it takes the colours in a few seconds.': ['Gespeichert. Ist dieses Design am Display gewählt, übernimmt es die Farben in ein paar Sekunden.',
      '已保存。如果屏幕正在使用此主题，几秒钟后即可生效。', '已儲存。如果螢幕正在使用此主題，幾秒鐘後即可生效。',
      'Enregistré. Si ce thème est affiché, l’écran prend les couleurs en quelques secondes.', 'Guardado. Si este tema está en la pantalla, toma los colores en unos segundos.'],
    'Not saved: %s.': ['Nicht gespeichert: %s.', '未保存：%s。', '未儲存：%s。', 'Non enregistré : %s.', 'No guardado: %s.'],
    'The display changes to %s.': ['Das Display wechselt zu %s.', '屏幕正在切换到 %s。', '螢幕正在切換到 %s。', 'L’écran passe à %s.', 'La pantalla cambia a %s.'],
    'The display changes to %s, without the changes you have not saved.': ['Das Display wechselt zu %s, ohne die nicht gespeicherten Änderungen.', '屏幕正在切换到 %s，不含未保存的更改。', '螢幕正在切換到 %s，不含未儲存的變更。',
      'L’écran passe à %s, sans les changements non enregistrés.', 'La pantalla cambia a %s, sin los cambios no guardados.'],
    'Not changed: %s.': ['Nicht gewechselt: %s.', '未切换：%s。', '未切換：%s。', 'Pas de changement : %s.', 'Sin cambio: %s.'],
    'the printer asks for a login. Use Save as file and upload it under Machine': ['der Drucker verlangt eine Anmeldung. Nimm „Als Datei speichern“ und lade sie unter „Maschine“ hoch',
      '打印机要求登录。请使用“另存为文件”并在配置文件页面上传', '印表機要求登入。請使用「另存為檔案」並在設定檔頁面上傳',
      'l’imprimante demande une connexion. Enregistrez en fichier et envoyez-le avec les fichiers de configuration', 'la impresora pide iniciar sesión. Guarda como archivo y súbelo a los archivos de configuración'],
    'the printer cannot be reached': ['der Drucker ist nicht erreichbar', '无法连接打印机', '無法連線到印表機', 'l’imprimante est injoignable', 'no se puede acceder a la impresora'],
    'the printer answered %s': ['der Drucker antwortete %s', '打印机返回 %s', '印表機回應 %s', 'l’imprimante a répondu %s', 'la impresora respondió %s'],
    'Your changes to %s are not saved. Drop them?': ['Deine Änderungen an %s sind nicht gespeichert. Verwerfen?', '对 %s 的更改尚未保存。要放弃吗？', '對 %s 的變更尚未儲存。要捨棄嗎？',
      'Vos changements de %s ne sont pas enregistrés. Les abandonner ?', 'Tus cambios en %s no están guardados. ¿Descartarlos?'],
    'Your changes are not saved. Drop them?': ['Deine Änderungen sind nicht gespeichert. Verwerfen?', '更改尚未保存。要放弃吗？', '變更尚未儲存。要捨棄嗎？', 'Vos changements ne sont pas enregistrés. Les abandonner ?', 'Tus cambios no están guardados. ¿Descartarlos?'],
    'Changes dropped.': ['Änderungen verworfen.', '已放弃更改。', '已捨棄變更。', 'Changements abandonnés.', 'Cambios descartados.'],
    'Opened. Lines with a mistake, left out: %s. The first: %s': ['Geöffnet. Fehlerhafte Zeilen, weggelassen: %s. Die erste: %s', '已打开。有错误的行已忽略：%s 行。第一行：%s', '已開啟。有錯誤的行已略過：%s 行。第一行：%s',
      'Ouvert. Lignes erronées ignorées : %s. La première : %s', 'Abierto. Líneas con errores omitidas: %s. La primera: %s'],
    'Opened %s. Not saved to the printer yet.': ['%s geöffnet. Noch nicht auf dem Drucker gespeichert.', '已打开 %s。尚未保存到打印机。', '已開啟 %s。尚未儲存到印表機。', '%s ouvert. Pas encore enregistré sur l’imprimante.', '%s abierto. Aún no guardado en la impresora.'],
    'No picture: %s. The colours can be changed all the same.': ['Kein Bild: %s. Die Farben lassen sich trotzdem ändern.', '无法显示画面：%s。仍可更改颜色。', '無法顯示畫面：%s。仍可變更顏色。', 'Pas d’image : %s. Les couleurs restent modifiables.', 'Sin imagen: %s. Los colores se pueden cambiar igualmente.']
  };

  function t(words) {
    var args = Array.prototype.slice.call(arguments, 1), row = W[words], k = LANGS.indexOf(now);
    return (row && k >= 0 ? row[k] : words).replace(/%s/g, function () { return args.shift(); });
  }
  // 'de-AT', 'zh_TW', 'pt' ... -> one of the display's languages
  function known(code) {
    var c = String(code || '').toLowerCase().replace('_', '-');
    if (/^zh/.test(c)) { return /tw|hk|mo|hant/.test(c) ? 'zh_hant' : 'zh_hans'; }
    return LANGS.indexOf(c.slice(0, 2)) >= 0 ? c.slice(0, 2) : 'en';
  }
  function setting(namespace, key, name) {
    return fetch('/server/database/item?namespace=' + namespace + '&key=' + key, {cache: 'no-store'}).then(function (r) {
      return r.ok ? r.json() : null;
    }).then(function (j) { var v = j && j.result && j.result.value && j.result.value[name];
      return v === 'default' ? null : v;             // Fluidd: follow the browser
    }).catch(function () { return null; });
  }
  // ui: the interface this page was opened from ('mainsail', 'fluidd'), else the first of both that has a language set
  function choose(ui) {
    var mainsail = function () { return setting('mainsail', 'general', 'language'); };
    var fluidd = function () { return setting('fluidd', 'uiSettings.general', 'locale'); };
    var ask = ui === 'mainsail' ? mainsail() : ui === 'fluidd' ? fluidd() : mainsail().then(function (l) { return l || fluidd(); });
    return ask.then(function (l) { now = known(l || (ui === 'mainsail' ? 'en' : root.navigator.language)); return now; });
  }

  root.ArcoWords = {t: t, known: known, choose: choose, words: W, use: function (l) { now = l; }};
})(typeof window === 'undefined' ? globalThis : window);
