"""Plan a reversible conversion of a managed F008 setup. No printer writes."""
import base64
import fnmatch
import importlib.util
import os
from pathlib import Path
import re
import stat
import sys

REPO = Path(__file__).resolve().parents[1]
CHECKOUT = '/mnt/UDISK/root/k2-improvements'
CFG = 'mnt/UDISK/printer_data/config/'
CUSTOM = CFG + 'custom/'
KLIPPY = 'usr/share/klipper/klippy/'
EXTRAS = KLIPPY + 'extras/'
PRINTER = CFG + 'printer.cfg'
USB = 'installer/extras/nozzle-usb-cartographer/'
SAFE = 'features/macros/start_print/'
CARTO = 'features/cartographer/'
PROBE_LINK = 'mnt/UDISK/bin/usb_bridge_new'
MOONRAKER = CFG + 'moonraker.conf'
CARTO_UPDATER = 'updates/cartographer.cfg'
SECTION = re.compile(r'^[ \t]*\[([^\]\r\n]+)\][ \t]*(?:[#;][^\n]*)?$', re.M)
SAVE = re.compile(r'^#\*#\s*\[([^\]\r\n]+)\][^\n]*$', re.M)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def regular(data, mode=0o644):
    return dict(data=base64.b64encode(data).decode('ascii'), mode=mode)


def snapshot(path):
    if path.is_symlink():
        return dict(link=os.readlink(path))
    if not path.exists():
        return None
    meta = path.stat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_size <= 4 * 1024 * 1024,
            'Unexpected file type or size: ' + str(path))
    return regular(path.read_bytes(), stat.S_IMODE(meta.st_mode))


def klipper_boot_plan(path, enable):
    # Reuse the camera installer's exact validation and dependency markers.
    spec = importlib.util.spec_from_file_location('nozzle_setup', REPO / USB / 'configure.py')
    nozzle = importlib.util.module_from_spec(spec)
    previous = sys.path[:]
    try:
        sys.path.insert(0, str(REPO / USB))
        spec.loader.exec_module(nozzle)
        return nozzle.klipper_boot_plan(path, enable)
    finally:
        sys.path[:] = previous


def sections(text, pattern=SECTION):
    matches = list(pattern.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        yield match[1].strip().lower(), text[match.start():end]


def section(text, name):
    found = [body for key, body in sections(text) if key == name]
    require(len(found) == 1, 'Expected one [' + name + ']')
    return found[0]


def shared_calibration(saved):
    if not saved:
        return ''
    require(saved.startswith('#*# <---------------------- SAVE_CONFIG'), 'Unknown SAVE_CONFIG format')
    return saved[:next((m.start() for m in SAVE.finditer(saved)), len(saved))] + ''.join(
        block for name, block in sections(saved, SAVE)
        if not name.startswith(('cartographer', 'bed_mesh', 'prtouch', 'probe', 'axis_twist_compensation')))


def printer_config(text, template):
    # Keep hardware changes (including R3men), heater tuning and input shaping.
    # Never reuse a mesh or Z reference from the outgoing probe.
    body, marker, tail = text.partition('#*# <')
    saved = marker + tail
    require(body.splitlines().count('[include custom/main.cfg]') == 1 and
            '#*# [' not in body and
            not re.search(r'^\s*\[(?:prtouch|cartographer|mcu cartographer|probe|homing_override)', body, re.I | re.M),
            'Unexpected probe sections or missing custom/main.cfg in printer.cfg')
    for name in ('stepper_y', 'stepper_z', 'stepper_z1', 'bed_mesh', 'z_tilt'):
        require(section(body, name).strip() == section(template, name).strip(),
                'Review non-factory [' + name + '] settings before conversion')
    probe = section(template, 'prtouch_v3')
    require(re.search(r'(?m)^z_offset:\s*0(?:\.0+)?\s*$', probe) and 'pres_swap_pin:' in probe,
            'Unexpected factory PR Touch section')
    body = body.replace(section(body, 'bed_mesh'), probe.rstrip() + '\n\n' + section(body, 'bed_mesh'), 1)
    return body + shared_calibration(saved)


def overrides(text):
    require(not re.search(r'(?im)^\s*\[(?:include |probe\]|prtouch|homing_override|stepper_z|axis_twist)', text),
            'Review additional probe overrides first')
    result = [text[:SECTION.search(text).start()] if SECTION.search(text) else text]
    grid = False
    for name, block in sections(text):
        if name.startswith(('cartographer', 'k2_cartographer', 'carto_chip_id', 'mcu cartographer',
                            'temperature_sensor cartographer', 'k2_safe_move_z')):
            continue
        if name == 'bed_mesh':
            require(not grid, 'Duplicate bed mesh overrides')
            grid = True
            # The stock macro package uses a 19x19 grid with factory boundaries.
            block = re.sub(r'(?im)^[ \t]*(?:mesh_min|mesh_max|probe_count|speed|zero_reference_position|'
                           r'fade_start|fade_end|mesh_pps|adaptive_margin|horizontal_move_z|'
                           r'relative_reference_index)\s*[:=].*\n?', '', block)
            block = re.sub(r'(?m)^# cartographer-offset-setup:.*\n?', '', block)
            block = block.rstrip() + '\nprobe_count: 19, 19\n\n'
        if name == 'stepper_y':
            require('cartographer-offset-setup:' in block, 'Review custom stepper_y overrides first')
            block = re.sub(r'(?im)^[ \t]*position_(?:endstop|min)\s*[:=].*\n?', '', block)
            if not re.search(r'(?m)^[ \t]*[a-zA-Z_]', block):
                continue
        if name == 'gcode_macro _start_print_vars':
            block = re.sub(r'(?im)^([ \t]*variable_offset_\w+[ \t]*[:=])[^\n#;]*([#;].*)?$',
                           lambda m: m[1] + ' 0' + (' ' + m[2] if m[2] else ''), block)
            block = re.sub(r'(?im)^[ \t]*variable_carto_\w+[ \t]*[:=].*\n?', '', block)
        result.append(block)
    if not grid:
        result.append('\n[bed_mesh]\nprobe_count: 19, 19\n')
    return ''.join(result)


def without_include(text, name):
    return re.sub(r'(?im)^[ \t]*\[include[ \t]+' + re.escape(name) +
                  r'\][ \t]*(?:[#;][^\n]*)?(?:\n|$)', '', text)


def check_moonraker_base(text):
    """An existing updater or matching wildcard would load the registration twice."""
    headers = [name for name, _ in sections(text.replace('\r\n', '\n'))]
    require(headers.count('server') == 1, 'Review the Moonraker server configuration')
    for name in headers:
        require('cartographer' not in name, 'Conflicting Cartographer section in moonraker.conf')
        parts = name.split(None, 1)
        if len(parts) == 2 and parts[0] == 'include':
            pattern = os.path.normpath(parts[1]).split('/')
            target = (('/' + CFG if parts[1].startswith('/') else '') + CARTO_UPDATER).split('/')
            require(len(pattern) != len(target) or not all(
                    fnmatch.fnmatchcase(part, glob) for part, glob in zip(target, pattern)),
                    'Conflicting Cartographer wildcard include in moonraker.conf')


def remove_moonraker_updater(text):
    updated, count = re.subn(r'(?im)^[ \t]*\[include[ \t]+' + re.escape(CARTO_UPDATER) +
                             r'\][ \t]*(?:[#;][^\r\n]*)?(?:\r?\n|$)', '', text)
    require(count == 1, 'Expected one Cartographer updater include in moonraker.conf')
    check_moonraker_base(updated)
    return updated


def main_config(text, removed):
    require(text.splitlines().count('[include cartographer.cfg]') == 1 and
            text.splitlines().count('[include overrides.cfg]') == 1,
            'Expected managed Cartographer and overrides includes')
    for name in removed:
        text = without_include(text, name)
    require(not re.search(r'(?im)^\s*\[.*(?:carto|touch_offsets|prtouch_v3|k2_prtouch_version_compat)', text),
            'Review unmanaged probe includes in custom/main.cfg')
    safe = '[include k2_prtouch_safe_xy.cfg]'
    text = text.replace('#' + safe, safe)
    if safe not in text:
        text = safe + '\n' + text
    require(text.splitlines().count(safe) == 1, 'Missing or duplicate PR Touch clearance include')
    return text


class Plan:
    def __init__(self, root):
        self.root = root
        self.changes = {}

    def data(self, name):
        path = self.root / name
        require(not path.is_symlink() and path.is_file(), 'Expected a regular file: ' + name)
        return path.read_bytes()

    def text(self, name):
        return self.data(name).decode()

    def change(self, name, after=None):
        before = snapshot(self.root / name)
        if before != after:
            self.changes[name] = [before, after]

    def edit(self, name, text):
        self.change(name, regular(text.encode(), stat.S_IMODE((self.root / name).stat().st_mode)))

    def managed(self, name, source, optional=False):
        path = self.root / name
        if optional and not os.path.lexists(path):
            return False
        require(path.is_symlink() and os.path.normpath(os.readlink(path)) == CHECKOUT + '/' + source,
                'Missing or unmanaged link: ' + name)
        return True

    def restore_drivers(self):
        for name in ('mcu.py', 'serialhdl.py', 'clocksync.py', 'extras/homing.py',
                     'extras/temperature_mcu.py', 'extras/bed_mesh.py', 'extras/probe.py'):
            path = KLIPPY + name
            factory = self.data('rom/' + path)
            if name == 'extras/probe.py':
                require(self.data(path) in (factory, factory.replace(
                    b'self.use_offsets = False', b'self.use_offsets = True', 1)), 'Unrecognized probe.py edits')
            else:
                self.managed(path, CARTO + 'patches/' + Path(name).name)
            self.change(path, regular(factory, stat.S_IMODE((self.root / 'rom' / path).stat().st_mode)))
        for module in ('prtouch_v3.py', 'prtouch_v3_wrapper.cpython-39.so'):
            require(self.data(EXTRAS + module) == self.data('rom/' + EXTRAS + module),
                    'Stock driver mismatch: ' + module)
        plugin = EXTRAS + 'cartographer.py'
        require(self.text(plugin).strip() == "import sys\nsys.path.insert(0, '/mnt/UDISK/root/cartographer3d-plugin/src')\nfrom cartographer.extra import *",
                'Review unmanaged Cartographer plugin')
        self.change(plugin)
        for module in ('carto_chip_id.py', 'k2_cartographer_scan_guard.py', 'k2_cartographer_probe_wait.py',
                       'k2_cartographer_touchscreen.py', 'k2_prtouch_version_compat.py',
                       'k2_safe_move_z.py', 'k2_cartographer_offset_editor.py'):
            folder = CARTO
            if module == 'k2_safe_move_z.py':
                folder += 'patches/'
            if module == 'k2_cartographer_offset_editor.py':
                folder = 'installer/extras/global-touch-offsets/'
            if self.managed(EXTRAS + module, folder + module, optional=True):
                self.change(EXTRAS + module)
        for ext, prefix in (('.py', EXTRAS), ('.cfg', CUSTOM)):
            name = 'k2_prtouch_safe_xy' + ext
            require((REPO / SAFE / name).is_file(), 'Missing PR Touch clearance helper')
            if not self.managed(prefix + name, SAFE + name, optional=True):
                self.change(prefix + name, dict(link=CHECKOUT + '/' + SAFE + name))

    def camera(self):
        # Keep the removed-camera AI guard. Its USB boot dependency would
        # otherwise prevent Klipper from starting with the scanner unplugged.
        guard = CUSTOM + 'k2_nozzle_camera_guard.cfg'
        init = 'etc/init.d/k2-nozzle-usb'
        boot = 'etc/rc.d/S53k2-nozzle-usb'
        power = 'usr/bin/nozzle_cam_power.sh'
        service = 'etc/init.d/klipper'
        if (self.root / guard).is_file() and '# usb_power_hold: 1' in self.text(guard):
            require(self.data(init) == (REPO / USB / 'nozzle-usb.init').read_bytes()
                    and os.readlink(self.root / boot) == '/' + init
                    and self.data(power) == (REPO / USB / 'nozzle-power.sh').read_bytes()
                    and self.data(power + '.k2-factory') == self.data('rom/' + power),
                    'Unrecognized nozzle USB protection or factory backup')
            restored = klipper_boot_plan(self.root / service, False)
            require(restored.encode() == (REPO / 'features/better-init/klipper.init').read_bytes(),
                    'Review nonstandard Klipper startup before changing USB protection')
            self.edit(service, restored)
            self.edit(guard, self.text(guard).replace('# usb_power_hold: 1', '# usb_power_hold: 0'))
            self.change(power, snapshot(self.root / ('rom/' + power)))
            for name in (power + '.k2-factory', boot, init):
                self.change(name)
        else:
            require(not any(os.path.lexists(self.root / f) for f in (init, boot, power + '.k2-factory'))
                    and 'k2-nozzle-usb' not in self.text(service), 'Unexpected nozzle USB startup dependency')

    def build(self, route=CHECKOUT + '/' + CARTO + 'usb_bridge_new'):
        printer = self.text(PRINTER)
        header = re.search(r'(?m)^# Version: .+$', printer)
        require(header and printer.startswith('# F008\n'), 'Missing F008 firmware configuration header')
        templates = [f.read_text() for f in (self.root / 'rom/usr/share/klipper/config').glob('F008*/printer.cfg')
                     if f.is_file() and not f.is_symlink() and header[0] in f.read_text().splitlines()]
        require(len(templates) == 1, 'Cannot identify a unique PR Touch template on this firmware')
        restored = printer_config(printer, templates[0])
        self.restore_drivers()
        self.camera()
        require(snapshot(self.root / PROBE_LINK) == dict(link=str(route)),
                'Unexpected Cartographer service link')
        self.change(PROBE_LINK)
        for path, source in (('etc/init.d/cartographer', 'cartographer.init'),
                             ('opt/etc/init.d/S50cartographer', 'cartographer.init'),
                             ('mnt/UDISK/bin/cartographer.sh', 'cartographer.sh')):
            self.managed(path, CARTO + source)
            self.change(path)
        require(not list((self.root / 'etc/rc.d').glob('*cartographer*')), 'Unexpected Cartographer boot hooks')
        self.edit(MOONRAKER, remove_moonraker_updater(self.data(MOONRAKER).decode()))
        require([key for key, _ in sections(self.text(CFG + CARTO_UPDATER))]
                == ['update_manager cartographer'], 'Review custom Moonraker updater sections')
        self.change(CFG + CARTO_UPDATER)
        source = SAFE + 'start_print.cfg'
        start = CUSTOM + 'start_print.cfg'
        if not (self.root / start).is_symlink():
            unwrapped = re.sub(r'(?ms)^  # === BEGIN surface-selection wrapper ===\n.*?'
                               r'^  # === END surface-selection wrapper ===\n\n', '', self.text(start))
            require(unwrapped == (REPO / source).read_text(), 'Review custom START_PRINT before conversion')
            self.change(start, dict(link=CHECKOUT + '/' + source))
        else:
            self.managed(start, source)
        removed = ('cartographer.cfg', 'cartographer_macros.cfg', 'k2_cartographer_touchscreen.cfg',
                   'k2_prtouch_version_compat.cfg', 'global_touch_offsets.cfg', 'prtouch_v3.cfg')
        for name, folder in (('cartographer_macros.cfg', 'installer/extras/cartographer-macros/'),
                             ('global_touch_offsets.cfg', 'installer/extras/global-touch-offsets/'),
                             ('k2_cartographer_touchscreen.cfg', CARTO),
                             ('k2_prtouch_version_compat.cfg', CARTO)):
            self.managed(CUSTOM + name, folder + name, optional=True)
        carto = self.text(CUSTOM + 'cartographer.cfg')
        require('[mcu cartographer]' in carto and '[cartographer]' in carto and
                re.search(r'(?m)^serial:[ \t]*/dev/cartographer[ \t]*(?:#.*)?$', carto),
                'Expected the managed USB Cartographer config')
        for name in ('plate-workflow-slicers.json', 'prtouch_v3.cfg'):
            require(not (self.root / CUSTOM / name).is_symlink(), 'Unexpected linked file: ' + name)
        for name in removed + ('plate-workflow-slicers.json',):
            self.change(CUSTOM + name)
        self.edit(CUSTOM + 'overrides.cfg', overrides(self.text(CUSTOM + 'overrides.cfg')))
        self.edit(CUSTOM + 'main.cfg', main_config(self.text(CUSTOM + 'main.cfg'), removed))
        self.edit(PRINTER, restored)
        return self.changes
