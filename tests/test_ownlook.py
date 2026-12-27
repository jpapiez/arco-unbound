"""The design "Flexit" (arcoscreen/ownlook.py): what the host writes for the picture pages, turned into what Flexit's
own pages on the panel understand; the colours sent, the colour file, the way in and out of the design."""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arcoscreen import fontmetrics, lookfile, own_hmi, ownlook, ownpanel, ownsaver, panel, textfit, tjc   # noqa: E402

P = own_hmi.PICTURES
CHECK = P['maint_base']
MARK = P['colours'][ownlook.THEME]


class NoMoonraker(object):
    def __init__(self, *_):
        pass

    async def call(self, *_, **__):
        return {}


class Settings(dict):
    def set(self, k, v):
        self[k] = v


class Base(unittest.TestCase):
    def screen(self, theme=2, content=None):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'arcoscreen_flexit.cfg')
        if content is not None:
            with open(self.path, 'w', encoding='utf-8') as f:
                f.write(content)
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close)
        p = panel.Panel(lambda b: None, own_hmi.OBJECTS, own_hmi.PAGES)
        s = ownpanel.OwnScreen(p, NoMoonraker, light=False, settings=Settings(theme=theme, lang='en'),
                               texts_file=os.path.join(self.dir, 'none.cfg'), look_dir=self.dir)
        s.notes = []
        s.spawn = lambda coro: coro.close()
        s.panel_fw = '0.7.0'
        self.said = []
        s.texts_reply = self.reply
        return s

    async def reply(self, note):
        pass

    def out(self, s):
        got = []
        while not s.panel.queue.empty():
            got.append(s.panel.queue.get_nowait())
        return got


class EdgeTouch(Base):
    """the left keys answer up to the frame, also where the component of the panel is smaller than the key (2026-12-27)"""
    def tap(self, s, x, y, page_after=None):
        s.on_frame(tjc.Frame('xy', b'', x=x, y=y, pressed=True))
        if page_after:
            s.panel.current_page = page_after
        s.on_frame(tjc.Frame('xy', b'', x=x, y=y, pressed=False))
        return [str(c) for c in self.out(s) if str(c).startswith('click b_')]

    def test_every_design(self):
        for theme, inside in ((0, 30), (1, 30), (2, 7)):
            s = self.screen(theme)
            s.panel_fw = '0.7.9'
            s.panel.current_page = 'settings'
            s.saver = s.locked = False
            for y, key in ((100, 'b_back'), (200, 'b_home'), (310, 'b_estop'), (420, 'b_light')):
                self.assertEqual(self.tap(s, 1, y), ['click %s,1' % key, 'click %s,0' % key], theme)
                self.assertEqual(self.tap(s, inside, y), [], theme)                       # the panel did it already
            self.assertEqual(self.tap(s, 1, 200, 'home'), ['click b_home,1'])             # another page came meanwhile
            s.panel.current_page = 'settings'
            self.assertEqual(self.tap(s, 300, 30), [])
            s.locked = True
            self.assertEqual(self.tap(s, 1, 200), [])

    def test_a_display_of_pictures_keeps_to_itself(self):
        s = self.screen(0)
        s.panel_fw = '0.7.0'
        s.panel.current_page = 'settings'
        self.assertEqual(self.tap(s, 1, 200), [])


class TranslatorTest(Base):
    def setUp(self):
        self.t = ownlook.Translator()

    def test_pages_and_names(self):
        self.assertEqual(self.t('page home', None), ['page c_home'])
        for same in ('page saver', 'page boot', 'page boot.va_back.val', 'sendme', 'dim=80', 'boot.va_act.val=2',
                     'saver.p_worm.pic=515', 'c_zl=1234'):
            self.assertEqual(self.t(same, 'home'), [same])
        self.assertEqual(self.t('kbd.va_cmp.val=temps.t_nv.id', 'temps'), ['c_kbd.va_cmp.val=c_temps.t_nv.id'])
        n = ownlook.FLEXIT['first_page'] + ownlook.PAGES.index('temps')
        self.assertEqual(self.t('kbd.va_pg.val=%d' % own_hmi.PAGES['temps'], 'temps'), ['c_kbd.va_pg.val=%d' % n])
        self.assertEqual(self.t('t_ltitle.txt="see home.b_print.txt"', 'list'), ['t_ltitle.txt="see home.b_print.txt"'])

    def test_every_page_but_two_has_a_twin_with_the_same_components(self):
        self.assertEqual(set(own_hmi.PAGES) - set(ownlook.PAGES), {'boot', 'saver'})
        for page, objs in own_hmi.OBJECTS.items():
            if page in ownlook.PAGES:
                have = set(ownlook.FLEXIT['objects'][page])
                missing = {o for o, m in objs.items() if m[1] in ('text', 'button') and o not in have}
                missing -= {'t_time', 'b_t0', 'b_t1', 'b_t2'}        # the clock (home only) and the design keys: the panel's own
                if page == 'home':                                   # drawn as fields by ownbig.py
                    missing -= {'t_noz', 't_bed', 't_cham', 't_noams'}
                if page == 'printing':
                    missing -= {'t_file', 't_pct', 't_state', 't_i1', 't_i2', 't_i3', 't_i4', 't_i5'}
                self.assertEqual(missing, set(), page)

    def test_pictures_become_symbols(self):
        self.assertEqual(self.t('p_wifi.pic=%d' % P['icons']['wifi_3'], 'home'),
                         ['p_wifi.txt="%s"' % ownlook.small_symbol('wifi_3')])
        on = self.t('maint.p_chk1.pic=%d' % (CHECK + 9), 'maint')
        off = self.t('p_chk1.pic=%d' % (CHECK + 8), 'maint')
        self.assertEqual(on, ['c_maint.p_chk1.txt="%s"' % ownlook.symbol('chk_on').replace('\r', '\\r')])
        self.assertNotEqual(on[0].split('=')[1], off[0].split('=')[1])
        photo = 'p_photo.pic=%d' % P['mcu_photo_base']
        self.assertEqual(self.t(photo, 'mcuhelp'), [photo])

    def test_a_chosen_key(self):
        self.assertEqual(self.t('b_st2.picc=b_st2.picc2', 'move'), ['b_st2.bco=c_ha', 'b_st2.pco=c_sh'])
        self.assertEqual(self.t('b_st2.picc=move.pic', 'move'), ['b_st2.bco=c_ka', 'b_st2.pco=c_sk'])
        self.assertEqual(self.t('b_st2.pco=%d' % MARK['on'], 'move'), [])          # said by picc already
        self.assertEqual(self.t('b_acut.pco=%d' % MARK['accent_hi'], 'calib'), ['b_acut.bco=c_ha', 'b_acut.pco=c_sh'])
        self.assertEqual(self.t('b_light.picc=336', 'home'), ['b_light.bco=c_ha', 'b_light.pco=c_sh'])

    def test_colours_follow_the_ground(self):
        self.assertEqual(self.t('t_step.pco=%d' % MARK['muted'], 'update'), ['t_step.pco=c_sr'])
        self.assertEqual(self.t('fill 1,2,3,4,%d' % MARK['card'], 'confirm'), ['fill 1,2,3,4,c_zr'])
        self.assertEqual(self.t('fill 1,2,3,4,%d' % MARK['card'], 'job'), ['fill 1,2,3,4,c_fe'])
        self.assertEqual(self.t('fill 400,2,3,4,%d' % MARK['bar'], 'home'), ['fill 400,2,3,4,c_zr'])
        self.assertEqual(self.t('fill 100,2,3,4,%d' % MARK['bar'], 'home'), ['fill 100,2,3,4,c_zl'])
        self.assertEqual(self.t('fill 1,2,3,4,63488', 'job'), ['fill 1,2,3,4,63488'])
        text = 'xstr 1,2,3,4,4,%d,0,1,1,3,"a,%d,b"' % (MARK['text'], MARK['text'])
        self.assertEqual(self.t(text, 'job'), ['xstr 1,2,3,4,4,c_sl,0,1,1,3,"a,%d,b"' % MARK['text']])

    def test_no_mark_reaches_the_panel(self):
        for key, mark in MARK.items():
            for page in ownlook.PAGES:
                for cmd in ('fill 1,2,3,4,%d', 'line 400,2,3,4,%d', 'cirs 1,2,3,%d', 'xstr 1,2,3,4,4,%d,0,1,1,3,"x"',
                            't_title.pco=%d', 'b_home.pco=%d'):
                    for got in self.t(cmd % mark, page):
                        self.assertNotIn(str(mark), got, (key, page))

    def test_bookworm(self):
        self.assertEqual(len(self.t('p_worm.pic=%d' % P['worker_base'], 'confirm')), 1)      # not shown yet
        shown = self.t('vis p_worm,1', 'confirm')
        self.assertTrue(shown[0].startswith('fill ') and len(shown) > 5)
        level = self.t('p_worm.pic=%d' % (P['level_base'] + 4), 'confirm')                    # another one, while shown
        self.assertNotEqual(level, shown)
        self.assertEqual(len(self.t('vis p_worm,0', 'confirm')), 1)
        for pose in ('work', 'think', 'idea', 'level0', 'level1', 'level2', 'level3', 'level4'):
            self.assertIn(pose, ownlook.FLEXIT['worm']['poses'])


class LabelTest(unittest.TestCase):
    def test_sizes(self):
        got = {s: ownlook.label('Reset', None, 200, 58, 4, s) for s in lookfile.SIZES}
        self.assertEqual({t for t, _ in got.values()}, {'Reset'})
        h = [fontmetrics.HEIGHTS[got[s][1]] for s in lookfile.SIZES]
        self.assertEqual(h, sorted(h))
        self.assertLess(h[0], h[2])

    def test_too_long_becomes_smaller_then_cut(self):
        _, font = ownlook.label('Speichern und schließen', None, 200, 58, 4, 'large')
        self.assertLess(fontmetrics.HEIGHTS[font], fontmetrics.HEIGHTS[21])
        text, font = ownlook.label('ein viel zu langer eigener Text für diese Taste', None, 120, 58, 4, 'normal')
        self.assertTrue(text.endswith('…'))
        self.assertLessEqual(textfit.width(font, text), 120)

    def test_symbol_and_text(self):
        text, font = ownlook.label(' \r \r \r \rPrint', 'layers', 136, 206, 0, 'normal')
        self.assertTrue(text.endswith('   Print') and font is None)       # the panel's own font, the same on all six keys
        text, font = ownlook.label('Druckaufträge', 'layers', 136, 206, 0, 'large')
        self.assertIn(font, (18, 20))                                     # a longer text of one's own: smaller
        text, _ = ownlook.label('Pause', 'pause', 254, 112, 4, 'normal')
        self.assertEqual(text.count('\r'), 2)
        for t in ('暂停', 'Zażółć', 'Пауза'):                            # nothing may vanish: a font that holds it
            text, font = ownlook.label(t, 'pause', 254, 112, 4, 'large')
            self.assertTrue(textfit.holds(font, t) or font == textfit.DEFAULT_FONT, t)

    def test_every_own_label_fits_in_every_size(self):
        """the host's texts for keys, in all languages"""
        keys = {'console.b_krst': 'con_krst', 'console.b_frst': 'con_frst', 'confirm.b_yes': 'cf_yes',
                'confirm.b_no': 'cf_no', 'view.b_va': 'v_save', 'view.b_vb': 'v_close', 'progress.b_hide': 'lvl_hide',
                'files.b_loc': 'f_loc', 'home.b_print': 'home_print', 'printing.b_pause': 'pr_pause',
                'calib.b_acut': 'ap_cut', 'calib.b_apurge': 'ap_purge'}
        for target, key in keys.items():
            page, obj = target.split('.')
            _, w, h, _, _, font, icon = ownlook.FLEXIT['objects'][page][obj]
            for words in ownpanel.MSG[key]:
                for size in lookfile.SIZES:
                    text, f = ownlook.label(words, icon, w, h, font, size)
                    self.assertNotIn('…', text, (target, words, size))
                    self.assertLessEqual(max(textfit.width(f, x) for x in text.split('\r')), w, (target, words, size))


class LookTest(Base):
    def test_the_other_designs_are_untouched(self):
        s = self.screen(theme=1)
        s.panel.goto('home')
        out = self.out(s)
        self.assertIn('page home', out)
        self.assertFalse([c for c in out if 'c_' in c.replace('va_c_', '') and not c.startswith('home.')][:1])

    def test_design_chosen_on_the_display(self):
        s = self.screen(theme=0)
        s.panel.page_detected(own_hmi.PAGES['theme'])
        self.out(s)
        s.handle('theme:2')
        out = self.out(s)
        self.assertTrue(s.flexit)
        self.assertTrue(os.path.exists(self.path))                       # a file to edit
        self.assertEqual([c for c in out if c in set(s.look.look.commands())], s.look.look.commands())
        self.assertIn('page c_theme', out)
        self.assertLess(out.index(s.look.look.commands()[-1]), out.index('page c_theme'))
        s.handle('theme:0')
        self.assertIn('page theme', self.out(s))

    def test_page_numbers_of_the_new_pages(self):
        s = self.screen()
        s.panel.page_detected(ownlook.FLEXIT['first_page'] + ownlook.PAGES.index('settings'))
        self.assertEqual(s.panel.current_page, 'settings')

    def test_colours_again_after_a_restart_of_the_panel(self):
        s = self.screen()
        self.out(s)
        s.theme_from_panel(2)
        self.assertIn('c_zl=%d' % s.look.look.values()['c_zl'], self.out(s))
        s.theme_from_panel(0)                                            # an older display, or its memory was cleared
        self.assertEqual(s.theme, 0)

    def test_new_file_and_bad_file(self):
        s = self.screen(content='[areas]\nleft = #000000\n')
        self.assertEqual(s.look.problems, [])
        s.panel.goto('home')
        self.out(s)
        with open(self.path, 'w') as f:
            f.write('[areas]\nleft = blue\n')
        self.assertTrue(s.look.changed())
        s.look_reload()
        out = self.out(s)
        self.assertIn('c_zl=%d' % lookfile.rgb565(lookfile.STANDARD['c_zl']), out)
        self.assertIn('page c_home', out)
        self.assertIn('built-in colours', s.look_note(s.look))

    def test_sets_by_macro_keep_the_old_file(self):
        s = self.screen(content='[areas]\nleft = #000000\n')
        s.look_command('flexit graphite')
        self.assertEqual(s.look.look, lookfile.SETS['graphite'])
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'arcoscreen_flexit.old1.cfg')))
        for nonsense in ('flexit nonsense', 'nonsense', 'open', 'open flexit', 'unbound', ''):
            s.look_command(nonsense)
            self.assertEqual((s.theme, s.look.look), (2, lookfile.SETS['graphite']), nonsense)
        self.out(s)
        s.look_command('unbound grey')                                   # another design: written, nothing on the panel
        self.assertEqual(s.looks[0].look, lookfile.READY['unbound']['grey'])
        self.assertEqual(self.out(s), [])

    def test_the_macro_switches_the_display_to_a_design(self):
        s = self.screen(theme=2)
        s.panel_fw = '0.7.5'
        s.panel.goto('home')
        self.out(s)
        s.look_command('graphite show')
        out = self.out(s)
        self.assertEqual(s.theme, 1)
        self.assertIn('boot.va_theme.val=1', out)
        self.assertIn('page home', out)
        self.assertLess(out.index('g_bg=%d' % s.look.look.values()['g_bg']), out.index('page home'))
        s.look_command('graphite show')                                  # shown already
        self.assertEqual(self.out(s), [])

    def test_a_display_of_pictures_gets_no_colours(self):
        s = self.screen(theme=1)
        s.look_reload()
        self.assertEqual([c for c in self.out(s) if c.startswith('g_')], [])
        self.assertIn('need display firmware', s.look_note(s.look))

    def test_a_dialog_is_not_opened_again(self):
        s = self.screen()
        s.confirm('t', 'b')
        self.out(s)
        s.look_applied()
        self.assertFalse([c for c in self.out(s) if c.startswith('page ')])

    def test_bookworm_again_after_the_page_is_built(self):
        s = self.screen()
        s.confirm('t', 'b', worm='think')
        s.panel.page_detected(ownlook.FLEXIT['first_page'] + ownlook.PAGES.index('confirm'))
        self.out(s)
        s.look_worm(s.confirm_seq - 1)                                     # an older question
        self.assertEqual(self.out(s), [])
        s.look_worm(s.confirm_seq)
        self.assertGreater(len(self.out(s)), 5)

    def test_bars(self):
        s = self.screen()
        s.state.update(extruder={'temperature': 175.0, 'target': 350}, heater_bed={'temperature': 70.0, 'target': 0})
        s.panel.goto('home')
        out = self.out(s)
        self.assertIn('j_noz.val=50', out)
        self.assertIn('vis k_noz,1', out)
        self.assertIn('vis k_bed,0', out)
        s.render_bars()
        self.assertEqual(self.out(s), [])                                 # nothing new, nothing sent

    def test_saver(self):
        s = self.screen()
        s.panel.goto('theme')
        out = self.out(s)
        self.assertTrue([c for c in out if c.startswith('fill 80,386,460,86,c_ka')])
        self.assertTrue(s.saver_pick_hit(300, 460))
        s.state['print_stats'] = {'state': 'printing'}
        s.panel.goto('saver')
        self.assertTrue([c for c in self.out(s) if c.endswith('p_worm.pic=%d' % P['saver']['work_full'])])


if __name__ == '__main__':
    unittest.main()
