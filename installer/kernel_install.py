"""Offline, fixed-image writer for the K2 Plus inactive bootB partition only."""
import hashlib
import os
from pathlib import Path
import stat
import tempfile


UDISK = Path('/mnt/UDISK')
IMAGE = UDISK / 'k2-plus-1.1.8.0-8ms.img'
IMAGE_SIZE = 5392384
IMAGE_HASH = '49e5906d2c11e31e7cd8ec0200ba570ca0d23ffaf28bef96bc47fdbaf5dc8e33'
PREVIOUS = '4c45f5b5fea01d63415c2bed45c5d743dc383ba8442ec77184c8130d58e8e17d'
SIZE = 16 * 1024 * 1024
DEVICE = Path('/dev/mmcblk0p5')
SYS = Path('/sys/class/block/mmcblk0p5')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, size):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size != size:
            raise RuntimeError('Unexpected file type or size for %s' % path)
        return f.read(size + 1)


def load_image(expected):
    if not IMAGE.exists():
        raise RuntimeError('Copy the verified 8 ms image to %s and try again.' % IMAGE)
    data = read_file(IMAGE, IMAGE_SIZE)
    if sha(data) != IMAGE_HASH:
        raise RuntimeError('Custom kernel image SHA-256 mismatch.')
    image = data.ljust(SIZE, b'\0')
    if sha(image) != expected:
        raise RuntimeError('Padded boot image SHA-256 mismatch.')
    return image


def check_storage():
    mounts = [row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines()]
    if [r[2] for r in mounts if r[4] == str(UDISK)] != ['179:14']:
        raise RuntimeError('Shared UDISK is not mounted on p14.')
    if ((SYS / 'start').read_text().strip() != '126976'
            or int((SYS / 'size').read_text()) * 512 != SIZE
            or (SYS / 'dev').read_text().strip() != '179:5'
            or any((SYS / 'holders').iterdir()) or any(r[2] == '179:5' for r in mounts)):
        raise RuntimeError('Unexpected or busy bootB partition.')


def store_once(path, data, mode):
    # Publish only complete files. Never overwrite an unknown launcher or backup.
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix='.k2-stage-', delete=False) as f:
            tmp = Path(f.name)
            try:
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
    if read_file(path, len(data)) != data:
        raise RuntimeError('Existing file differs or readback failed for %s' % path)


def write_checked(device, data):
    device.seek(0)
    if device.write(data) != SIZE:
        raise RuntimeError('Short bootB write.')
    device.flush()
    os.fsync(device.fileno())
    device.seek(0)
    if device.read(SIZE) != data:
        raise RuntimeError('BootB readback mismatch.')


def replace(device, prior_hash, image, recheck):
    device.seek(0)
    original = device.read(SIZE)
    if len(original) != SIZE or sha(original) != prior_hash or len(image) != SIZE:
        raise RuntimeError('BootB changed. Check the images again.')
    backup = UDISK / ('k2-bootB-%s.img' % prior_hash)
    store_once(backup, original, 0o600)
    print('  Original bootB verified at %s' % backup)
    recheck()
    try:
        write_checked(device, image)
    except BaseException:
        try:
            write_checked(device, original)
        except BaseException as exc:
            raise RuntimeError('BootB restore failed. Stay on A. Preserve %s for recovery.' % backup) from exc
        raise RuntimeError('Installation interrupted. Original bootB restored and verified.')


def flash(prior_hash, image, recheck):
    check_storage()
    flags = os.O_RDWR | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(DEVICE, flags), 'r+b', buffering=0) as device:
        node = os.fstat(device.fileno())
        if not stat.S_ISBLK(node.st_mode) or node.st_rdev != os.makedev(179, 5):
            raise RuntimeError('Wrong bootB device.')
        replace(device, prior_hash, image, recheck)
