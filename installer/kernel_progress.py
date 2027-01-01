"""Byte progress and optional transcripts for interactive slot operations."""
import contextlib
import os
import sys
import time


MIB = 1024 * 1024


class _Mirror:
    """Leave the terminal interactive and log complete lines, not redraws."""
    def __init__(self, terminal, log):
        self.terminal = terminal
        self.log = log
        self.pending = ''

    def isatty(self):
        return self.terminal.isatty()

    def write(self, text):
        self.pending += text
        if self.pending.endswith('\r'):
            self.pending = ''
        elif self.pending.endswith('\n'):
            self.record()
        return self.terminal.write(text)

    def record(self):
        if self.pending:
            # Python flushes a prompt before reading stdin. Never echo the reply.
            with contextlib.suppress(OSError, ValueError):
                self.log.write(self.pending.rstrip('\n') + '\n')
            self.pending = ''

    def flush(self):
        self.record()
        self.terminal.flush()


@contextlib.contextmanager
def transcript():
    path = os.environ.get('K2_KERNEL_LOG')
    if not path:
        yield
        return
    try:
        log = open(path, 'a', buffering=1, encoding='utf-8')
    except OSError:
        report('  Kernel log unavailable. Continuing without a transcript.')
        yield
        return
    try:
        with contextlib.redirect_stdout(_Mirror(sys.stdout, log)), \
                contextlib.redirect_stderr(_Mirror(sys.stderr, log)):
            yield
    finally:
        with contextlib.suppress(OSError):
            log.close()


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
