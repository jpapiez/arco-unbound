# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""File browser model for our own panel's `files` page: the G-code files of Moonraker's `gcodes` root and its
folders (USB sticks are mounted as gcodes/USB*), sorted by date, name or size, five rows per page, check boxes for
several files (delete) or one (print).

Moonraker calls made by the screen: server.files.get_directory (list), server.files.metadata (print time and
filament for the confirm text), server.files.delete_file, printer.print.start.
"""
import posixpath
import time

GCODE_EXT = ('.gcode', '.g', '.gco', '.gc')
SORTS = ('date', 'name', 'size')
ROWS = 5


def human_size(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1000 or unit == 'GB':
            return '%d %s' % (n, unit) if unit == 'B' else ('%.1f %s' % (n, unit)).replace('.0 ', ' ')
        n /= 1000.


def human_date(ts, now=None):
    """'14:32' today, '07.11. 14:32' this year, '07.11.2025' before"""
    if not ts:
        return ''
    t, n = time.localtime(ts), time.localtime(time.time() if now is None else now)
    if t[:3] == n[:3]:
        return time.strftime('%H:%M', t)
    if t.tm_year == n.tm_year:
        return time.strftime('%d.%m. %H:%M', t)
    return time.strftime('%d.%m.%Y', t)


def human_duration(secs):
    secs = int(secs or 0)
    h, m = secs // 3600, secs % 3600 // 60
    return '%d h %02d min' % (h, m) if h else '%d min' % max(1, m)


class Entry(object):
    __slots__ = ('name', 'is_dir', 'size', 'modified', 'parent')

    def __init__(self, name, is_dir=False, size=0, modified=0, parent=False):
        self.name, self.is_dir, self.size, self.modified, self.parent = name, is_dir, size, modified, parent

    def __repr__(self):
        return 'Entry(%r%s)' % (self.name, '/' if self.is_dir else '')


class FileBrowser(object):
    def __init__(self):
        self.path = ''                     # folder relative to gcodes, '' = the root
        self.dirs, self.files_here = [], []
        self.entries = []                  # what the rows show: parent row, folders (A-Z), files (sorted)
        self.selected = set()              # checked files, paths relative to gcodes (this folder only)
        self.sort = 'date'
        self.desc = True                   # date / size: newest / biggest first; name: A-Z
        self.page = 0

    def rel(self, name):
        return posixpath.join(self.path, name) if self.path else name

    # -- listing -------------------------------------------------------------------------------------------------
    def load(self, listing):
        """listing = the result of server.files.get_directory for gcodes/<path>"""
        self.dirs = [Entry(d['dirname'], True, d.get('size', 0), d.get('modified', 0))
                     for d in listing.get('dirs', []) if not d['dirname'].startswith('.')]
        self.files_here = [Entry(f['filename'], False, f.get('size', 0), f.get('modified', 0))
                           for f in listing.get('files', [])
                           if f['filename'].lower().endswith(GCODE_EXT) and not f['filename'].startswith('.')]
        self.selected &= {self.rel(f.name) for f in self.files_here}
        self.apply_sort()

    def apply_sort(self):
        key = {'date': lambda e: e.modified, 'name': lambda e: e.name.lower(), 'size': lambda e: e.size}[self.sort]
        dirs = sorted(self.dirs, key=lambda e: e.name.lower())
        files = sorted(self.files_here, key=key, reverse=self.desc)
        self.entries = ([Entry('..', True, parent=True)] if self.path else []) + dirs + files
        self.page = min(self.page, self.pages - 1)

    def set_sort(self, sort):
        """a tap on the active sort flips its direction; another sort starts in its natural direction"""
        if sort not in SORTS:
            return
        if sort == self.sort:
            self.desc = not self.desc
        else:
            self.sort, self.desc = sort, sort != 'name'
        self.page = 0
        self.apply_sort()

    # -- paging --------------------------------------------------------------------------------------------------
    @property
    def pages(self):
        return max(1, (len(self.entries) + ROWS - 1) // ROWS)

    def flip(self, step):
        self.page = min(max(0, self.page + step), self.pages - 1)

    def scroll_to(self, val):                     # vertical slider: maxval is the top end
        self.page = min(max(0, self.pages - 1 - int(val)), self.pages - 1)

    def entry(self, row):
        k = self.page * ROWS + row
        return self.entries[k] if 0 <= row < ROWS and k < len(self.entries) else None

    # -- folders and selection -----------------------------------------------------------------------------------
    def tap(self, row):
        """a row: a folder (or '..') -> the new folder path to list; a file -> its check box flips, None"""
        e = self.entry(row)
        if e is None:
            return None
        if e.is_dir:
            self.path = posixpath.dirname(self.path) if e.parent else self.rel(e.name)
            self.page = 0
            self.selected = set()
            return self.path
        self.toggle(row)
        return None

    def toggle(self, row):
        e = self.entry(row)
        if e is not None and not e.is_dir:
            self.selected ^= {self.rel(e.name)}

    def is_selected(self, e):
        return not e.is_dir and self.rel(e.name) in self.selected

    def select_all(self):
        """every file of this folder; when all of them are checked already: none"""
        here = {self.rel(f.name) for f in self.files_here}
        self.selected = set() if here and here <= self.selected else here

    def chosen(self):
        return sorted(self.selected)
