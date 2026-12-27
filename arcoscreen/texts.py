# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Display texts the user can change on the printer: ~/printer_data/config/arcoscreen_texts.cfg (editable in
Mainsail / Fluidd under Machine / Config). Only the texts the host writes (dialogs, states, lists, results) --
the labels compiled into the panel stay as they are.

    # comment
    [de]
    pr_pause = Anhalten
    fin_body = %s\\nDauer %s · Filament %.1f m

One section per language (de, en, zh_hans, zh_hant, fr, es), `key = text`; `\\n` is a line break. A text must keep the
placeholders of the original (%s, %d, %.1f ... in the same order), otherwise it is skipped with a warning -- a
wrong text never breaks a dialog. Unknown keys are reported and ignored.

`template(msg, langs, overrides)` writes the full list (every key with its current text, the original as a
comment when changed): the starting point for editing.
"""
import logging
import os
import re

log = logging.getLogger('arcoscreen.texts')

RE_PLACEHOLDER = re.compile(r'%(?:%|[-+ #0]*\d*(?:\.\d+)?[sdifgxXr])')
HEADER = """# arcoscreen display texts -- change a text, save: the display takes it within a few seconds.
# One section per language, `key = text`; \\n is a line break. Keep the placeholders (%s, %d, %.1f ...) in
# the same order. Delete a line to get the original back. Labels compiled into the panel are not in here.
# Keep texts for keys SHORT, about as long as the original: a key does not grow with its text. A longer text is shown
# smaller where that is possible, and what still does not fit is cut off. Look at the page on the display afterwards.
"""


def placeholders(text):
    return [p for p in RE_PLACEHOLDER.findall(text) if p != '%%']


def formats(text):
    """True when `text % args` works with stand-ins for its placeholders"""
    args = tuple(0.0 if p[-1] in 'fg' else 0 if p[-1] in 'dixX' else '' for p in placeholders(text))
    try:
        text % args
    except (TypeError, ValueError):
        return False
    return True


def escape(text):
    return text.replace('\\', '\\\\').replace('\r', '\\n').replace('\n', '\\n')


def unescape(text):
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == '\\' and i + 1 < len(text):
            nxt = text[i + 1]
            out.append('\r' if nxt == 'n' else nxt)
            i += 2
            continue
        out.append(c)
        i += 1
    return ''.join(out)


def parse(content, msg, langs):
    """-> ({lang: {key: text}}, [problems]) -- only valid overrides are returned"""
    result, problems, lang = {}, [], None
    for n, raw in enumerate(content.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(('#', ';')):
            continue
        if line.startswith('[') and line.endswith(']'):
            lang = line[1:-1].strip().lower()
            if lang not in langs:
                problems.append('line %d: unknown language [%s]' % (n, lang))
                lang = None
            continue
        key, sep, value = line.partition('=')
        key, value = key.strip(), unescape(value.strip())
        if not sep or not key:
            problems.append('line %d: no "key = text"' % n)
            continue
        if lang is None:
            problems.append('line %d: %s outside a language section' % (n, key))
            continue
        if key not in msg:
            problems.append('line %d: unknown text %s' % (n, key))
            continue
        original = msg[key][langs.index(lang)]
        if placeholders(value) != placeholders(original):
            problems.append('line %d: %s needs the placeholders %s' % (n, key, ' '.join(placeholders(original))
                                                                        or '(none)'))
            continue
        if placeholders(original) and not formats(value):
            # a lone % ("100% Dateien") is no placeholder, but formatting the text raised in the middle of a dialog
            problems.append('line %d: %s has a %% that is no placeholder (write %%%% for a percent sign)' % (n, key))
            continue
        result.setdefault(lang, {})[key] = value
    return result, problems


def template(msg, langs, overrides=None):
    overrides = overrides or {}
    lines = [HEADER]
    for i, lang in enumerate(langs):
        lines.append('\n[%s]' % lang)
        own = overrides.get(lang, {})
        for key in sorted(msg):
            original = msg[key][i]
            if key in own and own[key] != original:
                lines.append('# %s = %s' % (key, escape(original)))
                lines.append('%s = %s' % (key, escape(own[key])))
            else:
                lines.append('%s = %s' % (key, escape(original)))
    return '\n'.join(lines) + '\n'


class Texts:
    """the override file: load() when it changed (mtime), get(lang, key)"""

    def __init__(self, path, msg, langs):
        self.path, self.msg, self.langs = path, msg, langs
        self.overrides = {}
        self.problems = []
        self.mtime = None

    def get(self, lang, key):
        return self.overrides.get(lang, {}).get(key)

    def changed(self):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = None
        return mtime != self.mtime

    def load(self):
        """read the file again; True when the texts changed"""
        try:
            self.mtime = os.path.getmtime(self.path)
            with open(self.path, 'rb') as f:
                raw = f.read()
        except OSError:
            self.mtime = None
            raw = b''
        try:
            content = raw.decode('utf-8-sig')
        except UnicodeDecodeError as e:
            # saved in another encoding (a Windows editor's cp1252): reading it as UTF-8 raised in the constructor
            # and the service restarted in a loop with a dead display. Read on, the broken characters replaced,
            # and say how to fix it
            log.warning('%s is not UTF-8 (%s): texts with umlauts or other special characters come out wrong -- '
                        'save the file as UTF-8', self.path, e)
            content = raw.decode('utf-8', 'replace')
        before = self.overrides
        self.overrides, self.problems = parse(content, self.msg, self.langs)
        for p in self.problems[:20]:
            log.warning('%s: %s', self.path, p)
        n = sum(len(v) for v in self.overrides.values())
        if n or before:
            log.info('%s: %d own texts', self.path, n)
        return self.overrides != before

    def export(self, path=None):
        """write the full list to path (default: the override file when it does not exist yet, else
        <name>.all.cfg next to it) -> the path written"""
        if path is None:
            path = self.path if not os.path.exists(self.path) else self.path[:-4] + '.all.cfg'
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(template(self.msg, self.langs, self.overrides))
        os.replace(tmp, path)
        return path
