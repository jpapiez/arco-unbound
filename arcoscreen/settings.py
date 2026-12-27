# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""arcoscreen's own persistent settings (standby time, country, time zone, ...): a small JSON file."""
import json
import logging
import os

log = logging.getLogger('arcoscreen.settings')

# what a new installation starts with where it differs from the default in the code: the screensaver comes, the
# backlight stays on. A printer that already has a settings file keeps what it did.
FRESH = {'screen_off': 'never'}
SETTINGS_FILE = os.path.expanduser('~/.config/arcoscreen/settings.json')


def sync_dir(path):
    """the entry of a file just renamed or removed, on the disk now: the root file system commits every 120 s, and a
    power cut in that time brings back the old one -- the fsync of the file itself does not cover its new name"""
    try:
        fd = os.open(os.path.dirname(path), os.O_RDONLY)
    except OSError:
        return                                             # no directory handles (not Linux): the rename stands
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class Settings(object):
    """arcoscreen's own persistent settings (standby time, ...) - a small JSON file, written atomically"""

    def __init__(self, path=SETTINGS_FILE):
        self.path = path
        self.data = {}
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            self.data = dict(FRESH)
            return
        except (OSError, ValueError):
            return
        # valid JSON that is no object ([], null, a number -- edited by hand or from another backup) made every
        # get() raise in OwnScreen.__init__, and the service died at each start (2026-12-14): the defaults instead
        if isinstance(data, dict):
            self.data = data
        else:
            log.error('settings %s hold no JSON object (%s) -- using the defaults', path, type(data).__name__)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(self.data, f, indent=1)
                # on the disk before the rename (2026-12-14): the root file system commits every 120 s, and a
                # power cut in that time brought back the old settings (the setup's "done" among them)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            sync_dir(self.path)
        except OSError as e:
            log.error('settings not saved: %s', e)
