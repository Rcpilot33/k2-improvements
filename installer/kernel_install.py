"""Fetch and verify pinned K2 Plus images before writing the inactive slot."""
import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import stat
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from kernel_progress import MIB, report, track_blocks


UDISK = Path('/mnt/UDISK')
RELEASE = 'https://github.com/Rcpilot33/k2-improvements/releases/download/k2-plus-8ms-rc1/'
IMAGE = UDISK / 'k2-plus-1.1.8.0-8ms.img'
IMAGE_SIZE = 5392384
IMAGE_HASH = '49e5906d2c11e31e7cd8ec0200ba570ca0d23ffaf28bef96bc47fdbaf5dc8e33'
LEGACY_PADDED = 'dd004df0080045fb79c005e25616dfecb0393b65afb8843a9bdf45292947cc9b'
PREVIOUS = '4c45f5b5fea01d63415c2bed45c5d743dc383ba8442ec77184c8130d58e8e17d'
SIZE = 16 * 1024 * 1024
DEVICE = Path('/dev/mmcblk0p5')
DUAL_HASH = '19a475eeb28747badb00b7ee17b34bb40b70ab97b71f0a3a430415a9a1bd36ee'
DUAL_SIZE = 5392384
DUAL_PADDED = 'a7599527bb1ddb26d850293897b883131f5d63cad8a24b64c2043fc56b824353'
BLOCK = Path('/sys/class/block')
START = {4: 94208, 5: 126976, 6: 159744, 7: 774144}
SIZES = {4: SIZE, 5: SIZE, 6: 300 * MIB, 7: 300 * MIB}
SLOTS = {'A': (4, 6), 'B': (5, 7)}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, size):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size != size:
            raise RuntimeError('Unexpected file type or size for %s' % path)
        return f.read(size + 1)


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != 'https' or url.netloc not in (
                'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'):
            raise RuntimeError('Unexpected kernel download redirect.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_image(name, size):
    # Keep only the bounded asset in RAM. No partial file can survive a failed transfer.
    report('  Downloading %s from GitHub Releases...' % name)
    try:
        with build_opener(ReleaseRedirect()).open(RELEASE + name, timeout=30) as response:
            if response.status != 200 or response.headers.get('Content-Length') not in (None, str(size)):
                raise RuntimeError('Unexpected kernel download response or size.')
            blocks = iter(lambda: response.read(128 * 1024), b'')
            return b''.join(track_blocks('Download kernel', size, blocks))
    except HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError('Kernel release unavailable (HTTP 404). For offline installation, '
                               'place the verified image at %s.' % (UDISK / name)) from exc
        raise RuntimeError('Kernel download failed (HTTP %d). Check the release for %s.' %
                           (exc.code, name)) from exc
    except (OSError, HTTPException) as exc:
        raise RuntimeError('Kernel download interrupted. Check the connection and retry.') from exc


def load_image(expected):
    if expected == DUAL_PADDED:
        path, size, fingerprint = UDISK / 'k2-plus-dual-8ms.img', DUAL_SIZE, DUAL_HASH
    elif expected == LEGACY_PADDED:
        path, size, fingerprint = IMAGE, IMAGE_SIZE, IMAGE_HASH
    else:
        raise RuntimeError('No pinned release for this kernel.')
    if os.path.lexists(path):
        report('  Checking local kernel image %s...' % path)
        data = read_file(path, size)
    else:
        data = download_image(path.name, size)
    if len(data) != size or sha(data) != fingerprint:
        raise RuntimeError('Custom kernel image SHA-256 mismatch.')
    image = data.ljust(SIZE, b'\0')
    if sha(image) != expected:
        raise RuntimeError('Padded boot image SHA-256 mismatch.')
    report('  Verified kernel size, file SHA-256 and padded boot SHA-256.')
    return image


def check_storage(target):
    mounts = [row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines()]
    # Extended MMC partitions may have a dynamically assigned major/minor.
    shared = BLOCK / 'mmcblk0p14'
    dev = (shared / 'dev').read_text().strip()
    if (int((shared / 'partition').read_text()) != 14 or
            [(r[2], r[3]) for r in mounts if r[4] == str(UDISK)] != [(dev, '/')]):
        raise RuntimeError('Shared UDISK is not mounted on p14.')
    for n in START:
        node = BLOCK / ('mmcblk0p%d' % n)
        if (int((node / 'start').read_text()) != START[n]
                or int((node / 'size').read_text()) * 512 != SIZES[n]
                or (node / 'dev').read_text().strip() != '179:%d' % n):
            raise RuntimeError('Unexpected layout on p%d.' % n)
        if n in SLOTS[target] and (any((node / 'holders').iterdir())
                                   or any(r[2] == '179:%d' % n for r in mounts)):
            raise RuntimeError('Busy destination p%d.' % n)


def store_once(path, data, mode):
    # Publish only complete files. Never overwrite an unknown launcher or backup.
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix='.k2-stage-', delete=False) as f:
            tmp = Path(f.name)
            try:
                if len(data) >= MIB:
                    view = memoryview(data)
                    blocks = (view[i:i + MIB] for i in range(0, len(view), MIB))
                    for block in track_blocks('Backup boot image', len(view), blocks):
                        if f.write(block) != len(block):
                            raise RuntimeError('Short boot backup write.')
                    report('  Flushing backup to UDISK...')
                else:
                    f.write(data)
                f.flush()
                os.fchmod(f.fileno(), mode)
                os.fsync(f.fileno())
                os.link(tmp, path)
            finally:
                tmp.unlink()
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    if len(data) >= MIB:
        report('  Checking backup against the original boot image...')
    if read_file(path, len(data)) != data:
        raise RuntimeError('Existing file differs or readback failed for %s' % path)


def write_checked(device, data):
    device.seek(0)
    if device.write(data) != SIZE:
        raise RuntimeError('Short boot write.')
    report('  Flushing boot image to storage...')
    device.flush()
    os.fsync(device.fileno())
    report('  Checking boot image readback...')
    device.seek(0)
    if device.read(SIZE) != data:
        raise RuntimeError('Boot readback mismatch.')


def replace(device, prior_hash, image, recheck, target='B'):
    device.seek(0)
    original = device.read(SIZE)
    if len(original) != SIZE or sha(original) != prior_hash or len(image) != SIZE:
        raise RuntimeError('Boot image changed. Check the images again.')
    backup = UDISK / ('k2-boot%s-%s.img' % (target, prior_hash))
    store_once(backup, original, 0o600)
    print('  Original boot image verified at %s' % backup)
    recheck()
    try:
        report('  Writing the custom kernel to slot %s...' % target)
        write_checked(device, image)
    except BaseException:
        try:
            report('  Write or verification interrupted. Restoring the original boot image...')
            write_checked(device, original)
        except BaseException as exc:
            raise RuntimeError('Boot restore failed. Stay on the running slot. Preserve %s for recovery.' % backup) from exc
        raise RuntimeError('Installation interrupted. Original boot image restored and verified.')


def open_partition(n, writable=False):
    path = DEVICE if n == 5 else Path('/dev/mmcblk0p%d' % n)
    flags = os.O_RDWR | os.O_EXCL if writable else os.O_RDONLY
    device = os.fdopen(os.open(path, flags | os.O_NOFOLLOW), 'r+b' if writable else 'rb', buffering=0)
    try:
        node = os.fstat(device.fileno())
        if not stat.S_ISBLK(node.st_mode) or node.st_rdev != os.makedev(179, n):
            raise RuntimeError('Wrong block device for p%d.' % n)
        return device
    except BaseException:
        device.close()
        raise


def flash(prior_hash, image, recheck, target):
    check_storage(target)
    with open_partition(SLOTS[target][0], True) as device:
        replace(device, prior_hash, image, recheck, target)
