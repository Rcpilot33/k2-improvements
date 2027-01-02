"""Read-only K2 Plus checks shared by probe conversion and development slot tools."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from urllib.request import urlopen
import zlib

import kernel_probe as launcher
from kernel_progress import MIB, track_blocks


LEGACY_PADDED = 'dd004df0080045fb79c005e25616dfecb0393b65afb8843a9bdf45292947cc9b'
PREVIOUS = '4c45f5b5fea01d63415c2bed45c5d743dc383ba8442ec77184c8130d58e8e17d'
DUAL_PADDED = 'a7599527bb1ddb26d850293897b883131f5d63cad8a24b64c2043fc56b824353'
SLOTS = {'A': (4, 6), 'B': (5, 7)}
PRINT = '/usr/sbin/fw_printenv'
SET = '/usr/sbin/fw_setenv'
RTC = Path('/sys/devices/platform/soc@3000000/7090000.rtc/flag')
BIN = Path('/mnt/UDISK/bin')
LINK = BIN / 'usb_bridge_new'
LEGACY = BIN / 'rc2-probe-route'
ROUTE = LEGACY if os.path.lexists(LEGACY) else BIN / 'k2-kernel-probe'
DUAL_ROUTES = {'A': BIN / 'k2-kernel-dual-p6', 'B': BIN / 'k2-kernel-dual-p7'}
BRIDGE = Path('/mnt/UDISK/root/k2-improvements/features/cartographer/usb_bridge_new')
PROBE = Path('/dev/cartographer')
ENV_SIZE = 0x20000
STOCK = 'cf161844e5a0e1fdc8ebcccefa8fa411d2742cff6b3bc4786c91c19b3300a763'
CUSTOM = '2369a367cc002e20ad51b1ed23bb121d0afebbd979f661bbcfee2a96f9103753'
NOTES = {STOCK: 'stock 1.1.8.0 build', CUSTOM: 'custom 8 ms build'}
ROOT_HASH = '80de263d17d72fefaeecab8c204b7c325b3b56df5cccba3b7fbf158c98c38dd1'
PARTITIONS = {
    4: 'b4d9fbf968d5621776bdf5c33ec11f031e64222c4279d8db1fb61988d4787e7b',
    5: LEGACY_PADDED,
    6: ROOT_HASH, 7: ROOT_HASH,
}
STOCK_182 = '64f0b215f9646756c923b52733618b41a22341497ae2a2b9d7cf97b5a184ced2'
DUAL = launcher.BUILDS['dual'][0]
CUSTOM_BUILDS = (CUSTOM, DUAL)
NOTES[DUAL] = 'dual-slot custom 8 ms build'
NOTES[STOCK_182] = 'stock 1.1.8.2 build'
# Full partition SHA-256, including padding. Older stock is a backup source
# only. Never select it or install a custom kernel based on its version.
STOCK_PAIRS = {
    '1.1.6.4': ('dda4bf9e7cff733f4e02377554302fb4150b0cf6c77d89207bdc35939ae38b2e',
                '3fb0c0918efcc126c926144bee6876335f7b651975534dc21700db5d7d25d3ee'),
    '1.1.8.0': (PARTITIONS[4], ROOT_HASH),
    '1.1.8.2': ('f53a9087fede40ed5812495ee0f57f555114c6bde34674642f9ad9d654780862',
                '280751b95800dfe07f33e8eb1d93d2ee404bb325979d7556cc6a141144008a59'),
}
STOCK_NOTES = {'1.1.8.0': STOCK, '1.1.8.2': STOCK_182}
BUILDS = {boot: (version, STOCK_NOTES.get(version))
          for version, (boot, _) in STOCK_PAIRS.items()}
BUILDS[PARTITIONS[5]] = ('1.1.8.0', CUSTOM)
BUILDS[DUAL_PADDED] = (None, DUAL)
BUILDS[PREVIOUS] = ('1.1.8.0', 'previous')
OTHER = {'A': 'B', 'B': 'A'}
BASELINE_182 = 'bd4d6949b1527db98ffd2fa1384141cd073ed1fdfdefee71268a93e97f412de2'
TRIAL = (b'setenv boot_partition bootB;setenv root_partition rootfsB;'
         b'setenv mmc_root /dev/mmcblk0p7 rootwait k2_compaction_trial=1;'
         b'run setargs_mmc boot_normal')
# The RTC fastboot request is consumed by U-Boot. These setenv commands
# affect only that boot. Never save the custom selectors or call saveenv.
TRIAL_HANDLERS = {
    slot: (f'setenv boot_partition boot{slot};setenv root_partition rootfs{slot};'
           f'setenv mmc_root /dev/mmcblk0p{root} rootwait k2_kernel_trial=1;'
           'run setargs_mmc boot_normal').encode()
    for slot, (_, root) in SLOTS.items()
}
PROBE_PENDING = Path('/mnt/UDISK/root/.k2-improvements/installer-state/stock-probe-pending')
BASELINE = 'f674972779407ade7d1e4cdbec240587165d92c5d169a42d9f4a02ccd02c2fae'
# Verified against BASELINE with only old_version changed from 1.1.6.4 to 1.1.8.2.
BASELINE_180_FROM_182 = 'b4852224b0aca37a131e9b6fb4a1f6af0ea5c943b1458fb79d5aee56ec4b4981'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path, opener=open):
    h = hashlib.sha256()
    with opener(path, 'rb') as f:
        blocks = iter(lambda: f.read(131072), b'')
        if path in (part(6), part(7)):
            label = 'Reading root A (p6)' if path == part(6) else 'Reading root B (p7)'
            blocks = track_blocks(label, 300 * MIB, blocks)
        for block in blocks:
            h.update(block)
    return h.hexdigest()


def output(*args):
    return subprocess.check_output(args, timeout=5, stderr=subprocess.DEVNULL).strip()


def part(n):
    return Path('/dev/mmcblk0p%d' % n)


def running(cmdline, bootargs, mounts):
    roots = [x for x in cmdline.split() if x.startswith('root=')]
    other = [x for x in bootargs.rstrip('\0').split() if x.startswith('root=')]
    rom = [x.split()[2] for x in mounts.splitlines() if x.split()[4] == '/rom']
    for slot, n in [('A', 6), ('B', 7)]:
        if roots == other == ['root=' + str(part(n))] and rom == ['179:%d' % n]:
            return slot
    raise RuntimeError('Boot arguments and mounted /rom do not identify one slot.')


def saved(boot, root):
    for letter in ('A', 'B'):
        if (boot, root) == (('boot' + letter).encode(), ('rootfs' + letter).encode()):
            return letter
    raise RuntimeError('Saved boot and root settings are missing or inconsistent.')


def state():
    require(output('/usr/bin/get_sn_mac.sh', 'model') == b'F008', 'K2 Plus only.')
    active = running(*(Path(p).read_text() for p in (
        '/proc/cmdline', '/proc/device-tree/chosen/bootargs', '/proc/self/mountinfo')))
    selected = saved(output(PRINT, '-n', 'boot_partition'), output(PRINT, '-n', 'root_partition'))
    return active, selected, digest('/sys/kernel/notes')


def kernel_label(slot, build):
    name = {STOCK: 'Stock', STOCK_182: 'Stock', CUSTOM: 'Custom', DUAL: 'Custom'}.get(build, 'Unknown')
    return '%s (%s)' % (name, slot)


def environment(raw, older=False):
    require(len(raw) == 1048576 and zlib.crc32(raw[5:ENV_SIZE]) == int.from_bytes(raw[:4], 'little'),
            'Invalid settings length or CRC.')
    body, end, _ = raw[5:ENV_SIZE].partition(b'\0\0')
    rows = body.split(b'\0')
    values = dict(row.split(b'=', 1) for row in rows)
    require(end and len(values) == len(rows), 'Ambiguous settings record.')
    version = values.get(b'version')
    downgrade = version == b'1.1.8.0' and values.get(b'old_version') == b'1.1.8.2'
    # A completed USB upgrade or Cloud downgrade can leave this flag in
    # the previous generation. inspect_pair requires an otherwise exact match.
    stale = older and values.get(b'swu_next') == b'reboot' and (version == b'1.1.8.2' or downgrade)
    require(not values.get(b'swu_mode') and (not values.get(b'swu_next') or stale),
            'Firmware operation pending.')
    slot = saved(values[b'boot_partition'], values[b'root_partition'])
    require(values.get(b'boot_fastboot') in (TRIAL, b'fastboot', TRIAL_HANDLERS[OTHER[slot]]),
            'Unknown boot handler.')
    canonical = values.copy()
    canonical.update({b'boot_partition': b'bootA', b'root_partition': b'rootfsA',
                      b'boot_fastboot': b'fastboot'})
    if stale:
        del canonical[b'swu_next']
    normalized = b'\0'.join(sorted(k + b'=' + v for k, v in canonical.items()))
    baseline = BASELINE_182 if version == b'1.1.8.2' else BASELINE
    if downgrade:
        baseline = BASELINE_180_FROM_182
    require(hashlib.sha256(normalized).hexdigest() == baseline, 'Unqualified boot environment.')
    return values


def inspect_pair(pair, selected):
    require(all(len(raw) == 1048576 for raw in pair), 'Invalid settings length.')
    delta = (pair[0][4] - pair[1][4]) % 256
    require(delta in (1, 255), 'Ambiguous settings generations.')
    index = 0 if delta == 1 else 1
    records = [environment(raw, i != index) for i, raw in enumerate(pair)]
    current, previous = records[index], records[1-index]
    require(all(previous.get(key) == current.get(key) for key in (b'version', b'old_version')),
            'Different settings versions.')
    if previous.get(b'swu_next'):
        require(previous == {**current, b'swu_next': b'reboot'} and current[b'boot_fastboot'] == b'fastboot',
                'Unexpected previous firmware operation.')
    require(saved(current[b'boot_partition'], current[b'root_partition']) == selected,
            'Settings and vendor selection disagree.')
    return index, records


def pair():
    return tuple(part(n).read_bytes() for n in (2, 3))


def check_layout():
    require(os.path.realpath(SET) == PRINT and digest(PRINT) == digest('/rom' + PRINT),
            'Unexpected settings tool.')
    config = Path('/etc/fw_env.config')
    require(digest(config) == '5be1bdece5eedac0312f22eae7daa9b4b8404b1d8e1966c747aba8226e3a1aec',
            'Unknown environment layout.')
    rows = [s.split() for s in config.read_text().splitlines() if s.strip() and not s.lstrip().startswith('#')]
    require(len(rows) == 2, 'Unexpected settings devices.')
    for n, (path, offset, size) in enumerate(rows, 2):
        require(Path(path).resolve() == part(n) and int(offset, 0) == 0 and int(size, 0) == ENV_SIZE
                and Path('/sys/class/block/mmcblk0p%d/size' % n).read_text().strip() == '2048',
                'Unexpected settings device.')
    require(int(RTC.read_text(), 0) == 0 and 'k2_compaction_trial=' not in Path('/proc/cmdline').read_text(),
            'One-time boot request or trial detected.')
    for p in Path('/proc').glob('[0-9]*/comm'):
        try:
            name = p.read_text().strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        require(name not in ('swupdate', 'sysupgrade', 'fw_setenv'), 'Another update is active.')


def idle(s, cartographer=True, *, allow_homed=False, allow_warm_bed_chamber=False):
    require(s['webhooks']['state'] == 'ready' and s['motor_control']['motor_ready'] is True
            and s['print_stats']['state'] in ('standby', 'complete')
            and s['pause_resume']['is_paused'] is False and s['virtual_sdcard']['is_active'] is False
            and s['idle_timeout']['state'] in ('Ready', 'Idle')
            and ('k2_nozzle_video' not in s or s['k2_nozzle_video']['running'] is False),
            'Wait for ready motors, idle and 3DO off.')
    if not allow_homed:
        require(s['toolhead']['homed_axes'] == '', 'This action requires unhomed axes.')
    for name, label in (('extruder', 'Hotend'), ('heater_bed', 'Bed'),
                        ('heater_generic chamber_heater', 'Chamber')):
        h = s.get(name)
        require(isinstance(h, dict) and all(type(h.get(k)) in (int, float)
                                           for k in ('power', 'temperature', 'target'))
                and 0 < h['temperature'] < float('inf'), f'{label} heater readings invalid.')
        require(h['target'] == h['power'] == 0, f'Heaters must be off. Check the {label.lower()} heater.')
        if name == 'extruder' or not allow_warm_bed_chamber:
            require(h['temperature'] < 50, f"{label} must be below 50 C (currently {h['temperature']:.2f} C).")
    if cartographer:
        require(s['mcu cartographer']['mcu_version'] == 'CARTOGRAPHER v4 6.2.0',
                'This test pair requires the verified Cartographer V4 setup.')
    else:
        require('mcu cartographer' not in s and not os.path.lexists(PROBE)
                and not os.path.lexists(LINK), 'Unexpected Cartographer setup.')


def launcher_path(slot, build=CUSTOM):
    return DUAL_ROUTES[slot] if build == DUAL else ROUTE


def launcher_image(slot='B', build=CUSTOM):
    # Only hashes of local data are substituted in the executable.
    usb = Path(launcher.PROBE)
    require([(usb / attr).read_text().strip() for attr in ('idVendor', 'idProduct', 'product')]
            == ['1d50', '614e', 'stm32g431xx'] and (usb / 'serial').read_text().strip(),
            'Check the Cartographer USB port and identity.')
    config = Path(launcher.CONFIG)
    require(any(row.split('#')[0].strip().split() == ['serial:', '/dev/cartographer']
                for row in config.read_text().splitlines()), 'Unexpected Cartographer serial setting.')
    fingerprints = dict(launcher.FINGERPRINTS)
    fingerprints[launcher.CONFIG] = digest(config)
    root = str(SLOTS[slot][1])
    launcher.identify(fingerprints, root, build == DUAL)
    require(os.access('/bin/sleep', os.X_OK) and os.access('/usr/bin/python3', os.X_OK),
            'Probe launcher runtime unavailable.')
    return render_launcher(slot, build, digest(usb / 'serial'), fingerprints[launcher.CONFIG])


def render_launcher(slot, build, serial_hash, config_hash):
    root = str(SLOTS[slot][1])
    template = Path(launcher.__file__).read_text()
    template = template.replace("CUSTOM_ROOT = '7'", "CUSTOM_ROOT = '%s'" % root)
    if build == DUAL:
        template = template.replace('DUAL = False', 'DUAL = True')
    return template.replace('@SERIAL@', serial_hash).replace('@CONFIG@', config_hash).encode()


def check_launcher(slot='B', build=CUSTOM):
    route = launcher_path(slot, build)
    image = launcher_image(slot, build)
    require(route.is_file() and not route.is_symlink() and os.access(route, os.X_OK),
            'Custom probe launcher missing. Install from stock.')
    if route == LEGACY:
        require(digest(route) == '2c7fb2d5becdd3bc49cd1bf0069b0b744ca241344bd2b5269879e21cecdafac8'
                and digest(launcher.CONFIG) in route.read_text()
                and digest(Path(launcher.PROBE) / 'serial') in route.read_text(),
                'Existing test launcher or probe has changed.')
    elif digest(route) != hashlib.sha256(image).hexdigest():
        # Preserve the original B-only launcher when still bound to this probe.
        raw = route.read_bytes()
        serial = digest(Path(launcher.PROBE) / 'serial').encode()
        cfg = digest(launcher.CONFIG).encode()
        original = raw.replace(serial, b'@SERIAL@').replace(cfg, b'@CONFIG@')
        require(build == CUSTOM and slot == 'B' and raw.count(serial) == raw.count(cfg) == 1 and
                hashlib.sha256(original).hexdigest() ==
                '61e075f1d12c2dc28aaab523fae1dac5d9f4f4e577a2e688f0454166d6b972ac',
                'Custom probe launcher mismatch.')


def probe(native, route):
    if route == ROUTE:
        check_launcher()
    elif route in DUAL_ROUTES.values():
        check_launcher('A' if route == DUAL_ROUTES['A'] else 'B', DUAL)
    require(os.readlink(LINK) == str(route) and os.access(BRIDGE, os.X_OK),
            'Unexpected Cartographer service link.')
    port = os.readlink(PROBE)
    require(os.path.exists(port) and (port == '/dev/ttyACM0' if native
                                     else port.startswith('/dev/pts/')), 'Probe route mismatch.')
    owners, bridges = set(), []
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if (proc / 'comm').read_text().strip() == 'usb_bridge_new':
                bridges.append((proc / 'exe').resolve())
            for fd in (proc / 'fd').iterdir():
                if os.readlink(fd) == port:
                    owners.add(proc)
        except (FileNotFoundError, ProcessLookupError):
            continue
    require(bridges == ([] if native else [BRIDGE]), 'Unexpected probe bridge process.')
    require(len(owners) == 1 and any(arg.endswith(b'/klippy.py') for arg in
            (owners.pop() / 'cmdline').read_bytes().split(b'\0')[:5]), 'Check the Klipper probe connection.')


def guard(info, route, *, allow_homed=False, allow_warm_bed_chamber=False):
    check_layout()
    require(state() == info, 'Boot state changed. Recheck the printer.')
    query = ('webhooks=state&motor_control=motor_ready&print_stats=state&pause_resume=is_paused'
             '&virtual_sdcard=is_active&idle_timeout=state&toolhead=homed_axes'
             '&extruder&heater_bed&heater_generic%20chamber_heater')
    base = 'http://127.0.0.1:7125/printer/objects/'
    with urlopen(base + 'list', timeout=4) as response:
        objects = json.load(response)['result']['objects']
    require(('mcu cartographer' in objects) == (route is not None), 'Probe configuration mismatch.')
    if route is not None:
        query += '&mcu%20cartographer=mcu_version'
    if 'k2_nozzle_video' in objects:
        query += '&k2_nozzle_video=running'
    with urlopen(base + 'query?' + query, timeout=4) as response:
        status = json.load(response)['result']['status']
    require('k2_nozzle_video' not in objects or 'k2_nozzle_video' in status, '3DO status unavailable.')
    idle(status, route is not None, allow_homed=allow_homed, allow_warm_bed_chamber=allow_warm_bed_chamber)
    if route is not None:
        probe(info[2] in CUSTOM_BUILDS, route)
    current = pair()
    inspect_pair(current, info[1])
    return current


def boot_info(slot):
    n = SLOTS[slot][0]
    image = digest(part(n))
    require(image in BUILDS, 'Unrecognized kernel on p%d. Leave the slots unchanged.' % n)
    release, build = BUILDS[image]
    require(slot == 'B' or build not in (CUSTOM, 'previous'), 'B-only kernel on p4. Do not switch.')
    return image, (release, build)


def check_pr_touch():
    require(not os.path.lexists(PROBE_PENDING), 'Complete the pending probe change first.')
    with urlopen('http://127.0.0.1:7125/printer/objects/query?configfile=config&probe', timeout=4) as response:
        status = json.load(response)['result']['status']
    config = status['configfile']['config']
    require('probe' in status and 'prtouch_v3' in config
            and not any(key.startswith(('cartographer', 'mcu cartographer', 'k2_cartographer',
                                        'k2_prtouch_version_compat')) for key in config),
            'Verify native PR Touch before using the custom kernel.')
