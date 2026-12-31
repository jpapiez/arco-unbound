<p align="center">
  <img src="assets/logo.png" alt="Arco Unbound — Bookworm Edition" width="680">
</p>

<p align="center">
  <img alt="Klipper v0.14" src="https://img.shields.io/badge/Klipper-v0.14-2f52d6">
  <img alt="Debian Bookworm, kernel 6.18" src="https://img.shields.io/badge/Debian-Bookworm%20%C2%B7%20kernel%206.18-a81d33">
  <a href="LICENSE"><img alt="Licence: AGPL-3.0" src="https://img.shields.io/badge/licence-AGPL--3.0-2f52d6"></a>
</p>

# Arco Unbound — Bookworm Edition

A complete, self-contained system for the **Phrozen Arco**: Debian Bookworm (kernel 6.18), mainline
**Klipper v0.14** and **Moonraker**, Mainsail and Fluidd — and **no vendor software at all**. Everything the
printer needs runs on open code from this repository:

- **Own display firmware + `arcoscreen`.** The touch panel runs the Arco Unbound display firmware; the host
  side (`arcoscreen`) drives it over the serial line: home, print, files, filament/AMS, Wi-Fi, settings,
  boot progress, Klipper state in the status bar. Three themes, all of them in your own colours if you
  like ([Themes](docs/THEMES.md)). The firmware is installed automatically on the first boot.
- **`arco_ams`** — a Klipper extra that drives the Arco AMS directly: status polling, tool changes with one
  purge, cutter/chute/wipe positions, auto-refill for single-colour prints (off by default).
- **Self-healing guards** — small systemd drop-ins that keep the kit's extras, macros and update entries in
  place after a Klipper/Moonraker update. Each has an off switch (`*.conf.disabled`, never delete those).
- **AddOn layer** (`AddOn.cfg`) — optional macros you switch on and off from the menu: belt warm-up, Z-tilt,
  screws tilt, PID tune, input-shaper helpers, filament load/unload, M600, support bundle and more, and the print
  start macros the kit's slicer profiles call.
- **Mainsail/Fluidd theme**, macro groups, an OrcaSlicer printer profile, `unbound.local` via mDNS.

Nothing is downloaded during installation and nothing has to be supplied besides the USB stick.

Every feature with pictures, and what is different from the factory system: **[docs/FEATURES.md](docs/FEATURES.md)**.
Every macro and switch, what it is for and where to start it: **[docs/MACROS.md](docs/MACROS.md)**.
▶️ Every page of the display as a video, 8 minutes: **[Display Tutorial](https://youtu.be/iD4MC_00mw0)** on YouTube.

## Install

> 🛑 **Do not install KAOS.** It is currently no longer supported and must not be installed on Arco Unbound: it is
> incompatible with the new scripts and the new software.

The supported way is the **USB self-flash**: the running printer (stock Buster, Arco Unleashed or Arco
Unbound) writes the image onto its own eMMC — no opening the printer, no PC flashing.

▶️ The whole installation as a video, 8 minutes: **[Arco Unbound Installation Guide](https://youtu.be/B7Yz22078B0)** on YouTube.
In short, a minute and a half: **[Install Arco Unbound on YouTube](https://youtube.com/shorts/Yfqpbc8tELo)**.

1. Download `Arco-Unbound-USB.zip` and extract it to the top level of a FAT32 stick.
2. Plug it in, log in via SSH as `mks` (password `makerbase` unless you changed it; change it afterwards with
   `passwd`), run `cd ~/printer_data/gcodes/USB && sudo sh install-unbound.sh`.
3. *Optional, recommended:* pick **back up** first. Then **install**.

The complete way with pictures: **[docs/MANUAL.md](docs/MANUAL.md)** · in short:
**[docs/QUICKSTART.md](docs/QUICKSTART.md)** · the flow as diagrams:
**[docs/INSTALL-FLOW.md](docs/INSTALL-FLOW.md)** · the flasher itself: **[selfflash/README.md](selfflash/README.md)**.
If something goes wrong: **[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)**.

### First boot

1. SSH keys, filesystem growth, USB automount and the guards are set up (`arco-firstrun.service`).
2. **Wi-Fi first**, when the old system's network was taken over or a `wifi-seed.txt` is on the stick: the
   printer joins it, so SSH and Mainsail already work during the next step.
3. **The display firmware is flashed — about 10 minutes. Do not switch off.** Only when the panel does not
   carry this version yet (the installer asks whether to flash it anyway when it does). Interrupted anyway?
   Power-cycle: it starts again by itself. After three failed attempts it stops trying; flash it from the
   menu (`unbound` → `d`).
4. **The first-run setup on the display:** language, country, time zone, theme and Wi-Fi (already joined
   when step 2 had a network). Without a display that works, the printer opens the Wi-Fi portal
   **`Arco-Unbound-Setup`** instead — join it with a phone and pick your network (2.4 GHz).
5. **Coming from stock Buster: flash the MCUs, required once.** The display guides you through it (or menu
   `unbound` → `1`). **The extruder's covers have to come off for it**, because the toolhead's two buttons are
   underneath: **[docs/MCU-FLASH.md](docs/MCU-FLASH.md)**. Coming from Arco Unleashed or an older Arco Unbound,
   the covers stay on and no button is needed.

Then open **http://unbound.local** (or the IP the display shows): that is Mainsail. Fluidd is in the image
as well, at **http://unbound.local:8808**. Display stuck or no network:
[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## The `unbound` menu

SSH in and type `unbound` (the old name `unleashed` still works and points here).

| Key | What it does |
|---|---|
| `1` | Flash the MCUs (F407 via DFU, F103 via Katapult, host MCU) — the menu's own line says whether they are current |
| `2` | Settings: save, copy to the stick, put back, calibration only, import from the stick |
| `i` | Whole system: save an eMMC image, restore one, or go back to Buster |
| `3` | Self-heal guards: check, repair, switch single guards on/off |
| `r` | Emergency repair (extras, `[arco_mcu_timing]`, ownership, restart) |
| `4` | Features: AddOn macros on/off, theme, Fluidd |
| `d` | Display: firmware version, re-flash, restart, key click |
| `a` | AMS: status, stage (`status` / `motion`), auto-refill |
| `n` | Network: printer name / `.local` name, avahi |
| `b` | Beacon probe on/off |
| `s` | Sensorless XY homing on/off |
| `6` | Check for updates |
| `c` | Update channel |
| `q` | Quit |

## Updates

The kit is a git clone in `~/arco-unbound` and shows up in Mainsail/Fluidd's update manager as
**arco-unbound**, next to Klipper and Moonraker. Menu `6` does the same from SSH. After a kit update,
the guards bring extras, macros and AddOn templates in line on the next Klipper start; your `AddOn.cfg`
keeps its on/off choices. During the beta three pieces are the kit's and are replaced by its current version
at every Klipper start: the update console and the `support_bundle` block in `AddOn.cfg`, and
`unbound-theme-macros.cfg` ([FAQ](docs/FAQ.md#kit-owned)). Everything else in your config is yours.

**Without a network: from a USB stick.** Each release has an update package,
`Arco-Unbound-Update-<version>.zip`. Unzip it onto a FAT32 stick, so that the folder `UNBOUND-UPDATE` is in
the top level. Plug the stick in and open **System → USB** on the display. The page lists the kit, the display
firmware and the AMS, each with the installed and the new version. What has an update is ticked already;
tap a row to change that, then tap **Install**.
The parts are installed one after the other. For the kit, the display asks for one restart. The package holds
no AMS firmware: for the AMS, put your own firmware file into `UNBOUND-UPDATE` first
([Troubleshooting › Updating the AMS firmware](docs/TROUBLESHOOTING.md)). An update from a stick also works
while the privacy mode is on.

Channels (menu `c`): **stable** (`main`, the default), **beta** (main plus the commits still being
tested), **alpha** (experimental, needs an access phrase). Switching back to stable lists what beta added
instead of silently removing it.

## Probing and homing

- **Beacon** (menu `b`, experimental): switches the Beacon config in and the kit's homing include out,
  because Beacon brings its own `[safe_z_home]`.
- **Sensorless XY** (menu `s`): a repair option for a broken endstop, not an upgrade.
- Homing always lifts the probe first (`unbound-homing.cfg`); do not replace that with a plain `G28` macro.

## OrcaSlicer

Import the printer profiles from [`orca/`](orca/) (`UNBOUND`, `UNBOUND (adaptive)` and
`UNBOUND (adaptive + tower)`, whose mesh also covers the prime tower), or subscribe to them in OrcaCloud:
[Arco Unbound Profiles](https://cloud.orcaslicer.com/app/bundles/shared-bundles/311402fe-8cfc-46c0-a164-f0e53a69e193).
The start and
change G-code call `UNBOUND_PRINT_START` and `UNBOUND_SPOOLCHANGE`; behind them is `arco_ams`. Files sliced
with earlier profiles (and with Arco Unleashed) call the old names `PHROZEN_AMS_START` / `PHROZEN_TOOLCHANGE`,
which stay as aliases, so nothing needs slicing again. A single-colour print without AMS runs as standalone
(`P0 M3`); a multicolour slice without AMS asks before the first layer: print with a manual filament change
at every colour (`M600`), or cancel.

## Going back to Buster

Menu `i` → `b`, or by hand with [revert-to-buster/PACKAGE-START-HERE.txt](revert-to-buster/PACKAGE-START-HERE.txt).
Keep the eMMC backup you made before installing: only it brings back your own installation. Without one, Phrozen's
support can provide a factory image for the eMMC. The display keeps the
Unbound firmware unless you flash the factory one back (see the package notes).

## Layout

| Path | Contents |
|---|---|
| `arcoscreen/` | display host (Python) |
| `firmware/display/` | display firmware (`arco-unbound.tft`), its version, licence and font notices |
| `klippy-extras/` | `arco_ams`, `arco_mcu_timing`, virtual pins, presence sensor, file check, switches, filament temperature dialog, shell command |
| `config/` | kit macros, homing, AMS macros, templates for `printer.cfg`, `printer_MCU.cfg`, `AddOn.cfg` |
| `scripts/` | menu, guards, first boot, Wi-Fi portal, backups, flashing, updates |
| `selfflash/` | the USB self-flasher (installer + initramfs writer) |
| `system/` | systemd units and the USB automount |
| `theme/` | Mainsail and Fluidd themes |
| `web/` | the Theme Painter: the page for the colours of the display's themes |
| `orca/` | OrcaSlicer printer profiles |
| `revert-to-buster/` | MCU firmware and guide for going back to the stock system |
| `tests/` | offline test suite (`python -m pytest`) |

## Help

- **[Feature guide](docs/FEATURES.md)** — what the printer can do now, with pictures of the display
- **[Macro and function guide](docs/MACROS.md)** — every macro, switch and automatic function, and where to start it
- **[Themes](docs/THEMES.md)** — the display in your own colours and words, with the Theme Painter
- **[Manual](docs/MANUAL.md)** — the whole way from the stick to the first print, with pictures
- **[Flashing the MCUs](docs/MCU-FLASH.md)** — once, when coming from stock Buster; the toolhead button step
- **[Troubleshooting](docs/TROUBLESHOOTING.md)** — install, first boot, display flash, Wi-Fi, Klipper errors, updates
- **[FAQ](docs/FAQ.md)** — settings, updates, going back to stock, backups
- **[Display interface](docs/DISPLAY-API.md)** — for developers: run your own display software
- Before asking for help: the support bundle, AddOn macro `UNBOUND_SUPPORT` (menu `4`)

The printer is meant for your own home network: the web interface asks for no login. See
[FAQ › Which network is the printer meant for?](docs/FAQ.md).

## Credits

Arco Unbound grows out of **Arco Unleashed** (same author, AGPL-3.0) and keeps its self-flash, guard and
AddOn machinery. Thanks to the Klipper, Moonraker, Mainsail, Fluidd, Armbian and Katapult projects, and to
everyone who tested on their own printer. Third-party components and their licences:
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

The layout of the display was inspired by [KlipperScreen](https://github.com/KlipperScreen/KlipperScreen). It is
an independent implementation and contains no KlipperScreen code or graphics. Thanks to the KlipperScreen project.

## Trademarks & disclaimer

*Phrozen* and *Arco* are trademarks of **Phrozen Tech Co., Ltd.**, used here only to say which machine this
fits (nominative fair use). All trademarks and copyrights remain with their respective owners.

**Arco Unbound is an independent, community-made project — not developed, supported, sponsored, endorsed by,
or affiliated with Phrozen. No Phrozen software is bundled, hosted or mirrored, and Phrozen cannot be asked
for support on a printer running it.**

Replacing the factory OS and firmware will very likely **void your warranty**, and you do it **entirely at
your own risk**. There is no guarantee of any kind, and nobody here is liable for a printer that ends up
damaged or unbootable. The eMMC backup before the installation is optional, but recommended.

## License

- Everything in this repository: **GNU AGPL-3.0** — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
- The compiled display firmware (`*.tft`): its own licence, [firmware/display/LICENSE.md](firmware/display/LICENSE.md)
  — free to use, also in a business on its own printers, and to redistribute unchanged and non-commercially.
  Selling it, or shipping it with a sold printer, paid image or paid installation, is not allowed.
- Display fonts (Barlow, Noto Sans CJK): SIL Open Font License, see
  [firmware/display/THIRD-PARTY-NOTICES.md](firmware/display/THIRD-PARTY-NOTICES.md).
