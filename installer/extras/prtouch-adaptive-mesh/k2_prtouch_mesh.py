"""Temporary K2 PR Touch meshes. The normal profile manager stays untouched."""
import json
import math
import os
import tempfile


MODE_FILE = "/mnt/UDISK/printer_data/config/custom/prtouch_mesh_mode.json"


def read_mode(path):
    try:
        with open(path) as source:
            mode = json.load(source)["mode"]
    except FileNotFoundError:
        return "ADAPTIVE"
    if mode not in ("SAVED", "ADAPTIVE"):
        raise ValueError("Expected SAVED or ADAPTIVE")
    return mode


def write_mode(path, mode):
    if os.path.islink(path):
        raise ValueError("Refusing to replace linked mesh settings")
    tmp = tempfile.NamedTemporaryFile(mode="w", dir=os.path.dirname(path), delete=False)
    try:
        with tmp:
            json.dump({"mode": mode}, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


def plan_mesh(config, polygons, margin):
    """Clip to native probe travel and keep at least the full grid's density."""
    low, high = config["mesh_min"], config["mesh_max"]
    counts = (config["x_count"], config["y_count"])
    full = (low, high, counts)
    if config.get("radius") is not None:
        raise ValueError("PR Touch requires a rectangular bed")
    if counts[0] != counts[1] or counts[0] % 2 != 1 or counts[0] < 3:
        raise ValueError("PR Touch spiral requires equal, odd probe counts")
    if not math.isfinite(margin) or margin < 0:
        raise ValueError("Invalid adaptive margin")
    if config.get("rri") is not None:
        # The reference is an index in the original grid, not in the crop.
        return full, "fixed reference point"
    points = []
    for polygon in polygons:
        if not polygon:
            continue
        if len(polygon) < 3:
            return full, "incomplete polygon"
        for point in polygon:
            if len(point) != 2 or not all(math.isfinite(x) for x in point):
                return full, "invalid coordinates"
            points.append(point)
    if not points:
        return full, "no first-layer geometry"
    start, end, size = [], [], []
    for axis in (0, 1):
        coords = [p[axis] for p in points]
        left = max(low[axis], min(coords) - margin)
        right = min(high[axis], max(coords) + margin)
        if min(coords) >= max(coords) or right - left < 4:
            return full, "unusable print bounds"
        intervals = counts[axis] - 1
        n = math.ceil(intervals * (right - left) / (high[axis] - low[axis])) + 1
        minimum = 5 if config["algo"] == "bicubic" else 3
        start.append(left)
        end.append(right)
        size.append(min(counts[axis], max(minimum, n)))
    # Creality visits a spiral from the center. A rectangular footprint is
    # fine, but its two sample counts must be equal and odd.
    side = max(size) | 1
    for axis in (0, 1):
        # Klipper rejects spacing below 1 mm. Expand a narrow strip inwards
        # at the bed edge without dropping any part of the footprint.
        if end[axis] - start[axis] < side - 1:
            center = (start[axis] + end[axis]) / 2
            start[axis] = max(low[axis], min(center - side // 2, high[axis] - side + 1))
            end[axis] = start[axis] + side - 1
            if end[axis] > high[axis]:
                raise ValueError("Insufficient probe travel for the PR Touch grid")
    return (start, end, [side, side]), None


class MeshConfig:
    """A per-command view for PR Touch's separate read of [bed_mesh]."""

    def __init__(self, config, counts):
        self.config = config
        self.counts = tuple(counts)

    def __getattr__(self, name):
        return getattr(self.config, name)

    def getsection(self, name):
        section = self.config.getsection(name)
        return MeshConfig(section, self.counts) if name == "bed_mesh" else section

    def getintlist(self, name, *args, **kwargs):
        if name == "probe_count":
            return self.counts
        return self.config.getintlist(name, *args, **kwargs)


class TemporaryMesh:
    """Capture the native calibrator's result without entering save_profile."""
    def __init__(self, bed, counts, error):
        self.bed = bed
        self.counts = counts
        self.error = error
        self.mesh = None

    def set_mesh(self, mesh):
        if mesh is not None:
            matrix = mesh.get_probed_matrix()
            if len(matrix) != self.counts[1] or any(len(row) != self.counts[0] for row in matrix):
                raise self.error("PR Touch returned an unexpected mesh size")
            self.bed.pmgr.current_profile = ""
        # The native handler reads bed_mesh.z_mesh immediately after its
        # finalize callback and attaches temperature compensation to it.
        self.bed.set_mesh(mesh)
        self.mesh = mesh

    def save_profile(self, name):
        # Both probe_finalize and PR Touch cleanup save automatically.
        # Keep the result in memory without touching the profile manager.
        pass


def probe_mesh(bed, gcode, plan, native):
    # Run the registered handler, including Creality's preparation and Fast
    # Stop. Its callbacks are bound to the original calibrator and helper.
    # Isolate their per-run state for this synchronous G-code command only.
    cal = bed.bmc
    helper = cal.probe_helper
    saved_cal = vars(cal).copy()
    saved_helper = vars(helper).copy()
    if (native is None or getattr(native, "phelper", None) is not helper
            or not callable(getattr(getattr(native, "config", None), "getsection", None))
            or getattr(cal, "faulty_regions", None)):
        raise gcode.error("Unsupported PR Touch grid. Use saved mesh mode")
    original_config = native.config
    original_save = bed.save_profile
    previous = getattr(native, "lst_mesh", None)
    capture = TemporaryMesh(bed, plan[2], gcode.error)
    params = ["%s=%s" % (key, ",".join(map(str, value))) for key, value in
              zip(("MESH_MIN", "MESH_MAX", "PROBE_COUNT"), plan)]
    bed.set_mesh(None)
    try:
        cal.mesh_config = cal.mesh_config.copy()
        cal.substituted_indices = type(cal.substituted_indices)()
        cal.bedmesh = capture
        # The compiled multi_probe_end saves "default" directly on the
        # real bed after probe_finalize. Scope this to the same command.
        bed.save_profile = capture.save_profile
        # PROBE_COUNT updates Klipper's points, but the compiled spiral
        # reads config.getsection('bed_mesh').getintlist('probe_count').
        native.config = MeshConfig(original_config, plan[2])
        native.lst_mesh = []
        gcode.run_script_from_command("BED_MESH_CALIBRATE " + " ".join(params))
        if capture.mesh is None or bed.get_mesh() is not capture.mesh:
            raise gcode.error("PR Touch did not complete the mesh")
        return capture.mesh
    except Exception:
        if capture.mesh is not None:
            bed.set_mesh(None)
        raise
    finally:
        bed.save_profile = original_save
        native.config = original_config
        native.lst_mesh = previous
        for obj, state in ((cal, saved_cal), (helper, saved_helper)):
            vars(obj).clear()
            vars(obj).update(state)


class PRTouchMesh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.active = None
        try:
            self.mode = read_mode(MODE_FILE)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            raise config.error("Invalid PR Touch mesh settings: %s" % exc)
        self.gcode.register_command("K2_PRTOUCH_MESH_MODE", self.cmd_mode)
        self.gcode.register_command("K2_PRTOUCH_ADAPTIVE", self.cmd_mesh)
        self.printer.register_event_handler("idle_timeout:ready", self._clear_finished)
        self.printer.register_event_handler("idle_timeout:idle", self._clear_finished)

    def get_status(self, eventtime):
        return {"adaptive": self.mode == "ADAPTIVE", "mode": self.mode, "grid_version": 3}

    def _check_native(self, gcmd):
        probe = self.printer.lookup_object("probe", None)
        if (self.printer.lookup_object("cartographer", None) is not None
                or getattr(probe, "name", None) != "prtouch_v3"):
            raise gcmd.error("Adaptive PR Touch requires the stock PR Touch V3 probe")

    def _clear_finished(self, *args):
        if self.active is None:
            return
        now = self.printer.get_reactor().monotonic()
        state = self.printer.lookup_object("print_stats").get_status(now)["state"]
        if state in ("printing", "paused"):
            return
        bed = self.printer.lookup_object("bed_mesh")
        if bed.get_mesh() is self.active:
            bed.set_mesh(None)
        if getattr(bed, "z_mesh_bak", None) is self.active:
            bed.z_mesh_bak = None
        self.active = None

    def cmd_mode(self, gcmd):
        self._check_native(gcmd)
        mode = gcmd.get("MODE", "STATUS").upper()
        if mode not in ("SAVED", "ADAPTIVE", "STATUS"):
            raise gcmd.error("Choose MODE=SAVED or MODE=ADAPTIVE")
        if mode != "STATUS":
            now = self.printer.get_reactor().monotonic()
            if self.printer.lookup_object("print_stats").get_status(now)["state"] in ("printing", "paused"):
                raise gcmd.error("Change PR Touch mesh mode between prints")
            try:
                write_mode(MODE_FILE, mode)
            except (OSError, ValueError) as exc:
                raise gcmd.error("Could not save PR Touch mesh mode: %s" % exc)
            self.mode = mode
        gcmd.respond_info("PR Touch mesh mode: " + self.mode)

    def cmd_mesh(self, gcmd):
        self._check_native(gcmd)
        now = self.printer.get_reactor().monotonic()
        if self.mode != "ADAPTIVE" or self.printer.lookup_object("toolhead").get_status(now)["homed_axes"] != "xyz":
            raise gcmd.error("Adaptive mode and homed axes required")
        scanner = self.printer.lookup_object("prime_tower")
        status = scanner.wait_for_scan(now)
        if status.get("blocked"):
            raise gcmd.error(status["block_reason"])
        exclude = self.printer.lookup_object("exclude_object", None)
        objects = exclude.get_status(now)["objects"] if exclude is not None else []
        polygons = [obj.get("polygon") for obj in objects]
        if status.get("detected"):
            polygons.append(status["polygon"])
        bed = self.printer.lookup_object("bed_mesh")
        margin = gcmd.get_float("MARGIN", 5., minval=0.)
        try:
            plan, reason = plan_mesh(bed.bmc.orig_config, polygons, margin)
        except (TypeError, KeyError, ValueError) as exc:
            raise gcmd.error("Invalid PR Touch mesh geometry: %s" % exc)
        if reason:
            gcmd.respond_info("Warning: %s. Probing the full bed for this print only." % reason)
        low, high, count = plan
        gcmd.respond_info("Temporary PR Touch mesh %dx%d X%.2f..%.2f Y%.2f..%.2f" %
                          (count[0], count[1], low[0], high[0], low[1], high[1]))
        self.active = probe_mesh(bed, self.gcode, plan, self.printer.lookup_object("prtouch_v3", None))


def load_config(config):
    return PRTouchMesh(config)
