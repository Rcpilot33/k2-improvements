"""One supervised K2 Plus Linux slot switch, at most one extruder reset."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from http.client import HTTPException
from urllib.request import urlopen

HOOK = Path('/etc/rc.d/S99zz-k2-switch-recovery')
BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
ROOT = Path('/mnt/UDISK/root/k2-improvements')
LOG = '/tmp/k2-switch-recovery.log'
WINDOW = 180  # seconds since Linux boot, never since the last Klipper restart
ERRORS = (OSError, HTTPException, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError)
QUERY = ('printer/objects/query?webhooks=state,state_message&motor_control=motor_ready'
         '&print_stats=state&pause_resume=is_paused&virtual_sdcard=is_active'
         '&idle_timeout=state&toolhead=homed_axes&extruder=target&heater_bed=target'
         '&heater_generic%20chamber_heater=target&mcu%20cartographer=mcu_version&probe=z_offset')


def get(path):
    with urlopen('http://127.0.0.1:7125/' + path, timeout=4) as response:
        return json.load(response)['result']


def cfs():
    data = get('server/k2_device/status')
    if data['connected'] is not True or not isinstance(data['slots'], list) or not data['slots']:
        raise RuntimeError('CFS inventory unavailable')
    boxes = {slot['box_id'] for slot in data['slots'] if not slot['external']}
    if any(type(i) is not int or not 1 <= i <= 4 for i in boxes):
        raise ValueError('Invalid CFS inventory')
    return sorted(boxes)


def before_switch():
    try:
        return cfs()
    except ERRORS:
        print('  CFS inventory unavailable. Automatic extruder recovery skipped.')
        return None


def arm(target, build, boxes, *, trial=None):
    # OpenWrt invokes S* with "boot". Consume the hook before starting the
    # observer, even if Python, UDISK or Moonraker subsequently fails.
    previous = BOOT_ID.read_text().strip()
    ids = ''.join(map(str, boxes)) or '-'
    if (target not in ('A', 'B') or not re.fullmatch('[0-9a-f]{64}', build)
            or not re.fullmatch('[0-9a-f-]{36}', previous) or not re.fullmatch('-|[1-4]+', ids)):
        raise ValueError('Invalid kernel switch recovery data.')
    if trial is not None:
        if boxes or not re.fullmatch('[0-9a-f]{64}', trial):
            raise ValueError('Invalid one-time boot settings digest.')
        ids = 'trial-' + trial
    script = f"""#!/bin/sh
[ "$1" = boot ] || exit 0
rm '{HOOK}' || exit 0
umask 077
set -C
(
    # OpenWrt starts services concurrently. Never hold up the UDISK mount.
    echo 'Waiting for UDISK and the kernel recovery file...'
    worker='{ROOT}/installer/kernel_recovery.py'
    udisk_ready() {{
        read -r dev < /sys/class/block/mmcblk0p14/dev &&
            [ -n "$dev" ] && grep -Fq " $dev / /mnt/UDISK " /proc/self/mountinfo
    }}
    result=
    while read -r up _ < /proc/uptime && [ "${{up%%.*}}" -lt {WINDOW} ]; do
        if udisk_ready && [ -r "$worker" ]; then
            echo "UDISK ready at $up seconds. Starting kernel recovery check."
            /usr/bin/python3 -IBS -u "$worker" {previous} {target} {build} {ids}
            result=$?
            break
        fi
        sleep 1 || break
    done
    if [ -z "$result" ]; then
        result=1
        echo 'Stopped. UDISK or kernel recovery file unavailable during startup. No restart.'
    fi
    # Archive only after monitoring so logging cannot delay or repeat recovery.
    # Never write to the unmounted directory on the root filesystem.
    if udisk_ready && [ -f '{LOG}' ] && [ ! -L '{LOG}' ]; then
        INSTALLER_DIR='{ROOT}'
        . "$INSTALLER_DIR/installer/lib/common.sh"
        . "$INSTALLER_DIR/installer/detect/printer_fw.sh"
        . "$INSTALLER_DIR/installer/menus/main.sh"
        log=$(installer_log_path) || exit 1
        {{
            installer_log_header 'kernel-switch-recovery'
            echo 'Selected slot {target}'
            cat '{LOG}'
            echo "Recovery check finished (exit code $result)."
        }} >> "$log"
    fi
) </dev/null >'{LOG}' 2>&1 &
exit 0
"""
    # Publish only the complete executable. Never overwrite a pre-existing hook.
    with tempfile.NamedTemporaryFile(dir=HOOK.parent, prefix='.k2-switch-', mode='w') as tmp:
        tmp.write(script)
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o700)
        os.fsync(tmp.fileno())
        os.link(tmp.name, HOOK)


def disarm():
    HOOK.unlink(missing_ok=True)


def extruder_fault(status):
    # Creality emits a Python-style ['e'] inside an otherwise JSON message.
    hooks = status['webhooks']
    if hooks['state'] != 'shutdown' or status['motor_control']['motor_ready'] is not False:
        return False
    raw = hooks.get('state_message')
    if not isinstance(raw, str):
        return False
    try:
        message = json.loads(raw.replace("['e']", '["e"]'))
    except ValueError:
        return False
    return message == {'code': 'key798', 'values': ['e'],
                       'msg': 'Motor connection failed, exceeding maximum retry count'}


def quiet(s):
    return (s['print_stats']['state'] == 'standby' and s['pause_resume']['is_paused'] is False
            and s['virtual_sdcard']['is_active'] is False and s['toolhead']['homed_axes'] == ''
            and s['idle_timeout']['state'] in ('Ready', 'Idle')
            and all(type(s[name]['target']) in (int, float) and s[name]['target'] == 0
                    for name in ('extruder', 'heater_bed', 'heater_generic chamber_heater')))


def check_boot(previous, target, build):
    import kernel_slots as slots
    if (time.monotonic() >= WINDOW or BOOT_ID.read_text().strip() == previous
            or build not in slots.NOTES or slots.state() != (target, target, build)):
        raise RuntimeError('Not the selected K2 Plus startup.')
    slots.check_layout()


def verify_recovery(boxes):
    # Motor discovery can finish several seconds before CFS enumeration.
    for _ in range(10):
        s = get(QUERY)['status']
        if s['webhooks']['state'] != 'ready' or s['motor_control']['motor_ready'] is not True:
            raise RuntimeError('Klipper or motors unavailable after restart.')
        if (s['mcu cartographer']['mcu_version'] != 'CARTOGRAPHER v4 6.2.0'
                or s['probe']['z_offset'] is None):
            raise RuntimeError('Cartographer unavailable after restart.')
        try:
            if cfs() == boxes:
                print('Recovered. Klipper, motors, Cartographer and CFS verified:', boxes)
                return
        except ERRORS:
            pass
        time.sleep(3)
    raise RuntimeError('CFS inventory did not return. Check the touchscreen.')


def monitor(previous, target, build, boxes):
    check_boot(previous, target, build)
    print('Checking motor discovery on slot', target, 'Expected CFS:', boxes)
    while time.monotonic() < WINDOW:
        try:
            s = get(QUERY)['status']
        except ERRORS:  # Moonraker and Klipper can still be starting.
            time.sleep(4)
            continue
        state = s['webhooks']['state']
        # Klipper can report ready while motor discovery is still in progress.
        # Only a qualifying shutdown needs the restart safety checks.
        if state == 'ready' and s.get('motor_control', {}).get('motor_ready') is True:
            print('All motors ready. No firmware restart required.')
            return
        if state in ('startup', 'ready'):
            time.sleep(4)
            continue
        if not extruder_fault(s):
            print('No recoverable extruder shutdown. No restart.')
            return
        if not quiet(s):
            print('Idle, unhomed axes and heaters off required. No restart.')
            return
        # Require a persistent fault. Yield to manual intervention.
        time.sleep(3)
        check_boot(previous, target, build)
        history = get('server/gcode_store?count=1000')['gcode_store']
        if any(row['type'] == 'command' and 'RESTART' in row['message'].upper() for row in history):
            print('Restart already requested. No automatic restart.')
            return
        s = get(QUERY)['status']
        if time.monotonic() >= WINDOW or not extruder_fault(s) or not quiet(s):
            print('Startup state changed. No restart.')
            return
        print('Confirmed CM-2798E on motor e. One protected firmware restart.')
        subprocess.run(['/bin/sh', str(ROOT / 'scripts/firmware_restart.sh'), '--switch-recovery'],
                       check=True, timeout=480, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin:/opt/bin'})
        verify_recovery(boxes)
        return
    print('Motor discovery window closed. No restart.')


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        old, slot, notes, ids = sys.argv[1:]
        if ids.startswith('trial-'):
            import kernel_slots
            kernel_slots.finish_trial(old, slot, notes, ids[6:])
        else:
            monitor(old, slot, notes, [] if ids == '-' else [int(x) for x in ids])
    except ERRORS as exc:
        sys.exit('Stopped. No retry. Check the printer before homing. ' + str(exc))
