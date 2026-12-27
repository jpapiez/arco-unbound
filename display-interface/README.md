# Display interface

How arcoscreen (the host, in this repository) and the Arco Unbound display firmware (the panel, a separate
program under `firmware/display/LICENSE.md`) talk to each other. Everything a host needs to drive the panel is
here; no code from arcoscreen is needed to write another one.

| File | What |
|---|---|
| `interface.json` | pages, components, picture numbers, colours and the event texts of the panel -- the editable source |
| `../tools/gen_own_hmi.py` | writes `arcoscreen/own_hmi.py` from `interface.json` (`--check` compares) |

To change what arcoscreen knows about the panel: edit `interface.json`, run `python3 tools/gen_own_hmi.py`. A test
(`tests/test_display_interface.py`) fails when `own_hmi.py` and `interface.json` disagree.

## The line

The panel is a USART HMI (TJC, Nextion family) display on the printer's serial port `/dev/ttyS1`, 115200 baud,
8N1. Every message in either direction ends with the three bytes `FF FF FF`.

**Host to panel** -- the panel's own instruction set, plain ASCII:

| Instruction | Example |
|---|---|
| show a page | `page home` |
| set a component's attribute (any page with `global` scope, else the shown page) | `home.t_noz.txt="215"`, `home.p_wifi.pic=12`, `update.j_prog.val=40` |
| colours (RGB565) and visibility | `home.t_noz.pco=65535`, `vis b_go,0` |
| draw | `fill 70,410,174,64,2113`, `pic 300,120,469`, `xstr ...` |
| sound, brightness, sleep | `beep 70`, `dim=80`, `sleep=0` |
| read a value | `get boot.va_ver.txt` -- answered with `70` + text, or `71` + int32 little endian |

**Panel to host** -- the event texts in `interface.json` (`events`), sent by the page code as plain text:

```
@<page>:<action> [argument]          e.g.  @update:row 2   @ams:load 1   @console:send G28
```

Keyed by the code that sends them (`page.component.event`); `{t_cmd.txt}` stands for the current text of that
component. A key with a list sends one of them, depending on the page's state (a Wi-Fi row: `@wifi:next` /
`@wifi:prev` on a swipe, `@wifi:row <n>` on a tap). Some events only report a page change the panel made by itself
(`@nav:back`, `@nav:home`, `@home:move`, ...); a host may ignore them. Besides these the panel sends its own system
frames: `66 pp` (page), `86` / `87` (asleep / awake), `88` (ready after power-up).

arcoscreen still understands two texts of displays before 0.6.4, `@settings:click` and `@settings:signals`; the
current panel does not send them, so they are not in `interface.json`.

## interface.json

| Key | Meaning |
|---|---|
| `pages` | page names in the panel's order; the position is the page id |
| `objects` | per page: component name -> `type` (`text`, `button`, `picture`, `variable`, `timer`, ...), `global` when writable from every page |
| `sizes` | per page: `[w, h]` of texts and buttons (the host wraps long texts itself) |
| `fonts` | per page: the font id a page gives a component when it opens |
| `pictures` | picture numbers the host sets (`*_base`, `*_stride`: per theme `base + theme * stride`), `colours`: the themes' palette in RGB565 |
| `events` | see above |
| `flexit` | the pages of the design Flexit, see below |
| `unbound` | the six pages of the design Unbound with a layout of their own, see below |
| `painted` | how Unbound and Graphite are painted, see below |
| `objects.boot.va_ver` | the display firmware version (text, `global`); a host asks it at start |

The pictures themselves are part of the display firmware; `interface.json` only names their numbers.

## The three designs

`boot.va_theme` chooses the design: 0 Unbound, 1 Graphite, 2 Flexit. Each has pages of its own with the same component names
and the same events as the page `<name>` in the list `pages`:

| Design | Page name | Page id | Its colour variables |
|---|---|---|---|
| Graphite | `<name>` | position in `pages` | `g_...` |
| Flexit | `c_<name>` | `flexit.first_page` + position in `flexit.pages` | `c_...` |
| Unbound | `u_<name>` | `painted.designs.unbound.first_page` + position in `painted.pages` | `n_...` |

The start picture and the screensaver exist once. The keys of the panel open the pages of the chosen design on their own.

**Colours** are global variables of the panel. The host sets them after every start of the panel, for example `c_zl=6469`,
and a page shows them when it opens. The names and what they stand for are in `arcoscreen/lookfile.py`.

arcoscreen itself writes to `home`, `settings`, ... only and translates each command on its way to the panel
(`arcoscreen/ownlook.py` for Flexit, `arcoscreen/ownpaint.py` for the other two).

### Flexit

- **Symbols** are characters of the fonts 18 to 23, mostly two on top of each other.
- **Size of the key labels:** the panel variable `c_fs`; the label of a key the host writes needs a font that fits, see
  `label()` in `arcoscreen/ownlook.py`.

### Unbound and Graphite

Since display firmware 0.7.5 their pages are no pictures any more, the panel paints them. The key `painted` describes it:

- A key is a **round shape painted by the page**, the component inside it holds only the label. The code stands in one hotspot
  per page (`hot`). `c_fk=<n>` followed by a click on the hotspot (`click m_1,1`) paints key `n` again; 100 + n paints it chosen,
  200 + n and 300 + n only its symbols.
- `keys`, `texts` and `spots` give the places and the colour variables, `round` the characters of the corners (font 28).

Unbound has six pages with a layout of their own: home, printing, job, temps, ams and move. What belongs to the printer in them
the host draws: spools, tube, head, bed and the part being printed. The places and commands are in the key `unbound`,
`arcoscreen/ownmachine.py` and `arcoscreen/stage.py` use them. `u_printing` has no texts for the elapsed time and for
speed and flow.
