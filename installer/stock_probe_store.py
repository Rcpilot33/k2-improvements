"""Durable, reversible file changes for the supervised stock probe conversion."""
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from stock_probe_plan import CFG, KLIPPY, PRINTER, regular, require, snapshot

STATE = 'mnt/UDISK/root/.k2-improvements/installer-state'
BASELINE = STATE + '/updater/verified-setup'
PENDING = 'stock-probe-pending'
# An interrupted write must leave Klipper unable to load a mixed probe setup.
BLOCK = regular(b'[include custom/.incomplete-probe-conversion.cfg]\n')


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(path, value):
    if value is None:
        path.unlink()
    else:
        with tempfile.TemporaryDirectory(dir=path.parent, prefix='.probe-') as tmp:
            staged = Path(tmp) / 'new'
            if 'link' in value:
                staged.symlink_to(value['link'])
            else:
                with staged.open('xb') as out:
                    out.write(base64.b64decode(value['data'], validate=True))
                    out.flush()
                    os.fchmod(out.fileno(), value['mode'])
                    os.fsync(out.fileno())
            os.replace(staged, path)
    sync_dir(path.parent)
    require(snapshot(path) == value, 'Readback failed for ' + str(path))


def clear_cache(source):
    cache = source.parent / '__pycache__'
    require(not cache.is_symlink(), 'Unexpected Klippy cache link')
    for path in [source.with_suffix('.pyc'), *cache.glob(source.stem + '.*.pyc')]:
        if path.is_file() and not path.is_symlink():
            path.unlink()
            sync_dir(path.parent)


class Store:
    def __init__(self, root):
        self.root = root
        self.pending = root / STATE / PENDING

    def path(self, name):
        require(name.startswith((CFG, KLIPPY, 'etc/init.d/', 'etc/rc.d/', 'opt/etc/init.d/',
                                 'mnt/UDISK/bin/', 'usr/bin/')) and '..' not in Path(name).parts,
                'Invalid backup path')
        path = self.root / name
        parent = path.parent.resolve(strict=True)
        require(parent == path.parent or (name.startswith('opt/') and
                parent == self.root / 'mnt/UDISK/opt/etc/init.d'), 'Unexpected linked directory: ' + name)
        return path

    def create(self, changes, version, slot, boot, source='cartographer', probe=None, restored=False,
               build=None):
        require(source in ('cartographer', 'stock-probe'), 'Unknown probe setup')
        require(not os.path.lexists(self.pending), 'Finish the pending conversion first')
        self.check(changes, 0)
        record = dict(changes=changes, version=version, slot=slot, boot=boot,
                      source=source, probe=probe, restored=restored,
                      baseline=snapshot(self.root / BASELINE))
        if build is not None:
            record['build'] = build
        data = json.dumps(record).encode()
        self.pending.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=self.pending.parent, prefix='probe-backup-'))
        replace(tmp / 'files.json', regular(data, 0o600))
        replace(tmp / 'sha256', regular(hashlib.sha256(data).hexdigest().encode(), 0o600))
        replace(tmp / 'phase', regular(b'applying', 0o600))
        replace(tmp / 'source', regular(source.encode(), 0o600))
        tmp.rename(self.pending)
        sync_dir(self.pending.parent)
        require(self.load() == (record, 'applying'), 'Backup verification failed')
        print('Verified backup:', self.pending)

    def load(self):
        require(not self.pending.is_symlink() and self.pending.is_dir(), 'No valid conversion in progress')
        data = (self.pending / 'files.json').read_bytes()
        require(hashlib.sha256(data).hexdigest() == (self.pending / 'sha256').read_text(),
                'Backup checksum mismatch. Leave the printer stopped.')
        record = json.loads(data)
        if 'source' in record:
            require(record['source'] == (self.pending / 'source').read_text(), 'Backup source mismatch')
        return record, (self.pending / 'phase').read_text()

    def phase(self, value):
        replace(self.pending / 'phase', regular(value.encode(), 0o600))

    def check(self, changes, index=None):
        require(PRINTER in changes and not os.path.lexists(self.root / CFG / 'custom/.incomplete-probe-conversion.cfg'),
                'Cannot protect printer.cfg during file changes')
        for name, pair in changes.items():
            current = snapshot(self.path(name))
            allowed = [pair[index]] if index is not None else pair + ([BLOCK] if name == PRINTER else [])
            require(current in allowed, 'File changed outside this conversion: ' + name)

    def write(self, changes, index):
        self.check(changes, 0 if index else None)
        config = self.path(PRINTER)
        if snapshot(config) != BLOCK:
            replace(config, BLOCK)
        items = list(changes.items())
        if not index:
            items.reverse()
        for n, (name, pair) in enumerate(items, 1):
            if name == PRINTER:
                continue
            path = self.path(name)
            print('[%d/%d] %s' % (n, len(items), name))
            current = snapshot(path)
            require(current in pair, 'Concurrent change: ' + name)
            if current != pair[index]:
                replace(path, pair[index])
            if name.startswith(KLIPPY) and name.endswith('.py'):
                clear_cache(path)
        require(snapshot(config) == BLOCK, 'printer.cfg changed during conversion')
        replace(config, changes[PRINTER][index])
        self.check(changes, index)

    def apply(self):
        record, phase = self.load()
        require(phase == 'applying', 'Conversion already started')
        try:
            self.write(record['changes'], 1)
            self.phase('stock-probe' if record.get('source', 'cartographer') == 'cartographer'
                       else 'cartographer ' + record['boot'])
        except Exception:
            print('Write failed. Restoring the verified backup.')
            self.rollback(record['boot'])
            raise

    def rollback(self, boot):
        record, phase = self.load()
        source = record.get('source', 'cartographer')
        require(phase in ('applying', 'restoring') or
                (source == 'cartographer' and phase == 'stock-probe') or
                (source == 'stock-probe' and phase.startswith('cartographer ')), 'Rollback already staged')
        require(snapshot(self.root / BASELINE) == record['baseline'],
                'OTA baseline already changed. Retry verification.')
        self.check(record['changes'])
        self.phase('restoring')
        self.write(record['changes'], 0)
        self.phase(source + ' ' + boot)

    def archive(self):
        _, phase = self.load()
        setup = phase.split()[0]
        require(setup in ('stock-probe', 'cartographer'), 'File changes incomplete')
        # This file can keep removed extras eligible for future migrations.
        # Retire outgoing choices only after verification succeeds.
        previous = self.root / STATE / 'updater/installed-before-update'
        if previous.exists():
            require(not previous.is_symlink(), 'Unexpected linked update snapshot')
            removed = ({b'cartographer', b'cartographer-plate-workflow', b'global-touch-offsets'}
                       if setup == 'stock-probe' else {b'global-prtouch-offsets', b'plate-aware-mesh',
                                                     b'prtouch-adaptive-mesh'})
            original = previous.read_bytes()
            filtered = b''.join(line for line in original.splitlines(True) if line.strip() not in removed)
            if filtered != original:
                replace(previous, regular(filtered, snapshot(previous)['mode']))
        path = self.pending.with_name('stock-probe-backup-%d' % time.time_ns())
        self.pending.rename(path)
        sync_dir(path.parent)
        print('Retained conversion backup:', path)
