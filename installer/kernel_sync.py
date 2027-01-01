"""Stream a verified root and optional custom boot image to its inactive slot during opt-in installation."""
from contextlib import ExitStack
import hashlib
import io
import os
import shutil
import stat
import tempfile

import kernel_install as writer
from kernel_progress import MIB, report, track_blocks


def transfer(source, dest, size, expected, label):
    source.seek(0)
    if dest is not None:
        dest.seek(0)
    digest = hashlib.sha256()
    blocks = iter(lambda: source.read(128 * 1024), b'')
    for block in track_blocks(label, size, blocks):
        digest.update(block)
        if dest is not None and dest.write(block) != len(block):
            raise RuntimeError('Short write during ' + label)
    if digest.hexdigest() != expected:
        raise RuntimeError('Checksum mismatch during ' + label)
    if dest is not None:
        report('  Flushing ' + label + '...')
        dest.flush()
        os.fsync(dest.fileno())


def backup(device, n, expected, stack):
    size = writer.SIZES[n]
    path = writer.UDISK / ('k2-p%d-%s.img' % (n, expected))
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=writer.UDISK, prefix='.k2-copy-') as tmp:
            transfer(device, tmp, size, expected, 'Backup p%d' % n)
            os.link(tmp.name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    else:
        transfer(device, None, size, expected, 'Check original p%d' % n)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    saved = stack.enter_context(os.fdopen(os.open(path, flags), 'rb'))
    if not stat.S_ISREG(os.fstat(saved.fileno()).st_mode):
        raise RuntimeError('Invalid backup file for p%d.' % n)
    transfer(saved, None, size, expected, 'Verify backup p%d' % n)
    report('  Verified ' + str(path))
    return saved


def install_pair(active, hashes, image, expected_boot, recheck):
    """The source is always stock. Never write the stock boot over a matching custom kernel."""
    target = {'A': 'B', 'B': 'A'}[active]
    writer.check_storage(target)
    src = writer.SLOTS[active][1]
    boot, root = writer.SLOTS[target]
    plan = {root: hashes[src]}
    if hashes[boot] != expected_boot:
        if image is None or len(image) != writer.SIZES[boot] or writer.sha(image) != expected_boot:
            raise RuntimeError('Custom boot image missing or changed.')
        plan[boot] = expected_boot
    needed = sum(writer.SIZES[n] for n in plan)
    if shutil.disk_usage(writer.UDISK).free < needed + 32 * MIB:
        raise RuntimeError('Insufficient UDISK space for verified backups.')
    with ExitStack() as stack:
        devices, backups = {}, {}
        sources = {root: stack.enter_context(writer.open_partition(src))}
        if boot in plan:
            sources[boot] = io.BytesIO(image)
        for dst in plan:
            devices[dst] = stack.enter_context(writer.open_partition(dst, True))
            backups[dst] = backup(devices[dst], dst, hashes[dst], stack)
        touched = []
        try:
            for dst, expected in plan.items():
                recheck()
                touched.append(dst)
                size = writer.SIZES[dst]
                label = 'Copy p%d to p%d' % (src, dst) if dst == root else 'Write custom p%d' % dst
                transfer(sources[dst], devices[dst], size, expected, label)
                transfer(devices[dst], None, size, expected, 'Verify p%d' % dst)
            recheck()
        except BaseException as error:
            report('  Copy stopped. Keep slot %s selected.' % active)
            for dst in reversed(touched):
                try:
                    recheck()
                    size = writer.SIZES[dst]
                    transfer(backups[dst], devices[dst], size, hashes[dst], 'Restore p%d' % dst)
                    transfer(devices[dst], None, size, hashes[dst], 'Verify restored p%d' % dst)
                except BaseException as failure:
                    raise RuntimeError('Recovery incomplete. Stay on %s and preserve UDISK backups.'
                                       % active) from failure
            if touched:
                raise RuntimeError('Copy interrupted. Original images restored and verified.') from error
            raise
