#!/usr/bin/python3 -IBS
"""F008 Cartographer launcher. Bound to the local probe at installation."""
import glob
import gzip
import hashlib
import os
import stat
import subprocess
import sys
import time

BIN = '/mnt/UDISK/bin/'
LINK = BIN + 'usb_bridge_new'
CUSTOM_ROOT = '7'
DUAL = False
SELF = BIN + ('k2-kernel-dual-p' + CUSTOM_ROOT if DUAL else 'k2-kernel-probe')
ORIGINAL = '/mnt/UDISK/root/k2-improvements/features/cartographer/usb_bridge_new'
ALIAS = '/dev/cartographer'
UPDATER = '/rom/usr/bin/upgrade-server'
CONFIG = '/mnt/UDISK/printer_data/config/custom/cartographer.cfg'
USB = '/sys/bus/usb/devices/'
PROBE = USB + '1-1.2.4'
TTY = '/sys/class/tty/'
SERIAL = '@SERIAL@'
FINGERPRINTS = {
    ORIGINAL: 'acab226e89a065f4255906196e52ea6f6f3fcb0d2bf2f3ef7a765a625fb707df',
    CONFIG: '@CONFIG@',
    UPDATER: '2ce038cd2a21a74f2cfb4e601d84ec94d1f995882f249663e060fe9c9a4a3f18',
    '/etc/init.d/cartographer': '3ab041ac7cb0b85d5c956f8fda430c29632a30e8e22d9e233474da1be740368a',
}
BUILDS = {
    'stock': ('cf161844e5a0e1fdc8ebcccefa8fa411d2742cff6b3bc4786c91c19b3300a763',
          'ed335cade2190519469c2cc005518edb6ff4be756b6676b0d4fd3e9a35ea3b34'),
    'stock182': ('64f0b215f9646756c923b52733618b41a22341497ae2a2b9d7cf97b5a184ced2',
                 'ed335cade2190519469c2cc005518edb6ff4be756b6676b0d4fd3e9a35ea3b34'),
    'dual': ('5c0ffb3aa9f9326a9177ccf9af9cf188a1cca639e4d84e988b6f71531015f79d',
             '4cad2dec0bf7f36cef168940429e3063a52a172621f8954d113daff190e2dc48'),
    'custom': ('2369a367cc002e20ad51b1ed23bb121d0afebbd979f661bbcfee2a96f9103753',
          '4cad2dec0bf7f36cef168940429e3063a52a172621f8954d113daff190e2dc48')
}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def text(path):
    with open(path) as f:
        return f.read().rstrip('\0\n')


def digest(path, opener=open):
    h = hashlib.sha256()
    with opener(path, 'rb') as f:
        for block in iter(lambda: f.read(65536), b''):
            h.update(block)
    return h.hexdigest()


def identify(fingerprints=FINGERPRINTS, custom_root=CUSTOM_ROOT, dual=DUAL):
    model = subprocess.check_output(['/usr/bin/get_sn_mac.sh', 'model'], timeout=5)
    require(model.strip() == b'F008', 'model')
    mount = [r.split()[2] for r in text('/proc/self/mountinfo').splitlines()
             if r.split()[4] == '/rom']
    require(mount in (['179:6'], ['179:7']), 'ROM device')
    p = mount[0][-1]
    for path in ('/proc/cmdline', '/proc/device-tree/chosen/bootargs'):
        roots = [s for s in text(path).split() if s.startswith('root=')]
        require(roots == ['root=/dev/mmcblk0p' + p], 'root mismatch')
    if p == custom_root:
        allowed = [BUILDS['dual' if dual else 'custom']]
    else:
        allowed = [BUILDS['stock'], BUILDS['stock182']] if dual else [BUILDS['stock']]
    require((digest('/sys/kernel/notes'), digest('/proc/config.gz', gzip.open)) in allowed,
            'running kernel mismatch')
    for path, expected in fingerprints.items():
        require(digest(path) == expected, 'installation mismatch ' + path)
    require(os.access(ORIGINAL, os.X_OK), 'original missing')
    return p


def exclusive():
    for path in glob.glob('/proc/[0-9]*/comm'):
        if path.split('/')[2] == str(os.getpid()):
            continue
        try:
            require(text(path) != 'usb_bridge_new', 'another bridge active')
        except (FileNotFoundError, ProcessLookupError):
            continue


def choose(p):
    exclusive()
    ports = glob.glob(TTY + 'ttyACM*')
    require(p in ('6', '7'), 'unsupported partition')
    if p != CUSTOM_ROOT:
        require(not ports and not os.path.lexists(ALIAS), 'stock probe conflict')
        return ORIGINAL
    require(len(ports) <= 1, 'ambiguous ACM devices')
    if not ports or not os.path.exists(PROBE + '/idProduct'):
        return None
    tty = ports[0]
    name = os.path.basename(tty)
    require(name.startswith('ttyACM') and name[6:].isdigit(), 'bad tty')
    dev = os.path.realpath(tty + '/device')
    require(dev == os.path.realpath(PROBE + ':1.0') and
            os.path.dirname(dev) == os.path.realpath(PROBE), 'unexpected USB topology')
    if not os.path.exists(dev + '/driver'):
        return None
    require(os.path.basename(os.path.realpath(dev + '/driver')) == 'cdc_acm', 'driver')
    require([text(PROBE + '/' + attr) for attr in ('idVendor', 'idProduct', 'product')]
            == ['1d50', '614e', 'stm32g431xx'] and digest(PROBE + '/serial') == SERIAL,
            'different probe')
    port = '/dev/' + name
    if not os.path.lexists(port):
        return None
    node = os.lstat(port)
    require(stat.S_ISCHR(node.st_mode) and text(tty + '/dev') ==
            '%d:%d' % (os.major(node.st_rdev), os.minor(node.st_rdev)), 'wrong device node')
    require(not os.path.lexists(ALIAS) or
            (os.path.islink(ALIAS) and os.readlink(ALIAS) == port), 'alias in use')
    return port


def selected():
    require(os.path.islink(LINK) and os.readlink(LINK) == SELF, 'route not selected')


def launch():
    selected()
    p = identify()
    for attempt in range(120):
        dest = choose(p)
        if dest is not None:
            break
        time.sleep(1)
    else:
        raise RuntimeError('probe enumeration timeout')
    selected()
    require(choose(p) == dest, 'route changed')
    if dest == ORIGINAL:
        tmp = LINK + '.p' + CUSTOM_ROOT + '-return'
        os.symlink(ORIGINAL, tmp)
        try:
            selected()
            os.replace(tmp, LINK)
        except BaseException:
            os.unlink(tmp)
            raise
        os.sync()
        require(os.readlink(LINK) == ORIGINAL, 'stock link')
        os.execv(ORIGINAL, [ORIGINAL] + sys.argv[1:])
        return
    if not os.path.lexists(ALIAS):
        os.symlink(dest, ALIAS)
    require(os.readlink(ALIAS) == dest and choose(p) == dest, 'alias verification')
    print('K2 native probe', dest, flush=True)
    # Match the tested procd trial behavior. No open serial descriptor.
    os.execv('/bin/sleep', ['sleep', '86400'])

if __name__ == '__main__':
    launch()
