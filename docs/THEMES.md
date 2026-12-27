<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="../assets/logo-docs-dark.svg"><img src="../assets/logo-docs.svg" alt="Arco Unbound" width="260"></picture></p>

# The display's themes and your own colours

The display has three themes: **Unbound**, **Graphite** and **Flexit**. Each has its own layout, and in all three you can
change the colours: areas, texts, symbols and every single menu key. The **Theme Painter** does it with a few clicks in the
browser. New colours are there within seconds; the display is not flashed for it.

**Contents:** [The three themes](#themes) · [Switch the theme](#on) · [The Theme Painter](#page) · [Ready colour sets](#sets) ·
[Only in Flexit: text size and temperature bars](#flexit) · [By hand: the colour files](#file) ·
[Your own words on the display](#texts) · [When something does not work](#help)

> The pictures show the pages of the Arco Unbound display, drawn on a PC, with example values. They are not photos
> of a printer.

**You need** display firmware **0.7.5** or newer; Unbound looks as shown here from **0.7.9** on, Flexit from **0.7.8**. Kit 1.2.9 brings both. The version is on the display under
**Settings → System**. With firmware 0.7.0 to 0.7.4 only Flexit can be coloured.

<a id="themes"></a>

## The three themes

| Theme | What it looks like |
|---|---|
| **Unbound** | shows the printer: spools, tube, print head and bed on the home page, the print bed with the model while it prints. Dark blue, one bright key for what matters most |
| **Graphite** | dark, rounded keys with a border and a coloured line, a symbol colour for every key, orange for the main key |
| **Flexit** | large figures you can read from across the room: every temperature is a field that fills up, below it the four spools. While it prints, a wall grows layer by layer with the progress. Black, square keys, lime green for what matters. Three sizes for the text on the keys |

<p>
  <img src="../assets/themes/unbound-blue.png" alt="Home page of the theme Unbound: four spools, tube, print head and bed, the menu keys below" width="260">
  <img src="../assets/themes/graphite-colourful.png" alt="Home page of the theme Graphite: temperatures on the left, six rounded keys in different colours" width="260">
  <img src="../assets/themes/flexit-lime.png" alt="Home page of the theme Flexit: large temperatures on fields that fill up, four spools with the loaded one in lime green, six keys below" width="260">
</p>

<a id="on"></a>

## Switch the theme

On the display: **Settings → Theme**, tap a card: the page changes to the new look and the tick is on your choice. Then
**Next**. In the first-run setup the same page comes by itself. The colours of the other themes are kept.

<p align="center"><img src="../assets/manual/setup-theme.png" alt="The page Theme with a card for each of the three themes; the tick is on Unbound" width="520"></p>

<a id="page"></a>

## The Theme Painter

The easy way. It works on a PC, a tablet and a phone, in the same network as the printer.

▶️ As a video, one minute: **[the Theme Painter in the Display Tutorial](https://youtu.be/iD4MC_00mw0?t=401)**.

1. **Open it:** in Mainsail or Fluidd click the macro **`UNBOUND_THEME_PAINTER`** (group *Kit & Updates*). It opens as a
   popup. Or open **http://unbound.local/server/theme-painter/** directly, for example on a phone.
2. **Choose the theme** at the top.
3. **Click what you want to change** in the picture of the display. The buttons above it show other pages: Home, Printing,
   Temperatures, AMS, More, Settings, System, Calibrate.
4. **Choose the colour** on the right, or type its value, for example `#2450d6`.
5. **Save to the printer.** When this theme is on, the display shows the colours within a few seconds. **Show this theme on
   the display** switches to it.

<p align="center"><img src="../assets/themes/page.png" alt="Theme Painter: at the top the three themes, on the left the picture of the display, on the right the colours of what was clicked" width="760"></p>

- **The language** is the one Mainsail or Fluidd is set to: German, English, French, Spanish, Simplified or Traditional
  Chinese. With any other language it is English.
- **Every menu key can have colours of its own**: one for the key and one for its text, in Unbound and Graphite also one for its
  symbol. A key without them takes the common colours. Take the tick at *its own colours* away to go back to that.
- **In Unbound** the spools, the tube, the print head and the **print bed** have colours too: bed, lines, edge, and the colour
  for what is heated.
- The display has fewer shades than your screen, so a colour can look a little different there.
- **Is a text hard to read** on its new colour, the page says so and offers a colour that fits. The printer does not take a
  file with a text that cannot be read.
- **The emergency stop and Stop are always red**, in every theme. The coloured line at the top of Graphite stays as well.
- **The model on the print page** has the colours of the filaments in your slicer, not of the theme.
- **Save as file** keeps your colours on your PC, **Open file** brings them back. That is also the way to pass them on.

**No popup?** It appears only in a browser tab that is already open. After the update to kit 1.2.6, reload that tab once.

<a id="sets"></a>

## Ready colour sets

Start from one of these and change what you like. In the Theme Painter: *Start from*. Or as a command in the console:

| Theme | Set | Look | Command |
|---|---|---|---|
| Unbound | **Blue** | as delivered | `UNBOUND_THEME_PAINTER THEME=unbound SET=blue` |
| Unbound | **Petrol** | dark green-blue | `UNBOUND_THEME_PAINTER THEME=unbound SET=petrol` |
| Unbound | **Grey** | neutral grey, blue main key | `UNBOUND_THEME_PAINTER THEME=unbound SET=grey` |
| Graphite | **Colourful** | as delivered, every key in its own colour | `UNBOUND_THEME_PAINTER THEME=graphite SET=colourful` |
| Graphite | **Plain** | grey keys, orange main key | `UNBOUND_THEME_PAINTER THEME=graphite SET=plain` |
| Graphite | **Blue** | grey keys with light blue symbols, blue main key | `UNBOUND_THEME_PAINTER THEME=graphite SET=blue` |
| Flexit | **Lime** | as delivered: black, lime green main key | `UNBOUND_THEME_PAINTER THEME=flexit SET=lime` |
| Flexit | **Bright** | light pages and white keys, lime green main key | `UNBOUND_THEME_PAINTER THEME=flexit SET=bright` |
| Flexit | **Steel** | steel grey, light keys, blue main key | `UNBOUND_THEME_PAINTER THEME=flexit SET=steel` |
| Flexit | **Plain** | like Steel, without coloured fields | `UNBOUND_THEME_PAINTER THEME=flexit SET=plain` |
| Flexit | **Blue** | dark blue, only the main key is bright | `UNBOUND_THEME_PAINTER THEME=flexit SET=blue` |
| Flexit | **Graphite** | dark, every key in its own colour | `UNBOUND_THEME_PAINTER THEME=flexit SET=graphite` |

<p>
  <img src="../assets/themes/unbound-petrol.png" alt="Unbound with the set Petrol" width="260">
  <img src="../assets/themes/unbound-grey.png" alt="Unbound with the set Grey" width="260">
  <img src="../assets/themes/graphite-plain.png" alt="Graphite with the set Plain" width="260">
  <img src="../assets/themes/graphite-blue.png" alt="Graphite with the set Blue" width="260">
  <img src="../assets/themes/flexit-bright.png" alt="Flexit with the set Bright" width="260">
  <img src="../assets/themes/flexit-steel.png" alt="Flexit with the set Steel" width="260">
  <img src="../assets/themes/flexit-plain.png" alt="Flexit with the set Plain, without coloured fields" width="260">
  <img src="../assets/themes/flexit-blue.png" alt="Flexit with the set Blue" width="260">
  <img src="../assets/themes/flexit-graphite.png" alt="Flexit with the set Graphite" width="260">
</p>

- `SHOW=1` behind the command also switches the display to that theme.
- The command replaces the theme's colour file. The one before it stays beside it as `arcoscreen_flexit.old1.cfg`, `old2`
  and so on.

<a id="flexit"></a>

## Only in Flexit: text size and temperature bars

<p>
  <img src="../assets/themes/flexit-lime.png" alt="Home page of Flexit: nozzle, bed and chamber, spools 1 to 4" width="380">
  <img src="../assets/themes/flexit-printing.png" alt="Print page of Flexit: a wall of layers with the nozzle on top, the percentage in front of it, the model, time left, nozzle and bed" width="380">
</p>

**The spools** on the home page: a full reel is ready, a bare one is empty, the one on the green field is loaded. A tap on them
opens the AMS page. Without an AMS there is a single spool. If you told the display the material of a slot, it stands beside the number.

**Text on the keys: small, normal or large**, in the Theme Painter under *Look*, or in the file as `button_text`. The reading
texts keep their size. A key does not grow with its text: a text too long for its key is shown smaller, also when you
chose *large*.

**Temperature bars:** the fields of nozzle, bed and chamber fill with colour as they get warm; a white line shows the target.
Switch the colours off with the tick *temperature bars on the home page*, or with `show = no` in the file: then there are
no fields at all, only the figures on the ground of the page. Every bar has its own colour.

<a id="file"></a>

## By hand: the colour files

Every theme has a file: **`arcoscreen_unbound.cfg`**, **`arcoscreen_graphite.cfg`** and **`arcoscreen_flexit.cfg`**. You find
them in Mainsail and Fluidd among the configuration files (**Machine**, or **Configuration**). The display writes a theme's
file when you choose the theme there the first time. Change a value and save; no restart.

```ini
[areas]
background   = #0b1638                      ; behind everything
main_action  = #3a5fe6                      ; Print, Next, Yes
[tiles]
move         = #0f766e, #ffffff, #bff5ec    ; key, text, symbol
fans         = #7a2fb8                      ; only the key
```

**Unbound and Graphite**

| Section | Entries |
|---|---|
| `[areas]` | `background`, `bar`, `card`, `line`, `key`, `main_action`, `pressed`, `inactive` |
| `[text]` | `normal`, `muted`, `symbol`, `on_main_action` |
| `[printer]`, only Unbound | `spool`, `spool_in_use`, `tube`, `tube_in_use`, `head`, `head_idle`, `fan`, `nozzle`, `hot`, `bed`, `bed_grid`, `bed_edge`, `frame` |
| `[temperatures]`, only Graphite | `nozzle`, `bed`, `chamber` |
| `[tiles]` | one line per menu key with up to three colours: key, text, symbol |

**Flexit**

| Section | Entries |
|---|---|
| `[look]` | `button_text` |
| `[areas]` | `left`, `right`, `card`, `tile`, `main_action`, `pressed` |
| `[text]` | `left`, `left_muted`, `right`, `tile`, `main_action`, `pressed` |
| `[bars]` | `show`, `nozzle`, `bed`, `chamber`, `target_mark` |
| `[print_page]` | `button`, `button_text` |
| `[tiles]` | one line per menu key with up to two colours: key, then text and symbol |

- In Unbound the menu keys lie on a shared card with fine lines between them. They have the colour of `card`; a key with
  a ground of its own in `[tiles]` becomes a filled key, and the lines beside it disappear. `key` is the ground of the keys
  and key strips that lie on a card, for example on the page Fans.
- In Flexit `left` is the ground of the home page, the print page and the strip with the side keys, `right` that of the
  other pages, `card` that of the fields. The wall on the print page takes its colour from `main_action`.
- The menu keys are `move`, `fans`, `filament`, `calibrate`, `more`, `print` and so on; the file lists them all.
- A line you delete goes back to its built-in value. Delete the whole file and choose a set to start again.
- In the file as it comes, the lines of `[tiles]` begin with `#`, so they do nothing. Take the `#` in front away to use one.
- **A mistake in the file** (a wrong name, a wrong colour, a text that cannot be read): the display shows its built-in
  colours, and the console says which line it was. Nothing is broken; correct the line and save again.

<a id="texts"></a>

## Your own words on the display

Works in all three themes and is a file of its own, `arcoscreen_texts.cfg`.

1. Click the macro **`UNBOUND_SCREEN_TEXTS`**, then **Write template**. The file appears among the configuration files.
2. Change the text after the `=` in the section of your language, for example under `[en]`. Save.
3. The display takes it within a few seconds.

> ⚠️ **Keep texts for keys short**, about as long as the original. A key does not grow with its text: a longer one is
> shown smaller where that is possible, and what still does not fit is **cut off**. Look at the page on the display
> afterwards, in Flexit also with the text size you chose.

- Keep placeholders such as `%s`, `%d` or `%.1f`, in the same order: the display puts names and numbers there.
- `\n` is a line break. A line you delete brings the original back.
- Some labels are part of the display firmware and are not in the file, for example those on the menu keys.

<a id="help"></a>

## When something does not work

| What you see | What to do |
|---|---|
| The macro runs, but no popup opens | Reload the browser tab once. Or open `http://unbound.local/server/theme-painter/` |
| "the printer asks for a login" when saving | Your Mainsail or Fluidd has a password. Use **Save as file** and upload the file, for example `arcoscreen_unbound.cfg`, among the configuration files |
| The display does not change | Is the theme you changed the one chosen under **Settings → Theme**? Every theme has its own colours. Unbound and Graphite need display firmware 0.7.5 |
| Built-in colours instead of yours | There is a mistake in the file. Look into the console, or open and save the colours in the Theme Painter |
| Unbound or Graphite keeps its colours | The display firmware is older than 0.7.5. SSH: `unbound` → `d` |
| Page not found | The Theme Painter came with kit 1.2.6. Is the kit up to date? SSH: `unbound` → `6` |

---

*Arco Unbound is an independent community project, not developed, supported or endorsed by Phrozen Tech Co., Ltd.
"Phrozen" and "Arco" are trademarks of their owner, used only to say which printer this kit is for. At your own risk,
without any warranty; replacing the factory system will very likely void the manufacturer's warranty.*

More: [Feature guide](FEATURES.md) · [Macro and function guide](MACROS.md) · [Manual](MANUAL.md) ·
[Quickstart](QUICKSTART.md) · [FAQ](FAQ.md) · [Troubleshooting](TROUBLESHOOTING.md) ·
[Display interface](DISPLAY-API.md) · [README](../README.md)
