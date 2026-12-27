"""The Theme Painter (web/theme-painter/): the same rules as arcoscreen/lookfile.py, and the lines
scripts/setup-theme-painter.sh puts into the nginx sites."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arcoscreen import lookfile, ownlook, ownwebui                                                       # noqa: E402
from tools import gen_web_look                                                                 # noqa: E402

WEB = os.path.join(ROOT, 'web', 'theme-painter')
NODE = shutil.which('node')
SITE = """server {
    listen 81;
    root /home/mks/mainsail;
    server_name _;
    location / {
        try_files $uri $uri/ /index.html;
    }

    location = /index.html {
        add_header Cache-Control "no-store";
    }
    location ~ ^/(printer|api|access|machine|server)/ {
        proxy_pass http://apiserver$request_uri;
    }
}
"""


def read(name):
    with open(os.path.join(WEB, name), encoding='utf-8') as f:
        return f.read()


def js(code):
    run = ('globalThis.window=globalThis;const fs=require("fs");for(const f of ["look","colours"])'
           '(0,eval)(fs.readFileSync(%s+"/"+f+".js","utf8"));const C=ArcoColours,L=ARCO_LOOK;'
           % json.dumps(WEB.replace(os.sep, '/')))
    out = subprocess.run([NODE, '-e', run + code], capture_output=True, check=True)
    return json.loads(out.stdout.decode('utf-8'))


LANGS = ('en', 'de', 'zh_hans', 'zh_hant', 'fr', 'es')


def pages(lang='en'):
    return json.loads(read('pages.%s.js' % lang).split('= ', 1)[1].rstrip(';\n'))


class PageTest(unittest.TestCase):
    def test_look_js_is_up_to_date(self):
        self.assertEqual(read('look.js'), gen_web_look.render(), 'run tools/gen_web_look.py')

    def test_every_menu_key_is_on_a_page_of_every_design(self):
        """and the display project knew every colour when it wrote the pages"""
        for lang in LANGS:
            self.every_key(pages(lang))

    def every_key(self, data):
        self.assertEqual(set(data['labels']), set(lookfile.TILES))
        self.assertEqual(set(data['designs']), set(lookfile.DESIGNS))
        for name, sizes in data['designs'].items():
            d = lookfile.DESIGNS[name]
            self.assertEqual(set(sizes), set(lookfile.SIZES) if d['sizes'] else {'normal'})
            for size in sizes.values():
                used = {o[8] if o[0] == 't' else o[-1] for p in size.values() for o in p['draw'] + p['down'] if o[0] != 'p'}
                names = {u for u in used if u[0] != '#'}
                self.assertLessEqual(names, set(d['look']().values()), name)
                for i in range(len(lookfile.TILES)):
                    self.assertIn('%sg%02d' % (d['prefix'] or 'c_', i), names, name)

    def test_every_character_of_the_pages_is_in_the_picture(self):
        for lang in LANGS:
            self.every_character(pages(lang))

    def every_character(self, data):
        for sizes in data['designs'].values():
            for size in sizes.values():
                for page in size.values():
                    for o in page['draw'] + page['down']:
                        if o[0] == 't':
                            self.assertLessEqual(set(o[9]) - {' '}, set(data['fonts'][str(o[1])]), o)

    def test_every_entry_of_a_file_can_be_reached(self):
        """each colour of each design stands in the list of what can be clicked"""
        text = read('page.js')
        for name, d in lookfile.DESIGNS.items():
            for section in d['keys'].values():
                for var in section.values():
                    self.assertIn("'%s']" % var, text, name)

    def test_files_of_the_page_exist(self):
        for name in re.findall(r'(?:src|href)="([^"]+)"', read('theme_painter.html')):
            self.assertTrue(os.path.isfile(os.path.join(WEB, name)), name)

    def test_nothing_from_other_servers(self):
        for name in os.listdir(WEB):
            self.assertNotRegex(read(name), r'https?://', name)

    def test_popup_waits_for_the_line_of_the_macro(self):
        self.assertIn('%sopen' % ownlook.LOOK_TRIGGER, read('popup.js'))
        self.assertNotIn('open', lookfile.DESIGNS)               # the display must not take it for a design

    @unittest.skipIf(NODE is None, 'node missing')
    def test_every_word_in_every_language(self):
        page, sheet = read('page.js'), read('theme_painter.html')
        used = set(re.findall(r"\b[tT]\('([^']+)'", page)) | set(re.findall(r'data-(?:t|label)="([^"]+)"', sheet))
        used |= set(lookfile.SIZES)
        words = js('(0,eval)(fs.readFileSync(%s,"utf8"));console.log(JSON.stringify(ArcoWords.words))'
                   % json.dumps(os.path.join(WEB, 'words.js').replace(os.sep, '/')))
        self.assertEqual(used, set(words))
        for key, row in words.items():
            self.assertEqual(len(row), len(LANGS) - 1, key)
            for text in row:
                self.assertTrue(text)
                self.assertEqual(text.count('%s'), key.count('%s'), text)

    @unittest.skipIf(NODE is None, 'node missing')
    def test_follows_the_language_of_mainsail_and_fluidd(self):
        '''the codes the display writes there (ownwebui.py) lead to the display's own language'''
        codes = [(c, lang) for _, m in ownwebui.WEBUI_LANGS.values() for lang, c in m.items()]
        got = js('(0,eval)(fs.readFileSync(%s,"utf8"));console.log(JSON.stringify(%s.map(ArcoWords.known)))' % (
            json.dumps(os.path.join(WEB, 'words.js').replace(os.sep, '/')), json.dumps([c for c, _ in codes] + ['pt', 'de-AT'])))
        self.assertEqual(got, [lang for _, lang in codes] + ['en', 'de'])

    @unittest.skipIf(NODE is None, 'node missing')
    def test_the_part_on_the_bed_goes_on_in_the_next_row(self):
        """since display 0.7.6 it comes as characters that wrap at the edge of their field; in one line only a few blue dots
        were left of it"""
        got = js('''
            globalThis.window = globalThis;
            globalThis.ImageData = function (w, h) { this.width = w; this.height = h; this.data = new Uint8ClampedArray(w * h * 4); };
            globalThis.Image = function () { this.width = 8; this.height = 8; setTimeout(() => this.onload(), 0); };
            globalThis.document = {createElement: () => ({getContext: () => ({drawImage() {},
                getImageData: () => ({width: 8, height: 8, data: new Uint8ClampedArray(256).fill(255)})})})};
            (0, eval)(fs.readFileSync(%s, "utf8"));
            const page = {draw: [['t', 36, 10, 20, 10, 20, 8, 6, '#ffffff', 'aaa']]};
            ArcoPicture.ready({glyphs: '', line: '', fonts: {36: {a: [0, 0, 4, 3, 4, 0]}}}).then(() => {
                const d = ArcoPicture.draw(page, {}, () => 0).image.data, on = [];
                for (let k = 0; k < d.length; k += 4) { if (d[k]) { on.push([k / 4 %% 800, Math.floor(k / 3200)]); } }
                console.log(JSON.stringify(on));
            });''' % json.dumps(os.path.join(WEB, 'picture.js').replace(os.sep, '/')))
        want = [[x, y] for y in range(20, 23) for x in range(10, 18)] + [[x, y] for y in range(23, 26) for x in range(10, 14)]
        self.assertEqual(got, want)

    @unittest.skipIf(NODE is None, 'node missing')
    def test_same_file_as_the_printer_writes(self):
        got = js('const o={};for(const d in L.designs){o[d]={};for(const k in L.designs[d].sets)'
                 'o[d][k]=C.template(L.designs[d].sets[k])}console.log(JSON.stringify(o))')
        self.assertEqual(got, {d: {k: lookfile.template(v) for k, v in s.items()} for d, s in lookfile.READY.items()})

    @unittest.skipIf(NODE is None, 'node missing')
    def test_same_colours_as_the_display_gets(self):
        got = js('const o={};for(const d in L.designs){o[d]={};for(const k in L.designs[d].sets)'
                 'o[d][k]=C.values(L.designs[d].sets[k])}console.log(JSON.stringify(o))')
        for d, sets in lookfile.READY.items():
            for k, look in sets.items():
                want = {n: v for n, v in look.values().items() if n != 'c_fs'}
                self.assertEqual({n: lookfile.rgb565(v) for n, v in got[d][k].items()}, want, (d, k))

    @unittest.skipIf(NODE is None, 'node missing')
    def test_reads_like_the_printer(self):
        text = ('\ufeff[look]\nbutton_text = Large ; note\n[bars]\nshow=no\n; line\n[areas]\nleft: #ABCDEF\n[text]\n'
                'left = #000000\nleft_muted = #101010\n[tiles]\nmove = #101820, #ffffff\nfans = #ffffff\n')
        got = js('const r=C.parse(%s,"flexit");console.log(JSON.stringify([r.bad,C.template(r.look)]))' % json.dumps(text))
        look, bad = lookfile.parse(text.lstrip('\ufeff'))
        self.assertEqual(got[0], [])
        self.assertTrue(all('hard to read' in b for b in bad), bad)      # the card is dark: both complain about it
        self.assertIn('move         = #101820, #ffffff', got[1])
        self.assertIn('fans         = #ffffff, %s' % lookfile.STANDARD['c_sk'], got[1])
        self.assertIn('left         = #abcdef', got[1])

    @unittest.skipIf(NODE is None, 'node missing')
    def test_reads_the_other_designs_like_the_printer(self):
        for design in ('unbound', 'graphite'):
            text = '[areas]\nkey = #204060\n[text]\nsymbol = #ffee00\n[tiles]\nmove = #204060\nfans = #103050, #ffffff, #ff0000\n'
            got = js('const r=C.parse(%s,"%s");console.log(JSON.stringify([r.bad,C.template(r.look)]))' % (json.dumps(text), design))
            look, bad = lookfile.parse(text, design)
            self.assertEqual((got[0], bad), ([], []))
            self.assertEqual(got[1], lookfile.template(look))

    @unittest.skipIf(NODE is None, 'node missing')
    def test_same_verdict_on_readability(self):
        edits = [('flexit', e) for e in ('[text]\nleft = #333333\n', '[tiles]\nmove = #808080, #909090\n',
                 '[bars]\nnozzle = #ffee00\n', '[bars]\nshow = no\nnozzle = #ffee00\n', '[areas]\npressed = #101010\n')]
        edits += [(d, e) for d in ('unbound', 'graphite') for e in (
                 '[text]\nnormal = #333333\n', '[tiles]\nmove = #808080, #909090\n', '[tiles]\nprint = #ff8000, #ffffff\n',
                 '[areas]\nmain_action = #fff0e0\n', '[text]\nmuted = #606060\n')]
        got = js('console.log(JSON.stringify(%s.map(e=>C.problems(C.parse(e[1],e[0]).look).length)))' % json.dumps(edits))
        for (design, edit), n in zip(edits, got):
            self.assertEqual(n, len(lookfile.parse(edit, design)[1]), (design, edit))

    @unittest.skipIf(NODE is None, 'node missing')
    def test_a_line_with_a_mistake_does_not_lose_the_rest(self):
        r = js('console.log(JSON.stringify(C.parse("[areas]\\nleft = blue\\nright = #eeeeee\\n[nope]\\na = b","flexit")))')
        self.assertEqual(len(r['bad']), 2)
        self.assertEqual(r['look']['colours']['c_zr'], '#eeeeee')
        self.assertEqual(js('console.log(C.parse("[look]\\nbutton_text = large\\n[bars]\\nshow = no","unbound").bad.length)'), 2)


@unittest.skipIf(os.name == 'nt' or not shutil.which('bash'), 'needs a Linux shell')
class SiteTest(unittest.TestCase):
    def setUp(self):
        self.ng = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.ng)
        os.mkdir(os.path.join(self.ng, 'sites-available'))
        for name in ('mainsail', 'fluidd'):
            self.write(name, SITE)
        self.logs = os.path.join(self.ng, 'log')
        os.mkdir(self.logs)
        self.verdict('exit 0')

    def verdict(self, line):
        self.bin = os.path.join(self.ng, 'nginx')
        with open(self.bin, 'w') as f:
            f.write('#!/bin/sh\n%s\n' % line)
        os.chmod(self.bin, 0o755)

    def path(self, name):
        return os.path.join(self.ng, 'sites-available', name)

    def write(self, name, text):
        with open(self.path(name), 'w') as f:
            f.write(text)

    def site(self, name='mainsail'):
        with open(self.path(name)) as f:
            return f.read()

    def run_it(self, *args):
        return subprocess.run(['bash', os.path.join(ROOT, 'scripts', 'setup-theme-painter.sh')] + list(args),
                              env=dict(os.environ, ARCO_NGINX_DIR=self.ng, ARCO_NGINX_BIN=self.bin,
                                       ARCO_NGINX_LOG=self.logs),
                              capture_output=True, text=True)

    def test_twice_is_once_and_remove_gives_the_site_back(self):
        self.assertEqual(self.run_it().returncode, 0)
        once = self.site()
        self.assertEqual(once.count('include '), 2)
        inside = once[once.index('location = /index.html'):]
        self.assertIn('arco-theme-painter-index.conf', inside[:inside.index('}')])
        self.assertIn('unchanged', self.run_it().stdout)
        self.assertEqual(self.site(), once)
        self.assertEqual(self.site('fluidd'), once)
        self.run_it('remove')
        self.assertEqual(self.site(), SITE)
        self.assertEqual(os.listdir(os.path.join(self.ng, 'snippets')), [])

    def test_the_page_of_an_older_kit_goes(self):
        snippets = os.path.join(self.ng, 'snippets')
        os.mkdir(snippets)
        lines = []
        for name in ('arco-flexit.conf', 'arco-flexit-index.conf'):
            lines.append('include %s;' % os.path.join(snippets, name))
            with open(os.path.join(snippets, name), 'w') as f:
                f.write('# old\n')
        old = SITE.replace('server_name _;\n', 'server_name _;\n    %s\n' % lines[0]).replace(
            'index.html {\n', 'index.html {\n        %s\n' % lines[1])
        self.write('mainsail', old)
        self.assertEqual(self.run_it().returncode, 0)
        self.assertNotIn('flexit', self.site())
        self.assertEqual(self.site(), self.site('fluidd'))
        self.assertEqual(sorted(os.listdir(snippets)), ['arco-theme-painter-index.conf', 'arco-theme-painter.conf'])

    def test_rejected_change_is_taken_back(self):
        self.verdict('grep -q arco-theme-painter %s && { echo "[emerg] no"; exit 1; } || exit 0' % self.path('mainsail'))
        r = self.run_it()
        self.assertEqual(r.returncode, 1)
        self.assertIn('[emerg] no', r.stdout)
        self.assertEqual(self.site(), SITE)
        self.assertEqual(self.site('fluidd'), SITE)

    def test_works_without_a_log_folder(self):
        """while the image is built nginx has never run: its check fails without /var/log/nginx (2026-12-25)"""
        os.rmdir(self.logs)
        self.verdict('[ -d %s ]' % self.logs)
        self.assertEqual(self.run_it().returncode, 0)
        self.assertEqual(self.site().count('include '), 2)
        self.assertFalse(os.path.exists(self.logs))

    def test_broken_before_or_unknown_site_is_left_alone(self):
        self.verdict('exit 1')
        self.assertEqual(self.run_it().returncode, 1)
        self.assertEqual(self.site(), SITE)
        self.verdict('exit 0')
        self.write('mainsail', SITE + SITE)
        self.assertIn('left alone', self.run_it().stdout)
        self.assertEqual(self.site(), SITE + SITE)


if __name__ == '__main__':
    unittest.main()
