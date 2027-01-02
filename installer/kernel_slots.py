"""Opt-in K2 Plus slot controls for qualified images.

Only the vendor environment tool writes boot settings. Linux reboot is
opt-in after a verified switch. A slot letter alone proves nothing about
the kernel after a Creality update.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote
from urllib.request import urlopen
import zlib

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # Isolated Python (-I).
import kernel_install as writer
import kernel_probe as launcher
import kernel_recovery
import kernel_sync
from kernel_progress import MIB, track_blocks, transcript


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
    5: writer.LEGACY_PADDED,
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
BUILDS[writer.DUAL_PADDED] = (None, DUAL)
ROOT_RELEASES = {root: release for release, (_, root) in STOCK_PAIRS.items()}
# Display only. First 64 KiB of each known root, never used for write or boot decisions.
ROOT_PREVIEWS = {
    'cb220990d0f426bfd5b02d587fd46a5eb54993344a885cba47010184fcbaf290': '1.1.6.4',
    '63a6e195d72aa9f3ab540e37b14aad6e42a24f95babd2c38fbb2e363725dfc61': '1.1.8.0',
    '7baff06f41b6479828c6da569b72ce585dd189ba603d5a2e0e4c5be390342c36': '1.1.8.2',
}
BUILDS[writer.PREVIOUS] = ('1.1.8.0', 'previous')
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
    for slot, (_, root) in writer.SLOTS.items()
}
PROBE_PENDING = Path('/mnt/UDISK/root/.k2-improvements/installer-state/stock-probe-pending')
BASELINE = 'f674972779407ade7d1e4cdbec240587165d92c5d169a42d9f4a02ccd02c2fae'
# Verified against BASELINE with only old_version changed from 1.1.6.4 to 1.1.8.2.
BASELINE_180_FROM_182 = 'b4852224b0aca37a131e9b6fb4a1f6af0ea5c943b1458fb79d5aee56ec4b4981'
LOCAL_OTA = '33ec092039098dd3e8b3c5dcaf19511a241417dd349a2fa40e1aa567eb21cdf1'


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


def on_trial(info):
    active, selected, notes = info
    return (active != selected and notes in CUSTOM_BUILDS
            and 'k2_kernel_trial=1' in Path('/proc/cmdline').read_text().split())


def trial_handler_present(records):
    return any(r[b'boot_fastboot'] in TRIAL_HANDLERS.values() for r in records)


def summary(info, version, mode='cartographer'):
    active, selected, notes = info
    next_build = notes
    if selected != active:
        next_build = BUILDS.get(digest(part(writer.SLOTS[selected][0])), (None, None))[1]
    print('  Firmware version      %s' % (version or 'unknown'))
    print('  Current kernel        %s' % kernel_label(active, notes))
    if RTC.exists() and int(RTC.read_text(), 0) != 0:
        print('  Saved default         %s' % kernel_label(selected, next_build))
        print('\n  RTC request pending. The next boot may differ. Do not change firmware or slots.')
        return
    print('  Next boot             %s' % kernel_label(selected, next_build))
    if on_trial(info):
        print('\n  One-time custom boot. Restart Linux to return to stock. Do not update firmware.')
    elif selected != active:
        print('\n  Restart pending. Do not update firmware until the selected slot boots.')
    elif not supported(version, notes):
        print('\n  Unsupported build. Check Advanced diagnostics before proceeding.')
    elif notes in CUSTOM_BUILDS and mode == 'stock':
        print('\n  PR Touch. Switch to stock %s before preparing a Creality update.' % OTHER[active])
    elif notes in CUSTOM_BUILDS:
        print('\n  Option 4 prepares this slot. A Creality update can overwrite stock %s.' % OTHER[active])
    elif trial_handler_present(inspect_pair(pair(), selected)[1]):
        print('\n  Trial cleanup pending. Use option 4 to restore factory fastboot before switching.')


def slot_overview(info):
    active, selected, _ = info
    print('  Slot    Kernel                   Firmware     Boot selection', flush=True)
    versions = set()
    for slot, (boot, root) in writer.SLOTS.items():
        try:
            image = digest(part(boot))
            release, build = BUILDS.get(image, (None, None))
            if image not in BUILDS:
                label = 'Unknown'
            elif build == DUAL:
                label = 'Custom 8 ms (dual)'
            elif build == CUSTOM:
                label = 'Custom 8 ms (B only)'
            elif build == 'previous':
                label = 'Older custom (B only)'
            else:
                label = 'Stock ' + release
        except OSError:
            label = 'Unreadable'
        try:
            with part(root).open('rb') as source:
                prefix = hashlib.sha256(source.read(65536)).hexdigest()
            firmware = ROOT_PREVIEWS.get(prefix, 'Unknown')
            if firmware != 'Unknown':
                versions.add(firmware)
        except OSError:
            firmware = 'Unreadable'
        flags = [name for name, letter in [('Running', active), ('Next boot', selected)] if slot == letter]
        print('  %-7s %-24s %-12s %s' % (slot, label, firmware, ', '.join(flags) or '-'))
    print('  Firmware is a preview. Choose 1 to verify both full images and the probe.')
    if len(versions) > 1:
        print('  Firmware versions differ. Switching is blocked until they match.')


def show(info, version, *, overview=False):
    active, selected, notes = info
    if overview:
        slot_overview(info)
    else:
        print('  Installed firmware    %s' % (version or 'unknown'))
        print('  Running root          %s (p%s)' % (active, '6' if active == 'A' else '7'))
        print('  Running kernel        %s' % NOTES.get(notes, 'unrecognized build'))
        print('  Saved boot and root   %s' % selected)
    if on_trial(info):
        print('  One-time custom boot. Restart Linux to return to stock. Do not update firmware.')
    elif selected != active:
        print('\n  STOP. Running and saved slots differ. Do not update firmware.')
        print('  Complete the selected boot and check again.')
    elif not supported(version, notes):
        print('  Slot switching unavailable for this build. Review the installed setup.')
    elif notes in CUSTOM_BUILDS:
        print('  A firmware update from here can replace the stock fallback.')


def supported(version, notes):
    return version in STOCK_NOTES and (notes in (STOCK_NOTES[version], DUAL) or
                                       (version == '1.1.8.0' and notes == CUSTOM))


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
    root = str(writer.SLOTS[slot][1])
    launcher.identify(fingerprints, root, build == DUAL)
    require(os.access('/bin/sleep', os.X_OK) and os.access('/usr/bin/python3', os.X_OK),
            'Probe launcher runtime unavailable.')
    return render_launcher(slot, build, digest(usb / 'serial'), fingerprints[launcher.CONFIG])


def render_launcher(slot, build, serial_hash, config_hash):
    root = str(writer.SLOTS[slot][1])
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


def restore_stock_bridge(info, mode):
    active, selected, build = info
    # OTA releases can reuse the same kernel. Check the running build and
    # the launcher's actual dependencies independently of the release label.
    require(mode == 'cartographer' and active == selected and build in STOCK_NOTES.values(),
            'Expected the selected stock kernel after OTA.')
    previous = OTHER[active]
    require(os.readlink(LINK) in (str(DUAL_ROUTES[previous]), str(BRIDGE)) and not os.path.lexists(PROBE),
            'Cartographer route changed. Review the probe before continuing.')
    check_launcher(previous, DUAL)
    launcher.exclusive()
    # The verified launcher restores the stock bridge link itself. Do not
    # change slot selection or issue a separate Klipper restart here.
    subprocess.run(['/etc/init.d/cartographer', 'start'], check=True, timeout=15)
    for _ in range(30):
        if PROBE.exists():
            require(os.readlink(LINK) == str(BRIDGE) and os.readlink(PROBE).startswith('/dev/pts/'),
                    'Unexpected stock Cartographer route.')
            print('  Stock Cartographer USB bridge restored.')
            return
        time.sleep(1)
    raise RuntimeError('Cartographer USB bridge did not return. Check the probe before retrying.')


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


def select(values, target, prepare):
    desired = values.copy()
    desired.update({b'boot_partition': ('boot' + target).encode(),
                    b'root_partition': ('rootfs' + target).encode()})
    if prepare:
        desired[b'boot_fastboot'] = b'fastboot'
    return desired


def check_change(before, after, i, desired):
    j = 1 - i
    require(after[i] == before[i] and after[j][4] == (before[i][4] + 1) % 256
            and after[j][ENV_SIZE:] == before[j][ENV_SIZE:]
            and environment(after[j]) == desired, 'Settings readback failed. Do not reboot or update.')


def vendor_save(before, i, desired, prepare, recheck):
    # Rehearse each individual transaction on private RAM files before
    # changing a selector. An interrupted preparation can be run again.
    require(any(x.split()[1:3] == ['/tmp', 'tmpfs']
                for x in Path('/proc/mounts').read_text().splitlines()), 'RAM workspace unavailable.')
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='k2-slots-') as tmp:
        paths = [Path(tmp) / n for n in ('first', 'second')]
        config, script = Path(tmp) / 'config', Path(tmp) / 'pair'
        for path, data in zip(paths, before):
            path.write_bytes(data)
        config.write_text(''.join('%s 0x0 0x20000\n' % p for p in paths))
        keys = [b'boot_partition', b'root_partition']
        if prepare:
            keys.append(b'boot_fastboot')
        script.write_bytes(b''.join(k + b' ' + desired[k] + b'\n' for k in keys))
        subprocess.run([SET, '-c', str(config), '-s', str(script)], check=True, timeout=10)
        predicted = tuple(p.read_bytes() for p in paths)
        check_change(before, predicted, i, desired)
        require(recheck() == before, 'Settings changed before save.')
        subprocess.run([SET, '-s', str(script)], check=True, timeout=20)
        os.sync()
        require(pair() == predicted, 'Unexpected settings readback. Do not reboot or update.')
        return predicted


def relink(old, new):
    # Atomic link replacement keeps the running bridge process intact.
    with tempfile.TemporaryDirectory(dir=str(BIN), prefix='.k2-route-') as d:
        tmp = Path(d) / 'link'
        tmp.symlink_to(new)
        require(os.readlink(LINK) == str(old), 'Route changed before selection.')
        os.replace(tmp, LINK)
        os.sync()


def selection_guard(info, route, target_build):
    # The source kernel remains live until reboot, including on the way back to stock.
    current = guard(info, route)
    if route is None and DUAL in (info[2], target_build):
        check_pr_touch()
    return current


def commit(info, before, target, prepare, route, target_build):
    i, records = inspect_pair(before, info[1])
    desired = select(records[i], target, prepare)
    changed_link = target_build in CUSTOM_BUILDS and route == BRIDGE and target != info[0]
    destination = launcher_path(target, target_build)
    original = before
    try:
        if changed_link:
            require(guard(info, BRIDGE) == before, 'Printer changed.')
            relink(BRIDGE, destination)
            route = destination
        for _ in range(2 if prepare else 1):
            if prepare and records[0] == records[1] == desired:
                break
            before = vendor_save(before, i, desired, prepare, lambda: selection_guard(info, route, target_build))
            info = (info[0], target, info[2])
            require(selection_guard(info, route, target_build) == before, 'Saved selection not confirmed.')
            i, records = inspect_pair(before, target)
        require(records[i] == desired and (not prepare or records[1-i] == desired),
                'Incomplete selection. Check both settings copies before continuing.')
        return before, route
    except BaseException:
        # Only undo staging if both original records are still intact.
        if changed_link and os.readlink(LINK) == str(destination) and pair() == original and state()[1] == info[0]:
            relink(destination, BRIDGE)
        raise


def confirm_selection(info, target, build, quick_switch, prepare):
    active, _, notes = info
    if quick_switch:
        print('  Current kernel        ' + kernel_label(active, notes))
        print('  Switch to             ' + kernel_label(target, build))
        print('\n  This changes the default for future boots. SSH will disconnect.')
        print('  Stay at the printer with UART and FEL recovery available. No automatic rollback.')
        return input('  Switch kernels and reboot? [y/N] ').strip().lower() in ('y', 'yes')
    if prepare:
        print('  Restore factory fastboot and select %s in both settings copies.' % target)
        print('  A later Creality update can overwrite %s.' % OTHER[target])
        phrase = 'PREPARE ' + target
    else:
        print('  Save %s for the next boot. No automatic rollback.' % target)
        print('  After verification you can choose a Linux reboot or a manual power cycle.')
        print('  Stay at the printer with UART connected and FEL recovery available.')
        phrase = 'SWITCH ' + target
    return input('  Type %s to continue, or Enter to cancel > ' % phrase) == phrase


def offer_reboot(info, target, verified, route, build):
    active = info[0]
    print('  Saved %s and verified readback. Still running %s.' % (target, active))
    print('  Keep the printer idle. Do not update firmware until the selected slot boots.')
    print('  A Linux reboot disconnects SSH. Stay with the printer and verify it after startup.')
    phrase = 'REBOOT ' + target
    try:
        answer = input('  Type %s to reboot now, or Enter to power cycle manually > ' % phrase)
    except EOFError:
        answer = ''
    if answer != phrase:
        print('  No reboot requested. When cool and idle, power off, wait for fans and screen')
        print('  to stop, then power on and verify the slots.')
        return
    reboot_selected(info, target, verified, route, build)


def reboot_selected(info, target, verified, route, build):
    active, _, notes = info
    boxes = kernel_recovery.before_switch() if route is not None else None
    # The existing kernel and live probe still belong to the source slot.
    # The symlink and saved boot settings may already point at the destination.
    require(selection_guard((active, target, notes), route, build) == verified,
            'Settings changed after selection. Reboot cancelled.')
    if boxes is not None:
        kernel_recovery.arm(target, build, boxes)
    try:
        if boxes is not None:
            print('  Motor recovery check armed for slot %s. Expected CFS: %s' % (target, boxes))
        print('  Requesting Linux reboot to %s now.' % target, flush=True)
        subprocess.run(['/sbin/reboot'], check=True, timeout=10)
    except BaseException:
        if boxes is not None:
            kernel_recovery.disarm()
        raise


def prepared(records, slot='A'):
    return all(saved(v[b'boot_partition'], v[b'root_partition']) == slot
               and v[b'boot_fastboot'] == b'fastboot' and not v.get(b'swu_next') for v in records)


def check_updater():
    helper = '/etc/ota_bin/local_ota_update.sh'
    require(digest(helper) == digest('/rom' + helper) == LOCAL_OTA, 'Local updater not recognized.')


def ota_report(info):
    active, selected, build = info
    require(active == selected, 'Running and saved slots differ. Do not start a firmware change.')
    check_updater()
    target = 'B (p5/p7)' if selected == 'A' else 'A (p4/p6)'
    print('  Reviewed local updater would replace ' + target + ' and may update the shared bootloader.')
    print('  Touchscreen and USB behavior depends on the package. Downgrades are unverified.')
    if build in CUSTOM_BUILDS:
        print('  Experimental. The stock fallback can be lost. Shared settings may change.')
    check_layout()
    _, records = inspect_pair(pair(), selected)
    if prepared(records, active):
        print('  Both settings copies select %s with the factory handler.' % active)
    else:
        print('  HOLD. Use option 4 to prepare the running slot first.')


def boot_info(slot):
    n = writer.SLOTS[slot][0]
    image = digest(part(n))
    require(image in BUILDS, 'Unrecognized kernel on p%d. Leave the slots unchanged.' % n)
    release, build = BUILDS[image]
    require(slot == 'B' or build not in (CUSTOM, 'previous'), 'B-only kernel on p4. Do not switch.')
    return image, (release, build)


def verify_images(info, version, allow_mixed=False):
    print('  Checking both slots. Keep the printer idle and powered on.', flush=True)
    hashes, builds = {}, {}
    for slot, (boot, root) in writer.SLOTS.items():
        hashes[boot], (release, build) = boot_info(slot)
        hashes[root] = digest(part(root))
        if build == DUAL:
            release = ROOT_RELEASES.get(hashes[root])
            require(release in STOCK_NOTES, 'Unsupported custom root on p%d.' % root)
        require(hashes[root] == STOCK_PAIRS[release][1],
                'Unexpected image on p%d. Stop and review firmware.' % root)
        print('  p%d verified as %s, p%d verified for %s' %
              (boot, NOTES.get(build, 'older custom' if build == 'previous' else 'older stock'),
               root, release))
        builds[slot] = release, build
    active, _, notes = info
    require(builds[active] == (version, notes), 'Running firmware or kernel does not match its slot.')
    other_version, other_build = builds[OTHER[active]]
    require(notes not in CUSTOM_BUILDS or other_build in STOCK_NOTES.values(), 'No verified stock fallback.')
    if other_version != version:
        print('  Slot %s has %s. Switching is blocked until firmware matches.' %
              (OTHER[active], other_version))
        require(allow_mixed, 'Different firmware versions. Keep the running slot selected.')
    return hashes, other_build


def remote_release():
    # Read metadata only. The writer and slot guards exclusively use local pins.
    repo = Path(__file__).resolve().parents[1]
    branch = output('git', '-C', str(repo), 'symbolic-ref', '--quiet', '--short', 'HEAD')
    require(branch, 'Missing installer branch.')
    url = ('https://raw.githubusercontent.com/Rcpilot33/k2-improvements/refs/heads/'
           + quote(branch, safe='/') + '/installer/kernel_release.json')
    with urlopen(url, timeout=5) as response:
        data = response.read(8193)
    require(len(data) <= 8192, 'Kernel release information too large.')
    return json.loads(data)


def kernel_update_status(version, online):
    if version not in STOCK_NOTES:
        return 'unsupported'
    images = [digest(part(n)) for n in (4, 5)]
    if images[0] in (PARTITIONS[5], writer.PREVIOUS) or any(image not in BUILDS for image in images):
        return 'unknown'
    custom = [image for image in images if BUILDS[image][1] in (*CUSTOM_BUILDS, 'previous')]
    if not custom:
        return 'not_installed'
    if len(custom) != 1:
        return 'unknown'
    image = custom[0]
    if image == writer.PREVIOUS or (image == PARTITIONS[5] and version != '1.1.8.0'):
        return 'available'
    if image == writer.DUAL_PADDED:
        root = digest(part(6 + images.index(image)))
        if ROOT_RELEASES.get(root) not in STOCK_NOTES:
            return 'unknown'
        if ROOT_RELEASES[root] != version:
            return 'sync_required'
    if not online:
        return 'installed'
    try:
        release = remote_release()
        if not isinstance(release, dict) or release.get('model') != 'F008':
            return 'installed_offline'
        if image == writer.DUAL_PADDED:
            release = release.get('dual', {})
            if not isinstance(release, dict) or version not in release.get('firmware', []):
                return 'installed_offline'
            candidate = release.get('boot_sha256')
        elif release.get('firmware') == version:
            candidate = release.get('boot_b_sha256')
        else:
            return 'installed_offline'
        if candidate == image:
            return 'installed'
        if (isinstance(candidate, str) and re.fullmatch('[0-9a-f]{64}', candidate)
                and candidate not in BUILDS and isinstance(release.get('replaces'), list)
                and image in release['replaces']):
            return 'new_installer'
    except (OSError, ValueError, RuntimeError, TypeError, subprocess.SubprocessError):
        pass
    return 'installed_offline'


def install(info, before, version):
    active, _, notes = info
    target = OTHER[active]
    boot, root = writer.SLOTS[target]
    if notes in CUSTOM_BUILDS:
        verify_images(info, version)
        require(guard(info, launcher_path(active, notes)) == before, 'State changed while checking slots.')
        print('  Custom %s is already installed and running. Nothing changed.' % active)
        return
    hashes, build = verify_images(info, version, allow_mixed=True)
    prior = hashes[boot]
    sync = hashes[root] != hashes[writer.SLOTS[active][1]]
    # Preserve a verified B-only installation on its native firmware.
    # Every new write uses the same dual-slot image, including B on 1.1.8.0.
    legacy = target == 'B' and version == '1.1.8.0' and build == CUSTOM
    expected = PARTITIONS[5] if legacy else writer.DUAL_PADDED
    desired = CUSTOM if legacy else DUAL
    current = prior == expected
    route = launcher_path(target, desired)
    present = os.path.lexists(route)
    if present:
        check_launcher(target, desired)
        if current and not sync:
            print('  Custom %s and its launcher already verified. Nothing changed.' % target)
            return
    writer.check_storage(target)
    launcher_data = launcher_image(target, desired)
    image = None if current else writer.load_image(expected)
    if desired == DUAL:
        print('  Experimental dual-slot build. No automatic rollback.')
    if sync:
        print('  Back up p%d on UDISK. Replace the %s fallback root with %s from stock %s.' %
              (root, ROOT_RELEASES[hashes[root]], version, active))
        print('  Copy p%d to p%d and verify readback.' % (writer.SLOTS[active][1], root))
        print('  Both boot settings copies will select %s with factory fastboot.' % active)
    if current:
        print('  Custom kernel matches. Keep p%d unchanged.' % boot)
    else:
        print('  Back up boot%s and write the verified 8 ms image to p%d.' % (target, boot))
    if not present:
        print('  Stage the Cartographer launcher without changing the running probe.')
    print('  Slot %s stays selected. Keep power connected and leave the printer idle.' % active)
    phrase = 'INSTALL ' + target
    if input('  Type %s to continue, or Enter to cancel > ' % phrase) != phrase:
        print('  Cancelled. Nothing changed.')
        return

    def stable():
        require(guard(info, BRIDGE) == before, 'Printer changed. Stay on %s.' % active)
        writer.check_storage(target)

    def recheck():
        stable()
        check_launcher(target, desired)

    stable()
    require(verify_images(info, version, allow_mixed=True)[0] == hashes, 'Images changed. Start again.')
    stable()
    if not present:
        writer.store_once(route, launcher_data, 0o755)
    recheck()
    if sync:
        # Both redundant records must protect the source through an interrupted copy.
        _, records = inspect_pair(before, active)
        if not prepared(records, active):
            before, _ = commit(info, before, active, True, BRIDGE, False)
        recheck()
        kernel_sync.install_pair(active, hashes, image, expected, recheck)
    elif not current:
        writer.flash(prior, image, recheck, target)
    require(digest(part(boot)) == expected, 'Boot verification failed. Stay on %s.' % active)
    recheck()
    print('  Custom %s verified. Still running and saved on %s. Switch separately when ready.' %
          (target, active))


def require_stock(info, version):
    active, selected, notes = info
    require(active == selected and version in STOCK_NOTES and notes == STOCK_NOTES[version],
            'A one-time boot requires the running and saved stock slot.')
    require(not os.path.lexists(PROBE_PENDING), 'Complete the pending probe change first.')


def trial_candidate(info, version, before):
    i, records = inspect_pair(before, info[1])
    require(records[i].get(b'version', b'1.1.8.0') == version.encode()
            and all(r[b'boot_fastboot'] == b'fastboot' for r in records),
            'Verify firmware and restore factory fastboot before a one-time boot.')
    target = OTHER[info[0]]
    image, (release, build) = boot_info(target)
    require(build in CUSTOM_BUILDS and (build == DUAL or release == version),
            'A compatible custom kernel must already be installed in the other slot.')
    return target, image, build


def check_pr_touch():
    require(not os.path.lexists(PROBE_PENDING), 'Complete the pending probe change first.')
    status = kernel_recovery.get('printer/objects/query?configfile=config&probe')['status']
    config = status['configfile']['config']
    require('probe' in status and 'prtouch_v3' in config
            and not any(key.startswith(('cartographer', 'mcu cartographer', 'k2_cartographer',
                                        'k2_prtouch_version_compat')) for key in config),
            'Verify native PR Touch before using the custom kernel.')


def check_slot_probe(slot, build, route, *, verify_only=False):
    if build not in CUSTOM_BUILDS:
        return
    if route is not None:
        check_launcher(slot, build)
    else:
        require(verify_only or build == DUAL, 'The legacy custom kernel requires Cartographer.')
        check_pr_touch()


def trial_digest(settings):
    return hashlib.sha256(b''.join(settings)).hexdigest()


def restore_fastboot(settings, stock, recheck):
    # Only clean up an exact trial pair. Even a power loss between saves
    # leaves BOTH normal boot paths on stock, with factory fastboot newest.
    i, records = inspect_pair(settings, stock)
    factory = select(records[i], stock, True)
    require(records[i] == {**factory, b'boot_fastboot': TRIAL_HANDLERS[OTHER[stock]]}
            and records[1-i] == factory, 'Unexpected one-time boot settings.')
    for index in (i, 1-i):
        settings = vendor_save(settings, index, factory, True, recheck)
    require(recheck() == settings and prepared(inspect_pair(settings, stock)[1], stock),
            'Factory fastboot restoration incomplete.')


def finish_trial(previous, target, build, expected):
    """Restore fastboot access only. Returning to stock never depends on this hook."""
    import fcntl

    with open(__file__, 'rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stock = OTHER[target]
        info = state()
        require(build in CUSTOM_BUILDS and info[1] == stock and
                ((info == (target, stock, build) and on_trial(info)) or
                 (info[0] == stock and info[2] in STOCK_NOTES.values()
                  and 'k2_kernel_trial=' not in Path('/proc/cmdline').read_text())),
                'Unexpected startup after one-time boot request.')

        def recheck():
            require(time.monotonic() < kernel_recovery.WINDOW
                    and kernel_recovery.BOOT_ID.read_text().strip() != previous
                    and state() == info, 'Unexpected boot or cleanup window closed.')
            check_layout()  # includes RTC flag consumed and no active updater
            return pair()

        settings = recheck()
        require(trial_digest(settings) == expected, 'Boot settings changed since the trial was armed.')
        restore_fastboot(settings, stock, recheck)
        print('One-time boot request consumed. Factory fastboot restored. Default remains stock', stock)


def boot_once(info, before, version, route):
    stock = info[0]
    target, image, build = trial_candidate(info, version, before)
    if route is None:
        check_pr_touch()
    else:
        check_launcher(target, build)
    print('  Experimental one-time boot to custom %s. Stock %s stays the default.' % (target, stock))
    print('  Temporarily replace factory fastboot and request a Linux reboot. SSH will disconnect.')
    print('  After the bootloader consumes the request, the next normal boot returns to stock.')
    print('  No automatic reset if it hangs. Stay with the printer and have UART and FEL available.')
    if input('  Type TRIAL %s to continue, or Enter to cancel > ' % target) != 'TRIAL ' + target:
        print('  Cancelled. No boot changes.')
        return
    hashes, other = verify_images(info, version)
    require(other == build and hashes[writer.SLOTS[target][0]] == image, 'Destination changed.')

    def recheck():
        require(not os.path.lexists(PROBE_PENDING), 'Probe change pending.')
        current = guard(info, route)
        if route is None:
            check_pr_touch()
        return current

    require(recheck() == before, 'Printer changed during verification.')
    i, records = inspect_pair(before, stock)
    desired = {**records[i], b'boot_fastboot': TRIAL_HANDLERS[target]}
    staged = None
    hooked = requesting = False
    try:
        if route is not None:
            destination = launcher_path(target, build)
            relink(BRIDGE, destination)
            route = destination
        staged = vendor_save(before, i, desired, True, recheck)
        index, saved_records = inspect_pair(staged, stock)
        require(saved_records[index] == desired and saved_records[1-index] == records[i],
                'Stock fallback settings not confirmed.')
        kernel_recovery.arm(target, build, [], trial=trial_digest(staged))
        hooked = True
        os.sync()
        require(recheck() == staged, 'Printer changed before one-time boot.')
        print('  Both copies select stock %s. Requesting one boot to custom %s.' % (stock, target),
              flush=True)
        requesting = True
        RTC.write_text('bootloader\n')
        require(int(RTC.read_text(), 0) == 0x5f and pair() == staged, 'One-time request not confirmed.')
        subprocess.run(['/sbin/reboot'], check=True, timeout=10)
    except BaseException:
        # This driver has no verified cancellation command. Preserve the
        # boot route and cleanup hook if the RTC write may have taken effect.
        if requesting:
            print('  RTC may still be armed. The next boot may run custom. Do not change firmware.')
        else:
            if hooked:
                kernel_recovery.disarm()
            if route not in (None, BRIDGE) and pair() == (staged or before):
                relink(route, BRIDGE)
                route = BRIDGE
            if staged is not None and recheck() == staged:
                restore_fastboot(staged, stock, recheck)
        raise


def run(action, version, mode='cartographer'):
    info = state()
    active, selected, notes = info
    if action in ('check', 'check-local'):
        print(kernel_update_status(version, action == 'check'))
        return
    if action == 'summary':
        return summary(info, version, mode)
    if action == 'status':
        return show(info, version, overview=True)
    if action in ('trial', 'trial-available'):
        require_stock(info, version)
    if action == 'trial-available':
        check_layout()
        trial_candidate(info, version, pair())
        return
    if action == 'ota-bridge':
        return restore_stock_bridge(info, mode)
    if action != 'switch':
        show(info, version)
    if action == 'ota':
        return ota_report(info)
    trial_verify = action == 'verify' and on_trial(info)
    require(active == selected or trial_verify, 'Finish the pending boot before continuing.')
    require(action in ('install', 'verify', 'switch', 'trial', 'A', 'B', 'prepare-check', 'prepare'), 'Unknown action.')
    require(mode in ('cartographer', 'stock'), 'Unknown probe setup.')
    require(supported(version, notes), 'Unqualified firmware or kernel.')
    if mode == 'stock':
        require(action != 'install', 'Installing a custom kernel requires Cartographer.')
        if notes in CUSTOM_BUILDS and not trial_verify:
            require(notes == DUAL, 'The legacy custom kernel requires Cartographer.')
            require(action in ('switch', 'A', 'B', 'verify'),
                    'Switch to stock before preparing a Creality update with PR Touch.')
        route = None
    else:
        route = launcher_path(active, notes) if notes in CUSTOM_BUILDS else BRIDGE
    verify_only = action == 'verify'
    before = guard(info, route, allow_homed=verify_only)
    i, records = inspect_pair(before, selected)
    require(records[i].get(b'version', b'1.1.8.0') == version.encode(), 'Settings version mismatch.')
    if action == 'trial':
        return boot_once(info, before, version, route)
    require(action in ('prepare', 'prepare-check', 'verify') or not trial_handler_present(records),
            'Trial cleanup pending. Restore factory fastboot from stock with option 4 before switching.')
    if notes in CUSTOM_BUILDS and route is None:
        check_pr_touch()
    if action == 'install':
        return install(info, before, version)
    if action in ('prepare', 'prepare-check'):
        check_updater()
        print('  Preparing %s. The Creality updater can replace slot %s and the shared bootloader.' %
              (kernel_label(active, notes), OTHER[active]))
        if notes in CUSTOM_BUILDS:
            print('  Experimental direct update. This can overwrite the stock fallback.')
            print('  Shared settings may change. There is no automatic rollback.')
        if action == 'prepare-check':
            return
        if not prepared(records, active) or notes in CUSTOM_BUILDS:
            if not confirm_selection(info, active, notes, False, True):
                print('  Cancelled. No boot changes.')
                return
        verify_images(info, version, allow_mixed=True)
        require(guard(info, route) == before, 'State changed while checking slots.')
        check_updater()
        if not prepared(records, active):
            commit(info, before, active, True, route, False)
        print('  Both settings copies verified on %s. No firmware was installed.' % active)
        print('  Check the intended package and recovery plan before using the screen or USB.')
        return

    quick = action == 'switch'
    target = OTHER[active] if quick else action
    switching = target in OTHER and target != active
    if switching:
        image, (release, build) = boot_info(target)
        require((build == DUAL or release == version) and build in NOTES,
                'Different firmware or unsupported kernel on p%d. Do not switch.' % writer.SLOTS[target][0])
        check_slot_probe(target, build, route)
        if build == DUAL:
            print('  Experimental dual-slot kernel. No automatic rollback.')
        if route is not None:
            print('  Linux reboot allows one protected firmware restart for extruder fault CM-2798E.')
        if not confirm_selection(info, target, build, quick, False):
            print('  Cancelled. No boot changes.')
            return
    hashes, other_build = verify_images(info, version, allow_mixed=verify_only and not trial_verify)
    if verify_only and hashes[6] != hashes[7]:
        require(guard(info, route, allow_homed=True) == before, 'State changed while checking slots.')
        print('  Both image pairs and the active setup verified. Keep slot %s selected.' % active)
        return
    require(other_build in NOTES, 'Inactive kernel is not supported for switching.')
    check_slot_probe(OTHER[active], other_build, route, verify_only=verify_only)
    require(guard(info, route, allow_homed=verify_only) == before, 'State changed while checking slots.')
    if verify_only:
        print('  Both slots and the active setup verified.')
        return
    if not switching:
        print('  Already running and saved. Nothing changed.')
        return
    require(hashes[writer.SLOTS[target][0]] == image, 'Destination changed. Recheck the printer.')
    verified, next_route = commit(info, before, target, False, route, build)
    if quick:
        print('  Saved %s and verified readback.' % target)
        reboot_selected(info, target, verified, next_route, other_build)
    else:
        offer_reboot(info, target, verified, next_route, other_build)


def locked_run(action, *args):
    import fcntl

    # A status refresh can overlap verification. New actions default to exclusive.
    readers = ('summary', 'status', 'verify', 'check', 'check-local', 'ota', 'trial-available')
    mode = fcntl.LOCK_SH if action in readers else fcntl.LOCK_EX
    with open(__file__, 'rb') as lock:
        try:
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            print('  Another kernel operation is in progress. Wait for it to finish and try again.',
                  file=sys.stderr)
            return os.EX_TEMPFAIL
        run(action, *args)
    return 0


if __name__ == '__main__':
    with transcript():
        try:
            sys.exit(locked_run(*sys.argv[1:]))
        except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
                EOFError, subprocess.SubprocessError) as exc:
            print('  Stopped. %s' % exc)
            print('  Verify the settings before rebooting or changing firmware.')
            sys.exit(1)
