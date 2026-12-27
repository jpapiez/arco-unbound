"""The material buttons as the question for an AMS slot shows them: without what the AMS cannot feed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from arcoscreen import ownams                    # noqa: E402


class TestAmsChoices(unittest.TestCase):
    def test_the_defaults_lose_tpu_and_nothing_else(self):
        self.assertEqual(ownams.ams_choices(ownams.TEMP_CHOICES),
                         [(230, 'PLA'), (250, 'PETG'), (270, 'ABS · ASA · PA')])

    def test_the_list_itself_keeps_it_for_the_filament_page(self):
        self.assertIn('TPU', dict(ownams.TEMP_CHOICES)[230])
        self.assertIn('230 = PLA · TPU', ownams.TEMP_FILE_TEXT)

    def test_an_owners_own_spelling(self):
        got = ownams.ams_choices([(225, 'PLA / tpu'), (230, 'TPU · PLA · Silk'), (240, 'TPU95A')])
        self.assertEqual(got, [(225, 'PLA'), (230, 'PLA · Silk'), (240, 'TPU95A')])   # only the bare name counts

    def test_a_button_that_names_nothing_else_keeps_its_text(self):
        self.assertEqual(ownams.ams_choices([(230, 'TPU'), (250, 'PETG')]), [(230, 'TPU'), (250, 'PETG')])


if __name__ == '__main__':
    unittest.main()
