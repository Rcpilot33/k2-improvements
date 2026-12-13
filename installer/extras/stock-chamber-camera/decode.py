"""Read a binary K2 chamber camera stream from stdin or a file-like object. No images are saved."""
import json
import re
import struct
import sys
import time

import av

HEADER = struct.Struct("!4sIIIdd")
START = re.compile(b"\x00\x00(?:\x00)?\x01(.)", re.S)


def read_exact(pipe, size):
    data = bytearray()
    while len(data) < size:
        block = pipe.read(size - len(data))
        if not block:
            raise ValueError("Stream truncated or stock restoration unconfirmed")
        data.extend(block)
    return bytes(data)


def decode(pipe, progress=None):
    codec = av.CodecContext.create("h264", "r")
    codec.options = {"err_detect": "explode"}
    codec.thread_count = 1
    received = decoded = changes = 0
    previous = first_arrival = last_pts = ready_at = None
    config = {}
    first_start = worst = 0

    def inspect(frames):
        nonlocal decoded, changes, previous
        for frame in frames:
            if frame.is_corrupt or (frame.width, frame.height) != (1920, 1080):
                raise ValueError("Corrupt or unexpected picture format")
            decoded += 1
            # A changing downscaled image is a sanity check, not a motion classifier.
            thumb = bytes(frame.reformat(width=32, height=18, format="gray").planes[0])
            if previous is not None and thumb != previous:
                changes += 1
            previous = thumb

    while True:
        tag, seq, pts, size, start, end = HEADER.unpack(read_exact(pipe, HEADER.size))
        if tag == b"K2CE":
            if seq != received or size or ready_at is None:
                raise ValueError("Missing pictures or malformed end")
            inspect(codec.decode(None))
            if decoded != received - ready_at + 1:
                raise ValueError("Decoded count mismatch")
            return dict(received=received, warmup=ready_at-1, decoded=decoded,
                        changed_thumbnails=changes, peak_arrival_drift_ms=round(1000*worst, 2),
                        stock_confirmed=True)
        if tag != b"K2CF" or seq != received+1 or not 0 < size <= 1024*1024 or not 0 < start <= end:
            raise ValueError("Unexpected frame record")
        if last_pts is not None and not 65000 <= (pts-last_pts) % (1<<32) <= 68000:
            raise ValueError("Unexpected PTS cadence")
        last_pts = pts
        payload = read_exact(pipe, size)
        received += 1
        arrived = time.monotonic()
        if first_arrival is None:
            first_arrival, first_start = arrived, start
        worst = max(worst, arrived-first_arrival-(start-first_start))
        if ready_at is None:
            units = list(START.finditer(payload))
            kinds = [u.group(1)[0] & 31 for u in units]
            for i, kind in enumerate(kinds):
                if kind in (7, 8):
                    stop = units[i+1].start() if i+1 < len(units) else len(payload)
                    config[kind] = payload[units[i].start():stop]
            if 5 not in kinds or len(config) != 2:
                if received >= 150:
                    raise ValueError("No Annex B SPS/PPS and IDR in first 150 frames")
                continue
            if not (7 in kinds and 8 in kinds):
                payload = config[7] + config[8] + payload
            ready_at = received
        inspect(codec.decode(av.Packet(payload)))
        if progress and received % 150 == 0:
            progress({"received": received, "decoded": decoded, "changes": changes,
                      "peak_arrival_drift_ms": round(1000*worst, 2)})


if __name__ == "__main__":
    def report(item):
        print(json.dumps(item), flush=True)
    report(decode(sys.stdin.buffer, report))
