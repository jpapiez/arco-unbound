# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The "Command refused" notice shows the whole reason (2026-12-13): it was cut at 120 characters, and a failed
colour change ended in "... check the cutt" with the sentence saying what to do gone."""
import unittest

from arcoscreen import ownams, textfit

LONG = ('arco_ams: RESUME: the change to slot 2 failed again (the toolhead still sees filament 5 s after the cut - '
        'check the cutter) - still paused. Put filament into slot 2 and resume, or change to another slot by hand '
        '(T<n>) first')


class RefusalText(unittest.TestCase):

    def test_the_driver_prefix_goes_and_the_cutter_stays_whole(self):
        t = ownams.refusal_text(RuntimeError(LONG))
        self.assertFalse(t.startswith('arco_ams'))
        self.assertTrue(t.startswith('The change to slot 2 failed again'))
        self.assertIn('check the cutter', t.replace('\r', ' '))

    def test_it_fits_the_confirm_body(self):
        lines = ownams.refusal_text(RuntimeError(LONG)).split('\r')
        self.assertLessEqual(len(lines), ownams.CONFIRM_LINES)
        for line in lines:
            self.assertLessEqual(textfit.width(textfit.DEFAULT_FONT, line), ownams.CONFIRM_W)

    def test_too_long_ends_with_an_ellipsis_not_inside_a_word(self):
        t = ownams.refusal_text(RuntimeError(LONG * 3))
        self.assertTrue(t.endswith(textfit.ELLIPSIS))
        self.assertLessEqual(len(t.split('\r')), ownams.CONFIRM_LINES)

    def test_other_errors_keep_their_text(self):
        self.assertEqual(ownams.refusal_text(RuntimeError('Klipper not ready')), 'Klipper not ready')


if __name__ == '__main__':
    unittest.main()
