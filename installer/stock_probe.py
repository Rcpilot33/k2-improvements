"""Supervised return to PR Touch. No motion, service, power or boot commands."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import kernel_slots as kernel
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


def check_runtime(status):
    config = status['configfile']['config']
    require('prtouch_v3' in config and 'probe' in status
            and status['k2_prtouch_safe_xy']['conversion_guard'] is True
            and not any(key.startswith(('cartographer', 'mcu cartographer', 'k2_cartographer',
                                        'k2_prtouch_version_compat')) for key in config),
            'Native PR Touch and the pending homing guard must be active')
    mesh = status['bed_mesh']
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
    previous = record['boot'] if setup == 'stock-probe' else phase.split()[1]
    require(previous != boot, 'Full power cycle required. Do not home or print.')
    store.check(record['changes'], int(setup == 'stock-probe'))
    kernel.guard(info, kernel.BRIDGE if setup == 'cartographer' else None)
    if setup == 'stock-probe':
        check_runtime(query('objects/query?configfile=config&probe&k2_prtouch_safe_xy'
                            '&bed_mesh&gcode_move=homing_origin')['status'])


def prepare(root, store, info, version, boot):
    updater = root / STATE / 'updater'
    for name in ('settings-restart-pending', 'cartographer-preparation-pending', 'ota-bridge-pending'):
        require(not (updater / name).exists(), 'Finish the previous update first: ' + name)
    baseline = (root / BASELINE).read_text().splitlines()
    require('firmware=' + version in baseline and 'setup=cartographer' in baseline
            and 'state=verified' in baseline, 'Complete Update installer → Review installed setup first')
    require(not os.path.lexists(root / CUSTOM / 'prtouch_global_z.json'),
            'Review the existing stock global offset before conversion')
    before = kernel.guard(info, kernel.BRIDGE)
    print('Checking stock firmware and the managed Cartographer installation...')
    require(kernel.digest(kernel.part(kernel.writer.SLOTS[info[0]][1])) == kernel.STOCK_PAIRS[version][1],
            'Active stock firmware filesystem mismatch')
    changes = Plan(root).build()
    store.check(changes, 0)
    print('Stock %s, firmware %s. Back up and change %d files.' % (info[0], version, len(changes)))
    print('Restore factory PR Touch and disable Cartographer services and plate selection.')
    print('Clear previous meshes, touch calibration and material Z offsets. Keep unrelated settings.')
    if 'etc/init.d/k2-nozzle-usb' in changes:
        print('Remove nozzle USB startup dependency. Keep the factory camera AI features disabled.')
    print('Confirm stock PR Touch hardware is intact and connected. Leave the scanner connected for now.')
    print('Stay at the printer. No jobs, restarts or firmware changes during conversion.')
    if input('Type RETURN PR TOUCH to stage, or Enter to cancel > ') != 'RETURN PR TOUCH':
        print('Cancelled. No changes.')
        return
    require(kernel.guard(info, kernel.BRIDGE) == before and Plan(root).build() == changes,
            'Setup changed. Review again.')
    store.create(changes, version, info[0], boot)
    require(kernel.guard(info, kernel.BRIDGE) == before, 'Printer changed. Restore the pending backup.')
    store.apply()
    print('Files staged. Do not home, print or use a software restart.')
    print('Power off fully. Disconnect Cartographer while off. Check stock hardware, power on and reopen the menu.')


def run(action, version, setup=None):
    require(REPO == Path(CHECKOUT) and os.geteuid() == 0, 'Run through the installed menu on the printer')
    root = Path('/')
    store = Store(root)
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    require(boot, 'Cannot identify the current boot')
    info = stock_kernel(version)
    if action == 'prepare':
        require(not os.path.lexists(store.pending), 'Conversion already pending')
        prepare(root, store, info, version, boot)
    elif action == 'rollback':
        record, phase = store.load()
        require(record['version'] == version and record['slot'] == info[0] and not phase.startswith('cartographer'),
                'Check the slot and pending recovery stage')
        check_recovery_idle()
        if input('Confirm cold and idle. Type RESTORE CARTOGRAPHER to restore files > ') != 'RESTORE CARTOGRAPHER':
            print('Cancelled. Conversion still pending.')
            return
        check_recovery_idle()
        store.rollback(boot)
        print('Power off fully. Reconnect Cartographer while off, power on and reopen this menu.')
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
        raise ValueError('Unknown stock probe operation')


if __name__ == '__main__':
    try:
        with open(kernel.__file__, 'rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(*sys.argv[1:])
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
            EOFError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. %s' % exc)
