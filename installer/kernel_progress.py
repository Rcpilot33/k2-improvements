"""Byte progress for slot operations, separate from menu results on stdout."""
import sys
import time


MIB = 1024 * 1024


def report(line, end='\n'):
    # Losing an SSH terminal must not interrupt a write or its recovery.
    try:
        print(line, file=sys.stderr, end=end, flush=True)
    except (OSError, ValueError):
        pass


def track_blocks(label, size, blocks):
    """Count a block only after the caller has processed it successfully."""
    try:
        interactive = sys.stderr.isatty()
    except (OSError, ValueError):
        interactive = False
    start = last = time.monotonic()
    done = milestone = 0

    def display(now, final=False):
        percent = done * 100 // size
        bar = '#' * (percent // 5)
        line = '  %s [%-20s] %3d%%  %3d/%d MiB  %ds' % (
            label, bar, percent, done // MIB, size // MIB, now - start)
        report(line, end='\r' if interactive and not final else '\n')

    display(start)
    try:
        for block in blocks:
            if done + len(block) > size:
                raise RuntimeError('%s exceeded the expected size.' % label)
            yield block
            done += len(block)
            now = time.monotonic()
            quarter = done * 4 // size
            if done < size and (now - last >= 0.25 if interactive else quarter > milestone):
                display(now)
                last, milestone = now, quarter
        if done != size:
            raise RuntimeError('%s ended early (%d of %d bytes).' % (label, done, size))
        display(time.monotonic(), final=True)
    except BaseException:
        if interactive:
            report('')
        raise
