"""tftflash.flash picks the upload rate: 230400 first, 115200 at once when that fails and on this printer from then on
(2026-11-15). The serial part itself (_upload) is replaced here; only the choice of rate is tested."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from arcoscreen import tftflash


class UploadRate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.mark = os.path.join(self.tmp, '.arco-unbound', 'display-flash.safe-baud')
        self.tries, self.fail_at = [], set()
        patches = [mock.patch.object(tftflash, 'SAFE_MARK', self.mark),
                   mock.patch.object(tftflash, 'termios', object()),       # tests may run where termios is missing
                   mock.patch.object(tftflash, '_upload', self.upload)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def upload(self, port, path, progress, baud):
        self.tries.append(baud)
        # while the upload runs, the mark already says "safe": a frozen host never gets to clear it
        self.marked_during = os.path.exists(self.mark)
        if baud in self.fail_at:
            raise tftflash.FlashError('no ack at 40%')
        return 'comok 1'

    def test_fast_first_and_nothing_left_behind(self):
        self.assertEqual(tftflash.flash('/dev/ttyS1', 'x.tft'), 'comok 1')
        self.assertEqual(self.tries, [230400])
        self.assertTrue(self.marked_during)
        self.assertFalse(os.path.exists(self.mark))

    def test_a_failed_fast_upload_goes_again_at_115200_and_stays_there(self):
        self.fail_at = {230400}
        self.assertEqual(tftflash.flash('/dev/ttyS1', 'x.tft'), 'comok 1')
        self.assertEqual(self.tries, [230400, 115200])
        self.assertTrue(os.path.exists(self.mark))
        self.tries = []
        tftflash.flash('/dev/ttyS1', 'x.tft')
        self.assertEqual(self.tries, [115200])          # the next update: no fast try any more

    def test_an_interrupted_fast_upload_continues_at_115200(self):
        # the host froze or the power went during a fast upload: the mark set before it is still there
        os.makedirs(os.path.dirname(self.mark))
        open(self.mark, 'w').close()
        tftflash.flash('/dev/ttyS1', 'x.tft')
        self.assertEqual(self.tries, [115200])

    def test_both_failing_reports_the_error_and_keeps_the_safe_rate(self):
        self.fail_at = {230400, 115200}
        with self.assertRaises(tftflash.FlashError):
            tftflash.flash('/dev/ttyS1', 'x.tft')
        self.assertEqual(self.tries, [230400, 115200])
        self.assertTrue(os.path.exists(self.mark))

    def test_an_explicit_rate_is_used_as_given(self):
        tftflash.flash('/dev/ttyS1', 'x.tft', upload_baud=115200)
        self.assertEqual(self.tries, [115200])
        self.assertFalse(os.path.exists(self.mark))


if __name__ == '__main__':
    unittest.main()
