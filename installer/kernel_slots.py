"""Opt-in K2 Plus slot controls for qualified 1.1.8.0 images.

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
from urllib.parse import quote
from urllib.request import urlopen
import zlib

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # Isolated Python (-I).
import kernel_probe as launcher


PRINT = '/usr/sbin/fw_printenv'
SET = '/usr/sbin/fw_setenv'
RTC = Path('/sys/devices/platform/soc@3000000/7090000.rtc/flag')
BIN = Path('/mnt/UDISK/bin')
LINK = BIN / 'usb_bridge_new'
LEGACY = BIN / 'rc2-probe-route'
ROUTE = LEGACY if os.path.lexists(LEGACY) else BIN / 'k2-kernel-probe'
BRIDGE = Path('/mnt/UDISK/root/k2-improvements/features/cartographer/usb_bridge_new')
PROBE = Path('/dev/cartographer')
ENV_SIZE = 0x20000
STOCK = 'cf161844e5a0e1fdc8ebcccefa8fa411d2742cff6b3bc4786c91c19b3300a763'
CUSTOM = '2369a367cc002e20ad51b1ed23bb121d0afebbd979f661bbcfee2a96f9103753'
NOTES = {STOCK: 'stock 1.1.8.0 build', CUSTOM: 'custom 8 ms build'}
ROOT_HASH = '80de263d17d72fefaeecab8c204b7c325b3b56df5cccba3b7fbf158c98c38dd1'
PARTITIONS = {
    4: 'b4d9fbf968d5621776bdf5c33ec11f031e64222c4279d8db1fb61988d4787e7b',
    5: 'dd004df0080045fb79c005e25616dfecb0393b65afb8843a9bdf45292947cc9b',
    6: ROOT_HASH, 7: ROOT_HASH,
}
# A stock B can have exactly the same image as A. Never infer this from the letter.
B_IMAGES = {PARTITIONS[4]: STOCK, PARTITIONS[5]: CUSTOM}
TRIAL = (b'setenv boot_partition bootB;setenv root_partition rootfsB;'
         b'setenv mmc_root /dev/mmcblk0p7 rootwait k2_compaction_trial=1;'
         b'run setargs_mmc boot_normal')
BASELINE = 'f674972779407ade7d1e4cdbec240587165d92c5d169a42d9f4a02ccd02c2fae'
LOCAL_OTA = '33ec092039098dd3e8b3c5dcaf19511a241417dd349a2fa40e1aa567eb21cdf1'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path, opener=open):
    h = hashlib.sha256()
    with opener(path, 'rb') as f:
        for block in iter(lambda: f.read(131072), b''):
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
    name = {STOCK: 'Stock', CUSTOM: 'Custom'}.get(build, 'Unknown')
    return '%s (%s)' % (name, slot)


def summary(info, version):
    active, selected, notes = info
    next_build = notes
    if selected != active:
        if selected == 'A':
            next_build = STOCK if digest(part(4)) == PARTITIONS[4] else None
        else:
            next_build = B_IMAGES.get(digest(part(5)))
    print('  Firmware version      %s' % (version or 'unknown'))
    print('  Current kernel        %s' % kernel_label(active, notes))
    print('  Next boot             %s' % kernel_label(selected, next_build))
    if selected != active:
        print('\n  Restart pending. Do not update firmware until the selected slot boots.')
    elif notes not in NOTES or version != '1.1.8.0':
        print('\n  Unsupported build. Check Advanced diagnostics before proceeding.')
    elif active == 'B':
        print('\n  Before updating Creality firmware, use option 4 to return to stock A.')


def show(info, version):
    active, selected, notes = info
    print('  Installed firmware    %s' % (version or 'unknown'))
    print('  Running root          %s (p%s)' % (active, '6' if active == 'A' else '7'))
    print('  Running kernel        %s' % NOTES.get(notes, 'unrecognized build'))
    print('  Saved boot and root   %s' % selected)
    if selected != active:
        print('\n  STOP. Running and saved slots differ. Do not update firmware.')
        print('  Complete the selected boot and check again.')
    elif notes not in NOTES or version != '1.1.8.0':
        print('  Slot switching unavailable for this build. Review the installed setup.')
    elif notes == CUSTOM:
        print('  Hold firmware changes on custom B. Check the destination first.')


def environment(raw):
    require(len(raw) == 1048576 and zlib.crc32(raw[5:ENV_SIZE]) == int.from_bytes(raw[:4], 'little'),
            'Invalid settings length or CRC.')
    body, end, _ = raw[5:ENV_SIZE].partition(b'\0\0')
    rows = body.split(b'\0')
    values = dict(row.split(b'=', 1) for row in rows)
    require(end and len(values) == len(rows), 'Ambiguous settings record.')
    require(not values.get(b'swu_mode') and not values.get(b'swu_next'), 'Firmware operation pending.')
    saved(values[b'boot_partition'], values[b'root_partition'])
    require(values.get(b'boot_fastboot') in (TRIAL, b'fastboot'), 'Unknown boot handler.')
    canonical = values.copy()
    canonical.update({b'boot_partition': b'bootA', b'root_partition': b'rootfsA',
                      b'boot_fastboot': b'fastboot'})
    normalized = b'\0'.join(sorted(k + b'=' + v for k, v in canonical.items()))
    require(hashlib.sha256(normalized).hexdigest() == BASELINE, 'Unqualified boot environment.')
    return values


def inspect_pair(pair, selected):
    records = [environment(raw) for raw in pair]
    delta = (pair[0][4] - pair[1][4]) % 256
    require(delta in (1, 255), 'Ambiguous settings generations.')
    index = 0 if delta == 1 else 1
    current = records[index]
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


def idle(s, cartographer=True):
    require(s['webhooks']['state'] == 'ready' and s['motor_control']['motor_ready'] is True
            and s['print_stats']['state'] in ('standby', 'complete')
            and s['pause_resume']['is_paused'] is False and s['virtual_sdcard']['is_active'] is False
            and s['idle_timeout']['state'] in ('Ready', 'Idle')
            and s['toolhead']['homed_axes'] == ''
            and ('k2_nozzle_video' not in s or s['k2_nozzle_video']['running'] is False),
            'Wait for ready motors, idle, unhomed axes and 3DO off.')
    for name in ('extruder', 'heater_bed', 'heater_generic chamber_heater'):
        h = s[name]
        require(all(type(h[k]) in (int, float) for k in ('power', 'temperature', 'target'))
                and h['target'] == h['power'] == 0 and 0 < h['temperature'] < 50,
                'Heaters must be off and below 50 C.')
    if cartographer:
        require(s['mcu cartographer']['mcu_version'] == 'CARTOGRAPHER v4 6.2.0',
                'This test pair requires the verified Cartographer V4 setup.')
    else:
        require('mcu cartographer' not in s and not os.path.lexists(PROBE)
                and not os.path.lexists(LINK), 'Unexpected Cartographer setup.')


def launcher_image():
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
    launcher.identify(fingerprints)
    require(os.access('/bin/sleep', os.X_OK) and os.access('/usr/bin/python3', os.X_OK),
            'Probe launcher runtime unavailable.')
    template = Path(launcher.__file__).read_text()
    return template.replace('@SERIAL@', digest(usb / 'serial')).replace(
        '@CONFIG@', fingerprints[launcher.CONFIG]).encode()


def check_launcher():
    image = launcher_image()
    require(ROUTE.is_file() and not ROUTE.is_symlink() and os.access(ROUTE, os.X_OK),
            'Custom probe launcher missing. Install from stock A.')
    if ROUTE == LEGACY:
        require(digest(ROUTE) == '2c7fb2d5becdd3bc49cd1bf0069b0b744ca241344bd2b5269879e21cecdafac8'
                and digest(launcher.CONFIG) in ROUTE.read_text()
                and digest(Path(launcher.PROBE) / 'serial') in ROUTE.read_text(),
                'Existing test launcher or probe has changed.')
    else:
        require(digest(ROUTE) == hashlib.sha256(image).hexdigest(), 'Custom probe launcher mismatch.')


def probe(native, route):
    if route == ROUTE:
        check_launcher()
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


def guard(info, route):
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
    idle(status, route is not None)
    if route is not None:
        probe(info[2] == CUSTOM, route)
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


def commit(info, before, target, prepare, route, custom_b):
    i, records = inspect_pair(before, info[1])
    desired = select(records[i], target, prepare)
    changed_link = custom_b and route == BRIDGE and target == 'B'
    original = before
    try:
        if changed_link:
            require(guard(info, BRIDGE) == before, 'Printer changed.')
            relink(BRIDGE, ROUTE)
            route = ROUTE
        for _ in range(2 if prepare else 1):
            if prepare and records[0] == records[1] == desired:
                break
            before = vendor_save(before, i, desired, prepare, lambda: guard(info, route))
            info = (info[0], target, info[2])
            require(guard(info, route) == before, 'Saved selection not confirmed.')
            i, records = inspect_pair(before, target)
        require(records[i] == desired and (not prepare or records[1-i] == desired),
                'Incomplete selection. Check both settings copies before continuing.')
        return before, route
    except BaseException:
        # Only undo staging if both original A records are still intact.
        if changed_link and os.readlink(LINK) == str(ROUTE) and pair() == original and state()[1] == 'A':
            relink(ROUTE, BRIDGE)
        raise


def confirm_selection(info, target, build, quick_switch, prepare):
    active, _, notes = info
    if quick_switch:
        if target == 'A':
            require(digest(part(4)) == PARTITIONS[4], 'Unrecognized kernel on p4. Do not switch slots.')
        print('  Current kernel        ' + kernel_label(active, notes))
        print('  Switch to             ' + kernel_label(target, STOCK if target == 'A' else build))
        print('\n  This changes the default for future boots. SSH will disconnect.')
        print('  Stay at the printer with UART and FEL recovery available. No automatic rollback.')
        return input('  Switch kernels and reboot? [y/N] ').strip().lower() in ('y', 'yes')
    if prepare:
        print('  Restore factory fastboot and select A in both settings copies.')
        print('  A later Creality update can overwrite B.')
        phrase = 'PREPARE A'
    else:
        print('  Save %s for the next boot. No automatic rollback.' % target)
        print('  After verification you can choose a Linux reboot or a manual power cycle.')
        print('  Stay at the printer with UART connected and FEL recovery available.')
        phrase = 'SWITCH ' + target
    return input('  Type %s to continue, or Enter to cancel > ' % phrase) == phrase


def offer_reboot(info, target, verified, route):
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
    reboot_selected(info, target, verified, route)


def reboot_selected(info, target, verified, route):
    active, _, notes = info
    # The existing kernel and live probe still belong to the source slot.
    # The symlink and saved boot settings may already point at the destination.
    require(guard((active, target, notes), route) == verified,
            'Settings changed after selection. Reboot cancelled.')
    print('  Requesting Linux reboot to %s now.' % target, flush=True)
    subprocess.run(['/sbin/reboot'], check=True, timeout=10)


def prepared(records):
    return all(v[b'boot_partition'] == b'bootA' and v[b'boot_fastboot'] == b'fastboot'
               for v in records)


def ota_report(info):
    active, selected, _ = info
    require(active == selected, 'Running and saved slots differ. Do not start a firmware change.')
    helper = '/etc/ota_bin/local_ota_update.sh'
    require(digest(helper) == digest('/rom' + helper) == LOCAL_OTA, 'Local updater not recognized.')
    target = 'B (p5/p7)' if selected == 'A' else 'A (p4/p6)'
    print('  Reviewed local updater would replace ' + target + ' and may update the shared bootloader.')
    print('  Touchscreen and USB behavior depends on the package. Downgrades are unverified.')
    if active == 'B':
        print('  HOLD. Updating from B would replace the stock recovery slot.')
        print('  Direct updates from B still need testing. Use stock A for the stock workflow.')
    else:
        print('  A stock update can erase custom B. Never switch back without verifying both slots.')
        check_layout()
        _, records = inspect_pair(pair(), selected)
        if prepared(records):
            print('  Both settings copies select stock A with the factory handler.')
        else:
            print('  HOLD. The previous selection or test handler remains. Prepare stock A first.')


def verify_base():
    print('  Checking both filesystems and stock A. Keep the printer idle and powered on.')
    for n in (4, 6, 7):
        require(digest(part(n)) == PARTITIONS[n], 'Unexpected image on p%d. Stop and review firmware.' % n)
        print('  p%d verified' % n)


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
    import kernel_install as writer
    if version != '1.1.8.0':
        return 'unsupported'
    image = digest(part(5))
    if image == PARTITIONS[4]:
        return 'not_installed'
    if image == writer.PREVIOUS:
        return 'available'
    if image != PARTITIONS[5]:
        return 'unknown'
    if not online:
        return 'installed'
    try:
        release = remote_release()
        if (isinstance(release, dict) and release.get('model') == 'F008'
                and release.get('firmware') == version
                and isinstance(release.get('boot_b_sha256'), str)
                and re.fullmatch('[0-9a-f]{64}', release['boot_b_sha256'])
                and release['boot_b_sha256'] != PARTITIONS[4]):
            if release['boot_b_sha256'] == image:
                return 'installed'
            if (release['boot_b_sha256'] != writer.PREVIOUS
                    and isinstance(release.get('replaces'), list) and image in release['replaces']):
                return 'new_installer'
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return 'installed_offline'


def install(info, before):
    import kernel_install as writer
    require(info == ('A', 'A', STOCK), 'Boot and save stock A before installing.')
    verify_base()
    prior = digest(part(5))
    require(prior in B_IMAGES or prior == writer.PREVIOUS, 'Unknown p5. Preserve it and review firmware.')
    current = prior == PARTITIONS[5]
    present = os.path.lexists(ROUTE)
    if present:
        check_launcher()
        if current:
            print('  Custom B and its launcher already verified. Nothing changed.')
            return
    writer.check_storage()
    launcher_data = launcher_image()
    if not current:
        image = writer.load_image(PARTITIONS[5])
        print('  Back up bootB to UDISK and replace only p5 with the verified 8 ms image.')
    if not present:
        print('  Stage the Cartographer launcher without changing the running probe.')
    print('  A will remain selected. Keep power connected and leave the printer idle.')
    if input('  Type INSTALL B to continue, or Enter to cancel > ') != 'INSTALL B':
        print('  Cancelled. Nothing changed.')
        return

    def recheck():
        require(guard(info, BRIDGE) == before, 'Printer changed. Stay on A.')
        writer.check_storage()
        check_launcher()

    # The operator may have left the confirmation prompt open during an update.
    verify_base()
    require(guard(info, BRIDGE) == before and digest(part(5)) == prior, 'Printer or bootB changed.')
    writer.check_storage()
    if not present:
        writer.store_once(ROUTE, launcher_data, 0o755)
    recheck()
    if not current:
        writer.flash(prior, image, recheck)
    require(digest(part(5)) == PARTITIONS[5], 'BootB verification failed. Stay on A.')
    recheck()
    print('  Custom B verified. Still running and saved on A. Select B separately when ready.')


def run(action, version, mode='cartographer'):
    info = state()
    if action in ('check', 'check-local'):
        print(kernel_update_status(version, action == 'check'))
        return
    active, selected, notes = info
    if action == 'summary':
        return summary(info, version)
    if action == 'preparation-slot':
        require(active == selected, 'Finish the pending boot before continuing.')
        print(active)
        return
    quick_switch = action in ('switch', 'return-for-ota')
    if not quick_switch:
        show(info, version)
    if action == 'status':
        return
    if action == 'ota':
        return ota_report(info)
    if quick_switch:
        if action == 'return-for-ota':
            require(active == 'B', 'Boot state changed. Start preparation again.')
            print('  Preparation starts on stock A. After reboot, run option 4 again to finish.')
            print('  Do not install firmware until preparation is complete.')
        action = 'B' if active == 'A' else 'A'
    require(action in ('install', 'verify', 'A', 'B', 'prepare-check', 'prepare'), 'Unknown action.')
    require(mode in ('cartographer', 'stock'), 'Unknown probe setup.')
    require(active == selected, 'Finish the pending boot before continuing.')
    prepare = action in ('prepare', 'prepare-check')
    require(not prepare or active == 'A', 'Select stock A, boot and verify it first.')
    require(version == '1.1.8.0' and notes in NOTES, 'Only verified 1.1.8.0 images are supported.')
    require(active != 'A' or notes == STOCK, 'Expected the stock kernel on A.')
    require(mode == 'cartographer' or (notes == STOCK and action != 'install'),
            'The custom build requires Cartographer.')
    route = ROUTE if notes == CUSTOM else BRIDGE
    if mode == 'stock':
        route = None
    before = guard(info, route)
    _, records = inspect_pair(before, selected)
    if action == 'install' and active == 'A':
        return install(info, before)
    if action == 'install':
        require(notes == CUSTOM, 'Boot stock A before installing on B.')
    switching = action in ('A', 'B') and action != active
    if not switching:
        verify_base()
    image = digest(part(5))
    build = B_IMAGES.get(image)
    require(build, 'Unrecognized kernel on p5. Do not switch slots.')
    if not quick_switch:
        print('  p5 verified as ' + NOTES[build])
    require(active != 'B' or notes == build, 'The running kernel does not match B.')
    if build == CUSTOM:
        require(mode == 'cartographer', 'Custom B requires Cartographer.')
        check_launcher()
    require(guard(info, route) == before, 'State changed while checking slots.')
    if action == 'install':
        print('  Custom B is already installed and running. Nothing changed.')
        return
    if action == active:
        print('  Already running and saved. Nothing changed.')
        return
    if action == 'verify':
        print('  Both slots and the active setup verified.')
        return
    if prepare:
        helper = '/etc/ota_bin/local_ota_update.sh'
        require(digest(helper) == digest('/rom' + helper) == LOCAL_OTA, 'Unknown updater.')
        if action == 'prepare-check':
            return
        if prepared(records):
            print('  Stock A already prepared. No settings written.')
            return
    target = 'A' if prepare else action
    if not confirm_selection(info, target, build, quick_switch, prepare):
        print('  Cancelled. No boot changes.')
        return
    verify_base()
    require(digest(part(5)) == image and guard(info, route) == before, 'Recheck the printer.')
    verified, next_route = commit(info, before, target, prepare, route, build == CUSTOM)
    if prepare:
        print('  Both settings copies verified on A. No firmware was installed.')
        print('  Check the intended package and recovery plan before using the screen or USB.')
    elif quick_switch:
        print('  Saved %s and verified readback.' % target)
        reboot_selected(info, target, verified, next_route)
    else:
        offer_reboot(info, target, verified, next_route)


def locked_run(action, *args):
    import fcntl

    # A status refresh can overlap verification. New actions default to exclusive.
    readers = ('summary', 'status', 'verify', 'check', 'check-local', 'ota')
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
    try:
        sys.exit(locked_run(*sys.argv[1:]))
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
            EOFError, subprocess.SubprocessError) as exc:
        print('  Stopped. %s' % exc)
        print('  Verify the settings before rebooting or changing firmware.')
        sys.exit(1)
