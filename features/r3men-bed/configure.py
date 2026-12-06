"""Apply the R3MEN thermistor profile for the detected K2 model."""

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path


THERMISTOR = "thermistor R3men_bed"
PRO = {"temperature1": "25", "resistance1": "100000", "beta": "4157.62"}
PLUS = {"temperature1": "25", "resistance1": "100000",
        "temperature2": "97", "resistance2": "1385",
        "temperature3": "248", "resistance3": "165"}
HEADER = re.compile(r"^\s*\[([^]]+)\]\s*(?:[#;].*)?$")
OPTION = re.compile(r"^([ \t]*)(\w+)([ \t]*[:=][ \t]*)([^#;]*?)([ \t]*(?:[#;].*)?)$")


def update_options(lines, values, remove=(), comment_old_sensor=False):
    pending = values.copy()
    result = []
    for line in lines:
        match = OPTION.fullmatch(line)
        if match and match[2] in remove:
            continue
        if match and match[2] in values:
            key = match[2]
            if key not in pending:
                raise ValueError("Duplicate bed configuration option: " + key)
            value = pending.pop(key)
            result.append(match[1] + key + match[3] + value + match[5])
            if comment_old_sensor and key == "sensor_type" and match[4] != value:
                result.append("# " + line)
        else:
            result.append(line)
    # Insert missing options before any trailing comments and section separator.
    end = len(result)
    while end and (not result[end - 1].strip() or result[end - 1].lstrip().startswith(("#", ";"))):
        end -= 1
    result[end:end] = [key + ": " + value for key, value in pending.items()]
    return result


def configure(text, model):
    if model not in ("F008", "F012"):
        raise ValueError("Unsupported R3MEN bed model: " + model)
    pro = model == "F012"
    lines = text.splitlines()
    # Keep the Klipper SAVE_CONFIG block outside all editable sections.
    end = next((i for i, line in enumerate(lines) if line.startswith("#*#")), len(lines))
    sections = {}
    for i in reversed(range(end)):
        header = HEADER.fullmatch(lines[i])
        if header:
            name = header[1]
            if name in (THERMISTOR, "heater_bed"):
                if name in sections:
                    raise ValueError("Duplicate section [" + name + "]")
                sections[name] = (i, end)
            end = i
    if "heater_bed" not in sections:
        raise ValueError("Missing active [heater_bed] in printer.cfg")

    profile = PRO if pro else PLUS
    bed_options = {"sensor_type": "R3men_bed"}
    if not pro:
        bed_options["max_power"] = "0.8"
    bed, bed_end = sections["heater_bed"]
    bed_lines = [lines[bed]] + update_options(lines[bed + 1:bed_end], bed_options,
                                              comment_old_sensor=not pro)
    edits = [(bed, bed_end, bed_lines)]
    if THERMISTOR not in sections:
        block = ["[" + THERMISTOR + "]"] + update_options([], profile) + [""]
        bed_lines[:0] = block
    elif pro:
        start, stop = sections[THERMISTOR]
        block = [lines[start]] + update_options(lines[start + 1:stop], PRO, PLUS.keys() - PRO.keys())
        if start > bed:
            edits.append((start, stop, []))
            bed_lines[:0] = block + ([""] if block[-1] else [])
        else:
            edits.append((start, stop, block))
    for start, stop, replacement in sorted(edits, reverse=True):
        lines[start:stop] = replacement
    newline = "\r\n" if "\r\n" in text else "\n"
    return newline.join(lines) + (newline if text.endswith("\n") else "")


def install(path, model):
    path = path.resolve(strict=True)
    original = path.read_bytes()
    updated = configure(original.decode(), model).encode()
    if original == updated:
        return
    tmp = tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False)
    try:
        with tmp:
            tmp.write(updated)
        shutil.copymode(path, tmp.name)
        os.replace(tmp.name, path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


if __name__ == "__main__":
    try:
        install(Path(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError) as exc:
        sys.exit("E: " + str(exc))
