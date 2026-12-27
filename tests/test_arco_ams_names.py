"""arco_ams status frame: the decoded keys (own descriptive names for the fields nothing outside the driver reads)."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from arco_ams import frames, state             # noqa: E402

RENAMED = {'info_flag': 'magic', 'end_dev_id': 'last_unit', 'target_dev_id': 'target_unit', 'others': 'byte5',
           'reserve': 'spare_bits', 'any_motor_running': 'motor_running'}


def frame(bits0):
    return struct.pack('<BBbbbBBBII', frames.FRAME_MAGIC, 2, 3, -1, 1, 0x5a, bits0, 0x21, 0b0101, 0b1000)


class TestStatusKeys(unittest.TestCase):
    def test_decoded_fields(self):
        st = frames.parse_status_frame(frame(0b10100110))
        self.assertEqual((st['magic'], st['dev_id'], st['last_unit'], st['active_dev_id'], st['target_unit'],
                          st['byte5']), (0x52, 2, 3, -1, 1, 0x5a))
        self.assertEqual(st['dev_mode'], 2)
        self.assertTrue(st['motor_running'])
        self.assertFalse(st['cache_empty'])
        self.assertFalse(st['cache_full'])
        self.assertTrue(st['cache_exist'])
        self.assertEqual(st['spare_bits'], 2)
        self.assertEqual((st['mc_state'], st['ma_state']), (1, 2))
        self.assertEqual((st['entry_channels'], st['park_channels']), ([1, 3], [4]))

    def test_old_names_are_gone(self):
        st = frames.parse_status_frame(frame(0))
        for old, new in RENAMED.items():
            self.assertNotIn(old, st)
            self.assertIn(new, st)

    def test_status_line_keys_unchanged(self):
        # the P114 line is an interface; none of the renamed keys was ever part of it
        self.assertEqual(state.P114_KEYS, ('dev_id', 'active_dev_id', 'dev_mode', 'cache_empty', 'cache_full',
                                           'cache_exist', 'mc_state', 'ma_state', 'entry_state', 'park_state'))
        self.assertFalse(set(RENAMED) & set(state.P114_KEYS))


if __name__ == '__main__':
    unittest.main()
