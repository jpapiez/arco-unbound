<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="../assets/logo-docs-dark.svg"><img src="../assets/logo-docs.svg" alt="Arco Unbound" width="260"></picture></p>

# Flashing the MCUs

**Only needed once, when you come from stock Buster.** Arco Unbound runs Klipper v0.14; the printer's three
microcontrollers still carry the old firmware, and Klipper cannot talk to them until they are flashed
(`mcu: Unable to connect` / `Command format mismatch`). Coming from Arco Unleashed or an older Arco Unbound,
the MCUs are already on v0.13 or later, which Klipper v0.14 talks to as they are: the printer works, and
flashing is only recommended (see the rule below).

Until the MCUs are flashed, the display works but its status bar shows a **Klipper hint** pill.

> 🛑 **Do not install KAOS.** It is currently no longer supported and must not be installed on Arco Unbound: it is
> incompatible with the new scripts and the new software.

## Which MCU version is right

The display and the SSH menu use the same rule. Both read the versions from Moonraker: Klipper's own version on
the host, and the version each MCU reports.

| The MCUs carry | Status | What to do |
|---|---|---|
| exactly the host Klipper's version | **current** | nothing |
| another version, but v0.13 or later | **works** | flashing is recommended, not required -- a hint, not a fault |
| a version older than v0.13 | **old** | flash them |
| nothing readable (Klipper not up, no answer) | **unknown** | start Klipper, or flash if it cannot reach the MCUs |

A trailing `-dirty` is ignored on both sides: the kit's Klipper tree is dirty by design (its extras are copies),
and firmware built from it says so. "Another version" also means another commit of the same release.

## From the display (display 0.6.2 and later)

After the first start (display firmware, then the setup on the display) the display sees that Klipper cannot
reach the MCUs and asks **"MCU firmware does not match -- flash it from the display now?"**. When Klipper does
run but the MCUs carry another version from v0.13 on (a Klipper update that kept the protocol), the printer
works and the display recommends flashing at a quiet moment -- but only when the kit asks for it: a new id in
`firmware/mcu/FLASH-REQUEST`, after a kit update or after the first-run setup of an image that ships one. Each id
is asked once, **Later** counts as an answer. The page is always under
**More → Power → Flash MCU firmware**.

The page lists the three MCUs with the version on each and Klipper's own; what does not match is ticked.
It shows them as well while Klipper does not start because an MCU still runs a version that is too old.
**Flash** asks once, then flashes them **one after the other** (main board, toolhead, host MCU) with the step
and a progress bar on the display. Everything you do by hand is shown on the display too:

- **Toolhead without Katapult** (a stock toolhead): before anything is written the display says so and lists
  how to open the toolhead (power off, front cover with its fan, back cover with its four screws over the
  purge chute). Switch off right there or tap **Later** first, open it, and switch the printer on: the flash
  page opens by itself, tap **Flash** again. Already open? **Already open** goes on at once.
- **The buttons:** a photo of the toolhead board plays the sequence -- hold BOOT (right), tap RESET (left),
  let go of BOOT -- and **Done** carries on. If the bootloader does not answer, the display asks for one tap
  of RESET without BOOT.
- **The power-cycle:** at the end the display asks you to switch off for 10 seconds (and to close the toolhead
  first, if it was opened). After the power-on it checks every MCU against Klipper and shows the result.

Nothing is flashed while a print is running or paused: the flasher stops Klipper, so it refuses, says so and
changes nothing. This holds for the display, the SSH menu and a script started by hand. When Klipper or
Moonraker does not answer, nothing can be printing, and the flasher runs. The display uses a small root helper that the kit installs for exactly this
(`/usr/local/sbin/arco-mcuflash`: stop/start Klipper, install the host MCU), so no password is needed on the
panel. The log of every run is `printer_data/logs/arco-mcuflash.log`.

## Over SSH

The SSH menu stays the other way in, with the same steps at the terminal. It waits while the display firmware
is still being written (about 10 minutes on a fresh install) instead of cutting that upload off.

### Start the flasher

SSH in as `mks` (`ssh mks@unbound.local`, or the IP the display shows) and open the menu:

```bash
unbound
```

The menu line of item `1` already says which of the four cases above applies: *nothing to do* (current),
*update recommended* (works), *older than v0.13 -- flash them!* (old) or *cannot check* (unknown).

That line is the only state the menu shows, and it is one answer for all MCUs together. Press **`1`**
(*Flash MCUs*). The list that opens shows no versions. It offers:

```
1)  Main board     STM32F407   (USB-DFU)
2)  Toolhead MKS_THR STM32F103 (Katapult)
3)  Linux host MCU             (CPU temp)
a)  All three
q)  Cancel
```

All three have to end up flashed, in one go (`a`) or one at a time. You can also type several numbers at
once, for example `1 3`. The display page (above) shows the version of each MCU.

- **Main board, STM32F407** — automatic, no buttons. It reads the board's chip id before flashing and
  writes it into `printer_MCU.cfg` for you.
- **Linux host MCU** — automatic, no buttons.
- **Toolhead, STM32F103 (MKS_THR)** — two cases, the flasher tells them apart by itself:
  - **Katapult is already on the toolhead** (it was installed once before, e.g. under Arco Unleashed): the
    flasher puts the board into Katapult over the serial line and writes Klipper. **No covers off, no
    buttons.**
  - **No Katapult yet** (stock toolhead): it needs the **button step** below, once, to install the Katapult
    bootloader. Read that section **before** you pick `2` or `a`: the toolhead covers have to be off and
    the printer has to be running.
- **After a Klipper update** the MCUs should run the same Klipper version as the host again. As long as they
  are on v0.13 or later the printer works and this is a recommendation; if Klipper reports that the MCU
  firmware does not match, it is required. Either way run `unbound` → `1` again; with Katapult on the
  toolhead this is a few minutes and no screwdriver.

Do not pull the power while the script or a DFU write is running.

## The toolhead button step

The RESET and BOOT buttons sit **inside** the toolhead, so two covers come off first. You need a hex key
(2.0 mm / 2.5 mm).

> ⚠️ **Power the printer off and unplug it for the teardown.** The flash itself needs the printer running,
> so you switch it back on before you touch a button.

> **PentaShield or other add-on panels fitted?** Remove at least the rear panel first: the back cover's
> screws are not reachable past it, and you need both hands at the toolhead. With the motors off you can
> move the toolhead to a comfortable spot by hand.

### 1. Front cover

Take the front cover off. It is still wired: **unplug the fan** before you set it aside.

<p align="center"><img src="../assets/manual/toolhead-front-cover.jpg" alt="Remove the extruder's front cover, then disconnect the fan before setting it aside" width="520"></p>

### 2. Back cover — four screws

Two on top, seen from behind the toolhead:

<p align="center"><img src="../assets/manual/toolhead-back-cover-top-screws.jpg" alt="The two screws on top of the toolhead's back cover" width="520"></p>

…and one low on each side, left and right:

<p align="center">
  <img src="../assets/manual/toolhead-back-cover-left-screw.jpg" alt="The left screw at the bottom of the back cover" width="400">
  <img src="../assets/manual/toolhead-back-cover-right-screw.jpg" alt="The right screw at the bottom of the back cover" width="400">
</p>

> ⚠️ **The two top screws drop backwards** — as the last thread lets go they tip straight into the
> **purge chute**, and you will not get them back without taking more of the printer apart. Hold a finger
> behind each one as you loosen it, or lay a rag over the chute opening first.
>
> ⚠️ **A microswitch sits behind the left edge.** Press the housing slightly sideways as you lift that side
> off instead of pulling the cover straight towards you.
>
> On the right, a **ribbon cable** is tucked in behind the cover. It has plenty of slack; take the cover off
> gently and let the cable follow instead of dragging it.

### 3. Power on and get the script waiting

Plug in, switch on, wait for the boot, SSH in again and run `unbound` → `1` → `2` (toolhead) or `a`.

The script stops Klipper and pauses the display, so nothing homes and nothing heats while the toolhead is
open; leave the part-cooling fan unplugged until the covers are back on. It finds no Katapult on a stock
toolhead and offers **`[i]nstall`** — take it. It then builds Katapult (a few minutes) and stops with:

```
Put the MKS_THR into the ROM bootloader. The printer stays ON for this.
```

**That prompt is where the buttons belong.** Before it they do nothing.

### 4. RESET and BOOT

On the toolhead board (*Phrozen-A V1.5*), find the two buttons **RESET** (left) and **BOOT** (right):

<p align="center"><img src="../assets/manual/toolhead-f103-buttons.jpg" alt="Phrozen-A V1.5 toolhead board: RESET on the left, BOOT on the right" width="620"></p>

<p align="center"><img src="../assets/manual/f103-bootloader-sequence.gif" alt="Animated: hold BOOT, tap RESET, release BOOT, press ENTER — shown on the real toolhead board" width="900"></p>

1. **Press and hold BOOT.**
2. **Tap RESET** (press and release) while BOOT is still held.
3. **Let go of BOOT.**
4. **Press ENTER** at the prompt.
5. **Wait** while it erases and writes Katapult (about 40 s at 9600 baud), then the Klipper firmware.

There is **no countdown**. The chip reads BOOT the moment RESET comes back up and then stays in the
bootloader until something resets it again, so taking your time cannot make you miss it.

If the script then asks you to **tap RESET once, without BOOT**, do just that and press ENTER — it is the
fallback for boards that do not jump into Katapult by themselves.

After this one-time Katapult install, later toolhead flashes run over the serial line with no buttons.

### 5. Close up and power-cycle

When the script says it is done:

1. Power the printer **off and unplug it**.
2. Plug the front cover's **fan back in**.
3. Refit the back cover with its four screws (mind the purge chute again) and the front cover.
4. Power on.

## Power-cycle and check

The flasher leaves Klipper stopped on purpose. Freshly flashed MCUs only start their new firmware after a
**real power cut** — switch off for about 10 s, then on. A reboot is not enough. (If you just closed up the
toolhead, that power-on already counts.)

After a flash from the display, the display checks every flashed MCU once Klipper is back: written **and**
the new version read back. Until that check passes it keeps its note (power-cycle, or flash again); a reboot
of Linux alone does not clear it.

Then open **http://unbound.local** (or the printer's IP). Mainsail/Fluidd should show Klipper **ready**,
with no MCU error, and the Klipper hint pill on the display is gone.

**Klipper says `mcu: Unable to connect`?** The F407's chip id is missing from `printer_MCU.cfg`. Before every
klipper start the kit writes it by itself when the configured port does not exist and exactly one F407 with
Klipper firmware is connected (a fresh install, a config from another printer); it changes nothing when it finds
none or several. So: is the board flashed with Klipper, and is only one connected? Then by hand, with the
printer running its new firmware:

```bash
bash ~/arco-unbound/scripts/set-mcu-serial.sh
sudo systemctl restart klipper
```

## When an MCU no longer answers

A flash that was cut off (power lost, SSH dropped, Ctrl+C) or firmware that does not start leaves Klipper
without contact to that board: `mcu: Unable to connect`, and the display's Klipper hint pill stays. Both
boards have a bootloader built into the chip, which no flash writes over. The toolhead board reaches it with
its BOOT and RESET buttons at any time. The main board has no such buttons: it gets there only while its
firmware still starts, or while it still waits in DFU mode after a write. So after a cut-off main board
flash, do **not** switch off before reading step 4 below.

A flasher that was cut off puts back what it stopped: Klipper starts again if it was running and nothing was
written yet. When an MCU was already written, or a write broke off, Klipper stays stopped until the power-cycle.

Do the rescue **over SSH**. There you see the flasher's messages; the display only shows *failed* and the
log `printer_data/logs/arco-mcuflash.log`.

### Main board (STM32F407)

1. **Do not switch off yet.** After a write the main board waits in its DFU mode until the next power cut.
   Check it:
   ```bash
   lsusb | grep 0483:df11
   ```
   A line with `0483:df11` means the board is in DFU mode.
2. Run `unbound` → `1` → `1` (main board). A board that is in DFU mode already is written directly:
   `[F407] already in DFU (0483:df11) -> flashing directly`.
3. The flasher says `[F407] NOT reachable — neither a Klipper serial nor a DFU device.`? Then the board
   answers neither as Klipper nor in its DFU mode right now. The main board is put into DFU mode **by
   software**: the flasher asks the running firmware to restart into it. There are no buttons to press for
   this; only the toolhead board has BOOT and RESET buttons. So: switch the printer off, wait about 10 s,
   switch it on, wait until it has started, and run `unbound` → `1` → `1` again. The firmware on the board
   starts again after the power-cycle and takes the flasher's request.
   If the board is still not found after that, stop here, keep `printer_data/logs/arco-mcuflash.log`, and
   ask for help with that log. Do not open the electronics bay on a guess.
4. `[F407] FLASH FAILED — no 'File downloaded successfully' above`: the firmware may be **partly written**.
   Do **not** switch the printer off: the main board has no boot button, and a half-written firmware may not
   be able to bring it into DFU mode again after a power cut. Run the flash again at once, while
   `lsusb | grep 0483:df11` still shows the board: `unbound` → `1` → `1`, or
   `bash ~/arco-unbound/scripts/flash_mcus.sh f407`. Klipper stays stopped after such a run, and the last
   lines say `FIRST flash the main board (F407) again (see above), THEN power-cycle the printer.`
5. `[F407] firmware WRITTEN OK`: power-cycle (off about 10 s, then on). The message about `can't detach` is
   expected on this board and harmless.
6. Two main boards connected (a spare on the USB, for example)? The flasher writes the one `printer_MCU.cfg`
   names. When that one is not among them, it stops, writes nothing and changes no configuration: unplug
   the other board, or set the serial by hand.
7. A board that was already in DFU mode when the flasher started cannot tell its chip id. The flasher then
   ends with `printer_MCU.cfg still has the chip-id PLACEHOLDER`. After the power-cycle the kit writes the
   id by itself at the next Klipper start; if not, run `set-mcu-serial.sh` as shown above.

### Toolhead (STM32F103)

Klipper on the toolhead is written behind the Katapult bootloader, not over it. So a toolhead flash that was
cut off usually only needs to run again — run it before you switch the printer off; until then Katapult
waits on the toolhead.

1. Run `unbound` → `1` → `2` (toolhead). It asks Katapult for the write by itself.
2. It says `flash didn't take — tap RESET on the toolhead TWICE, quickly (no BOOT)` (the kit's Katapult has
   double-reset detection; a Katapult built without it gets `ONCE`): do that without BOOT and press ENTER; the flasher then
   asks Katapult again by itself. RESET sits inside the toolhead: the covers have to come off for this
   ([the toolhead button step](#the-toolhead-button-step)).
3. It ends with `[F103] FLASH FAILED — Katapult never took the connection, nothing was written`: Katapult
   itself is missing or damaged, for example after a Katapult install that was cut off. The flasher asks the toolhead every time whether
   Katapult answers; when it does not, it offers the install with the button step (BOOT and RESET). To
   install it in any case:
   ```bash
   bash ~/arco-unbound/scripts/flash_mcus.sh --install-katapult f103
   ```
   BOOT + RESET put the toolhead into the bootloader built into its chip; that works whatever was written
   before. `FLASH FAILED — the write began and did not complete`: do not switch off; run the toolhead flash
   again right away. Klipper stays stopped after such a run, and the last lines say
   `FIRST flash the toolhead (F103) again (see above), THEN power-cycle the printer.`
4. The Katapult install stopped **after the toolhead was erased** (the installer says so: "A power-cycle
   does NOT help")? Then the toolhead holds no firmware at all. Run the toolhead flash again, with the
   button step; it writes Katapult and then Klipper. The display offers this by itself ("Toolhead is empty",
   **Flash toolhead**) until both are written.
5. At the end: power-cycle, as after every flash.

More: [Troubleshooting](TROUBLESHOOTING.md) · [FAQ](FAQ.md) · [Quickstart](QUICKSTART.md)
