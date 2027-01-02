"""Check the effective K2 Standard grid before enabling adaptive probing."""


def verify_standard_grid(settings):
    bed = settings.get("bed_mesh", {})
    low, high = bed.get("mesh_min", ()), bed.get("mesh_max", ())
    if (len(low) != 2 or len(high) != 2 or
            not all(5 <= a < b <= 255 for a, b in zip(low, high))):
        raise ValueError("K2 Standard requires mesh bounds within X5..255 and Y5..255")
    counts = bed.get("probe_count", ())
    if (len(counts) != 2 or counts[0] != counts[1] or
            counts[0] < 3 or counts[0] % 2 != 1):
        raise ValueError("PR Touch requires equal, odd probe counts of at least three")
    saved = settings.get("bed_mesh default", {})
    if (saved.get("x_count"), saved.get("y_count")) != tuple(counts):
        raise ValueError("Calibrate and save a %dx%d default mesh, then restart before "
                         "using adaptive PR Touch" % tuple(counts))
