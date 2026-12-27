# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""File browser page `files` (mixin for ownpanel.OwnScreen; the list logic is filebrowser.py).
"""
import glob
import logging
import os

from . import filebrowser, own_hmi
from .ownprint import START_WAIT

log = logging.getLogger('arcoscreen.ownfiles')

PICS = own_hmi.PICTURES
# Is a stick there? Answered from the kernel's mount table, as Klipper's arco_presence_sensor does (2026-11-27): the
# status icon asked glob + listdir on the stick every 5 s in the event loop, and a hanging stick froze the display.
# /proc answers without touching the stick's file system.
MOUNTS_FILE = '/proc/self/mounts'
MOUNT_ESCAPES = (('\\040', ' '), ('\\011', '\t'), ('\\012', '\n'), ('\\134', '\\'))   # the kernel's escapes
# the release's update zip as downloaded (docs: Arco-Unbound-Update-<version>.zip; a browser may add " (1)"), lower case
UPDATE_ZIP = ('arco-unbound-update', '.zip')


def holds_something(path):
    """a folder with at least one entry -- BLOCKING. One that cannot be read (a stick pulled meanwhile, a folder
    without rights) holds nothing here: its OSError ended the whole USB search, and the tap on USB did nothing
    (2026-12-14, audit 5 D8)"""
    try:
        return os.path.isdir(path) and bool(os.listdir(path))
    except OSError as e:
        log.info('USB: %s not readable: %s', path, e)
        return False


def unescape_mount(field):
    for esc, ch in MOUNT_ESCAPES:
        field = field.replace(esc, ch)
    return field


class FilesMixin:
    mounts_file = MOUNTS_FILE

    def usb_dirs(self):
        """the stick folders that hold something -- BLOCKING: it reads the stick (run it off the event loop)"""
        return [d for d in glob.glob(os.path.join(self.gcodes, 'USB*')) if holds_something(d)]

    def usb_mounts(self):
        """the USB* mount points in the gcodes folder from the mount table; None when there is no table to read
        (not Linux). Never touches the stick."""
        try:
            with open(self.mounts_file, encoding='utf-8', errors='replace') as f:
                table = f.read()
        except OSError:
            return None
        if getattr(self, '_gcodes_roots', (None,))[0] != self.gcodes:
            # the folder as given and as the kernel names it (a symlinked gcodes folder); the local disk, once
            self._gcodes_roots = (self.gcodes, {os.path.normpath(self.gcodes), os.path.realpath(self.gcodes)})
        roots = self._gcodes_roots[1]
        out = set()
        for line in table.splitlines():
            fields = line.split(' ')
            if len(fields) < 2:
                continue
            parent, name = os.path.split(os.path.normpath(unescape_mount(fields[1])))
            if parent in roots and name.startswith('USB'):
                out.add(os.path.join(self.gcodes, name))
        return sorted(out)

    def usb_places(self):
        """(sticks, folders, mounts) for System -> USB -- BLOCKING: it reads the gcodes folder (run it off the event
        loop). sticks: the USB* mount points of the mount table; folders: the other USB* folders that hold something,
        on the printer's own storage. 2026-12-14: an update package once copied over the network into gcodes/USB-NET
        stayed there and was opened as if it were on a stick, with no stick in and before the .tft of a real one.
        Without a mount table (not Linux) every USB* folder counts as a stick as before, and mounts is None."""
        mounts = self.usb_mounts()
        if mounts is None:
            return self.usb_dirs(), [], None
        taken = {os.path.basename(m) for m in mounts}
        folders = [d for d in glob.glob(os.path.join(self.gcodes, 'USB*'))
                   if os.path.basename(d) not in taken and holds_something(d)]
        return [m for m in mounts if os.path.isdir(m)], sorted(folders), mounts

    @staticmethod
    def usb_tfts(dirs):
        """every .tft in the top folder of dirs and one folder deeper -- BLOCKING"""
        files = []
        for d in dirs:
            files += glob.glob(os.path.join(d, '*.tft')) + glob.glob(os.path.join(d, '*', '*.tft'))
        return files

    @staticmethod
    def usb_packed(dirs):
        """the name of the release's update zip in the top folder of one of dirs, None without -- BLOCKING. Copied
        to the stick without unpacking it, it held neither a package nor a .tft (2026-12-14)"""
        for d in dirs:
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for name in names:
                low = name.lower()
                if low.startswith(UPDATE_ZIP[0]) and low.endswith(UPDATE_ZIP[1]) and \
                        os.path.isfile(os.path.join(d, name)):
                    return name
        return None

    def usb_present(self):
        """the status icon, every poll: from the mount table; without one the folders are read in a worker thread
        and the icon follows on a later poll"""
        mounts = self.usb_mounts()
        if mounts is not None:
            return bool(mounts)
        task = getattr(self, '_usb_scan', None)
        if task is None or task.done():
            self._usb_scan = self.spawn(self.usb_scan())
        return getattr(self, '_usb_seen', False)

    async def usb_scan(self):
        self._usb_seen = bool(await self.update_call(self.usb_dirs))

    async def usb_names(self):
        """the stick folders for the files page's USB button; read off the event loop only without a mount table"""
        mounts = self.usb_mounts()
        if mounts is None:
            mounts = await self.update_call(self.usb_dirs)
        return sorted(os.path.basename(d) for d in mounts)

    async def files_usb(self):
        """the USB button: the stick's list (Moonraker reads it), or the note that there is none"""
        usb = await self.usb_names()
        if not usb:
            self.confirm(self.msg('f_nousb_t'), self.msg('f_nousb_b'), yes=False, worm='idea')
            self.confirm_back = 'files'
            return
        fb = self.files
        fb.path, fb.page, fb.selected = usb[0], 0, set()
        await self.files_load()

    async def files_load(self):
        """the list of the folder shown; only the answer to the latest request counts: a slow answer for the folder
        left a moment ago came after the new one and showed the old list (audit 2026-11-26)"""
        fb = self.files
        self.files_seq = seq = getattr(self, 'files_seq', 0) + 1
        path = 'gcodes/' + fb.path if fb.path else 'gcodes'
        try:
            res = await self.mr.call('server.files.get_directory', {'path': path, 'extended': False})
        except Exception as e:                       # folder gone (stick pulled): back to the root
            if seq != self.files_seq:
                return
            log.warning('file list %s: %s', path, e)
            if fb.path:
                fb.path = ''
                return await self.files_load()
            res = {}
        if seq != self.files_seq:                    # another folder was asked for meanwhile
            log.info('file list %s: an older answer, dropped', path)
            return
        fb.load(res or {})
        if not fb.path and self.panel.exists('files', 'b_usb'):
            # the stick has its own button (2026-11-09): the local list does not show USB* again
            fb.dirs = [d for d in fb.dirs if not d.name.startswith('USB')]
            fb.apply_sort()
        self.render_files()

    def render_files(self):
        p, fb = self.panel, self.files
        for key in filebrowser.SORTS:
            label = self.msg('f_' + key)
            if key == fb.sort:
                label += ' ↓' if fb.desc else ' ↑'
            p.set('files.b_s%s.txt' % key, label)
        n = len(fb.files_here)
        count = self.msg('f_count1') if n == 1 else self.msg('f_count', n)
        if p.exists('files', 'b_usb'):                  # narrower path field next to the Local / USB buttons
            usb = fb.path.split('/')[0].startswith('USB')
            p.set('files.b_loc.txt', self.msg('f_loc'))
            p.set('files.b_usb.txt', 'USB')
            self.mark_chosen('files', 'b_loc', not usb)
            self.mark_chosen('files', 'b_usb', usb)
            sub = fb.path.split('/', 1)[1] if usb and '/' in fb.path else (fb.path if not usb else '')
            where = sub.rsplit('/', 1)[-1]
            if len(where) > 9:
                where = where[:8] + '…'
            text = ('%s · %s' % (where, count) if where else count) if fb.entries else self.msg('f_none')
        else:
            where = fb.path.rsplit('/', 1)[-1] if fb.path else self.msg('f_root')
            if len(where) > 14:
                where = where[:13] + '…'
            text = '%s · %s' % (where, count) if fb.entries else self.msg('f_none')
        p.set('files.t_path.txt', text)
        check = PICS['maint_base'] + self.picset * PICS['maint_stride']
        for i in range(filebrowser.ROWS):
            k, e = i + 1, fb.entry(i)
            if e is None:
                name, info = '', ''
            elif e.parent:
                name, info = '↑ .. (%s)' % self.msg('f_up'), ''
            elif e.is_dir:
                name, info = e.name + ' /', ''
            else:
                name = e.name[:-6] if e.name.lower().endswith('.gcode') else e.name
                info = '%s\r%s' % (filebrowser.human_date(e.modified), filebrowser.human_size(e.size))
            if len(name) > 30:
                name = name[:29] + '…'
            p.set('files.b_row%d.txt' % k, name)
            p.set('files.t_inf%d.txt' % k, info)
            is_file = e is not None and not e.is_dir
            if is_file:
                p.set('files.p_chk%d.pic' % k, check + (9 if fb.is_selected(e) else 8))
            p.vis('files', 'p_chk%d' % k, is_file)
        top = fb.pages - 1                           # vertical slider: maxval is the top end
        p.set('files.h_scroll.maxval', top)
        p.set('files.h_scroll.val', top - fb.page)
        p.vis('files', 'h_scroll', fb.pages > 1)

    def files_event(self, action, arg):
        fb = self.files
        try:
            row = int(arg) - 1
        except ValueError:
            row = -1
        if action == 'open':
            self.spawn(self.files_load())
            return
        if action == 'src':
            if arg == 'usb':
                self.spawn(self.files_usb())             # no read of the stick in the event loop (P4)
                return
            fb.path = ''
            fb.page, fb.selected = 0, set()
            self.spawn(self.files_load())
            return
        if action == 'sort':
            fb.set_sort(arg)
        elif action == 'row':
            e = fb.entry(row)
            if e is not None and not e.is_dir and 'job' in self.panel.pages:
                fb.selected = {fb.rel(e.name)}               # a tap on a file: its job page (preview, print)
                self.spawn(self.files_print())
                return
            if fb.tap(row) is not None:
                self.spawn(self.files_load())
                return
        elif action == 'check':
            fb.toggle(row)
        elif action in ('prev', 'next'):
            fb.flip(-1 if action == 'prev' else 1)
        elif action == 'scroll':
            self.get('files.h_scroll.val', lambda v: (fb.scroll_to(v), self.render_files()))
            return
        elif action == 'all':
            fb.select_all()
        elif action == 'delete':
            self.files_delete()
            return
        elif action == 'delall':
            self.files_delete(everything=True)
            return
        elif action == 'print':
            self.spawn(self.files_print())
            return
        self.render_files()

    def files_delete(self, everything=False):
        """delete the checked files, or with everything=True all files of the folder shown (not its sub folders)"""
        fb = self.files
        chosen = sorted(fb.rel(f.name) for f in fb.files_here) if everything else fb.chosen()
        if everything and not chosen:
            self.confirm(self.msg('f_none'), '', yes=False)
            return
        if not chosen:
            self.confirm(self.msg('f_none_t'), self.msg('f_del_none'), yes=False)
            return
        # never the file of the running (or paused) print; the others may go
        chosen = [c for c in chosen if c != self.files_in_print()]
        if not chosen:
            self.files_refuse_printed()
            return
        names = [c.rsplit('/', 1)[-1] for c in chosen]
        body = '\r'.join(names[:4] + (['…'] if len(names) > 4 else []))
        title = self.msg('f_del_t1') if len(chosen) == 1 else self.msg('f_del_t', len(chosen))
        if everything:
            where = fb.path.rsplit('/', 1)[-1] if fb.path else self.msg('f_root')
            title = self.msg('f_delall_t', len(chosen))
            body = self.msg('f_delall_b', where)

        async def delete():
            failed = []
            for path in chosen:
                try:
                    await self.mr.call('server.files.delete_file', {'path': 'gcodes/' + path})
                except Exception as e:
                    log.warning('delete %s: %s', path, e)
                    failed.append(path.rsplit('/', 1)[-1])
            self.files.selected -= set(chosen)
            if failed:
                self.confirm(self.msg('f_del_fail'), '\r'.join(failed[:4]), yes=False, worm=True)
                self.confirm_back = 'files'
                return
            self.panel.goto('files')                  # its preinit asks for the list again (@files:open)

        def free():
            """asked again on "Yes": a print may have started with one of these files meanwhile"""
            if self.files_in_print() in chosen:
                self.files_refuse_printed()
                return False
            return True

        self.confirm(title, body, action=delete, worm='think', guard=free)

    def files_in_print(self):
        """the file of the running or paused print, relative to gcodes/ as the list has it; None without one"""
        if not self.printing:
            return None
        return (self.state.get('print_stats', {}).get('filename') or '').lstrip('/') or None

    def files_refuse_printed(self):
        self.confirm(self.msg('f_del_busy_t'), self.msg('f_del_busy_b'), yes=False, worm='idea')
        self.confirm_back = 'files'

    async def files_print(self):
        chosen = self.files.chosen()
        if not self.start_free():
            return
        if len(chosen) != 1:
            self.confirm(self.msg('f_pick_t'), self.msg('f_pick_b'), yes=False)
            return
        path = chosen[0]
        name = path.rsplit('/', 1)[-1]
        body = name[:-6] if name.lower().endswith('.gcode') else name
        try:
            meta = await self.mr.call('server.files.metadata', {'filename': path}) or {}
        except Exception:
            meta = {}
        if 'job' in self.panel.pages:
            self.open_job(path, meta)                  # preview, time, filament, AMS slots, start (ownprint.py)
            return
        if meta.get('estimated_time'):
            body += '\r' + self.msg('f_meta', filebrowser.human_duration(meta['estimated_time']),
                                     (meta.get('filament_total') or 0) / 1000.)

        async def start():
            try:
                await self.mr.call('printer.print.start', {'filename': path}, timeout=START_WAIT)
            except Exception as e:
                log.warning('print start %s: %s', path, e)
                # a timeout or a lost connection has no text of its own: the neutral sentence, as on the job page
                self.confirm(self.msg('f_start_fail'), self.start_error_text(e), yes=False, worm=True)
                self.confirm_back = 'files'
                return
            self.files.selected = set()
            if not self.filecheck_pending():           # the file check asks first: its question stays
                self.panel.goto('home')

        self.confirm(self.msg('f_print_t'), body, action=start, guard=self.start_free)
