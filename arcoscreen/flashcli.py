# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Flash the Arco Unbound display firmware from the command line (menu `unbound` -> d, scripts/display-flash.sh).

    python3 -m arcoscreen.flashcli [--port /dev/ttyS1] [--baud 115200|230400] [--kit|--factory] [--check] [file.tft]

Without a file it takes the kit's own firmware/display/arco-unbound.tft. The display service must be stopped
first (scripts/display-flash.sh does that); the panel lock /run/lock/arco-panel.lock makes sure nothing else writes
to the panel UART meanwhile. Writes the same state file as arcoscreen (~/.arco-unbound/display-flash.state). A file that is not the kit's own
firmware (the factory .tft before going back to Buster, say) ends in the state `foreign`: arcoscreen then leaves the
panel alone instead of flashing Unbound over it on its next start. `--kit` says that the file IS the kit's display
firmware although it lies elsewhere (the display step of an update package, updatepkg.install_display): state `done`.

`--factory` (the way back to Buster, scripts/_arco-lib.sh, 2026-11-30) says the file must be the factory display
firmware: the kit's own firmware is refused however it is named (tftflash.kit_firmware), a <file>.sha256 beside it
must match, and after the upload the restarted panel must answer, but not with a version of the kit's firmware
(tftflash.after_factory_upload). With --check only the file is checked.

Exit status: 0 done -- 1 the upload failed -- 2 the panel is busy -- 3 the file was refused, nothing was sent to the
panel -- 4 (--factory) the upload went through, but the panel still answers as the kit's firmware, or not at all.
"""
import argparse
import fcntl
import os
import sys
import time

from . import tftflash
from .ownpanel import OwnScreen


def main(argv=None):
    ap = argparse.ArgumentParser(prog='arcoscreen.flashcli')
    ap.add_argument('file', nargs='?', default=os.path.join(OwnScreen.FW_DIR, 'arco-unbound.tft'))
    ap.add_argument('--port', default='/dev/ttyS1')
    # nothing above FAST_BAUD: 921600 froze the host, 460800 hung the panel (tftflash.py)
    ap.add_argument('--baud', type=int, default=None, choices=(tftflash.SAFE_BAUD, tftflash.FAST_BAUD),
                    help='default: 230400, falling back to 115200 when that fails (tftflash.flash)')
    ap.add_argument('--kit', action='store_true',
                    help="the file is the kit's display firmware (an update package's): state done, not foreign")
    ap.add_argument('--factory', action='store_true',
                    help="the file must be the factory display firmware: the kit's own is refused, the panel checked after")
    ap.add_argument('--check', action='store_true', help='only check the file, do not touch the panel')
    a = ap.parse_args(argv)
    if a.kit and a.factory:
        ap.error('--kit and --factory exclude each other')
    try:
        info = tftflash.inspect(a.file)
    except (OSError, tftflash.FlashError) as e:
        print('REFUSED: %s' % e)
        return 3
    print('file   : %s (%d bytes, %dx%d)' % (a.file, info['size'], info.get('width', 0), info.get('height', 0)))
    if a.factory:
        why = tftflash.kit_firmware(a.file)
        if why:
            print("REFUSED: %s is not the factory display firmware -- %s" % (os.path.basename(a.file), why))
            return 3
        try:
            summed = tftflash.factory_sum(a.file)
        except (OSError, tftflash.FlashError) as e:
            print('REFUSED: %s' % e)
            return 3
        print("factory: not the kit's display firmware%s" % (
            ', checksum beside it OK' if summed else ' (no checksum beside it to compare)'))
    if a.check:
        return 0
    lock = open(OwnScreen.PANEL_LOCK, 'a')
    for _ in range(20):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.5)
    else:
        print('the panel is busy (is the display service still running? systemctl --user stop arcoscreen)')
        return 2
    state = OwnScreen.__new__(OwnScreen)          # only for the state-file helpers
    _, attempts = state.fw_state()
    state.fw_set_state('running', attempts + 1)
    last = [-1]

    def progress(pct):
        if pct != last[0]:
            last[0] = pct
            print('  %3d %%' % pct, flush=True)
    try:
        tftflash.flash(a.port, a.file, progress, upload_baud=a.baud)
    except Exception as e:
        state.fw_set_state('failed', attempts + 1)
        print('FAILED: %s' % e)
        return 1
    own = a.kit or os.path.realpath(a.file) == os.path.realpath(os.path.join(OwnScreen.FW_DIR, 'arco-unbound.tft'))
    state.fw_set_state('done' if own else 'foreign')
    if a.factory:
        # the flasher's success is not the panel's word: the eMMC of the way back follows only on this one
        print('upload done - waiting for the panel to restart (up to a minute) ...', flush=True)
        ok, text = tftflash.after_factory_upload(a.port)
        print(('panel  : %s' if ok else 'NOT CONFIRMED: %s') % text)
        if not ok:
            return 4
    print('done - the display restarts by itself')
    if not own:
        print('not the kit firmware: arcoscreen will not replace it automatically (menu unbound -> d to go back)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
