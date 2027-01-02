"""Per-printer snapshots for supervised switches between verified probe setups."""
import base64
import difflib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import zipfile

from stock_probe_plan import (CARTO_UPDATER, CFG, CHECKOUT, CUSTOM, EXTRAS, MOONRAKER,
                              PRINTER, REPO, SAFE, SAVE, USB, check_moonraker_base, remove_moonraker_updater,
                              overrides, regular, require, section, sections, shared_calibration,
                              snapshot, without_include)
from stock_probe_store import BASELINE, STATE, replace

CARTO = 'cartographer'
STOCK = 'stock-probe'
MAIN = CUSTOM + 'main.cfg'
OVERRIDES = CUSTOM + 'overrides.cfg'
KAMP = CUSTOM + 'kamp_settings.cfg'
SLICERS = CUSTOM + 'plate-workflow-slicers.json'
GLOBAL = CUSTOM + 'prtouch_global_z.json'
MESH_MODE = CUSTOM + 'prtouch_mesh_mode.json'
MESH_CONFIG = CUSTOM + 'prtouch_adaptive_mesh.cfg'
MESH_HELPER = EXTRAS + 'k2_prtouch_mesh.py'
# Only this reviewed pair of START_PRINT versions can use the wrapper upgrade.
PRE_ADAPTIVE_START = '574deaa8e2e649800c1fc81cdcf4ca3908757aae579c38ecffadee18039eaa07'
ADAPTIVE_START = '79fb6e29ab985f6faa52da2fbfb3846a576e23f1c79b483a139e45f4c165bd4c'
STANDARD_AWARE_START = 'e88165147a352ab36502c426d8c49eb465fb94a86fe19cdfd32a32ee0d992ff4'
STOCK_LINKS = {
    MESH_CONFIG: 'installer/extras/prtouch-adaptive-mesh/',
    MESH_HELPER: 'installer/extras/prtouch-adaptive-mesh/',
    CUSTOM + 'global_prtouch_offsets.cfg': 'installer/extras/global-prtouch-offsets/',
    EXTRAS + 'k2_prtouch_global_z.py': 'installer/extras/global-prtouch-offsets/',
    CUSTOM + 'prtouch_touchscreen.cfg': 'features/prtouch-touchscreen/',
    EXTRAS + 'k2_prtouch_touchscreen.py': 'features/prtouch-touchscreen/',
    CUSTOM + 'plate_aware_mesh.cfg': 'installer/extras/plate-aware-mesh/',
}
SETTINGS = (PRINTER, OVERRIDES, KAMP, SLICERS, GLOBAL, MESH_MODE, MAIN, CUSTOM + 'cartographer.cfg')
MARKER = '#*# <---------------------- SAVE_CONFIG'


def raw(value):
    require(value and 'data' in value, 'Missing or linked profile settings')
    return base64.b64decode(value['data'], validate=True)


def split_config(value):
    text = raw(value).decode()
    body, marker, rest = text.partition(MARKER)
    require('#*#' not in body and MARKER not in rest and
            all(not row.strip() or row.startswith('#*#') for row in rest.splitlines()[1:]),
            'Unexpected SAVE_CONFIG layout. Review printer.cfg.')
    return body, marker + rest


def scanner(root):
    identities = []
    for vendor in (root / 'sys/bus/usb/devices').glob('*/idVendor'):
        dev = vendor.parent
        if vendor.read_text().strip() == '1d50' and (dev / 'idProduct').read_text().strip() == '614e':
            serial = (dev / 'serial').read_text().strip()
            if serial and (dev / 'product').read_text().strip() == 'stm32g431xx':
                identities.append(hashlib.sha256(serial.encode()).hexdigest())
    require(len(identities) == 1, 'Cannot identify exactly one Cartographer USB scanner')
    return identities[0]


def copied_sources(changes):
    sources = []
    if CUSTOM + 'start_print.cfg' in changes:
        sources.append(SAFE + 'start_print.cfg')
    if 'etc/init.d/k2-nozzle-usb' in changes:
        sources.extend((USB + 'nozzle-usb.init', USB + 'nozzle-power.sh', 'features/better-init/klipper.init'))
    return {name: hashlib.sha256((REPO / name).read_bytes()).hexdigest() for name in sources}


def capture(root, setup, version, device, changes=None):
    require(setup in (CARTO, STOCK) and device, 'Missing printer identity')
    values = {name: snapshot(root / name) for name in SETTINGS + tuple(STOCK_LINKS)}
    for name in SETTINGS:
        if values[name] is not None:
            raw(values[name])
    for name, folder in STOCK_LINKS.items():
        value = values[name]
        if value is not None:
            require(value == dict(link=CHECKOUT + '/' + folder + Path(name).name),
                    'Review unmanaged stock feature: ' + name)
    if setup == STOCK:
        require(values[CUSTOM + 'cartographer.cfg'] is None and '[prtouch_v3]' in split_config(values[PRINTER])[0],
                'Expected stock PR Touch configuration')
    else:
        require(changes and PRINTER in changes and values[CUSTOM + 'cartographer.cfg'],
                'Missing Cartographer conversion plan')
    raw(values[OVERRIDES])
    raw(values[MAIN])
    return dict(setup=setup, firmware=version, device=device, files=values,
                options=[line[7:] for line in (root / BASELINE).read_text().splitlines()
                         if line.startswith('option=')],
                scanner=scanner(root) if setup == CARTO else None, changes=changes or {},
                sources=copied_sources(changes or {}))


def path_for(root, setup):
    require(setup in (CARTO, STOCK), 'Unknown probe profile')
    return root / STATE / 'probe-profiles' / (setup + '.zip')


def decode(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        record = archive.read('profile.json')
        require(hashlib.sha256(record).hexdigest().encode() == archive.read('sha256'), 'Profile checksum mismatch')
        profile = json.loads(record)
        require(archive.read('printer.cfg') == raw(profile['files'][PRINTER]) and
                archive.read('SAVE_CONFIG.cfg') == split_config(profile['files'][PRINTER])[1].encode(),
                'Profile configuration mismatch')
        return profile


def save(root, profile):
    path = path_for(root, profile['setup'])
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(not path.parent.is_symlink() and not path.is_symlink(), 'Unexpected linked profile path')
    record = json.dumps(profile, sort_keys=True).encode()
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('profile.json', record)
        archive.writestr('sha256', hashlib.sha256(record).hexdigest())
        archive.writestr('printer.cfg', raw(profile['files'][PRINTER]))
        archive.writestr('SAVE_CONFIG.cfg', split_config(profile['files'][PRINTER])[1].encode())
    require(decode(data.getvalue()) == profile, 'Profile verification failed')
    if path.exists():
        previous = path.read_bytes()
        old = decode(previous)
        require(old['device'] == profile['device'] and old['setup'] == profile['setup'],
                'Existing profile belongs to a different printer or probe type')
        if old == profile:
            print('Verified existing profile:', path)
            return
        replace(path.with_suffix('.previous.zip'), regular(previous, 0o600))
    replace(path, regular(data.getvalue(), 0o600))
    require(decode(path.read_bytes()) == profile, 'Profile readback failed')
    print('Saved and verified:', path)


def load(root, setup, version, device):
    path = path_for(root, setup)
    require(not path.parent.is_symlink() and not path.is_symlink(), 'Unexpected linked profile path')
    if not path.exists():
        return None
    profile = decode(path.read_bytes())
    require((profile['setup'], profile['firmware'], profile['device']) == (setup, version, device),
            'Saved profile is for another printer or firmware. Use a fresh setup or review the backup.')
    # Older archives predate this opt-in extra. Keep their files on disk intact.
    for name in (MESH_CONFIG, MESH_HELPER, MESH_MODE):
        profile['files'].setdefault(name, None)
    return profile


def describe(current, target):
    print('Saved %s profile, firmware %s' % (target['setup'], target['firmware']))
    print('Saved extras:', ', '.join(target['options']) or 'none')
    old = current['files']
    new = target['files']
    saved = split_config(new[PRINTER])[1]
    print('Saved printer.cfg sections:', ', '.join(name for name, _ in sections(saved, SAVE)) or 'none')
    print('Review changes to shared settings. The saved values will replace the current ones.')
    for name in (OVERRIDES, KAMP, PRINTER):
        def shared(value):
            if not value:
                return []
            if name == PRINTER:
                return [line for key, block in sections(split_config(value)[1], SAVE)
                        if not key.startswith(('prtouch', 'cartographer', 'bed_mesh', 'probe', 'axis_twist'))
                        for line in block.splitlines()]
            text = raw(value).decode()
            return (overrides(text) if name == OVERRIDES else text).splitlines()
        for line in difflib.unified_diff(shared(old[name]), shared(new[name]), 'current/' + name,
                                         'saved/' + name, lineterm=''):
            print(line)


def set_change(root, changes, name, value):
    before = snapshot(root / name)
    if before != value:
        changes[name] = [before, value]
    else:
        changes.pop(name, None)


def stock_extras(text):
    for name in STOCK_LINKS:
        if name.startswith(CUSTOM):
            text = without_include(text, Path(name).name)
    return text


def finish_first_install(root, profile):
    """Retire saved PR Touch-only options before the normal installer's first restart."""
    require(profile and profile['setup'] == STOCK, 'Missing original PR Touch backup')
    files = profile['files']
    main = snapshot(root / MAIN)
    config = snapshot(root / PRINTER)
    body, saved = split_config(config)
    text = raw(main).decode()
    require('[include cartographer.cfg]' in text.splitlines() and '[prtouch_v3]' not in body,
            'Complete the Cartographer installation first')
    changes = {}
    for name in (*STOCK_LINKS, GLOBAL, MESH_MODE, SLICERS):
        current = snapshot(root / name)
        if current is not None:
            require(current == files[name], 'Stock option changed since backup: ' + name)
            changes[name] = None
    clean = stock_extras(text)
    if clean != text:
        changes[MAIN] = regular(clean.encode(), main['mode'])
    shared = shared_calibration(saved)
    if shared != saved:
        changes[PRINTER] = regular((body + shared).encode(), config['mode'])
    for name in (MAIN, PRINTER, *STOCK_LINKS, GLOBAL, MESH_MODE, SLICERS):
        if name in changes:
            replace(root / name, changes[name])


def stock_hardware(value):
    body, saved = split_config(value)
    probe = section(body, 'prtouch_v3')
    # Klipper comments out the original option when saving a native Z offset.
    # Allow that single edit only when its replacement is in SAVE_CONFIG.
    normalized = probe
    if any(key == 'prtouch_v3' and re.search(r'(?m)^#\*#\s+z_offset\s*=', block)
           for key, block in sections(saved, SAVE)):
        normalized = re.sub(r'(?m)^#[ \t]*(z_offset:[ \t]*0(?:\.0+)?[ \t]*)$', r'\1', probe)
    return body.replace(probe, normalized.rstrip() + '\n', 1).strip()


def restore_stock(root, changes, profile):
    # Always rebuild drivers and the live base config from this firmware.
    files = profile['files']
    require(stock_hardware(files[PRINTER]) == stock_hardware(changes[PRINTER][1]),
            'Stock printer.cfg hardware settings changed. Review before restoring.')
    set_change(root, changes, PRINTER, files[PRINTER])
    for name in (OVERRIDES, KAMP, SLICERS, GLOBAL, MESH_MODE):
        set_change(root, changes, name, files[name])
    main = raw(changes[MAIN][1]).decode()
    for name, folder in STOCK_LINKS.items():
        value = files[name]
        if value:
            source = folder + Path(name).name
            require(value == dict(link=CHECKOUT + '/' + source) and (REPO / source).is_file(),
                    'Unrecognized stock option: ' + name)
            if name.startswith(CUSTOM):
                inc = '[include ' + Path(name).name + ']'
                if inc in raw(files[MAIN]).decode().splitlines() and inc not in main.splitlines():
                    main = main.replace('[include overrides.cfg]', inc + '\n[include overrides.cfg]')
        set_change(root, changes, name, value)
    set_change(root, changes, MAIN, regular(main.encode(), files[MAIN]['mode']))


def checked_start_print(profile):
    """Upgrade known managed Plus macros, preserving the plate wrapper."""
    live = copied_sources(profile['changes'])
    saved = profile['sources']
    if live == saved:
        return None
    name = SAFE + 'start_print.cfg'
    prior = saved.get(name)
    require(live.get(name) == STANDARD_AWARE_START and prior in (PRE_ADAPTIVE_START, ADAPTIVE_START)
            and saved == {**live, name: prior},
            'Installer files changed. Review the saved START_PRINT or camera setup before restoring.')
    old = profile['changes'][CUSTOM + 'start_print.cfg'][0]
    data = raw(old)
    block = re.compile(rb'(?ms)^  # === BEGIN surface-selection wrapper ===\n.*?'
                       rb'^  # === END surface-selection wrapper ===\n\n')
    match = block.search(data)
    require(hashlib.sha256(block.sub(b'', data, count=1)).hexdigest() == prior,
            'Review the saved START_PRINT before restoring.')
    updated = (REPO / name).read_bytes()
    if match:
        anchor = re.search(rb'(?m)^  STATUS_MSG .*MSG="Preheating', updated)
        require(anchor, 'Missing START_PRINT preheat step')
        updated = updated[:anchor.start()] + match.group() + updated[anchor.start():]
    return regular(updated, old['mode'])


def restore_moonraker(live, carto, stock):
    # The original conversion removed one registration. Other services can
    # legitimately change the shared file while PR Touch is installed.
    original = raw(carto).decode().replace('\r\n', '\n')
    require(remove_moonraker_updater(original) == raw(stock).decode().replace('\r\n', '\n'),
            'Unexpected Moonraker changes in the saved profile')
    if live == stock:
        return carto
    text = raw(live).decode()
    check_moonraker_base(text)
    newline = '\r\n' if '\r\n' in text else '\n'
    if not text.endswith('\n'):
        text += newline
    return regular((text + '[include ' + CARTO_UPDATER + ']' + newline).encode(), live['mode'])


def describe_moonraker(live, stock):
    """Explain a changed shared file without logging credentials or option values."""
    if live == stock:
        return
    before, now = (raw(value).decode() for value in (stock, live))
    if before == now:
        change = 'permissions only'
    elif before.splitlines() == now.splitlines():
        change = 'line endings'
    else:
        change = 'contents'
    print('Keeping current moonraker.conf (%s changed). Adding only the Cartographer updater.' % change)
    for label, text in (('after original conversion', before), ('now', now)):
        present = any(name.split() == ['include', 'filament-manager-api.cfg']
                      for name, _ in sections(text.replace('\r\n', '\n')))
        print('  FilamentDeck include %s: %s' % (label, 'present' if present else 'absent'))


def restore_cartographer(root, profile, store):
    # Only reverse a known conversion. Never replay unrelated system files or
    # roll back settings outside the verified conversion's write set.
    updated_start = checked_start_print(profile)
    require(MOONRAKER in profile['changes'] and CFG + CARTO_UPDATER in profile['changes'],
            'Missing saved Moonraker registration')
    changes = {}
    for name, (carto, stock) in profile['changes'].items():
        live = snapshot(store.path(name))
        if name == MOONRAKER:
            # Keep the precise snapshot we merged against for recheck and rollback.
            changes[name] = [live, restore_moonraker(live, carto, stock)]
            continue
        if name == PRINTER:
            require(stock_hardware(live) == stock_hardware(stock),
                    'Printer hardware settings changed since conversion')
        elif name == MAIN:
            require(stock_extras(raw(live).decode()).strip() == stock_extras(raw(stock).decode()).strip(),
                    'Shared includes changed. Review custom/main.cfg before restoring.')
        elif name not in SETTINGS and name not in STOCK_LINKS:
            require(live == stock, 'Managed file changed since conversion: ' + name)
            if carto and 'link' in carto and carto['link'].startswith(CHECKOUT + '/'):
                source = Path(os.path.normpath(carto['link'])).relative_to(CHECKOUT)
                require((REPO / source).is_file(), 'Missing source: ' + name)
        if name == CUSTOM + 'start_print.cfg' and updated_start:
            carto = updated_start
        set_change(root, changes, name, carto)
    for name in SETTINGS + tuple(STOCK_LINKS):
        set_change(root, changes, name, profile['files'][name])
    require(PRINTER in changes and MAIN in changes and profile['scanner'], 'Incomplete Cartographer profile')
    return changes
