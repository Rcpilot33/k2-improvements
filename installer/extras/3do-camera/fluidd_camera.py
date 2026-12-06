"""Register or remove the managed 3DO stream through Moonraker's webcam API."""
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "features" / "fluidd"))
from create_camera import get_ip_address

NAME = "3DO Nozzle Camera"
OWNER = "k2-improvements/3do-camera"


def request(path, method="GET", body=None):
    api = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125").rstrip("/")
    data = json.dumps(body).encode() if body is not None else None
    req = Request(api + "/server/webcams/" + path, method=method, data=data,
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return json.load(response)["result"]


def configure(action):
    cameras = request("list")["webcams"]
    managed = [c for c in cameras if c.get("source") == "database"
               and c.get("extra_data", {}).get("managed_by") == OWNER]
    if len(managed) > 1:
        raise ValueError("Multiple managed 3DO cameras found. Review Fluidd camera settings.")
    if action == "remove":
        if managed:
            request("item?" + urlencode({"uid": managed[0]["uid"]}), "DELETE")
        return "3DO camera entry removed." if managed else "No installer-managed camera entry."
    if action == "refresh" and not managed:
        return "No installer-managed camera entry."
    if action not in ("add", "refresh"):
        raise ValueError("Choose add, refresh or remove")
    base = "http://%s:8082" % get_ip_address()
    url, snapshot = base + "/stream", base + "/snapshot"
    if managed:
        if managed[0]["stream_url"] != url or managed[0].get("snapshot_url") != snapshot:
            request("item", "POST", {"uid": managed[0]["uid"], "stream_url": url,
                                     "snapshot_url": snapshot})
        return "3DO camera entry is available in Fluidd."
    if any(c["name"].casefold() == NAME.casefold() for c in cameras):
        raise ValueError("A camera already uses this name. Review it in Fluidd camera settings.")
    request("item", "POST", {"name": NAME, "service": "mjpegstreamer", "stream_url": url,
                             "snapshot_url": snapshot, "aspect_ratio": "16:9",
                             "extra_data": {"managed_by": OWNER}})
    return "Added 3DO Nozzle Camera to Fluidd."


if __name__ == "__main__":
    try:
        print(configure(sys.argv[1]))
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        sys.exit("Fluidd camera setup: %s" % exc)
