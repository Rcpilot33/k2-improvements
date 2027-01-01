"""Supervised return to PR Touch. No motion, service, power or boot commands."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile
from urllib.request import urlopen

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import kernel_slots as kernel
import probe_profiles as profiles
from stock_probe_plan import CHECKOUT, CUSTOM, Plan, REPO, require
from stock_probe_store import BASELINE, STATE, Store


def query(endpoint):
    with urlopen('http://127.0.0.1:7125/printer/' + endpoint, timeout=5) as response:
        return json.load(response)['result']


def stock_kernel(version):
    info = kernel.state()
    active, saved, notes = info
    require(version in kernel.STOCK_NOTES and active == saved and notes == kernel.STOCK_NOTES[version],
            'Requires the matching stock K2 Plus kernel running and selected for next boot.')
    kernel.check_layout()
    require(kernel.boot_info(active)[1] == (version, notes), 'Active boot image mismatch')
    return info


def check_runtime(status, expected=None):
    config = status['configfile']['config']
    require('prtouch_v3' in config and 'probe' in status
            and status['k2_prtouch_safe_xy']['conversion_guard'] is True
            and not any(key.startswith(('cartographer', 'mcu cartographer', 'k2_cartographer',
                                        'k2_prtouch_version_compat')) for key in config),
            'Native PR Touch and the pending homing guard must be active')
    mesh = status['bed_mesh']
    if expected:
        saved = profiles.split_config(expected)[1]
        names = {name[9:] for name, _ in profiles.sections(saved, profiles.SAVE)
                 if name.startswith('bed_mesh ')}
        require({key.lower() for key in mesh['profiles']} == names and
                (not mesh['profile_name'] or mesh['profile_name'].lower() in names)
                and status['probe']['z_offset'] == float(config['prtouch_v3']['z_offset'])
                and status['gcode_move']['homing_origin'][2] == 0,
                'Restored PR Touch calibration or mesh profiles do not match')
        return
    require(not mesh['profile_name'] and mesh['mesh_matrix'] in ([], [[]]) and not mesh['profiles']
            and status['probe']['z_offset'] == 0 and status['gcode_move']['homing_origin'][2] == 0,
            'Unexpected mesh or Z offset. Review the stock setup.')


def check_recovery_idle():
    # During an interrupted write the service can still run the old config,
    # or be halted at the intentional missing include on the next startup.
    state = query('info')['state']
    if state == 'error':
        print('Klipper startup error. Confirm the printer is physically idle and cold.')
        return
    require(state == 'ready', 'Cannot verify idle printer for rollback')
    status = query('objects/query?webhooks&motor_control&print_stats&pause_resume&virtual_sdcard'
                   '&idle_timeout&toolhead&extruder&heater_bed&heater_generic%20chamber_heater'
                   '&k2_nozzle_video&mcu%20cartographer')['status']
    kernel.idle(status, 'mcu cartographer' in status)


def check_pending(store, version, boot, info, setup):
    record, phase = store.load()
    require((record['version'], record['slot']) == (version, info[0]), 'Firmware or slot changed')
    require(phase.split()[0] == setup and setup in ('cartographer', 'stock-probe'),
            'File changes incomplete. Restore the backup before continuing.')
    previous = phase.split()[1] if len(phase.split()) > 1 else record['boot']
    require(previous != boot, 'Full power cycle required. Do not home or print.')
    index = int(setup != record.get('source', 'cartographer'))
    store.check(record['changes'], index)
    kernel.guard(info, kernel.BRIDGE if setup == 'cartographer' else None)
    if setup == 'stock-probe':
        expected = record['changes'][profiles.PRINTER][index] if record.get('restored') or not index else None
        check_runtime(query('objects/query?configfile=config&probe&k2_prtouch_safe_xy'
                            '&bed_mesh&gcode_move=homing_origin')['status'], expected)
    elif record.get('probe'):
        require(profiles.scanner(store.root) == record['probe'],
                'Connected scanner differs from the saved Cartographer. Do not home.')


def printer_id():
    serial = kernel.output('/usr/bin/get_sn_mac.sh', 'sn')
    require(serial and serial.strip(b'0'), 'Cannot identify this printer')
    return hashlib.sha256(serial).hexdigest()


def prepare(root, store, info, version, boot, source=profiles.CARTO, backup_only=False):
    updater = root / STATE / 'updater'
    for name in ('settings-restart-pending', 'cartographer-preparation-pending', 'ota-bridge-pending'):
        require(not (updater / name).exists(), 'Finish the previous update first: ' + name)
    baseline = (root / BASELINE).read_text().splitlines()
    require('firmware=' + version in baseline and 'setup=' + source in baseline
            and 'state=verified' in baseline, 'Complete Update installer → Review installed setup first')
    carto = source == profiles.CARTO
    target = profiles.STOCK if carto else profiles.CARTO
    route = kernel.BRIDGE if carto else None
    before = kernel.guard(info, route)
    print('Checking stock firmware and current probe setup...')
    require(kernel.digest(kernel.part(kernel.writer.SLOTS[info[0]][1])) == kernel.STOCK_PAIRS[version][1],
            'Active stock firmware filesystem mismatch')
    device = printer_id()
    if backup_only:
        profile = profiles.capture(root, source, version, device)
        require(kernel.guard(info, route) == before, 'Printer changed while saving settings')
        profiles.save(root, profile)
        return
    saved = profiles.load(root, target, version, device)
    require(carto or saved, 'No saved Cartographer profile. Use the normal installer.')
    if carto:
        require(not os.path.lexists(root / CUSTOM / 'prtouch_global_z.json'),
                'Review the existing stock global offset before conversion')

    def plan():
        if carto:
            changes = Plan(root).build()
            if saved:
                profiles.restore_stock(root, changes, saved)
        else:
            changes = profiles.restore_cartographer(root, saved, store)
        store.check(changes, 0)
        return changes, profiles.capture(root, source, version, device, changes if carto else None)

    changes, outgoing = plan()
    print('Stock %s, firmware %s. Back up %s before changing %d files.' %
          (info[0], version, source, len(changes)))
    if saved:
        profiles.describe(outgoing, saved)
        print('Restore the entire saved SAVE_CONFIG including calibration and mesh profiles.')
        print('Continue only with the same probe, mount, wiring, nozzle, bed and CFS arrangement.')
    if carto:
        print('Restore factory PR Touch and disable Cartographer services and plate selection.')
        if not saved:
            print('No PR Touch profile. Clear previous meshes, touch calibration and material Z offsets.')
        if 'etc/init.d/k2-nozzle-usb' in changes:
            print('Remove nozzle USB startup dependency. Keep the factory camera AI features disabled.')
        print('Confirm stock PR Touch hardware is intact and connected. Leave the scanner connected for now.')
    else:
        print('Restore Cartographer drivers, services and settings. Reconnect the saved scanner only while off.')
    print('Stay at the printer. No jobs, restarts or firmware changes during conversion.')
    phrase = 'RESTORE CARTOGRAPHER' if not carto else ('RESTORE PR TOUCH' if saved else 'RETURN PR TOUCH')
    if input('Type %s to stage, or Enter to cancel > ' % phrase) != phrase:
        print('Cancelled. No changes.')
        return
    require(kernel.guard(info, route) == before and plan() == (changes, outgoing),
            'Setup changed. Review again.')
    profiles.save(root, outgoing)
    store.create(changes, version, info[0], boot, source,
                 outgoing['scanner'] if carto else saved['scanner'], bool(saved))
    require(kernel.guard(info, route) == before, 'Printer changed. Restore the pending backup.')
    store.apply()
    print('Files staged. Do not home, print or use a software restart.')
    power_instructions(target)


def power_instructions(setup):
    action = 'Reconnect' if setup == profiles.CARTO else 'Disconnect'
    print('Power off fully. %s Cartographer while off. Check hardware, power on and reopen the menu.' % action)


def run(action, version, setup=None):
    require(REPO == Path(CHECKOUT) and os.geteuid() == 0, 'Run through the installed menu on the printer')
    root = Path('/')
    store = Store(root)
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    require(boot, 'Cannot identify the current boot')
    info = stock_kernel(version)
    if action in ('prepare', 'restore-carto', 'save-stock'):
        require(not os.path.lexists(store.pending), 'Conversion already pending')
        prepare(root, store, info, version, boot, profiles.CARTO if action == 'prepare' else profiles.STOCK,
                action == 'save-stock')
    elif action == 'finish-first':
        require(not os.path.lexists(store.pending), 'Conversion already pending')
        profiles.finish_first_install(root, profiles.load(root, profiles.STOCK, version, printer_id()))
    elif action == 'rollback':
        record, phase = store.load()
        source = record.get('source', 'cartographer')
        require(record['version'] == version and record['slot'] == info[0] and not phase.startswith(source),
                'Check the slot and pending recovery stage')
        check_recovery_idle()
        phrase = 'RESTORE CARTOGRAPHER' if source == profiles.CARTO else 'RESTORE PR TOUCH'
        if input('Confirm cold and idle. Type %s to restore files > ' % phrase) != phrase:
            print('Cancelled. Conversion still pending.')
            return
        check_recovery_idle()
        store.rollback(boot)
        power_instructions(source)
    elif action in ('verify', 'finish'):
        check_pending(store, version, boot, info, setup)
        if action == 'finish':
            baseline = (root / BASELINE).read_text().splitlines()
            require(all(line in baseline for line in ('setup=' + setup, 'state=verified', 'firmware=' + version)),
                    'Setup verification still pending')
            store.archive()
            if setup == 'stock-probe':
                print('PR Touch configuration verified. Supervise first homing and a fresh full mesh before printing.')
            else:
                print('Cartographer configuration verified. Check the mount and supervise homing and a fresh mesh.')
    else:
        raise ValueError('Unknown stock probe operation')


if __name__ == '__main__':
    try:
        with open(kernel.__file__, 'rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(*sys.argv[1:])
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
            EOFError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        sys.exit('Stopped. %s' % exc)
