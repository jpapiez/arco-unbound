"""selfflash/install-unbound.sh, audit 2026-11-30:

  * arming and disarming are judged by reading back the startup image the bootloader loads: a failed uInitrd
    rewrap or a failed rename is never reported as "disarmed" or "rewrapped", the old image stays in place, and
    the one-shot unit goes only after a clean read-back -- on --disarm as on the clean-up after a failed arming;
  * the read-back unpacks the image: exactly one job, byte for byte the params just confirmed (kind, image
    name, sha256, target), the flasher beside them; an earlier arming or two jobs at once are failures;
  * WHICH file is read from the boot configuration (extlinux.conf DEFAULT / MENU DEFAULT / the only LABEL,
    else boot.scr / boot.cmd), never from what lies in /boot; an ambiguous configuration is refused;
  * a uInitrd must carry a legacy U-Boot header that checks out (magic, header CRC, size, data CRC, type);
  * the one-shot disarm unit must be written and enabled (`systemctl is-enabled`) before anything is armed;
  * an image without its .rawsize sidecar is unpacked once and measured, so one too large for the eMMC is
    refused with or without the sidecar, and the measured size reaches the initramfs (ARCO_IMG_RAW);
  * nothing reaches the stick before the final `yes`: the Wi-Fi copy, the skip-portal marker, the decision log
    and the display re-flash marker are written after it, and a "no" leaves the stick as it was;
  * the image comes from the installer's own stick (--usb, the stick edition's ARCO_STICK_NAME, or the script's
    own directory); another stick only when it is the only other one, and the output says which way it went;
  * .display-version and the panel's record must be version strings, and an optional <image>.manifest is
    checked against the sidecars (image hash, raw size) and decides the display version and file hash;
  * the size is called verified only when it was measured; the backup's room check counts the sets on the stick.

The installer runs for real from a copy in the test directory, with /boot and /sys/block moved there and
stand-ins for update-initramfs, unmkinitramfs, mkimage, mv, uname, id, curl and systemctl in front of PATH. A
stand-in initramfs is a tar archive (unmkinitramfs = tar -x); a stand-in uInitrd is a real legacy header with
correct CRCs in front of one.
   python3 -m unittest tests.test_selfflash_arm_readback   (POSIX only)
ARCO_INSTALLER_UNDER_TEST=<path> runs the same tests against another revision of the installer.
"""
import gzip
import io
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SELFFLASH = os.path.join(ROOT, 'selfflash')
INSTALLER = os.environ.get('ARCO_INSTALLER_UNDER_TEST') or os.path.join(SELFFLASH, 'install-unbound.sh')
POSIX = os.name == 'posix' and bool(shutil.which('bash')) and bool(shutil.which('python3'))
KVER = '6.1.0-test'

# a legacy U-Boot image around a payload, as mkimage -T ramdisk -C none writes it; bad= damages one field
MKUIMAGE = r'''
import struct, sys, zlib
def uimage(payload, bad=''):
    dcrc = zlib.crc32(payload) & 0xffffffff
    if bad == 'dcrc':
        dcrc ^= 1
    size = len(payload) + (1 if bad == 'size' else 0)
    h = struct.pack('>IIIIIII', 0x27051956, 0, 0, size, 0, 0, dcrc) + bytes([5, 22, 3, 0]) + b'uInitrd'.ljust(32, b'\0')
    hcrc = zlib.crc32(h) & 0xffffffff
    if bad == 'hcrc':
        hcrc ^= 1
    return h[:4] + struct.pack('>I', hcrc) + h[8:] + payload
if __name__ == '__main__':
    src, dst, mode = sys.argv[1:4]
    with open(src, 'rb') as f:
        data = f.read()
    with open(dst, 'wb') as f:
        f.write(uimage(data, mode))
'''
exec(MKUIMAGE.split("if __name__ == '__main__':")[0])       # uimage() for the tests themselves

STUBS = {
    # builds the initrd the way the hook would: the job's params only while the hook is installed, copied as
    # they are; FAKE_UIR=stale embeds an earlier arming's params instead, both adds the other job as well
    'update-initramfs': r'''
echo "update-initramfs $*" >> "$CALLS"
[ "${FAKE_UIR:-ok}" = fail ] && { echo "mkinitramfs: failed"; exit 1; }
out="$ARCO_BOOT_DIR/initrd.img-%s"
st=$(mktemp -d); mkdir -p "$st/conf" "$st/scripts/init-premount"; : > "$st/init"; : > "$st/conf/arch.conf"
if [ -f "$ARCO_INITRAMFS_DIR/hooks/arco-emmc-flash" ] && [ "${FAKE_UIR:-ok}" != nojob ]; then
  [ -f "$ARCO_STATE_DIR/flash.conf" ] && cp "$ARCO_STATE_DIR/flash.conf" "$st/conf/arco-flash.conf"
  [ -f "$ARCO_STATE_DIR/backup.conf" ] && cp "$ARCO_STATE_DIR/backup.conf" "$st/conf/arco-backup.conf"
fi
[ -f "$ARCO_STATE_DIR/flash.conf" ] && case "${FAKE_UIR:-ok}" in
  stale) printf 'ARCO_FLASH_ARMED=1\nARCO_RESTORE=0\nARCO_IMG_NAME=Arco-Unbound-older.img.gz\n' > "$st/conf/arco-flash.conf" ;;
  both)  printf 'ARCO_BACKUP_ARMED=1\nARCO_BACKUP_NAME=x.img.gz\n' > "$st/conf/arco-backup.conf" ;;
esac
[ -f "$ARCO_INITRAMFS_DIR/scripts/init-premount/arco-emmc-flash" ] && cp "$ARCO_INITRAMFS_DIR/scripts/init-premount/arco-emmc-flash" "$st/scripts/init-premount/"
tar -C "$st" -cf "$out.new" . && "$REAL_MV" "$out.new" "$out"; rc=$?
rm -rf "$st"; exit $rc
''' % KVER,
    'unmkinitramfs': r'''
mkdir -p "$2" && tar -xf "$1" -C "$2" 2>/dev/null
''',
    'mkimage': r'''
echo "mkimage $*" >> "$CALLS"
out="${@: -1}"; in=""; prev=""
for a in "$@"; do [ "$prev" = -d ] && in="$a"; prev="$a"; done
case "${FAKE_MKIMAGE:-ok}" in
  fail)   exit 1 ;;
  garble) printf 'not an image' > "$out"; exit 0 ;;
  ok)     exec python3 "$MKUIMAGE_PY" "$in" "$out" "" ;;
  *)      exec python3 "$MKUIMAGE_PY" "$in" "$out" "$FAKE_MKIMAGE" ;;
esac
''',
    # replacing uInitrd fails on request; everything else is the real mv
    'mv': r'''
if [ "${FAKE_MV_FAIL:-0}" = 1 ]; then
  for a in "$@"; do case "$a" in */uInitrd) echo "mv: cannot move to $a" >&2; exit 1 ;; esac; done
fi
exec "$REAL_MV" "$@"
''',
    'uname': r'''
case "${1:-}" in -r) echo %s ;; -m) echo aarch64 ;; *) exec "$REAL_UNAME" "$@" ;; esac
''' % KVER,
    'id': r'''
[ "$*" = "-u" ] && { echo 0; exit 0; }
exec "$REAL_ID" "$@"
''',
    'curl': 'exit 7',
    'sync': 'exit 0',
    # enable fails on request, or "succeeds" without the unit ending up enabled (FAKE_ENABLE=lies)
    'systemctl': r'''
echo "systemctl $*" >> "$CALLS"
u="${@: -1}"
case "$1" in
  enable)     [ "${FAKE_ENABLE:-ok}" = fail ] && exit 1; [ "${FAKE_ENABLE:-ok}" = lies ] || : > "$ARCO_SYSTEMD_DIR/.enabled-$u"; exit 0 ;;
  is-enabled) [ -f "$ARCO_SYSTEMD_DIR/.enabled-$u" ] && { echo enabled; exit 0; }; echo disabled; exit 1 ;;
  disable)    rm -f "$ARCO_SYSTEMD_DIR/.enabled-$u"; exit 0 ;;
esac
exit 0
''',
}

# what arm() needs instead of plan(): the image on the stick, a stand-in eMMC, the same two size checks
OVERRIDES = r'''
refuse_if_printing(){ :; }
plan(){
  IMG="$FAKE_IMG"; EMMC=/dev/fakeemmc
  type read_manifest >/dev/null 2>&1 && read_manifest "$IMG"
  fits_target "$IMG" "$EMMC" quick
  fits_target "$IMG" "$EMMC"
}
'''
SYSTEMD_REAL = 'systemd_real(){ [ "$SYSTEMD_DIR" = /etc/systemd/system ] && command -v systemctl >/dev/null 2>&1; }\n'
BOOT_CMD = 'setenv ramdisk_addr_r 0x0a200000\nload mmc 0 ${ramdisk_addr_r} ${prefix}uInitrd\nbooti ${kernel_addr_r} ${ramdisk_addr_r} ${fdt_addr_r}\n'


def read(path, mode='r'):
    with open(path, mode, **({} if 'b' in mode else {'encoding': 'utf-8'})) as f:
        return f.read()


def write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb' if isinstance(data, bytes) else 'w', **({} if isinstance(data, bytes) else
                                                                  {'encoding': 'utf-8', 'newline': '\n'})) as f:
        f.write(data)
    if mode:
        os.chmod(path, mode)


def ramdisk(jobs=None):
    """a stand-in initramfs (a tar): /init, and for each job in `jobs` ({'flash': params, ...}) its params and
    the flasher; no jobs = clean"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tf:
        def add(name, data=b''):
            ti = tarfile.TarInfo('./' + name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        add('init')
        add('conf/arch.conf')
        for job, params in (jobs or {}).items():
            add('conf/arco-%s.conf' % job, params.encode())
        if jobs:
            add('scripts/init-premount/arco-emmc-flash', b'#!/bin/sh\n')
    return buf.getvalue()


def jobs_in(archive):
    """{job: params} of a stand-in initramfs, or of a uInitrd (header skipped)"""
    if archive[:4] == b'\x27\x05\x19\x56':
        archive = archive[64:]
    out = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
        for m in tf.getmembers():
            name = m.name[2:] if m.name.startswith('./') else m.name
            if name.startswith('conf/arco-') and name.endswith('.conf'):
                out[name[len('conf/arco-'):-len('.conf')]] = tf.extractfile(m).read().decode()
    return out


@unittest.skipUnless(POSIX, 'needs a POSIX system with bash and python3')
class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='arco-readback-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        j = lambda *p: os.path.join(self.tmp, *p)
        self.bin, self.boot, self.sd, self.it = j('bin'), j('boot'), j('etc-arco-selfflash'), j('initramfs-tools')
        self.units, self.stick, self.sysblock, self.tmpdir = j('systemd'), j('stick'), j('sys-block'), j('t')
        self.home = j('home')
        for d in (self.bin, self.boot, self.units, self.stick, self.sysblock, self.tmpdir, self.home):
            os.makedirs(d)
        for name, body in STUBS.items():
            write(os.path.join(self.bin, name), '#!/bin/bash\n' + body.lstrip('\n'), 0o755)
        write(j('mkuimage.py'), MKUIMAGE)
        self.calls = j('calls.log')
        open(self.calls, 'w').close()
        self.overrides = j('overrides.sh')
        write(self.overrides, OVERRIDES)
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], HOME=self.home,
                        CALLS=self.calls, TMPDIR=self.tmpdir, MKUIMAGE_PY=j('mkuimage.py'),
                        REAL_MV=shutil.which('mv'), REAL_UNAME=shutil.which('uname'), REAL_ID=shutil.which('id'),
                        ARCO_STATE_DIR=self.sd, ARCO_INITRAMFS_DIR=self.it, ARCO_SYSTEMD_DIR=self.units,
                        ARCO_BOOT_DIR=self.boot, ARCO_SELFFLASH_TEST='0', ARCO_TEST_OVERRIDES=self.overrides,
                        ARCO_TEST_SEARCH='')
        for k in ('SUDO_USER', 'ARCO_RESTORING', 'ARCO_WPA_SRC', 'ARCO_NM_DIR', 'ARCO_BACKUP_NAME', 'ARCO_STICK_NAME'):
            self.env.pop(k, None)
        self.device_size(8 * 1024 * 1024)
        self.boot_script()                                # the printers this was written for: boot.cmd -> uInitrd

    # ---- the pieces ------------------------------------------------------------------------------------
    SEARCH = '  dirs+=(/root/printer_data/gcodes/USB /home/*/printer_data/gcodes/USB /media/* /mnt/* /run/media/*/*)\n'

    def installer(self, lib=False, where=None):
        """a copy of the installer with /boot and /sys/block in the test directory, the initramfs pieces
        beside it; lib=True: without the root check and the dispatch, ending in ARCO_TEST_CALL instead.
        FAKE_SYSTEMD_REAL=1 lets it use the stand-in systemctl on the test's unit directory."""
        text = read(INSTALLER).replace('/sys/block/', self.sysblock + '/')
        if 'ARCO_BOOT_DIR' not in text:                   # an older revision: /boot written out
            text = text.replace('/boot/', self.boot + '/')
        assert self.SEARCH in text
        text = text.replace(self.SEARCH, '  dirs+=($ARCO_TEST_SEARCH)\n')       # the mount points: the test's sticks
        if SYSTEMD_REAL in text:
            text = text.replace(SYSTEMD_REAL, 'systemd_real(){ [ "${FAKE_SYSTEMD_REAL:-0}" = 1 ]; }\n')
        if lib:
            text = text.replace('[ "$(id -u)" = 0 ] || die "run as root (sudo)."\n', '')
            text = text[:text.index('\nif [ "$MODE_EXPLICIT" = 0 ]')]
            text += '\n. "$ARCO_TEST_OVERRIDES"\neval "$ARCO_TEST_CALL"\n'
        sf = where or os.path.join(self.tmp, 'sf')
        if not os.path.isdir(os.path.join(sf, 'initramfs')):
            shutil.copytree(os.path.join(SELFFLASH, 'initramfs'), os.path.join(sf, 'initramfs'))
        path = os.path.join(sf, 'install-unbound%s.sh' % ('-lib' if lib else ''))
        write(path, text, 0o755)
        return path

    def run_sh(self, argv, stdin='', **env):
        e = dict(self.env)
        for k, v in env.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        r = subprocess.run(['bash'] + argv, env=e, input=stdin, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=120)
        return r.returncode, r.stdout

    def call(self, what, stdin='', args=(), where=None, **env):
        return self.run_sh([self.installer(lib=True, where=where)] + list(args), stdin, ARCO_TEST_CALL=what, **env)

    def device_size(self, nbytes):
        write(os.path.join(self.sysblock, 'fakeemmc', 'size'), '%d\n' % (nbytes // 512))

    # the boot configuration
    def boot_script(self, text=BOOT_CMD, scr=False):
        for n in ('boot.cmd', 'boot.scr', 'extlinux/extlinux.conf'):
            if os.path.exists(os.path.join(self.boot, n)):
                os.remove(os.path.join(self.boot, n))
        if scr:
            write(os.path.join(self.boot, 'boot.scr'), b'\x27\x05\x19\x56' + b'\0' * 68 + text.encode())
        else:
            write(os.path.join(self.boot, 'boot.cmd'), text)

    def extlinux(self, text):
        self.boot_script()
        os.remove(os.path.join(self.boot, 'boot.cmd'))
        write(os.path.join(self.boot, 'extlinux', 'extlinux.conf'), text)

    def boot_plain_initrd(self):
        self.extlinux('DEFAULT unbound\nLABEL unbound\n  LINUX /Image\n  INITRD /initrd.img-%s\n' % KVER)

    # the startup images
    def uinitrd(self, jobs=None, bad=''):
        write(os.path.join(self.boot, 'uInitrd'), uimage(ramdisk(jobs), bad))

    def uinitrd_bytes(self):
        return read(os.path.join(self.boot, 'uInitrd'), 'rb')

    def initrd_jobs(self):
        return jobs_in(read(os.path.join(self.boot, 'initrd.img-' + KVER), 'rb'))

    def unit(self):
        return os.path.join(self.units, 'arco-selfflash-disarm.service')

    def armed_state(self, conf='flash.conf'):
        """what an earlier arming left: params, hooks, the one-shot unit"""
        for path in (os.path.join(self.sd, conf), os.path.join(self.it, 'hooks', 'arco-emmc-flash'),
                     os.path.join(self.it, 'scripts', 'init-premount', 'arco-emmc-flash')):
            write(path, 'ARCO_FLASH_ARMED=1\n')
        write(self.unit(), '[Unit]\n')

    def no_mkimage(self):
        os.remove(os.path.join(self.bin, 'mkimage'))
        if shutil.which('mkimage', path=self.env['PATH']):
            self.skipTest('a real mkimage is installed here')

    def image(self, raw=b'\0' * (3 * 1024 * 1024), sidecar=False, name='Arco-Unbound-test.img.gz', split=0,
              stick=None):
        """an image on the stick, with .sha256 (and .rawsize on request); split=N cuts it into N parts"""
        import hashlib
        path = os.path.join(stick or self.stick, name)
        gz = gzip.compress(raw)
        if split:
            n = (len(gz) + split - 1) // split
            for i in range(split):
                write('%s.%03d' % (path, i + 1), gz[i * n:(i + 1) * n])
            write(path + '.sha256', '# arco-stream-sha256: %s\n' % hashlib.sha256(gz).hexdigest())
        else:
            write(path, gz)
            write(path + '.sha256', '%s  %s\n' % (hashlib.sha256(gz).hexdigest(), name))
        if sidecar:
            write(path + '.rawsize', '%d\n' % len(raw))
        self.env['FAKE_IMG'] = path
        return path

    def stick_snapshot(self):
        out = {}
        for name in sorted(os.listdir(self.stick)):
            out[name] = read(os.path.join(self.stick, name), 'rb')
        return out


ARMED = {'flash': 'ARCO_FLASH_ARMED=1\nARCO_IMG_NAME=Arco-Unbound-test.img.gz\n'}


# ---- 1: --disarm ----------------------------------------------------------------------------------------------
class DisarmReadsBack(Rig):
    def disarm(self, **env):
        return self.run_sh([self.installer(), '--disarm'], **env)

    def test_failed_rewrap_keeps_the_unit_and_the_old_uinitrd(self):
        self.armed_state()
        self.uinitrd(ARMED)
        before = self.uinitrd_bytes()
        rc, out = self.disarm(FAKE_MKIMAGE='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('disarmed', out)
        self.assertTrue(os.path.exists(self.unit()), out)          # the next start tries again
        self.assertEqual(self.uinitrd_bytes(), before)
        self.assertIn('Pull the USB stick', out)

    def test_failed_rename_keeps_the_unit_and_the_old_uinitrd(self):
        self.armed_state()
        self.uinitrd(ARMED)
        before = self.uinitrd_bytes()
        rc, out = self.disarm(FAKE_MV_FAIL='1')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('disarmed', out)
        self.assertNotIn('(arch=', out)                    # the note of a rewrap that took place
        self.assertTrue(os.path.exists(self.unit()), out)
        self.assertEqual(self.uinitrd_bytes(), before)
        self.assertFalse(os.path.exists(os.path.join(self.boot, 'uInitrd.new')))

    def test_a_wrap_that_does_not_read_back_never_replaces_the_old_one(self):
        self.armed_state()
        self.uinitrd({'backup': 'ARCO_BACKUP_ARMED=1\n'})
        before = self.uinitrd_bytes()
        rc, out = self.disarm(FAKE_MKIMAGE='garble')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.unit()), out)
        self.assertEqual(self.uinitrd_bytes(), before)
        self.assertFalse(os.path.exists(os.path.join(self.boot, 'uInitrd.new')))

    def test_rewrapped_and_read_back_clean(self):
        self.armed_state()
        self.uinitrd(ARMED)
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertIn('disarmed', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {})
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_without_mkimage_a_uinitrd_that_was_never_armed_is_clean(self):
        """an arming needs mkimage too, so where it is missing the uInitrd never carried a job"""
        self.armed_state()
        self.uinitrd()
        self.no_mkimage()
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertIn('mkimage (u-boot-tools) is missing', out)
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_without_mkimage_an_armed_uinitrd_keeps_the_unit(self):
        self.armed_state()
        self.uinitrd(ARMED)
        self.no_mkimage()
        rc, out = self.disarm()
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('disarmed', out)
        self.assertTrue(os.path.exists(self.unit()), out)

    def test_plain_initrd_boot_is_read_back(self):
        self.boot_plain_initrd()
        self.armed_state()
        rc, out = self.disarm()
        self.assertEqual(rc, 0, out)
        self.assertIn('disarmed', out)
        self.assertEqual(self.initrd_jobs(), {})
        self.assertFalse(os.path.exists(os.path.join(self.boot, 'uInitrd')))
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_a_failed_rebuild_keeps_the_unit(self):
        self.armed_state()
        rc, out = self.disarm(FAKE_UIR='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.unit()), out)

    # J: the file the boot configuration names, not the uInitrd lying beside it
    def test_the_configured_initramfs_is_checked_not_the_uinitrd_beside_it(self):
        self.extlinux('DEFAULT unbound\nLABEL unbound\n  LINUX /Image\n  INITRD /initrd.img-other\n')
        write(os.path.join(self.boot, 'initrd.img-other'), ramdisk(ARMED))    # not rebuilt: still armed
        self.uinitrd()                                                         # clean, but not what boots
        self.armed_state()
        rc, out = self.disarm()
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('disarmed', out)
        self.assertIn('initrd.img-other', out)
        self.assertTrue(os.path.exists(self.unit()), out)

    def test_an_ambiguous_boot_configuration_keeps_the_unit(self):
        self.extlinux('LABEL a\n  INITRD /uInitrd\nLABEL b\n  INITRD /initrd.img-%s\n' % KVER)
        self.uinitrd()
        self.armed_state()
        rc, out = self.disarm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('cannot be told', out)
        self.assertTrue(os.path.exists(self.unit()), out)

    # K: the header U-Boot checks
    def test_a_uinitrd_with_a_bad_header_crc_is_not_clean(self):
        self.armed_state()
        self.uinitrd(bad='hcrc')
        self.no_mkimage()
        rc, out = self.disarm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('header does not check out', out)
        self.assertTrue(os.path.exists(self.unit()), out)


# ---- 1, 4, I-L: arming, and the clean-up after a failed one -------------------------------------------------
class ArmReadsBack(Rig):
    def setUp(self):
        super().setUp()
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\n')

    def arm(self, **env):
        return self.call('arm', stdin='yes\n', args=['--no-reboot'], **env)

    def flash_conf(self):
        return read(os.path.join(self.sd, 'flash.conf'))

    def test_armed_and_read_back(self):
        self.uinitrd()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': self.flash_conf()})
        self.assertIn('ARCO_IMG_NAME=Arco-Unbound-test.img.gz\n', self.flash_conf())
        self.assertIn('ARCO_TARGET=/dev/fakeemmc\n', self.flash_conf())
        self.assertTrue(os.path.exists(self.unit()))

    def test_a_failed_rename_is_no_arming(self):
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm(FAKE_MV_FAIL='1')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertNotIn('(arch=', out)                    # the note of a rewrap that took place
        self.assertEqual(self.uinitrd_bytes(), before)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')))
        self.assertFalse(os.path.exists(self.unit()), out)        # the old uInitrd read back clean

    def test_a_rebuilt_image_without_the_job_is_no_arming(self):
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm(FAKE_UIR='nojob')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {})      # the clean-up may rewrap it, clean
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_plain_initrd_without_the_job_is_no_arming(self):
        self.boot_plain_initrd()
        rc, out = self.arm(FAKE_UIR='nojob')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)

    def test_plain_initrd_armed(self):
        self.boot_plain_initrd()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('ARMED for the next boot', out)
        self.assertEqual(self.initrd_jobs(), {'flash': self.flash_conf()})

    def test_a_clean_up_that_cannot_be_confirmed_keeps_the_unit(self):
        """a uInitrd still armed from before, and nothing can replace it: the unit has to stay"""
        self.uinitrd({'backup': 'ARCO_BACKUP_ARMED=1\n'})
        rc, out = self.arm(FAKE_MKIMAGE='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertIn('could not be confirmed free of the arming', out)
        self.assertTrue(os.path.exists(self.unit()), out)

    def test_backup_arming_reads_back_its_own_job(self):
        self.uinitrd()
        params = 'ARCO_BACKUP_ARMED=1\nARCO_BACKUP_NAME=b.img.gz\nARCO_TARGET=/dev/fakeemmc\n'
        write(os.path.join(self.sd, 'backup.conf'), params)
        for path in (os.path.join(self.it, 'hooks', 'arco-emmc-flash'),
                     os.path.join(self.it, 'scripts', 'init-premount', 'arco-emmc-flash')):
            write(path, '')
        rc, out = self.call('run_update_initramfs strict; echo "RC=$?"')
        self.assertIn('RC=0', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'backup': params})

    # I: the read-back looks inside
    def test_an_earlier_arming_in_the_image_is_no_arming(self):
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm(FAKE_UIR='stale')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertIn('does not read back as expected (armed flash)', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {})      # never replaced by the wrong one
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_both_jobs_in_the_image_is_no_arming(self):
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm(FAKE_UIR='both')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertIn('does not read back as expected (armed flash)', out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {})      # never replaced by the wrong one
        self.assertFalse(os.path.exists(self.unit()), out)

    def test_a_restore_is_armed_as_a_restore(self):
        self.image(sidecar=True, name='arco-emmc-backup-unbound.img.gz')
        self.uinitrd()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('ARCO_RESTORE=1\n', jobs_in(self.uinitrd_bytes())['flash'])

    # J: which file
    def test_extlinux_default_names_the_file(self):
        self.extlinux('TIMEOUT 1\nDEFAULT second\nLABEL first\n  INITRD /uInitrd\n'
                      'LABEL second\n  LINUX /Image\n  INITRD /boot/initrd.img-%s\n' % KVER)
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertIn('Boot:    %s/initrd.img-%s' % (self.boot, KVER), out)
        self.assertEqual(self.initrd_jobs(), {'flash': self.flash_conf()})
        self.assertEqual(self.uinitrd_bytes(), before)                     # not what boots: left alone

    def test_menu_default_names_the_file(self):
        self.extlinux('LABEL first\n  INITRD /initrd.img-%s\nLABEL second\n  MENU DEFAULT\n  INITRD /uInitrd\n' % KVER)
        self.uinitrd()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': self.flash_conf()})

    def test_a_compiled_boot_script_names_the_file(self):
        self.boot_script(scr=True)
        self.uinitrd()
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertEqual(jobs_in(self.uinitrd_bytes()), {'flash': self.flash_conf()})

    def test_an_ambiguous_extlinux_is_refused_before_the_question(self):
        self.extlinux('LABEL a\n  INITRD /uInitrd\nLABEL b\n  INITRD /initrd.img-%s\n' % KVER)
        self.uinitrd()
        before = self.stick_snapshot()
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('refusing to arm. Nothing changed', out)
        self.assertFalse(os.path.exists(self.sd))
        self.assertEqual(self.stick_snapshot(), before)

    def test_no_boot_configuration_is_refused(self):
        os.remove(os.path.join(self.boot, 'boot.cmd'))
        self.uinitrd()
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('refusing to arm', out)

    def test_a_script_naming_two_ramdisks_is_refused(self):
        self.boot_script('load mmc 0 0x1 ${prefix}uInitrd\nload mmc 0 0x2 /boot/initrd.img-%s\n' % KVER)
        self.uinitrd()
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('refusing to arm', out)

    # K: the header
    def test_a_wrap_with_a_bad_header_crc_is_no_arming(self):
        self.uinitrd()
        before = self.uinitrd_bytes()
        rc, out = self.arm(FAKE_MKIMAGE='hcrc')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)
        self.assertIn('header does not check out', out)
        self.assertEqual(self.uinitrd_bytes(), before)

    def test_a_wrap_with_a_bad_data_crc_is_no_arming(self):
        self.uinitrd()
        rc, out = self.arm(FAKE_MKIMAGE='dcrc')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)

    def test_a_wrap_with_a_wrong_size_is_no_arming(self):
        self.uinitrd()
        rc, out = self.arm(FAKE_MKIMAGE='size')
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('ARMED', out)


# ---- L: no arming without a working automatic disarm --------------------------------------------------------
class DisarmUnitRequired(Rig):
    def setUp(self):
        super().setUp()
        self.env.update(ARCO_SELFFLASH_TEST='1', FAKE_SYSTEMD_REAL='1')
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\n')

    def arm(self, **env):
        return self.call('arm', stdin='yes\n', args=['--no-reboot'], **env)

    def nothing_armed(self, out):
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)
        self.assertFalse(os.path.exists(os.path.join(self.it, 'hooks', 'arco-emmc-flash')), out)
        self.assertFalse(os.path.exists(self.unit()), out)
        self.assertFalse(os.path.exists(os.path.join(self.stick, '.arco-wifi.conf')), out)

    def test_enable_failing_arms_nothing(self):
        rc, out = self.arm(FAKE_ENABLE='fail')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('nothing was armed', out)
        self.nothing_armed(out)

    def test_enable_without_the_unit_ending_up_enabled_arms_nothing(self):
        rc, out = self.arm(FAKE_ENABLE='lies')
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is 'disabled'", out)
        self.nothing_armed(out)

    def test_enabled_unit_arms(self):
        rc, out = self.arm()
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(self.unit()))
        self.assertIn('systemctl is-enabled arco-selfflash-disarm.service', read(self.calls))
        self.assertTrue(os.path.exists(os.path.join(self.sd, 'flash.conf')))

    def test_a_copy_that_cannot_be_kept_arms_nothing(self):
        os.makedirs(os.path.join(self.sd, 'install-unbound.sh'))     # a directory where the copy goes
        rc, out = self.arm()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('could not keep a copy', out)
        self.assertIn('nothing was armed', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')), out)

    def test_backup_with_enable_failing_arms_nothing_and_writes_no_token(self):
        over = ('detect_emmc(){ echo /dev/fakeemmc; }\nfind_usb_dir(){ echo "$FAKE_USB"; }\n'
                'estimate_backup_size(){ echo "1000 1000"; }\nfs_flashable(){ return 0; }\n')
        with open(self.overrides, 'a', encoding='utf-8', newline='\n') as f:
            f.write(over)
        write(os.path.join(self.bin, 'df'), '#!/bin/bash\necho Avail\necho 999999999\n', 0o755)
        rc, out = self.call('backup_emmc', stdin='yes\n', args=['--no-reboot'], FAKE_USB=self.stick,
                            FAKE_ENABLE='fail', ARCO_BACKUP_NAME='arco-emmc-backup-unbound.img.gz')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('nothing was armed', out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'backup.conf')), out)
        self.assertEqual([n for n in os.listdir(self.stick) if n.startswith('.arco-armed-')], [])


# ---- 2: the size without a .rawsize --------------------------------------------------------------------------
class SizeWithoutSidecar(Rig):
    def fits(self, quick=False):
        return self.call('fits_target "$FAKE_IMG" /dev/fakeemmc%s; echo "RC=$? RAW=$IMG_RAW"'
                         % (' quick' if quick else ''))

    def test_too_large_is_refused_with_the_sidecar(self):
        self.image(sidecar=True)
        self.device_size(2 * 1024 * 1024)
        rc, out = self.fits()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('does NOT fit', out)

    def test_too_large_is_refused_without_the_sidecar(self):
        self.image()
        self.device_size(2 * 1024 * 1024)
        rc, out = self.fits()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('does NOT fit', out)
        self.assertNotIn('RC=0', out)

    def test_measured_when_it_fits(self):
        self.image()
        rc, out = self.fits()
        self.assertIn('RC=0 RAW=%d' % (3 * 1024 * 1024), out)

    def test_a_split_set_is_measured_across_its_parts(self):
        self.image(name='arco-emmc-backup-unbound.img.gz', split=3)
        rc, out = self.fits()
        self.assertIn('RC=0 RAW=%d' % (3 * 1024 * 1024), out)

    def test_quick_does_not_unpack(self):
        self.image()
        self.device_size(2 * 1024 * 1024)
        rc, out = self.fits(quick=True)
        self.assertIn('RC=0 RAW=\n', out)

    def test_not_a_gzip_image_is_refused(self):
        path = self.image()
        write(path, b'\x00' * 4096)
        rc, out = self.fits()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('cannot be established', out)

    def test_a_truncated_image_is_refused(self):
        path = self.image(raw=os.urandom(256 * 1024))
        data = read(path, 'rb')
        write(path, data[:len(data) // 2])
        rc, out = self.fits()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('cannot be established', out)

    def test_an_unknown_target_size_is_refused(self):
        self.image(sidecar=True)
        os.remove(os.path.join(self.sysblock, 'fakeemmc', 'size'))
        rc, out = self.fits()
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn('RC=0', out)

    def test_the_measured_size_reaches_the_initramfs(self):
        self.image()
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='yes\n', args=['--no-reboot'], ARCO_SELFFLASH_TEST='1')
        self.assertEqual(rc, 0, out)
        self.assertIn('ARCO_IMG_RAW=%d\n' % (3 * 1024 * 1024), read(os.path.join(self.sd, 'flash.conf')))

    def test_too_large_without_the_sidecar_is_never_armed(self):
        self.image()
        self.device_size(2 * 1024 * 1024)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='yes\n', args=['--no-reboot'], ARCO_SELFFLASH_TEST='1')
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, 'flash.conf')))


# ---- 3: nothing on the stick before the `yes` ----------------------------------------------------------------
class StickUntouchedUntilYes(Rig):
    def setUp(self):
        super().setUp()
        self.env['ARCO_SELFFLASH_TEST'] = '1'
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'wifi-seed.txt'), 'SSID=HomeNet\nPSK=password123\n')

    def arm(self, answers):
        return self.call('arm', stdin=answers, args=['--no-reboot'])

    def test_no_leaves_the_stick_as_it_was(self):
        write(os.path.join(self.stick, '.arco-display-reflash'), '')      # a leftover stays a leftover
        before = self.stick_snapshot()
        rc, out = self.arm('no\n')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('nothing changed', out)
        self.assertEqual(self.stick_snapshot(), before)
        self.assertEqual(os.listdir(self.tmpdir), [], 'the staged Wi-Fi copy was not removed')
        self.assertFalse(os.path.exists(self.sd))

    def test_no_after_asking_for_the_display(self):
        write(self.env['FAKE_IMG'] + '.display-version', '0.6.11\n')
        write(os.path.join(self.home, '.config', 'arcoscreen', 'display.version'), '0.6.11\n')
        before = self.stick_snapshot()
        rc, out = self.arm('y\nno\n')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('flashed again at the first start', out)
        self.assertEqual(self.stick_snapshot(), before)

    def test_yes_writes_what_was_decided(self):
        write(self.env['FAKE_IMG'] + '.display-version', '0.6.11\n')
        write(os.path.join(self.home, '.config', 'arcoscreen', 'display.version'), '0.6.11\n')
        rc, out = self.arm('y\nyes\n')
        self.assertEqual(rc, 0, out)
        self.assertIn('Wi-Fi:   HomeNet', out)
        conf = read(os.path.join(self.stick, '.arco-wifi.conf'))
        self.assertIn('ssid="HomeNet"', conf)
        self.assertTrue(os.path.exists(os.path.join(self.stick, '.arco-skip-portal')))
        self.assertTrue(os.path.exists(os.path.join(self.stick, '.arco-display-reflash')))
        self.assertIn('SEED: wifi-seed.txt accepted', read(os.path.join(self.stick, '.arco-wifi-decision.log')))
        self.assertEqual(os.listdir(self.tmpdir), [])
        self.assertTrue(os.path.exists(os.path.join(self.sd, 'flash.conf')))

    def test_yes_replaces_leftovers_of_an_earlier_run(self):
        os.remove(os.path.join(self.stick, 'wifi-seed.txt'))
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        for name in ('.arco-wifi.conf', '.arco-skip-portal', '.arco-display-reflash'):
            write(os.path.join(self.stick, name), 'old\n')
        rc, out = self.arm('yes\n')
        self.assertEqual(rc, 0, out)
        for name in ('.arco-wifi.conf', '.arco-skip-portal', '.arco-display-reflash'):
            self.assertFalse(os.path.exists(os.path.join(self.stick, name)), name)

    def test_the_summary_is_shown_before_anything_is_written(self):
        """the Wi-Fi line comes from the staged copy, so the summary still names the network"""
        rc, out = self.arm('no\n')
        self.assertIn('Wi-Fi:   HomeNet', out)


# ---- G: the image comes from the installer's own stick -------------------------------------------------------
class ImageFromTheOwnStick(Rig):
    """two sticks, each with a valid set under the same name; A is mounted (searched) first"""

    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = (os.path.join(self.tmp, 'media', n) for n in ('stick-a', 'stick-b', 'stick-c'))
        for d in (self.a, self.b, self.c):
            os.makedirs(d)
        self.image(stick=self.a, raw=b'A' * 4096)
        self.image(stick=self.b, raw=b'B' * 4096)
        self.env['ARCO_TEST_SEARCH'] = '%s %s %s' % (self.a, self.b, self.c)

    def find(self, where=None, **env):
        return self.call('echo "PICKED=$(find_image)"', where=where, **env)

    def test_started_from_stick_b_takes_stick_b(self):
        rc, out = self.find(where=self.b)                 # the plain installer copied onto stick B
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.b, out)
        self.assertIn("from the installer's own stick (%s)" % self.b, out)

    def test_the_stick_edition_names_its_stick(self):
        """the stick edition runs from ~/selfflash; the file the owner ran says which stick it was"""
        rc, out = self.find(ARCO_STICK_NAME=os.path.join(self.b, 'install-unbound.sh'))
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.b, out)

    def test_usb_names_the_stick(self):
        rc, out = self.call('echo "PICKED=$(find_image)"', args=['--usb', self.b])
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.b, out)

    def test_two_other_sticks_are_listed_and_refused(self):
        rc, out = self.find()                             # from ~/selfflash, no image there, stick unknown
        self.assertIn('PICKED=\n', out)
        self.assertIn('refusing to guess', out)
        self.assertIn(self.a, out)
        self.assertIn(self.b, out)

    def test_the_only_other_stick_is_taken_and_said_so(self):
        shutil.rmtree(self.b)
        rc, out = self.find()
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.a, out)
        self.assertIn('taken from the only other stick with one (%s)' % self.a, out)

    def test_one_stick_under_two_mount_points_is_one_candidate(self):
        shutil.rmtree(self.b)
        os.symlink(self.a, self.c + '-again')
        self.env['ARCO_TEST_SEARCH'] += ' %s-again' % self.c
        rc, out = self.find()
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.a, out)

    def test_the_own_stick_without_an_image_and_one_other(self):
        rc, out = self.find(ARCO_STICK_NAME=os.path.join(self.c, 'install-unbound.sh'), ARCO_TEST_SEARCH=self.a)
        self.assertIn('PICKED=%s/Arco-Unbound-test.img.gz\n' % self.a, out)
        self.assertIn('none beside the installer (%s)' % self.c, out)


# ---- H: the display version and the package manifest -----------------------------------------------------------
class DisplayVersionChecked(Rig):
    def setUp(self):
        super().setUp()
        self.img = self.image(sidecar=True)

    def panel(self, version):
        write(os.path.join(self.home, '.config', 'arcoscreen', 'display.version'), version + '\n')

    def package(self, version):
        write(self.img + '.display-version', version + '\n')

    def manifest(self, **fields):
        write(self.img + '.manifest', ''.join('%s=%s\n' % kv for kv in fields.items()))

    def kit(self, version, tft):
        write(os.path.join(self.home, 'arco-unbound', 'firmware', 'display', 'VERSION'), version + '\n')
        write(os.path.join(self.home, 'arco-unbound', 'firmware', 'display', 'arco-unbound.tft'), tft)
        write(os.path.join(self.home, '.arco-unbound', 'display-flash.state'), 'done 2026-11-30\n')

    def decide(self, answers='n\n'):
        return self.call('IMG="$FAKE_IMG"; type read_manifest >/dev/null 2>&1 && read_manifest "$IMG"; '
                         'resolve_display; echo "LINE=$display_line"; echo "REFLASH=${DISPLAY_REFLASH:-}"',
                         stdin=answers)

    def sha(self, data):
        import hashlib
        return hashlib.sha256(data).hexdigest()

    def test_a_made_up_version_is_ignored(self):
        self.package('anything-at-all; yes')
        self.panel('anything-at-all; yes')
        # read -p shows no prompt without a terminal, so every test answers yes and judges by its effect
        rc, out = self.decide('y\n')
        self.assertIn('does not hold a version', out)
        self.assertIn('LINE=Display: updated at the first start when it needs it', out)
        self.assertIn('REFLASH=0', out)

    def test_a_real_match_is_still_asked(self):
        self.package('0.6.11')
        self.panel('0.6.11')
        rc, out = self.decide('y\n')
        self.assertIn('LINE=Display: firmware 0.6.11 flashed again at the first start, as asked', out)
        self.assertIn('REFLASH=1', out)

    def test_a_malformed_panel_record_is_unknown(self):
        self.package('0.6.11')
        self.panel('0.6.11\x01x')
        rc, out = self.decide('y\n')
        self.assertIn('unless the panel already has it', out)
        self.assertIn('REFLASH=0', out)

    def test_the_manifest_wins_over_a_disagreeing_sidecar(self):
        self.package('0.6.11')
        self.panel('0.6.11')
        self.manifest(DISPLAY_VERSION='0.6.12')
        rc, out = self.decide('y\n')
        self.assertIn('LINE=Display: firmware 0.6.12 flashed at the first start', out)
        self.assertIn('REFLASH=0', out)

    def test_same_version_other_file_is_not_a_match(self):
        self.package('0.6.11')
        self.kit('0.6.11', b'the kit file')
        self.manifest(DISPLAY_VERSION='0.6.11', DISPLAY_TFT_SHA256=self.sha(b'the image file'))
        rc, out = self.decide('y\n')
        self.assertIn('firmware file for it differs', out)
        self.assertIn('LINE=Display: firmware 0.6.11 flashed at the first start, as asked', out)
        self.assertIn('REFLASH=1', out)

    def test_same_version_same_file_is_a_match(self):
        self.package('0.6.11')
        self.kit('0.6.11', b'one file')
        self.manifest(DISPLAY_VERSION='0.6.11', DISPLAY_TFT_SHA256=self.sha(b'one file'))
        rc, out = self.decide('y\n')
        self.assertNotIn('differs', out)
        self.assertIn('LINE=Display: firmware 0.6.11 flashed again at the first start, as asked', out)
        self.assertIn('REFLASH=1', out)


class PackageManifest(Rig):
    def setUp(self):
        super().setUp()
        self.img = self.image(sidecar=True)
        self.want = read(self.img + '.sha256').split()[0]

    def manifest(self, **fields):
        write(self.img + '.manifest', '# package manifest\n' + ''.join('%s=%s\n' % kv for kv in fields.items()))

    def check(self):
        return self.call('read_manifest "$FAKE_IMG"; echo "RC=$? RAW=$IMG_RAW"')

    def test_a_consistent_manifest(self):
        self.manifest(BUILD_COMMIT='48f1746', IMAGE_SHA256=self.want, RAW_SIZE=3 * 1024 * 1024,
                      DISPLAY_VERSION='0.6.11', DISPLAY_TFT_SHA256='ab' * 32)
        rc, out = self.check()
        self.assertIn('RC=0 RAW=%d' % (3 * 1024 * 1024), out)
        self.assertIn('build 48f1746', out)

    def test_another_image_hash_is_refused(self):
        self.manifest(IMAGE_SHA256='0' * 64)
        rc, out = self.check()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('not from the same package', out)

    def test_another_raw_size_is_refused(self):
        self.manifest(RAW_SIZE=12345)
        rc, out = self.check()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('disagree', out)

    def test_a_malformed_field_is_refused(self):
        self.manifest(DISPLAY_VERSION='$(reboot)')
        rc, out = self.check()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('malformed: DISPLAY_VERSION', out)

    def test_raw_size_stands_in_for_a_missing_rawsize(self):
        os.remove(self.img + '.rawsize')
        self.manifest(RAW_SIZE=3 * 1024 * 1024)
        self.device_size(2 * 1024 * 1024)
        rc, out = self.call('read_manifest "$FAKE_IMG"; fits_target "$FAKE_IMG" /dev/fakeemmc quick; echo "RC=$?"')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('does NOT fit', out)
        self.assertNotIn('unpacking it once', out)          # the cheap answer, before the hash


# ---- the size is never claimed as verified when it was only read from a sidecar ----------------------------------
class SizeClaim(Rig):
    def test_a_sidecar_size_is_said_to_be_unverified(self):
        """a .rawsize that understates the image passes the early check; the output must not call it verified"""
        self.image(sidecar=False)
        write(self.env['FAKE_IMG'] + '.rawsize', '%d\n' % (1024 * 1024))
        self.device_size(2 * 1024 * 1024)
        rc, out = self.call('fits_target "$FAKE_IMG" /dev/fakeemmc; echo "RC=$? RAW=$IMG_RAW"')
        self.assertIn('RC=0 RAW=%d' % (1024 * 1024), out)            # handed on: the initramfs refuses it
        self.assertIn('according to the .rawsize (not verified yet', out)
        self.assertNotIn('measured', out)

    def test_a_measured_size_is_said_to_be_measured(self):
        self.image()
        rc, out = self.call('fits_target "$FAKE_IMG" /dev/fakeemmc; echo "RC=$?"')
        self.assertIn('measured by unpacking the whole image', out)

    def test_the_summary_says_how_the_size_is_known_and_how_long_it_takes(self):
        self.image(sidecar=True)
        write(os.path.join(self.stick, 'no_wifi.txt'), '')
        rc, out = self.call('arm', stdin='no\n', args=['--no-reboot'], ARCO_SELFFLASH_TEST='1')
        self.assertIn('Size:    0.0 GB unpacked according to the .rawsize (not verified yet', out)
        self.assertIn('Time:    about 1 min of writing', out)

    def test_a_restore_is_not_said_to_be_size_checked(self):
        self.image(sidecar=True, name='arco-emmc-backup-unbound.img.gz')
        rc, out = self.call('arm', stdin='no\n', args=['--no-reboot'], ARCO_SELFFLASH_TEST='1')
        self.assertNotIn('Size and checksum were checked', out)
        self.assertIn('nothing is written unless that succeeds', out)


# ---- a backup is written as a new set beside the current one and its .previous -----------------------------------
class BackupRoom(Rig):
    NAME = 'arco-emmc-backup-unbound.img.gz'
    OVER = r'''
detect_emmc(){ echo /dev/fakeemmc; }
find_usb_dir(){ echo "$FAKE_USB"; }
estimate_backup_size(){ echo "$FAKE_NEED $FAKE_NEED"; }
fs_flashable(){ return 0; }
'''

    def setUp(self):
        super().setUp()
        write(os.path.join(self.bin, 'df'), '#!/bin/bash\necho Avail\necho "$FAKE_FREE"\n', 0o755)
        with open(self.overrides, 'a', encoding='utf-8', newline='\n') as f:
            f.write(self.OVER)
        self.env.update(FAKE_USB=self.stick, FAKE_NEED='1000000', ARCO_BACKUP_NAME=self.NAME)

    def put(self, name, size):
        write(os.path.join(self.stick, name), b'x' * size)

    def backup(self, free):
        return self.call('backup_emmc', stdin='no\n', args=['--no-reboot'], FAKE_FREE=str(free))

    def test_enough_free_room(self):
        rc, out = self.backup(2000000)
        self.assertNotIn('does not have room', out)
        self.assertIn('nothing changed', out)                       # got as far as the question

    def test_a_leftover_new_set_counts_as_room(self):
        self.put(self.NAME + '.new.001', 300000)
        self.put(self.NAME + '.new.002', 300000)
        rc, out = self.backup(500000)
        self.assertNotIn('does not have room', out)
        self.assertIn('left by an interrupted run is deleted first', out)

    def test_room_only_if_the_previous_goes_is_refused_and_explained(self):
        self.put(self.NAME, 400000)
        self.put(self.NAME + '.previous', 800000)
        rc, out = self.backup(500000)
        self.assertNotEqual(rc, 0, out)
        self.assertIn('does not have room', out)
        self.assertIn('would fit only if %s on the stick checks good' % self.NAME, out)

    def test_split_sets_are_listed_as_sets(self):
        self.put(self.NAME + '.001', 300000)
        self.put(self.NAME + '.002', 300000)
        self.put(self.NAME + '.unverified', 100000)
        rc, out = self.backup(10)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(out.count('  %s  (' % self.NAME), 1, out)
        self.assertIn('%s.unverified  (0.0 GB) — did NOT match its checksum' % self.NAME, out)
        self.assertNotIn('.001  (', out)


# ---- --check: restorable here? asks nothing, writes nothing ------------------------------------------------------
class CheckMode(Rig):
    OVER = r'''
detect_emmc(){ echo /dev/fakeemmc; }
usb_device_of(){ echo "${FAKE_SRCDEV:-/dev/fakestick}"; }
'''

    def setUp(self):
        super().setUp()
        self.env['ARCO_RESTORING'] = '1'
        with open(self.overrides, 'a', encoding='utf-8', newline='\n') as f:
            f.write(self.OVER)
        write(os.path.join(self.bin, 'findmnt'), '#!/bin/bash\necho "${FAKE_FSTYPE:-vfat}"\n', 0o755)
        write(os.path.join(self.bin, 'modinfo'),
              '#!/bin/bash\ncase "$1" in vfat|exfat|ext4) exit 0 ;; esac\nexit 1\n', 0o755)

    def check(self, image, **env):
        return self.call('check_image', args=['--check', '--image', image], **env)

    def nothing_written(self, before, out):
        self.assertFalse(os.path.exists(self.sd), out)
        self.assertFalse(os.path.exists(self.it), out)
        self.assertEqual(os.listdir(self.units), [], out)
        self.assertEqual(self.stick_snapshot(), before, out)
        self.assertEqual(os.listdir(self.tmpdir), [], out)
        self.assertNotIn('WARRANTY', out)                  # no disclaimer
        self.assertNotIn('[y/n]', out)

    def test_restorable(self):
        img = self.image(sidecar=True, name='arco-emmc-backup-unleashed.img.gz')
        before = self.stick_snapshot()
        rc, out = self.check(img)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.rstrip('\n').splitlines()[-1],
                         'CHECK OK image=arco-emmc-backup-unleashed.img.gz target=/dev/fakeemmc raw=%d' % (3 * 1024 * 1024))
        self.nothing_written(before, out)

    def test_a_split_set_by_its_base_name(self):
        img = self.image(name='arco-emmc-backup-unbound.img.gz', split=3)
        rc, out = self.check(img)
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.rstrip('\n').splitlines()[-1].endswith('raw=%d' % (3 * 1024 * 1024)), out)

    def test_a_stream_damaged_before_its_hash_was_taken(self):
        """the sha256 matches and the trailer too -- only unpacking all of it shows the damage"""
        import hashlib
        img = self.image(raw=os.urandom(512 * 1024), sidecar=True)
        gz = bytearray(read(img, 'rb'))
        gz[len(gz) // 2] ^= 0xff
        write(img, bytes(gz))
        write(img + '.sha256', '%s  %s\n' % (hashlib.sha256(bytes(gz)).hexdigest(), os.path.basename(img)))
        rc, out = self.check(img)
        self.assertEqual(rc, 1, out)
        self.assertIn('does not unpack as a complete gzip stream', out)
        self.assertNotIn('CHECK OK', out)

    def test_a_wrong_rawsize_is_refused(self):
        img = self.image(sidecar=False)
        write(img + '.rawsize', '%d\n' % (3 * 1024 * 1024 + 1))
        rc, out = self.check(img)
        self.assertEqual(rc, 1, out)
        self.assertNotIn('CHECK OK', out)

    def test_too_large_for_the_target(self):
        img = self.image(sidecar=True)
        self.device_size(2 * 1024 * 1024)
        rc, out = self.check(img)
        self.assertEqual(rc, 1, out)
        self.assertIn('does NOT fit', out)

    def test_a_stick_the_initramfs_cannot_mount(self):
        img = self.image(sidecar=True)
        rc, out = self.check(img, FAKE_FSTYPE='ntfs')
        self.assertEqual(rc, 1, out)
        self.assertIn('cannot mount', out)

    def test_the_image_on_the_emmc_itself(self):
        img = self.image(sidecar=True)
        rc, out = self.check(img, FAKE_SRCDEV='/dev/fakeemmc')
        self.assertEqual(rc, 1, out)
        self.assertIn('SAME device', out)

    def test_a_wrong_checksum(self):
        img = self.image(sidecar=True)
        write(img + '.sha256', '%s  x\n' % ('0' * 64))
        rc, out = self.check(img)
        self.assertEqual(rc, 1, out)
        self.assertIn('MISMATCH', out)

    def test_a_name_the_flasher_cannot_take(self):
        img = self.image(sidecar=True, name='my backup.img.gz')
        rc, out = self.check(img)
        self.assertEqual(rc, 1, out)
        self.assertIn('characters the flasher cannot take', out)

    def test_a_missing_image(self):
        rc, out = self.check(os.path.join(self.stick, 'none.img.gz'))
        self.assertEqual(rc, 1, out)
        self.assertIn('image not found', out)

    def test_usage(self):
        rc, out = self.run_sh([self.installer(), '--check'])
        self.assertEqual(rc, 2, out)
        rc, out = self.run_sh([self.installer(), '--bogus'])
        self.assertEqual(rc, 2, out)


if __name__ == '__main__':
    unittest.main()
