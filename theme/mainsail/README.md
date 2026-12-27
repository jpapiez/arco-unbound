# ARCO UNBOUND — Bookworm Edition · Mainsail Theme

Electric-cobalt comic theme matching the Arco Unbound branding: navy glass
panels, halftone-burst background, brand-blue accents, the bookworm logo.

## Files
| File | Purpose |
|------|---------|
| `custom.css` | UI styling — accents, panels, sidebar, scrollbar, table/console |
| `main-background.svg` | Comic halftone-burst page background (subtle, stays readable) |
| `sidebar-logo.svg` / `.png` | The bookworm in a filament spool, at the top left |
| `favicon-16x16.png` / `favicon-32x32.png` | Bookworm browser-tab icon (the names Mainsail reads) |
| `unbound-wordmark.*` | ARCO UNBOUND in one line, used for the progress screen of the installation |
| `favicon-source.svg` | Editable vector source for the favicon |
| `apple-touch-icon.png`, `android-chrome-*.png` | Optional extras for mobile home-screen / PWA |

## Two variants: Light & Dark
Mainsail can't add *named* custom themes to its dropdown (that needs a Mainsail
fork/rebuild, which breaks on every update). Instead this kit ships **two variants**
and a switcher script:

- **Light** — navy base (`#070E1F`), the default. Folder `voron-light`, switcher `light`.
- **Dark** — near-black base (`#02050c`), same accents / logo / favicon. Folder `voron-dark`,
  switcher `dark`.

A third setting switches the theme off: Mainsail looks as it does without the kit.
The `SWITCH_THEME` macro and the `unbound` menu name the three settings differently:
the macro says `Bright`, `Dark` and `Original`, the menu (`unbound` → `4` → `t`) says
`light`, `dark` and `off`. They are the same three settings.

Layout in `printer_data/config/`:
```
.theme/                     ← the ACTIVE variant (Mainsail reads this; rebuilt by the script)
.theme-variants/
  shared/      sidebar-logo.*, favicon-*        (identical for both)
  voron-light/  custom.css, main-background.svg
  voron-dark/custom.css, main-background.svg
  local.css    ← YOURS. Optional, never written by the kit (see below)
unbound-theme.sh              ← switcher
```

### Your own CSS: `local.css`
Put anything of your own in `.theme-variants/local.css`. The switcher appends it to
`custom.css` **last**, so it overrides the variant, and it applies to *both* light and
dark. Nothing in the kit ever writes or deletes that file.

Use it rather than editing a variant's `custom.css` directly: `apply-theme-variants.sh`
refreshes the variants from the kit before every Klipper start, so a hand-written rule
there is replaced the next time the kit's copy differs — quietly, and possibly weeks
later. `local.css` is the file that survives.

### Ordering the Miscellaneous panel
`panel-order.py` puts that panel in the kit's preferred order — the chamber light and
the AMS / USB-stick indicators on top, the fans below, the things nobody touches last:

```bash
python3 ~/arco-unbound/theme/mainsail/panel-order.py                  # show, change nothing
python3 ~/arco-unbound/theme/mainsail/panel-order.py --write --rebuild
```
(or `unbound` → `4` → `t` (theme) → `o`.)

**Why a script and not a stylesheet.** Mainsail renders the panel as fixed groups in a
fixed order and sorts the first one by type → pwm → controllable → name, so the
indicators can never be moved above the fans by naming or config. CSS *can* reorder
them — but the rows carry no name in the DOM, only a position, and those positions
depend on which objects your printer has. Switch the beeper feature off and every row
below it moves up by one. So the wanted order is written by **name** and the positions
are computed per printer, from what Moonraker reports.

It prints the order it believes your panel currently has before writing anything.
**Compare that with the screen** — it replays Mainsail's own sorting, and a mismatch
means that sorting has changed and the result should not be applied.

Your own order: `.theme-variants/panel-order.txt`, one object name per line. Names your
printer does not have are skipped; objects you do not name keep their place at the end.
The result goes into `local.css` between markers, so the rest of that file is yours.

It takes effect on the next theme rebuild — either the refresh guard doing it for you,
or `sh unbound-theme.sh light` by hand. Then hard-reload Mainsail (Ctrl+F5).

### Install
```bash
# copy the variant tree + script into the config dir, then:
chmod +x ~/printer_data/config/unbound-theme.sh
sh ~/printer_data/config/unbound-theme.sh light      # activate the default
```
Hard-reload Mainsail (Ctrl+F5). `.theme*` are hidden — enable *Show Hidden Files*
in the file-manager cog menu to see them.

### Switching
```bash
sh ~/printer_data/config/unbound-theme.sh next      # cycle light → dark → original → light …
sh ~/printer_data/config/unbound-theme.sh light      # set explicitly
sh ~/printer_data/config/unbound-theme.sh dark
sh ~/printer_data/config/unbound-theme.sh original  # Mainsail's own look (theme off); the old word `stock` still works
sh ~/printer_data/config/unbound-theme.sh           # show active state
sh ~/printer_data/config/mainsail-stock.sh        # dedicated stock reset
```
Each switch rebuilds `.theme/` from `shared/` + the chosen variant; then Ctrl+F5.
The last state is stored in `.theme-state` (a file *outside* `.theme/`, so it survives
both `stock` — which removes `.theme/` — and reboots). Nothing re-applies a theme on
boot, so the printer comes up in whatever state it was last left in.

**One-click in Mainsail** (included): a single macro `SWITCH_THEME` appears in the
Macros panel and cycles Bright → Dark → Original on each click — then Ctrl+F5. Setup
(one time):
1. copy `../../klippy-extras/gcode_shell_command.py` → `~/klipper/klippy/extras/` *(it moved out of this folder: the
   base `AddOn.cfg` needs it too, so it lives with the other Klipper extras and is reinstalled
   automatically by `apply-arco-extras.sh` on every Klipper start)*
   (the standard Arksine extension, as shipped by KIAUH: https://github.com/dw-0/kiauh)
2. copy `unbound-theme-macros.cfg` → `~/printer_data/config/`
3. add `[include unbound-theme-macros.cfg]` to `printer.cfg`
4. `RESTART` Klipper

On Arco Unbound the `printer.cfg` template already carries the include (step 3), and
`scripts/apply-theme-variants.sh` puts `unbound-theme-macros.cfg` into the config dir if it is missing,
so steps 2–4 are only needed on a hand-built `printer.cfg`. `setup-theme-macros.sh` does steps 2–4
automatically. The switcher builds `.theme/`
in a temp dir and swaps it atomically, so rapid clicks never corrupt the theme.

> Note: the `.theme` overlay is global, so it also tints the other built-in themes.
> Keeping the built-in themes fully pristine would require a Mainsail fork (not
> update-safe) — out of scope for this kit. The one dropdown-selectable piece that
> still works natively is the Primary Color: `#2E74F2`.

## Favicon / logo alternatives
`favicon-source.svg` is the active mark, the head of the **bookworm** (`gen_worm.py`). Also in the repo:
`favicon-alt-wormhead.svg` (an earlier bookworm head) and `favicon-alt-burst.svg` (Burst „A", `gen_fav_burst.py`).
After a change run `render-png.sh`.

## Best result
For the cleanest accent, set the primary color to the brand blue:
**Mainsail → Settings → General → Primary Color → `#2E74F2`**
(`custom.css` already pushes most elements there, but this nails the rest.)

## Brand rules
Royal blue palette (table below), the bookworm mascot, **no amber** anywhere in the theme.

**Logo (Arco Unbound):** `sidebar-logo.svg`, the bookworm in a filament spool, comes from `gen_worm.py`, the `.png`
is its 144×144 export; both have copies in `variants/shared/`. `gen_worm.py` writes the same picture into the Fluidd
theme (`../fluidd/custom.css`). The big logo is `../../assets/logo.png`. The favicons and the `android-chrome-*` /
`apple-touch-icon` icons show the head of the worm.

**Lettering:** the letters are set in Barlow Black Italic (SIL Open Font License 1.1,
https://github.com/jpt/barlow) and stored as outlines, so the `.svg` files hold no text and look the same on
every device. The font file is not in the kit: `gen_logo.py` and `gen_fav_burst.py` take its path as their first argument or from
`ARCO_TITLE_FONT` (`lettering.py`, needs fontTools). `render-png.sh` then writes every `.png` from the `.svg`
files with Inkscape and then runs `strip_png.py`, which removes the text and time chunks (program name, time
stamp) from them without touching the pixels.

## Brand palette
| Token | Hex |
|-------|-----|
| ARCO electric blue | `#2E74F2` |
| Highlight / hover | `#5B97FF` |
| Panel navy | `#0E2247` |
| App background ink | `#070E1F` |

## Optional
- Add `favicon-32x32.png` / `favicon-16x16.png` (square) to brand the browser tab.
