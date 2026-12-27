"""The installer after the fifth audit (2026-12-14):

  I5-1  selfflash/install-unbound.sh refuse_factory_backup_alone   a backup whose name does not say the system
        (arco-emmc-backup.img.gz from older tools, or any image passed with --image) is looked into: a kernel
        older than 6 in its boot partition is the factory's, and on Arco Unbound it is refused like a
        -stock backup unless the guided way back set ARCO_GUIDED_REVERT=1. A kit kernel, or an image that
        tells nothing, goes on as before.

The shell tests need bash and python3 on a POSIX system
(WSL: python3 -m unittest test_installer_audit5, from tests/)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_installer_audit3 import POSIX, FactoryBackupNeedsTheGuidedWay   # noqa: E402
from test_selfflash_arm_readback import jobs_in, read                       # noqa: E402

BOOT_AT = 32768 * 512                     # the FAT boot partition starts here in every image of this printer


def boot_image(kernel):
    """a raw eMMC image with a kernel version string inside its boot partition"""
    tag = b'Linux version ' + kernel.encode() + b' (builder@host) #1 SMP PREEMPT\0'
    return b'\0' * (BOOT_AT + 4096) + tag + b'\0' * 4096


@unittest.skipUnless(POSIX, 'needs bash on a POSIX system')
class FactoryBackupWithoutASystemName(FactoryBackupNeedsTheGuidedWay):
    BARE = 'arco-emmc-backup.img.gz'

    def setUp(self):
        super().setUp()
        self.device_size(64 * 1024 * 1024)

    def test_a_bare_backup_of_the_factory_system_is_refused(self):
        self.running('unbound')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name=self.BARE)
        before = self.stick_snapshot()
        rc, out = self.arm(image_arg=True)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('holds the factory system (kernel 5.16)', out)
        self.assertIn('menu unbound -> i -> b', out)
        self.assertNotIn('ARMED', out)
        self.nothing_armed(out, before)

    def test_refused_after_plan_too_and_looked_into_once(self):
        self.running('unbound')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name=self.BARE)
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('holds the factory system (kernel 5.16)', out)
        self.assertNotIn("Type 'yes'", out)
        self.assertLessEqual(out.count('Looking into'), 1, out)

    def test_a_split_factory_backup_is_refused(self):
        self.running('unbound')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name=self.BARE, split=3)
        rc, out = self.arm(image_arg=True)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('holds the factory system (kernel 5.16)', out)

    def test_a_factory_image_under_any_other_name_is_refused(self):
        self.running('unbound')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name='my-printer.img.gz')
        rc, out = self.arm(image_arg=True)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('is a backup of the factory system', out)

    def test_a_bare_backup_of_unbound_goes_on(self):
        self.running('unbound')
        self.image(raw=boot_image('6.18.30-current-rockchip64'), sidecar=True, name=self.BARE)
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)

    def test_an_image_that_tells_nothing_goes_on(self):
        self.running('unbound')
        self.image(sidecar=True, name=self.BARE)
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)

    def test_the_guided_way_writes_a_bare_factory_backup(self):
        self.running('unbound')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name=self.BARE)
        rc, out = self.arm(image_arg=True, ARCO_RESTORING='1', ARCO_GUIDED_REVERT='1')
        self.assertEqual(rc, 0, out)
        conf = read(os.path.join(self.sd, 'flash.conf'))
        self.assertIn('ARCO_IMG_NAME=%s\n' % self.BARE, conf)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': conf})

    def test_the_factory_system_restoring_its_own_bare_backup_is_not_blocked(self):
        self.running('stock')
        self.image(raw=boot_image('5.16.20-rockchip64'), sidecar=True, name=self.BARE)
        rc, out = self.arm(image_arg=True)
        self.assertEqual(rc, 0, out)
        self.assertNotIn('Looking into', out)


del FactoryBackupNeedsTheGuidedWay     # its own tests run from test_installer_audit3

if __name__ == '__main__':
    unittest.main()
