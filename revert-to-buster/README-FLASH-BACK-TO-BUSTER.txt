Arco — flash the MCUs back to Buster (Klipper v0.11) firmware, from USB
======================================================================

WHAT THIS IS
  Two pre-built MCU firmware files + a flasher, so you can put a stock-Buster-compatible
  firmware back on the printer's MCUs WITHOUT building anything:

    arco-f407-buster-v0.11.bin   Mainboard  STM32F407  (built from the Klipper v0.11.0-122 source of the original Buster release)
    arco-f103-buster-v0.11.bin   Toolhead   STM32F103  (built from the same Klipper v0.11.0-122 source)
    flash-buster-mcus.sh         the flasher
    SHA256SUMS.txt               checksums
    arco-f103-build.patch        the one change to that source the toolhead file was built with
    arco-f103-build.config       its build settings

WHY DO THIS ON UNBOUND (Bookworm), NOT ON BUSTER
  The MCU firmware lives on the STM32 chips, NOT on the eMMC — putting Buster back on the eMMC does
  not change it. The MCUs must be put on v0.11 to match a Buster host. Do it here on the running
  Unbound system: it already has the flasher tools (katapult, dfu-util) and a modern Python.
  Building v0.11 on Buster's old toolchain is painful; flashing these ready .bin files is not.

THIS IS ONLY THE FIRST OF THREE STEPS
  Going back to Buster always takes three steps, in this order:
      1. MCUs  ->  2. display  ->  3. eMMC
  The MCU and display flashers need this Unbound system; writing the eMMC removes it, so the
  eMMC always comes last. This file covers step 1 only. For the whole way use
      unbound  then  i  then  b      (guided: does all three in order, stops if one fails)
  or the by-hand guide PACKAGE-START-HERE.txt next to this file. Skipping step 2 leaves the
  Unbound display firmware on the panel, which Buster cannot drive.

STEPS (step 1 by hand)
  1. Copy this whole revert-to-buster folder onto a FAT32 USB stick (the folder itself, not
     only the files in it).
  2. Plug the stick into the RUNNING Unbound printer (it auto-mounts at ~/printer_data/gcodes/USB).
  3. SSH in as mks and run the flasher from the stick, e.g.:

        bash ~/printer_data/gcodes/USB/revert-to-buster/flash-buster-mcus.sh all  # or no argument: menu F103 / F407 / both

     - F103 flashes through its Katapult bootloader — NO button.
     - F407 flashes via USB-DFU, also NO button: the script uses Klipper's flash_usb.py to
       reboot the running F407 into DFU (a 1200-baud touch) and then dfu-util writes it. The
       main board has no buttons for this. If flash_usb.py or the F407 serial can't be found,
       the script asks you to switch the printer off and on and run it again.
  4. POWER-CYCLE the printer.
  5. Check that both MCUs report v0.11 (PACKAGE-START-HERE.txt, Step 1b).
  6. Go on with step 2, the factory display firmware (PACKAGE-START-HERE.txt, Step 2), and only
     then step 3, the eMMC (Step 3). v0.11 host + v0.11 MCUs = they connect on Buster.

NOTES
  - After flashing, Klipper on Unbound will NOT reconnect (v0.14 host, v0.13 on older installs,
    + v0.11 MCUs). That is expected — go on with the display and then the eMMC.
  - Fully reversible: to go back to Unbound, re-run  ~/arco-unbound/scripts/flash_mcus.sh. It
    builds the firmware from the Klipper installed on the printer (v0.14 on current images).
  - The F103 uses serial baud 250000 (Klipper default, and the value the Arco uses). If the F103
    does not connect on Buster, check the [mcu ...] baud in your Buster printer.cfg.
  - Firmware version is v0.11.0-122; it matches the stock Buster host.

SOURCE & LICENSE
  The MCU firmware is Klipper (GPL-3.0). Both files were built for this package from the
  Klipper source of the original Buster release: Phrozen's Klipper fork at
  https://github.com/phrozen3d/klipper (tag v0.11.0-122-ge6ef48cd) — F407 with the
  application offset 0x8008000, F103 with 0x8002000 (Katapult). No proprietary Phrozen software
  is included. flash-buster-mcus.sh is part of Arco Unbound (AGPL-3.0).

  The two .bin files are GPL-3.0. The full licence text is beside them in
  COPYING-GPL-3.0.txt — GPL-3.0 requires that you receive it along with the
  binaries, and this project's own LICENSE is the AGPL, which is a different
  document.

  CORRESPONDING SOURCE. The fork and the tag named above are the complete corresponding
  source of the two .bin files; the offsets above are the only settings that differ from a
  plain Klipper build for these two chips. The toolhead file was built with the current ARM
  compiler, which cannot link that source as it is: arco-f103-build.patch (four lines in the
  linker script) is the change it needed, arco-f103-build.config its settings; its version
  text says "dirty" for that reason. The commit behind that tag (e6ef48cd) is also part
  of Klipper itself, https://github.com/Klipper3d/klipper. Should both ever be unavailable, the
  Arco Unbound project provides the same source on request, for at least three years after it
  last distributed these files: open an issue on the project's GitHub page.

RISK, WARRANTY & AFFILIATION
  - Flashing MCU firmware is done ENTIRELY AT YOUR OWN RISK. There is no guarantee of any kind,
    and nobody here is liable for a printer that ends up damaged or unusable.
  - Replacing the factory OS/firmware will very likely VOID YOUR PHROZEN WARRANTY, and reverting
    to stock may not restore it.
  - Arco Unbound is an independent, community-made project — NOT developed, supported,
    sponsored, endorsed by, or affiliated with Phrozen Tech Co., Ltd. This is not an official
    Phrozen procedure, and Phrozen cannot be asked for support on a printer running it.
  - "Phrozen" and "Arco" are trademarks of their respective owners, used here only for
    identification.
