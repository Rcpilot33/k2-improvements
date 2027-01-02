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
        # A long, narrow bicubic mesh still needs four points on both axes.
        minimum = 4 if config["algo"] == "bicubic" else 3
        start.append(left)
        end.append(right)
        size.append(min(counts[axis], max(minimum, n)))
    return (start, end, size), None


class TemporaryMesh:
    """Capture the native calibrator's result without entering save_profile."""
    def __init__(self):
        self.mesh = None

    def set_mesh(self, mesh):
        self.mesh = mesh

    def save_profile(self, name):
        # Creality's probe_finalize always calls this after set_mesh.
        # No configfile.set, profile dictionary entry or SAVE_CONFIG notice.
        pass


def probe_mesh(bed, gcode, plan):
    # Run the registered handler, including Creality's preparation and Fast
    # Stop. Its callbacks are bound to the original calibrator and helper.
    # Isolate their per-run state for this synchronous G-code command only.
    cal = bed.bmc
    helper = cal.probe_helper
    saved_cal = vars(cal).copy()
    saved_helper = vars(helper).copy()
    capture = TemporaryMesh()
    params = ["%s=%s" % (key, ",".join(map(str, value))) for key, value in
              zip(("MESH_MIN", "MESH_MAX", "PROBE_COUNT"), plan)]
    bed.set_mesh(None)
    try:
        cal.mesh_config = cal.mesh_config.copy()
        cal.substituted_indices = type(cal.substituted_indices)()
        cal.bedmesh = capture
        gcode.run_script_from_command("BED_MESH_CALIBRATE " + " ".join(params))
    finally:
        for obj, state in ((cal, saved_cal), (helper, saved_helper)):
            vars(obj).clear()
            vars(obj).update(state)
    if capture.mesh is None:
        raise gcode.error("PR Touch did not complete the mesh")
    matrix = capture.mesh.get_probed_matrix()
    if len(matrix) != plan[2][1] or any(len(row) != plan[2][0] for row in matrix):
        raise gcode.error("PR Touch returned an unexpected mesh size")
    bed.pmgr.current_profile = ""
    bed.set_mesh(capture.mesh)
    return capture.mesh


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
        return {"adaptive": self.mode == "ADAPTIVE", "mode": self.mode}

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
        self.active = probe_mesh(bed, self.gcode, plan)


def load_config(config):
    return PRTouchMesh(config)
