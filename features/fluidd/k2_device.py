"""K2 native device cards, exposed through Moonraker's authenticated API.

Protocol reference: Creality Print's Device Manager (SetFanSpeed,
GetBoxsInfo, feedInOrOutMaterial, SetRFIDRefresh, SetMaterials and ResetMaterials).
No arbitrary native commands are accepted.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
from pathlib import Path
import re
import time

from tornado.websocket import websocket_connect
from ..common import RequestType

FANS = {"model": ("modelFanPct", 0), "case": ("caseFanPct", 1),
        "side": ("auxiliaryFanPct", 2)}
DATABASE = Path("/mnt/UDISK/creality/userdata/box/material_database.json")
RGB = re.compile(r"#[0-9A-Fa-f]{6}")
# Creality Print's CFS editor palette. Custom profiles often omit base.colors.
SWATCHES = (
    "#F4E076", "#FF614B", "#6C84FF", "#9CFF4F", "#BA552A", "#FF1E1E",
    "#FFFFFF", "#9EA7AE", "#CE58F8", "#26EEEE", "#66FBA2", "#FC9DA9",
    "#FF8B1F", "#1B04AE", "#000000", "#7A92AC", "#00A3FF", "#72A530",
    "#3DDF57", "#FF37AF", "#FFF014", "#B2A1E1", "#8A43FF", "#FFA800",
)
# Creality supplies the other fields on connect and as deltas. Explicit
# requests for those six keys produce "no support key" warnings on K2 Plus.
QUERY = {"boxsInfo": 1, "boxConfig": 1}
STATUS_KEYS = (*QUERY, "state", "feedState", "materialDetector1",
               *(key for key, _ in FANS.values()))
HTTP_IDLE_SECONDS = 10.


def percentage(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(value) if math.isfinite(value) and 0 <= value <= 100 else None


def revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def read_catalog():
    """Only read the local printer catalog when opening or saving an editor."""
    with DATABASE.open("rb") as stream:
        data = stream.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("Material database is too large")
    rows = json.loads(data)["result"]["list"]
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("Invalid material database")
    profiles, colors = {}, dict.fromkeys(SWATCHES)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("base"), dict):
            continue
        base = row["base"]
        palette = base.get("colors")
        if isinstance(palette, list):
            for color in palette:
                if isinstance(color, str) and RGB.fullmatch(color):
                    colors[color.upper()] = None
        # The firmware spells this field "meterialType".
        fields = [base.get(key) for key in ("brand", "meterialType", "name")]
        if not all(isinstance(v, str) and v.strip() and len(v) <= 120 for v in fields):
            continue
        low, high = number(base.get("minTemp")), number(base.get("maxTemp"))
        params = row.get("kvParam", {})
        pa = number(params.get("pressure_advance", 0)) if isinstance(params, dict) else None
        if (low is None or high is None or not 0 < low <= high <= 350
                or pa is None or not 0 <= pa <= 1):
            continue
        profile = dict(brand=fields[0], material=fields[1], name=fields[2],
                       min_temp=low, max_temp=high, pressure=pa)
        profile["key"] = revision(profile)
        profiles[profile["key"]] = profile
    return {"profiles": list(profiles.values()), "colors": list(colors)}


def slots_from_info(info):
    """Treat each boxsInfo response as a snapshot; never retain removed slots."""
    slots = []
    boxes = info.get("materialBoxs", []) if isinstance(info, dict) else []
    if not isinstance(boxes, list):
        return slots
    seen = set()
    for box in boxes:
        if not isinstance(box, dict):
            continue
        box_id, box_type = box.get("id"), box.get("type")
        if type(box_id) is not int or type(box_type) is not int:
            continue
        external = box_type == 1
        if not ((external and box_id == 0) or
                (box_type == 0 and 1 <= box_id <= 4 and box.get("state"))):
            continue
        materials = box.get("materials", [])
        if not isinstance(materials, list):
            continue
        for material in materials:
            if not isinstance(material, dict):
                continue
            slot_id = material.get("id")
            if type(slot_id) is not int or not 0 <= slot_id < (1 if external else 4):
                continue
            key = (box_id, slot_id)
            if key in seen:
                continue
            seen.add(key)
            color = str(material.get("color", "")).lstrip("#")
            if len(color) == 7 and color.startswith('0'):
                color = color[1:]
            if len(color) == 8:
                color = color[2:]
            color = "#" + color if RGB.fullmatch("#" + color) else None
            material_type = material.get("type") or ""
            state = material.get("state")
            if type(state) is not int:
                state = None
            occupied = state in (1, 2) and bool(material_type)
            source = "rfid" if state == 2 else "manual" if (
                state == 1 or (external and state == 0)) else None
            slots.append({
                "box_id": box_id, "slot_id": slot_id, "external": external,
                "label": "Spool Holder" if external else f"{box_id}{chr(65 + slot_id)}",
                "material": str(material_type)[:80],
                "name": str(material.get("name", ""))[:120],
                "source": source,
                "can_clear": source == "manual" and occupied,
                "revision": revision([material.get(key) for key in (
                    "state", "rfid", "vendor", "type", "name", "color",
                    "minTemp", "maxTemp", "pressure")]),
                "brand": str(material.get("vendor") or "")[:120],
                "min_temp": number(material.get("minTemp")),
                "max_temp": number(material.get("maxTemp")),
                "pressure": number(material.get("pressure")),
                "color": color or "#777777", "has_color": color is not None, "occupied": occupied,
                "percent": percentage(material.get("percent")) if occupied else None,
                "humidity": percentage(box.get("humidity")),
            })
    return slots


class K2Device:
    def __init__(self, config):
        self.server = config.get_server()
        self.ws = None
        self.task = None
        self.closing = False
        self.viewers = set()
        self.http_timer = None
        self.snapshot_ready = asyncio.Event()
        self.raw = {}
        self.seen = {}
        self.last_message = 0.
        self.pending_until = 0.
        self.command_lock = asyncio.Lock()
        self.server.register_endpoint("/server/k2_device/status", RequestType.GET,
                                      self._status_request)
        self.server.register_endpoint("/server/k2_device/fan", RequestType.POST,
                                      self._fan_request)
        self.server.register_endpoint("/server/k2_device/filament", RequestType.POST,
                                      self._filament_request)
        self.server.register_endpoint("/server/k2_device/catalog", RequestType.GET,
                                      self._catalog_request)
        self.server.register_notification("k2_device:status_changed", "k2_device_status_changed")
        self.server.register_event_handler("websockets:client_removed", self._client_removed)

    def _in_use(self):
        return not self.closing and (bool(self.viewers) or self.http_timer is not None)

    def _start(self):
        if self.task is None and self._in_use():
            self.task = asyncio.create_task(self._connect())
            self.task.add_done_callback(self._stopped)

    def _stopped(self, task):
        self.task = None
        # Another viewer may have arrived while the last socket was closing.
        self._start()

    def _client_removed(self, client):
        self.viewers.discard(client.uid)
        self._stop_if_unused()

    def _expire_http(self):
        self.http_timer = None
        self._stop_if_unused()

    def _stop_if_unused(self):
        if not self._in_use() and self.task is not None:
            self.task.cancel()
            self._disconnect()

    def _disconnect(self):
        socket, self.ws = self.ws, None
        self.raw, self.seen = {}, {}
        self.last_message = 0.
        self.snapshot_ready.clear()
        if socket is not None:
            socket.close()

    def _fresh(self, key):
        # Native status is a full snapshot on connect followed by deltas.
        # Unchanged fan speeds and idle flags remain valid while messages
        # arrive on this connection. CFS snapshots still expire independently.
        updated = self.seen.get(key) if key in ('boxsInfo', 'boxConfig') else self.last_message
        return (self.ws is not None and key in self.seen and updated is not None
                and time.monotonic() - updated < 10.)

    def status(self):
        fresh = self._fresh("state") and self._fresh("feedState")
        idle = fresh and self.raw.get("state") in (0, 2, 3, 4)
        idle = idle and self.raw.get("feedState") in (0, 3, 14)
        pending = time.monotonic() < self.pending_until
        can_feed = bool(idle and not pending and self._fresh("boxsInfo"))
        return {
            "bridge_version": 13,
            "connected": self.ws is not None,
            "fans": {name: percentage(self.raw.get(key)) if self._fresh(key) else None
                     for name, (key, _) in FANS.items()},
            "slots": slots_from_info(self.raw.get("boxsInfo")) if self._fresh("boxsInfo") else [],
            "can_feed": can_feed,
            "can_scan": can_feed and self._path_clear(),
            "pending": pending,
            "feed_state": self.raw.get("feedState") if fresh else None,
            "auto_refill": self.raw.get("boxConfig", {}).get("autoRefill") == 1
                           if self._fresh("boxConfig") else None,
        }

    def _notify(self):
        if not self.viewers:
            return
        self.server.send_event("k2_device:status_changed", self.status())

    async def _status_request(self, request):
        # Fluidd requests status when it connects. Unrelated Moonraker clients
        # (including background services) do not need a native socket.
        client = request.get_client_connection()
        if self.closing or (client is not None and client.is_closed):
            return self.status()
        if client is not None:
            self.viewers.add(client.uid)
        else:
            # REST clients cannot receive later notifications. Give them a
            # bounded wait for the initial snapshot and a short reuse window.
            if self.http_timer is not None:
                self.http_timer.cancel()
            self.http_timer = asyncio.get_running_loop().call_later(
                HTTP_IDLE_SECONDS, self._expire_http)
        self._start()
        if client is None and not self.snapshot_ready.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.snapshot_ready.wait(), 2.)
        return self.status()

    def _path_clear(self):
        # Creality Print blocks preloading when the five-way hub or extruder
        # is occupied. Missing readings must not be treated as clear.
        if not self._fresh("materialDetector1") or self.raw["materialDetector1"] != 1:
            return False
        try:
            boxes = self.raw["boxsInfo"]["materialBoxs"]
            return all(m["selected"] == 0 for b in boxes if b["type"] == 1 or b["state"]
                       for m in b["materials"])
        except (KeyError, TypeError):
            return False

    async def _catalog_request(self, request):
        try:
            catalog = await asyncio.get_running_loop().run_in_executor(None, read_catalog)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise self.server.error("Printer material catalog unavailable", 409) from exc
        # Keep existing printer colors selectable even if absent from the catalog.
        live = [s["color"].upper() for s in self.status()["slots"] if s["occupied"] and s["has_color"]]
        catalog["colors"] = list(dict.fromkeys(live + catalog["colors"]))
        return catalog

    def _require_ready(self):
        connection = self.server.lookup_component("klippy_connection")
        if not connection.is_ready():
            raise self.server.error("Klipper is not ready", 409)
        if self.ws is None or not self._fresh("state"):
            raise self.server.error("Creality device service is disconnected or stale", 503)

    async def _fan_request(self, request):
        async with self.command_lock:
            self._require_ready()
            name = request.get_str("fan")
            speed = request.get_int("speed")
            if name not in FANS or not 0 <= speed <= 100:
                raise self.server.error("Invalid fan or speed", 400)
            key, index = FANS[name]
            if not self._fresh(key):
                raise self.server.error("Fan status is unavailable", 409)
            # Same P mapping and rounding as Creality Print. Use Moonraker for
            # G-code so existing Klipper errors/permissions remain in effect.
            api = self.server.lookup_component("klippy_apis")
            await api.run_gcode(f"M106 P{index} S{int(speed * 255 / 100 + .5)}")
            return {"sent": True}

    async def _material_update(self, request, slot):
        # Preserve the printer's own manual material ID, never accept tag data
        # or arbitrary temperatures from the browser. Capture it before awaiting I/O.
        tag = next((m.get("rfid", "") for b in self.raw["boxsInfo"]["materialBoxs"]
                    if isinstance(b, dict) and b.get("id") == slot["box_id"]
                    and isinstance(b.get("materials"), list)
                    for m in b["materials"]
                    if isinstance(m, dict) and m.get("id") == slot["slot_id"]), "")
        catalog = await self._catalog_request(request)
        key = request.get_str("profile")
        profile = next((p for p in catalog["profiles"] if p["key"] == key), None)
        color = request.get_str("color").upper()
        if profile is None or color not in catalog["colors"]:
            raise self.server.error("Profile or color unavailable. Reopen the editor", 409)
        return {"modifyMaterial": {
            "boxId": slot["box_id"], "id": slot["slot_id"], "rfid": tag,
            "vendor": profile["brand"], "type": profile["material"], "name": profile["name"],
            # Match SetMaterials' #0RRGGBB and floating-point temperature encoding.
            "color": "#0" + color[1:], "minTemp": profile["min_temp"] + 1e-8,
            "maxTemp": profile["max_temp"] + 1e-8, "pressure": profile["pressure"]}}

    async def _filament_request(self, request):
        async with self.command_lock:
            self._require_ready()
            box_id = request.get_int("box_id")
            slot_id = request.get_int("slot_id")
            action = request.get_str("action")
            state = self.status()
            if action not in ("feed", "retract", "scan", "edit", "clear"):
                raise self.server.error("Invalid filament action", 400)
            if not state["can_feed"]:
                raise self.server.error("Printer is busy or filament status is unavailable", 409)
            slot = next((s for s in state["slots"]
                         if s["box_id"] == box_id and s["slot_id"] == slot_id), None)
            if slot is None:
                raise self.server.error("Unknown filament slot", 400)
            socket = self.ws
            # Older Fluidd cards sent only the position for feed/retract.
            # Check newer cards' selection before and after the Klipper query.
            if action in ("feed", "retract"):
                selected_revision = request.get_str("revision", slot["revision"])
            else:
                selected_revision = request.get_str("revision")
            if selected_revision != slot["revision"]:
                raise self.server.error("Slot changed. Refresh and retry", 409)
            if action == "scan":
                if slot["external"] or not slot["source"] or not state["can_scan"]:
                    raise self.server.error("RFID scan requires a CFS spool and clear filament path", 409)
                params = {"refreshBox": {"boxId": box_id, "materialId": slot_id}}
            elif action == "clear":
                if not slot["can_clear"]:
                    raise self.server.error("Only a manual assignment can be cleared", 409)
                # Creality Print ResetMaterials clears slot metadata only.
                params = {"modifyMaterial": {
                    "boxId": box_id, "id": slot_id, "rfid": "", "type": "", "vendor": "",
                    "name": "", "color": "", "minTemp": 0, "maxTemp": 0, "pressure": 0}}
            elif action == "edit":
                if slot["source"] != "manual":
                    raise self.server.error("This slot cannot be edited", 409)
                params = await self._material_update(request, slot)
            else:
                if not slot["occupied"]:
                    raise self.server.error("Select an occupied slot with a known material", 400)
                params = {"feedInOrOut": {"boxId": box_id, "materialId": slot_id,
                                          "isFeed": int(action == "feed")}}
            # Query Klipper as well as the native state: never accept a stale
            # native idle flag during a print, pause or startup.
            api = self.server.lookup_component("klippy_apis")
            objects = await api.query_objects({"print_stats": None})
            if objects.get("print_stats", {}).get("state") not in ("standby", "complete", "cancelled"):
                raise self.server.error("Filament controls require an idle printer", 409)
            # The awaited Klipper query may have allowed a disconnect or update.
            self._require_ready()
            latest = self.status()
            if (self.ws is not socket or not latest["can_feed"] or
                    (action == "scan" and not latest["can_scan"]) or not any(
                    s["box_id"] == box_id and s["slot_id"] == slot_id and s["revision"] == slot["revision"]
                    for s in latest["slots"])):
                raise self.server.error("Device state changed; refresh and retry", 409)
            self.pending_until = time.monotonic() + 15.
            self._notify()
            await self.ws.write_message(json.dumps({"method": "set", "params": params}))
            # Native transport has no correlated completion response. Never
            # report physical success or retry a movement automatically.
            return {"sent": True}

    async def _poll(self):
        while self.ws is not None:
            try:
                await self.ws.write_message(json.dumps({"method": "get", "params": QUERY}))
            except Exception:
                # A dead writer must not leave a live reader serving old slots.
                self._disconnect()
                return
            self._notify()  # Also expires stale fields if only some keys arrive.
            await asyncio.sleep(3.)

    async def _connect(self):
        while self._in_use():
            poll = None
            try:
                # Fixed loopback destination: follows the selected Moonraker
                # printer and works with HTTPS and remote Fluidd connections.
                self.ws = await websocket_connect("ws://127.0.0.1:9999", connect_timeout=5.,
                                                  max_message_size=1024 * 1024)
                self.raw, self.seen = {}, {}
                self.last_message = 0.
                poll = asyncio.create_task(self._poll())
                while self.ws is not None:
                    message = await asyncio.wait_for(self.ws.read_message(), 12.)
                    if message is None or self.ws is None:
                        break
                    try:
                        data = json.loads(message)
                        if not isinstance(data, dict):
                            continue
                        data = data.get("params", data)
                        if not isinstance(data, dict):
                            continue
                        self.last_message = time.monotonic()
                        for key in STATUS_KEYS:
                            if key in data and (key != "boxConfig" or isinstance(data[key], dict)):
                                self.raw[key] = data[key]
                                self.seen[key] = time.monotonic()
                        if all(key in self.seen for key in ("state", "feedState", *QUERY)):
                            self.snapshot_ready.set()
                        self._notify()
                    except (ValueError, TypeError):
                        continue
            except asyncio.CancelledError:
                raise
            except Exception:
                # Service may be absent during boot. Reconnect without flooding logs.
                pass
            finally:
                self._disconnect()
                if poll is not None:
                    poll.cancel()
                    await asyncio.gather(poll, return_exceptions=True)
                self._notify()
            if self._in_use():
                await asyncio.sleep(5.)

    async def close(self):
        self.closing = True
        self.viewers.clear()
        if self.http_timer is not None:
            self.http_timer.cancel()
            self.http_timer = None
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task


def load_component(config):
    return K2Device(config)
