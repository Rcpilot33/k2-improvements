"""Offline checks for the chamber reader and host decoder. No device access."""
import importlib.util
from io import BytesIO, StringIO
from pathlib import Path
import struct
import socket
import contextlib
import unittest
from unittest.mock import Mock, patch, MagicMock
import os
import shutil
import subprocess
import sys
import tempfile
try:
    import av
    import numpy as np
except ImportError:
    av = np = None


def load(name):
    spec = importlib.util.spec_from_file_location("test_module_"+name, Path(__file__).with_name(name+".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(HERE))
try:
    s = load("__main__")
    manager = load("manage")
    if av:
        d = load("decode")
finally:
    sys.path.pop(0)
PERIOD = 1/15


def uvc(i, data=b"xyz", end=True, pts=None):
    stamp = i*66666 if pts is None else pts
    return struct.pack("<BBI", 6, 4 | (2 if end else 0) | i % 2, stamp & 0xffffffff) + data


def stock_packet(flags, stamp, data=b""):
    return struct.pack("<BBI6x", 12, flags, stamp & 0xffffffff) + data


def feed(stream, payload, when):
    return stream.feed(payload+bytes(16), len(payload), when)


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.output = BytesIO()
        self.stream = s.Stream(5120, PERIOD, self.output.write)

    def test_split_header_only_eof_and_pts_wrap(self):
        b = uvc(0, b"ab", False, 0xfffffff0)
        self.stream.feed(b, len(b), 9)
        feed(self.stream, b"c", 9.001)
        feed(self.stream, uvc(0, b"", True, 0xfffffff0), 9.002)
        feed(self.stream, uvc(1, b"d", True, 0xfffffff0+66666), 9+PERIOD)
        self.assertEqual(self.output.getvalue()[s.HEADER.size:][:3], b"abc")
        self.assertEqual(self.stream.counts.frames, 2)

    def test_online_faults(self):
        for data in (b"\x0c\x04x", b"\x02\x02a", b"\x02\x42x",
                     b"\x02\x06x", uvc(1, pts=0), uvc(0, pts=66666),
                     uvc(1, pts=133332), uvc(1, bytes(5120))):
            st = s.Stream(5120, PERIOD, lambda record: None)
            feed(st, uvc(0), 10)
            with self.subTest(data=data[:6]), self.assertRaises(RuntimeError):
                feed(st, data, 10+PERIOD)

    def test_queue_limit(self):
        for i in range(8):
            feed(self.stream, uvc(i), 10+i*PERIOD)
        feed(self.stream, uvc(8), 10+8*PERIOD)
        with self.assertRaisesRegex(RuntimeError, "queued"):
            feed(self.stream, uvc(9), 10+9*PERIOD)

    def test_continuous_schedule_survives_accumulated_host_delays(self):
        # Constructed schedule that stopped the previous reader at 9306 with
        # two queued frames in 11.5 ms, -73.7 ms skew and 1.1 ms delivery.
        # The camera never misses a frame. Honor each actual sleep request.
        delays = {9018: .024, 9019: .024, 9021: .024, 9298: .020, 9300: .020,
                  9304: .0716, 9305: .00445, 9306: .00445}
        now = wake = 100.

        def deliver(record):
            nonlocal now
            _, seq, pts, _, _, _ = s.HEADER.unpack_from(record)
            self.assertEqual(seq, st.delivered + 1)
            self.assertEqual(pts, (seq-1)*66666)
            now += .0011

        st = s.Stream(5120, .0666667, deliver, continuous=True)
        with patch.object(s, "time", monotonic=lambda: now):
            for _ in range(20000):
                i = st.delivered
                now = max(now, wake) + delays.pop(i+1, 0) + .0002
                payload = uvc(i) if now >= 100 + i*.066666 else b"\x02\x00"
                wake = now + feed(st, payload, now)
                if st.delivered == 9310:
                    break
        self.assertEqual(st.delivered, 9310)
        self.assertEqual(st.late, 1)
        self.assertEqual(st.peak_queue, 1)
        self.assertLess(st.counts.cadence.max_lag, .080)
        self.assertGreater(st.counts.cadence.empty_adjustments, 0)
        self.assertEqual(len(st.frame_times), 8)
        self.assertNotIn("xyz", st.timing_summary())
        self.assertIn("66666", st.timing_summary())

    def test_cadence_requires_sustained_delay_and_bounds_empty_correction(self):
        cadence = s.p.Cadence(PERIOD)
        due = 10.
        for residual in [.020]*7 + [.001] + [.020]*7:
            updated = cadence.advance(due, due + residual)
            self.assertAlmostEqual(updated, due + cadence.interval)
            due = updated
        updated = cadence.advance(due, due + .020)
        self.assertAlmostEqual(updated, due + cadence.interval + .001)
        self.assertEqual(cadence.lag_adjustments, 1)
        cadence.empty_at = updated + .015
        corrected = cadence.advance(updated, updated + .016)
        self.assertAlmostEqual(corrected, updated + cadence.interval + .002)
        self.assertIsNone(cadence.empty_at)
        self.assertEqual(cadence.empty_adjustments, 1)

    def test_empty_inside_frame_does_not_shift_next_read(self):
        st = s.Stream(5120, PERIOD, lambda record: None, continuous=True)
        feed(st, uvc(0), 10)
        due = st.counts.deadline
        feed(st, uvc(1, end=False), due)
        feed(st, uvc(1, b"", end=False), due+.008)
        feed(st, uvc(1, b""), due+.010)
        self.assertIsNone(st.counts.cadence.empty_at)
        self.assertEqual(st.counts.cadence.empty_adjustments, 0)
        self.assertAlmostEqual(st.counts.deadline, due + st.counts.cadence.interval)

    def test_queued_frame_advances_schedule_and_empty_header_resumes_it(self):
        st = s.Stream(5120, PERIOD, lambda record: None, continuous=True)
        feed(st, uvc(0), 10)
        due = st.counts.deadline
        self.assertEqual(feed(st, uvc(1), 10.125), 0)
        self.assertEqual(feed(st, uvc(2), 10.134), 0)
        pause = feed(st, b"\x02\x00", 10.135)
        self.assertAlmostEqual(pause, due + 2*st.counts.cadence.interval - 10.135)
        self.assertFalse(st.counts.check_queue)

    def test_early_queue_read_before_frame_44(self):
        # Seed on frame 39 and honor requested sleeps. With the old reader
        # this produced two early reads (-55.6 and -65.0 ms) and a 133.5 ms
        # gap at frame 44. Actual USB availability between reads was unknown.
        for paired in (False, True):
            with self.subTest(paired=paired):
                now = 10.
                def deliver(record):
                    nonlocal now
                    now += .0004

                st = s.Stream(5120, .0666667, deliver, continuous=True)
                st.counts.frames = 38
                with patch.object(s, "time", monotonic=lambda: now):
                    origin = now + feed(st, uvc(38), now)
                    wake = origin
                    jitter = {40: .0098, 41: .0008, 42: .00046, 43: .00086, 44: .00052}
                    for _ in range(2000):
                        i = st.counts.frames + 1
                        extra = .0002
                        if wake > now or i in (41, 43):
                            extra = jitter.pop(i, .00034 if i in (42, 44) else .0002)
                        now = max(now, wake) + extra
                        if paired:
                            ready = (.009, .0108, .1343, .1357, .2689)
                            available = ready[i-40] if i <= 44 else ready[-1] + (i-44)*.066666
                        else:
                            available = .002 + (i-41)*.066666
                        packet = uvc(i-1) if now >= origin+available else b"\x02\x00"
                        wake = now + feed(st, packet, now)
                        if st.counts.frames == 80:
                            break
                self.assertEqual(st.delivered, 42)
                self.assertEqual(st.early_reads, 1)
                self.assertEqual(st.paired_gaps, int(paired))
                self.assertEqual(st.late, 0)
                self.assertLess(st.counts.max_gap, .130 if paired else .085)
                self.assertLess(st.counts.empty, 100)

    def test_early_frame_cannot_mask_a_stall_or_unrelated_delay(self):
        for recent_idle, arrival, late in ((False, .133, 1), (True, .133, 0),
                                          (True, .159, 1)):
            with self.subTest(recent_idle=recent_idle, arrival=arrival):
                st = s.Stream(5120, PERIOD, lambda data: None, continuous=True)
                for i in range(8):
                    feed(st, uvc(i), 10 + i*PERIOD)
                early = 10 + 7*PERIOD + .001
                feed(st, uvc(8), early)
                pause = feed(st, b"\x02\x00", early+.001)
                self.assertAlmostEqual(pause, PERIOD-.001)
                if recent_idle:
                    feed(st, b"\x02\x00", early+arrival-.002)
                feed(st, uvc(9), early+arrival)
                self.assertEqual(st.late, late)
                self.assertEqual(st.paired_gaps, 1-late)
                self.assertEqual(st.queue_lead, 0)
                if not late:
                    # A second long interval cannot reuse the first early read.
                    feed(st, uvc(10), early+arrival+.125)
                    self.assertEqual(st.late, 1)

    def replay_early_gap(self, *, last_idle=True, shift=0, end=63252):
        # Reconstruct frame starts from RC1's two traces. Empty counts are
        # recorded, but their times are synthetic.
        output = []
        st = s.Stream(5120, PERIOD, output.append, continuous=True)
        start = end-9
        st.counts.frames = start
        st.anchor = 10.
        feed(st, uvc(start), 10.050 if end == 5908 else 10.)
        if end == 5908:
            skews = [50.3, 51.6, 52.8, 54.1, -10.7, 46.8, 50., 51.5]
        else:
            skews = [12.3, 12.1, 12., 12., -53.3, -6.1, -3.1, -2.2]
        st.counts.deadline = 10 + .066666 + skews[0]/1000 - .0005
        for i, skew in enumerate(skews, 1):
            when = 10 + i*.066666 + skew/1000
            if end == 5908 and 2 <= i <= 4:
                feed(st, b"\x02\x00", when-.0014)
            elif i == 6:
                feed(st, b"\x02\x00", early+.001)
                feed(st, b"\x02\x00", early+PERIOD)
            elif i == 7:
                feed(st, b"\x02\x00", previous+.001)
                feed(st, b"\x02\x00", when-.0015)
            elif i == 8:
                when += shift
                if last_idle:
                    feed(st, b"\x02\x00", when-.0015)
            feed(st, uvc(start+i), when)
            if i == 5:
                early = when
            previous = when
        return st, output, when

    def test_frame_5908_returns_to_pre_queue_camera_timing(self):
        st, output, when = self.replay_early_gap(end=5908)
        self.assertAlmostEqual(st.counts.max_gap, .124166)
        self.assertEqual([r[4] for r in st.frame_times], [0, 1, 1, 1, 0, 2, 2, 1])
        self.assertAlmostEqual(st.frame_times[-1][1], 51.5)
        self.assertIsNone(st.catch_up_by)
        self.assertEqual(st.late, 1)
        feed(st, uvc(5908), when+PERIOD)
        self.assertEqual([s.HEADER.unpack_from(r)[1] for r in output], list(range(5900, 5910)))

    def replay_retry_delay(self, *, idle=True, rollover=False, schedule_shift=0):
        # The diagnostic ends at 129.1 ms. Everything after this is synthetic.
        frames = []
        st = s.Stream(5120, PERIOD, frames.append, continuous=True)
        st.counts.frames = 1
        st.anchor = 10.
        feed(st, uvc(0), 10.040)
        st.counts.deadline = 10 + .066666 + .0394
        skews = [41.9, 42.8, 44.2, 45.7, 47.1, 48.6, 52.2, 129.1]
        for i, skew in enumerate(skews, 1):
            when = 10 + i*.066666 + skew/1000
            if i == 8:
                st.counts.deadline += schedule_shift
                if rollover:
                    st.anchor -= 29.5
                    st.elapsed_pts += 29_500_000
            if i < 8 or idle:
                if i == 4:
                    feed(st, b"\x02\x00", when-.0025)
                feed(st, b"\x02\x00", when-(.079 if i == 8 else .0015))
            feed(st, uvc(i), when)
        return st, frames, when

    def test_retry_delay_can_drain_and_recover_across_clock_rollover(self):
        for rollover in (False, True):
            with self.subTest(rollover=rollover):
                st, frames, when = self.replay_retry_delay(rollover=rollover)
                self.assertAlmostEqual(st.peak_lag, .1291)
                self.assertAlmostEqual(st.counts.max_gap, .143566)
                self.assertAlmostEqual(st.frame_times[-1][0], 79.1, delta=.2)
                self.assertTrue(st.counts.check_queue)
                feed(st, uvc(9), when+.002)
                feed(st, b"\x02\x00", when+.003)
                feed(st, uvc(10), 10 + 10*.066666 + .052)
                self.assertIsNone(st.catch_up_by)
                self.assertEqual(st.late, 1)
                self.assertEqual([s.HEADER.unpack_from(r)[1] for r in frames], list(range(2, 13)))

    def test_retry_delay_cannot_hide_backlog_or_loss(self):
        for options in (dict(idle=False), dict(schedule_shift=.030)):
            with self.subTest(options=options), self.assertRaisesRegex(RuntimeError, "drift"):
                self.replay_retry_delay(**options)
        for rollover in (False, True):
            for idx, delay, reason in [(9, PERIOD, "drift"), (10, .002, "Timestamp gap")]:
                with self.subTest(rollover=rollover, reason=reason):
                    st, frames, when = self.replay_retry_delay(rollover=rollover)
                    with self.assertRaisesRegex(RuntimeError, reason):
                        feed(st, uvc(idx), when+delay)
                    self.assertEqual(len(frames), 9)

    def test_frame_63252_recovers_after_early_queue_read(self):
        st, output, when = self.replay_early_gap()
        self.assertAlmostEqual(st.counts.max_gap, .113866)
        self.assertEqual([row[4] for row in st.frame_times], [0, 0, 0, 0, 0, 2, 2, 1])
        self.assertEqual((st.early_reads, st.paired_gaps, st.late), (1, 0, 1))
        self.assertIsNone(st.catch_up_by)
        feed(st, uvc(63252), when+PERIOD)
        self.assertEqual([s.HEADER.unpack_from(r)[1] for r in output], list(range(63244, 63254)))
        with self.assertRaisesRegex(s.TimingError, "Frame gap"):
            feed(st, uvc(63253), when+PERIOD+.125)

    def test_early_gap_still_requires_idle_and_on_time_followups(self):
        for end in (5908, 63252):
            for kwargs in (dict(last_idle=False), dict(shift=.025)):
                with self.subTest(end=end, kwargs=kwargs), self.assertRaisesRegex(
                        s.TimingError, "did not recover"):
                    self.replay_early_gap(end=end, **kwargs)

    def test_continuous_clock_drift_still_stops_with_idle_headers(self):
        st = s.Stream(5120, PERIOD, lambda frame: None, continuous=True)
        with self.assertRaisesRegex(RuntimeError, "Camera clock drift or backlog"):
            for i in range(60):
                when = 10 + i*.069
                feed(st, b"\x02\x00", when-.001)
                feed(st, uvc(i), when)
        self.assertEqual(st.late, 0)

    def test_gap_stop_records_timing_without_video_in_diagnostics(self):
        # Simulate a USB read stall after two good frames. Exercise the
        # actual continuous loop, boot-local failure log and option 4 output.
        clock = Mock()
        clock.monotonic.return_value = 10.
        usb = Mock()
        arrivals = iter(enumerate((10., 10.067, 10.267)))

        def drain(read, buf, period, maximum):
            def receive(*args):
                i, when = next(arrivals)
                clock.monotonic.return_value = when
                payload = uvc(i, b"private-video")
                buf[:len(payload)] = s.array("B", payload)
                return len(payload)
            usb.ioctl.side_effect = receive
            return 0

        output = BytesIO()
        with patch.dict(sys.modules, {"fcntl": usb}), patch.object(s, "time", clock), \
                patch.object(s.p, "drain", drain), self.assertRaisesRegex(RuntimeError, "Frame gap") as exc:
            s.sample(0, PERIOD, 5120, output.write, continuous=True)
        self.assertEqual(output.getvalue().count(b"private-video"), 2)
        self.assertNotIsInstance(exc.exception, s.TimingError)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(manager.service, "FAILURE", Path(tmp)/"failure"), \
                contextlib.redirect_stderr(StringIO()), contextlib.redirect_stdout(StringIO()) as menu:
            manager.service.log_failure(exc.exception, "frame delivery")
            manager.show_errors()
            report = menu.getvalue()
            self.assertIn("frame delivery", report)
            self.assertIn("Recent frames", report)
            self.assertIn("66666", report)
            self.assertNotIn("private-video", report)

    def test_only_established_valid_stream_timing_errors_can_retry(self):
        for bad_pts in (False, True):
            clock, usb = Mock(), Mock()
            clock.monotonic.return_value = 10.
            packets = []
            for i in range(60):
                packets.append((10+i*PERIOD, uvc(i)))
                if (i+1) % 8 == 0:
                    packets.append((10+i*PERIOD+.001, b"\x02\x00"))
            packets.append((10+59*PERIOD+.200, uvc(61 if bad_pts else 60)))
            def drain(read, buf, period, maximum):
                def receive(*args):
                    when, payload = packets.pop(0)
                    clock.monotonic.return_value = when
                    buf[:len(payload)] = s.array("B", payload)
                    return len(payload)
                usb.ioctl.side_effect = receive
                return 0
            output = []
            with patch.dict(sys.modules, {"fcntl": usb}), patch.object(s, "time", clock), \
                    patch.object(s.p, "drain", drain), self.assertRaises(RuntimeError) as exc:
                s.sample(0, PERIOD, 5120, output.append, continuous=True)
            self.assertEqual(len(output), 60)
            self.assertEqual(isinstance(exc.exception, s.TimingError), not bad_pts)

    def test_continuous_counts_elapsed_time_while_checking_queue(self):
        frames = []
        st = s.Stream(5120, PERIOD, frames.append, continuous=True)
        # No empty read between these on-time frames. The check starts
        # at frame 8 and another frame period passes during delivery.
        for i in range(10):
            feed(st, uvc(i), 10+i*PERIOD)
        self.assertEqual(st.extended_checks, 1)
        self.assertTrue(st.counts.check_queue)
        feed(st, b"\x02\x00", 10+9*PERIOD+.001)
        self.assertFalse(st.counts.check_queue)
        self.assertEqual(st.queued, 0)
        for i in range(10, 16):
            feed(st, uvc(i), 10+i*PERIOD)
        self.assertTrue(st.counts.check_queue)
        self.assertEqual([s.HEADER.unpack_from(r)[1] for r in frames], list(range(1, 17)))
        self.assertAlmostEqual(st.check_started, 10+15*PERIOD)

    def test_queue_must_clear_after_one_new_interval(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        for i in range(10):
            feed(st, uvc(i), 10+i*PERIOD)
        with self.assertRaisesRegex(RuntimeError, "queued frames at frame 11: count 3"):
            feed(st, uvc(10), 10+10*PERIOD)
        self.assertEqual(st.delivered, 10)

    def test_slow_eof_cannot_hide_two_queued_frames(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        for i in range(8):
            feed(st, uvc(i), 10+i*PERIOD)
        start = 10+7*PERIOD
        feed(st, uvc(8), start+.044)
        feed(st, uvc(9, end=False), start+.060)
        with self.assertRaisesRegex(RuntimeError, "count 2 in 60.0 ms"):
            feed(st, uvc(9), start+.085)
        self.assertEqual(st.delivered, 9)

    def test_delayed_frame_can_drain_across_one_interval(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        for idx, offset in enumerate((0, .125, .134, .200)):
            feed(st, uvc(idx), 10+offset)
        self.assertIsNone(st.catch_up_by)
        self.assertEqual(st.extended_checks, 1)
        self.assertEqual(st.rapid_recoveries, 0)
        feed(st, b"\x02\x00", 10.201)
        self.assertEqual(st.queued, 0)
        self.assertEqual(st.delivered, 4)

    def test_two_rapid_frames_recover_after_isolated_late_read(self):
        # Synthetic arrivals matching both reported queue spans and clock skews.
        for number, span, skew in [(752347, .0192, -.0106), (17830, .0115, -.0151)]:
            with self.subTest(frame=number):
                frames = []
                st = s.Stream(5120, PERIOD, frames.append, continuous=True)
                st.counts.frames = number - 4
                last = 3 * .066666 + skew
                for i, offset in enumerate((0, last-span, last-span+.003, last)):
                    feed(st, uvc(number-4+i), 10+offset)
                    if i == 0 and st.counts.check_queue:
                        feed(st, b"\x02\x00", 10.0001)
                self.assertEqual(st.last_delay_frame, number-2)
                self.assertIsNone(st.catch_up_by)
                self.assertEqual(st.rapid_recoveries, 1)
                self.assertEqual(st.extended_checks, 0)
                self.assertTrue(st.counts.check_queue)
                self.assertEqual(st.queued, 2)
                feed(st, b"\x02\x00", 10+last+.003)
                self.assertFalse(st.counts.check_queue)
                self.assertEqual(st.queued, 0)
                feed(st, uvc(number), 10+4*PERIOD)
                self.assertEqual([s.HEADER.unpack_from(r)[1] for r in frames],
                                 list(range(number-3, number+2)))

    def rc1_early_pair(self, output, last=3023):
        # RC1 option 4 at frame 3023. Reconstruct frame starts from PTS and
        # skew. Empty-header times and the split EOF at 3021 are synthetic.
        st = s.Stream(5120, PERIOD, output.append, continuous=True)
        st.counts.frames = 3014
        feed(st, uvc(3015), 10.)
        st.counts.deadline = 10 + .066666 - .0124
        for number, (offset, skew, empty) in enumerate([
                (1.8, -10.6, 1), (1.8, -9.3, 2), (1.8, -7.9, 1), (1.8, -6.6, 1),
                (2., -5., 1), (50.8, 45.1, 1), (15., 11.2, 0), (-48.1, -51.9, 0)], 3016):
            when = 10 + (number-3015)*.066666 + skew/1000
            if empty:
                idle = when - offset/1000 + (.00096 if number == 3021 else .00036)
                if empty == 2:
                    feed(st, b"\x02\x00", idle-.001)
                feed(st, b"\x02\x00", idle)
            if number == 3021:
                feed(st, uvc(number, end=False), when)
                when += .000032
            feed(st, uvc(number), when)
            if number == last:
                break
        return st, when

    def test_rc1_frame_3023_requires_idle_before_delivery(self):
        output = []
        st, when = self.rc1_early_pair(output)
        self.assertEqual(st.delivered, 8)
        self.assertEqual(st.queued, 2)
        self.assertAlmostEqual(when - st.check_started, .0363)
        self.assertAlmostEqual(st.frame_times[-1][1], -51.9)
        self.assertAlmostEqual(st.frame_times[-1][0], -48.1, delta=.2)
        pause = feed(st, stock_packet(0x8c, 3023*66666), when+.001)
        self.assertAlmostEqual(pause, PERIOD-.001)
        self.assertFalse(st.counts.check_queue)
        self.assertEqual(st.confirmed_pairs, 1)
        self.assertEqual(st.rapid_recoveries, 0)
        self.assertEqual(s.HEADER.unpack_from(output[-1])[-1], when)
        # Next frame resumes the normal schedule after an idle interval.
        for number in range(3024, 3050):
            start = 10 + (number-3015)*.066666 - .004
            feed(st, b"\x02\x00", start-.001)
            feed(st, uvc(number), start)
        self.assertEqual(st.late, 1)
        self.assertEqual([s.HEADER.unpack_from(r)[1] for r in output], list(range(3015, 3050)))

    def test_rc1_early_pair_rejects_backlog_stall_and_bad_headers(self):
        for packet, wait in [(uvc(3024), .001), (b"", .001), (b"\x02\x40", .001),
                             (b"\x02\x00", .025), (b"\x0c\x00", .001)]:
            with self.subTest(packet=packet, wait=wait):
                output = []
                st, when = self.rc1_early_pair(output)
                with self.assertRaises(RuntimeError):
                    feed(st, packet, when+wait)
                self.assertEqual(len(output), 8)
                self.assertEqual(st.confirmed_pairs, 0)
        for packet in (uvc(3024), uvc(3022, pts=3023*66666)):
            st, when = self.rc1_early_pair([], last=3022)
            with self.assertRaisesRegex(RuntimeError, "Timestamp gap or repeated FID"):
                feed(st, packet, when+.0036)

    def test_rapid_recovery_requires_elapsed_time_and_small_skew(self):
        # The prior frame arrived at 80 ms. The first case is too early
        # despite low skew. The second has enough elapsed time but high skew.
        for arrival in (.254, .290):
            with self.subTest(arrival=arrival):
                st = s.Stream(5120, PERIOD, Mock(), continuous=True)
                for i, offset in enumerate((0, .080, .240, .249)):
                    feed(st, uvc(i), 10+offset)
                with self.assertRaisesRegex(RuntimeError, "count 2"):
                    feed(st, uvc(4), 10+arrival)
                self.assertEqual(st.rapid_recoveries, 0)

    def test_rapid_recovery_stops_for_lost_frame_or_third_queued_frame(self):
        for missing, reason in [(True, "Timestamp gap"), (False, "count 3")]:
            with self.subTest(reason=reason):
                st = s.Stream(5120, PERIOD, Mock(), continuous=True)
                for i, offset in enumerate((0, .170, .173)):
                    feed(st, uvc(i), 10+offset)
                if not missing:
                    feed(st, uvc(3), 10.189)
                    self.assertEqual(st.rapid_recoveries, 1)
                with self.assertRaisesRegex(RuntimeError, reason):
                    feed(st, uvc(4), 10.191)

    def test_gap_and_drift(self):
        for step in (.125, .069):
            st = s.Stream(5120, PERIOD, lambda data: None)
            with self.assertRaisesRegex(RuntimeError, "gap|drift"):
                for i in range(70):
                    feed(st, uvc(i), 10+i*step)
                    if st.counts.check_queue:
                        feed(st, b"\x02\x00", 10+i*step+.0001)

    def test_continuous_recovers_one_late_host_read_without_loss(self):
        frames = []
        st = s.Stream(5120, PERIOD, frames.append, continuous=True)
        feed(st, uvc(0), 10)
        self.assertEqual(feed(st, uvc(1), 10.125), 0)
        self.assertTrue(st.counts.check_queue)
        feed(st, uvc(2), 10.134)
        feed(st, b"\x02\x00", 10.135)
        feed(st, uvc(3), 10.2)
        self.assertIsNone(st.catch_up_by)
        self.assertEqual(st.late, 1)
        self.assertEqual([s.HEADER.unpack_from(item)[1] for item in frames], [1, 2, 3, 4])
        self.assertAlmostEqual(st.counts.max_gap, .125)
        feed(st, uvc(4), 10.2667)
        self.assertEqual(st.delivered, 5)

    def test_continuous_rejects_lost_or_persistently_late_frames(self):
        for sequence, reason in [
                ([(1, .19)], "Frame gap"),
                ([(1, .125), (2, .19), (3, .26)], "did not recover"),
                ([(1, .125), (2, .134), (3, .20), (4, .32)], "Frame gap"),
                ([(2, .125)], "Timestamp gap"),
                ([(1, .125), (2, .134), (3, .135)], "queued")]:
            with self.subTest(reason=reason):
                st = s.Stream(5120, PERIOD, lambda record: None, continuous=True)
                feed(st, uvc(0), 10)
                with self.assertRaisesRegex(RuntimeError, reason):
                    for idx, seconds in sequence:
                        feed(st, uvc(idx), 10+seconds)
                        if st.counts.check_queue and reason != "queued":
                            feed(st, b"\x02\x00", 10+seconds+.0001)

    def test_rc1_exact_multiple_waits_for_confirmation(self):
        # Replay the observed final payloads. The following frame is synthetic.
        frames = []
        st = s.Stream(5120, PERIOD, frames.append, continuous=True)
        for i in range(1279):
            now = 11393.321 - (1279-i)*PERIOD
            pts = 2797998993 - (1279-i)*66666
            feed(st, stock_packet(142 | i%2, pts, b"prev"), now)
            if st.counts.check_queue:
                feed(st, b"\x02\x00", now+.0001)
        pts = 2797998993
        blocks = [bytes([i])*5108 for i in range(10)]
        for i, block in enumerate(blocks):
            feed(st, stock_packet(141, pts, block), 11393.321+i*.0005)
        for when in [11393.325946, 11393.327, 11393.350]:
            feed(st, stock_packet(140, pts), when)
            self.assertEqual(len(frames), 1279)
        self.assertEqual(st.counts.size, 51080)
        feed(st, stock_packet(142, pts+66666, b"next"), 11393.321+PERIOD)
        self.assertEqual(len(frames), 1281)
        self.assertEqual(st.confirmed_boundaries, 1)
        self.assertEqual(frames[-2][s.HEADER.size:], b"".join(blocks))
        self.assertEqual(frames[-1][s.HEADER.size:], b"next")
        self.assertEqual(st.counts.missing, 0)
        self.assertFalse(st.pending_boundary or st.counts.check_queue)

    def test_empty_toggle_can_be_followed_by_actual_eof_or_more_data(self):
        for tail in (b"", b"tail"):
            frames = []
            st = s.Stream(5120, PERIOD, frames.append, continuous=True)
            feed(st, stock_packet(140, 100, bytes(5108)), 1)
            feed(st, stock_packet(141, 100), 1.001)
            self.assertFalse(frames)
            feed(st, stock_packet(142, 100, tail), 1.002)
            self.assertEqual(frames[0][s.HEADER.size:], bytes(5108)+tail)
            self.assertFalse(st.pending_boundary or st.confirmed_boundaries)

    def test_unconfirmed_toggle_never_delivers_partial_video(self):
        for flags, pts, data, elapsed in [
                (143, 100, b"same", PERIOD), (143, 133432, b"lost", PERIOD),
                (143, 66766, b"", PERIOD), (142, 101, b"changed", PERIOD),
                (207, 66766, b"error", PERIOD), (143, 66766, b"late", .2)]:
            with self.subTest(flags=flags, pts=pts, elapsed=elapsed):
                sink = Mock()
                st = s.Stream(5120, PERIOD, sink, continuous=True)
                feed(st, stock_packet(140, 100, bytes(5108)), 1)
                feed(st, stock_packet(141, 100), 1.001)
                with self.assertRaises(RuntimeError):
                    feed(st, stock_packet(flags, pts, data), 1+elapsed)
                sink.assert_not_called()

    def test_only_exact_full_payloads_allow_empty_toggle(self):
        for continuous, size, flags, stamp, data in [
                (True, 5107, 141, 100, b""), (True, 5108, 141, 101, b""),
                (True, 5108, 141, 100, b"unexpected"), (True, 5108, 205, 100, b""),
                (False, 5108, 141, 100, b"")]:
            sink = Mock()
            st = s.Stream(5120, PERIOD, sink, continuous=continuous)
            feed(st, stock_packet(140, 100, bytes(size)), 1)
            with self.assertRaisesRegex(RuntimeError, "UVC stop"):
                feed(st, stock_packet(flags, stamp, data), 1.001)
            sink.assert_not_called()

    def test_error_flag_is_distinct(self):
        payload = bytearray(uvc(0, b"private"))
        payload[1] |= 64
        with self.assertRaisesRegex(RuntimeError, '"device_error": 1') as error:
            feed(self.stream, payload, 1)
        self.assertIn('"fid_change_before_eof": 0',str(error.exception))
        self.assertNotIn("private", str(error.exception))
        self.assertFalse(self.output.getvalue())

    def test_midframe_fid_is_distinct(self):
        feed(self.stream, uvc(0,b"partial",False),1)
        with self.assertRaisesRegex(RuntimeError, '"fid_change_before_eof": 1') as error:
            feed(self.stream,uvc(1),1.01)
        self.assertIn('"device_error": 0', str(error.exception))
        self.assertNotIn("partial", str(error.exception))
        self.assertFalse(self.output.getvalue())

    def test_duplicate_listener_blocks_success(self):
        stock = [Path("200"),Path("201")]
        table = {200:s.p.CAM,201:s.p.RTC}
        s.verify_unique(stock,table)
        with self.assertRaisesRegex(RuntimeError,"ownership"):
            s.verify_unique(stock,{**table,199:s.p.RTC})

    def test_stalled_sink(self):
        with patch.object(s.select, "select", return_value=([], [], [])):
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                s.send(3, b"data")

    def test_recovery_peer(self):
        for confirmed in (True, False):
            with contextlib.ExitStack() as stack:
                owner, peer = socket.socketpair()
                stack.enter_context(owner)
                stack.enter_context(peer)
                if confirmed:
                    owner.sendall(b"V")
                else:
                    owner.shutdown(socket.SHUT_WR)
                with patch.object(s.p, "restore") as restore:
                    s.recovery_peer(peer, 2)
                    self.assertEqual(owner.recv(1), b"R")
                    self.assertEqual(restore.call_count, 0 if confirmed else 1)

    def test_restore_on_link_loss(self):
        # Patch every system interface before exercising the cleanup path.
        p = s.p
        restore = Mock()
        tasks = (Path("3"),Path("4"))
        with patch.object(s, "boot_time", return_value=123), patch.object(s, "preflight", return_value=(2,tasks,26,{})), \
             patch.object(s,"reconcile"), patch.object(s,"check_listeners"), patch.object(s,"PENDING"), \
             patch.object(s,"rtc_processes", return_value={1:1, 2:2}), \
             patch.object(s.os,"fork",create=True,return_value=99), \
             patch.object(s.os,"waitpid",create=True,return_value=(99,0)), \
             patch.object(s.socket,"socketpair",return_value=(Mock(recv=Mock(return_value=b"R")),Mock())), \
             patch.multiple(p, check=lambda: (2, (3,4), 26, {}), stock=lambda: tasks,
                            uvc_counts=Mock(side_effect=[(0,0), (15,39900)]),
                            identify=lambda: 2, UVC=MagicMock(), wait_removed=Mock(),
                            negotiate=lambda *args: (PERIOD,5120), restore=restore), \
             patch.object(s, "guard"), patch.object(s,"unique_stock"), patch.object(s.time, "sleep"), \
             patch.object(s, "sample", side_effect=BrokenPipeError()), \
             patch("builtins.open", MagicMock()):
            with self.assertRaises(BrokenPipeError):
                s.trial(Mock())
            restore.assert_called_once_with(2)

    @unittest.skipUnless(av, "PC decoder requires PyAV and NumPy")
    def test_truncated_and_oversize(self):
        for msg in (b"", s.HEADER.pack(b"K2CF",1,0,7,1,1)+b"xx",
                    s.HEADER.pack(b"K2CF",1,0,s.LIMIT+1,1,1),
                    s.HEADER.pack(b"K2CE",0,0,0,0,0)):
            with self.assertRaises(ValueError):
                d.decode(BytesIO(msg))

    @unittest.skipUnless(av, "PC decoder requires PyAV and NumPy")
    def test_corrupt_h264_rejected(self):
        payload = b"\0\0\1\x67a\0\0\1\x68b\0\0\1\x65c"
        wire = s.HEADER.pack(b"K2CF",1,0,len(payload),1,1) + payload
        wire += s.HEADER.pack(b"K2CE",1,0,0,0,0)
        with self.assertRaises((ValueError, av.error.FFmpegError)):
            d.decode(BytesIO(wire))

    @unittest.skipUnless(av, "PC decoder requires PyAV and NumPy")
    def test_120_seconds_motion(self):
        # Simulated monotonic time. Exercise UVC segmentation and actual H.264 decoding.
        enc = av.CodecContext.create("libx264","w")
        enc.width, enc.height, enc.pix_fmt = 1920, 1080, "yuv420p"
        from fractions import Fraction
        enc.time_base = Fraction(1,15)
        enc.options = {"preset":"ultrafast", "tune":"zerolatency", "crf":"19",
                       "x264-params":"keyint=30:repeat-headers=1"}
        picture = np.full((1620,1920),128,dtype=np.uint8)
        count = 1800
        self.stream = s.Stream(5120, PERIOD, self.output.write, continuous=True)
        for i in range(count):
            left = i*17 % 1600
            picture[:1080] = 32
            picture[200:700,left:left+300] = 220
            frame = av.VideoFrame.from_ndarray(picture, format="yuv420p")
            frame.pts = i
            packets = enc.encode(frame)
            self.assertEqual(len(packets), 1)
            frame_bytes = bytes(packets[0])
            now = 10 + i*PERIOD + (i%4)*.0002
            if i == 1279:
                # Pad an encoded frame to the observed size with an H.264 filler NAL.
                filler = b"\x00\x00\x00\x01\x0c" + b"\xff"*(51080-len(frame_bytes)-6) + b"\x80"
                frame_bytes += filler
                self.assertEqual(len(frame_bytes), 51080)
                for off in range(0, 51080, 5108):
                    feed(self.stream, stock_packet(141, i*66666, frame_bytes[off:off+5108]), now)
                feed(self.stream, stock_packet(140, i*66666), now+.004)
                continue
            for off in range(0,len(frame_bytes),5108):
                flags = 140 | i%2 | (2 if off+5108 >= len(frame_bytes) else 0)
                payload = stock_packet(flags, i*66666, frame_bytes[off:off+5108])
                delay = feed(self.stream,payload,now)
            if self.stream.counts.check_queue:
                delay = feed(self.stream,b"\x02\x00",now)
            self.assertGreater(delay,0)
        self.assertFalse(enc.encode(None))
        self.assertTrue(self.stream.counts.valid(120))
        self.assertGreater(self.stream.counts.max_size,5114)
        self.output.write(s.HEADER.pack(b"K2CE",count,0,0,0,0))
        self.output.seek(0)
        result = d.decode(self.output)
        self.assertEqual(result["decoded"],count)
        self.assertGreater(result["changed_thumbnails"],1700)
        self.assertEqual(self.stream.counts.checks,225)
        self.assertEqual(self.stream.confirmed_boundaries,1)



class InstallerTests(unittest.TestCase):
    def test_recovery_only_rebinds_the_same_device_with_a_receipt(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(s,"guard"), \
             patch.object(s.p,"check_model"), patch.object(s.p,"identify",return_value=2), \
             patch.object(s.p,"restore") as restore, patch.object(s,"unique_stock"), patch.object(s,"verify_stock"), patch.object(s,"rtc_processes",return_value={}), \
             patch.object(sys,"argv",["camera","restore"]), \
             patch.object(s,"PENDING",Path(tmp)/"receipt"):
            s.main()
            restore.assert_not_called()
            s.PENDING.write_text("3")
            with self.assertRaisesRegex(RuntimeError,"Camera changed"):
                s.main()
            restore.assert_not_called()
            self.assertTrue(s.PENDING.exists())
            s.PENDING.write_text("2")
            s.main()
            restore.assert_called_once_with(2)
            self.assertFalse(s.PENDING.exists())
            s.PENDING.write_text("[2, 456, 1234]")
            with patch.object(s, "reconcile") as reconcile:
                s.main()
                reconcile.assert_called_once_with({456: 1234})
            self.assertFalse(s.PENDING.exists())

    def test_moonraker_clients_do_not_block_recovery_or_hide_warnings(self):
        with patch.object(s.p,"idle"), patch.object(s.p,"urlopen",return_value=BytesIO(
                b'{"result":{"klippy_state":"ready","websocket_count":1,"warnings":["error"]}}')), \
             self.assertRaisesRegex(RuntimeError,"Check Moonraker warnings"):
            s.guard(recovering=True)

    def test_different_camera_firmware_refused(self):
        with patch.object(s.p,"LINK",Path("/dev/video0")), \
             patch.object(Path,"resolve",lambda path,strict=False: path), \
             patch.object(s.p,"USB",Path("/sys/class/video4linux")), \
             patch.object(s.p,"CONTROL",Path("/stock")),patch.object(s.p,"STREAM",Path("/stock")), \
             patch.object(s.p,"UVC",Path("/stock/driver")), \
             patch.object(Path,"read_text",return_value='{"main_cam":{"manufactory":"STD-9613V2","cur_version":"other"}}'), \
             self.assertRaisesRegex(RuntimeError,"firmware"):
            s.p.stock()

    def test_install_refresh_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"camera.pyz"
            archive = manager.bundle()
            self.assertEqual(manager.state(target), "Stock")
            manager.install(target, archive)
            self.assertTrue(manager.managed(target))
            self.assertIn("Installed",manager.state(target))
            with patch.object(manager,"bundle",return_value=b"changed"):
                self.assertEqual(manager.state(target), "Update available")
            with patch.object(manager.os,"replace",side_effect=OSError):
                with self.assertRaises(OSError):
                    manager.install(target, archive)
            self.assertEqual(list(Path(tmp).iterdir()), [target])
            self.assertEqual(target.read_bytes(), archive)
            manager.install(target, archive)
            # Executing a bundle without an explicit action must never start a trial.
            proc = subprocess.run([sys.executable,"-B",str(target)], capture_output=True, timeout=8)
            self.assertNotEqual(proc.returncode,0)
            self.assertNotIn(b"Traceback",proc.stderr)
            self.assertNotIn(b"chamber_usb",proc.stderr)
            manager.remove(target)
            manager.remove(target)
            self.assertFalse(target.exists())

    def test_unmanaged_or_modified_file_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"tool"
            for content in (b"foreign",manager.bundle()+b"x"):
                target.write_bytes(content)
                self.assertEqual(manager.state(target),"File conflict")
                with self.assertRaises(RuntimeError):
                    manager.install(target,manager.bundle())
                with self.assertRaises(RuntimeError):
                    manager.remove(target)
                self.assertEqual(target.read_bytes(),content)

    def test_pro_and_unknown_model_blocked_before_usb(self):
        for model in (b"F012", b""):
            with patch.object(s.p.os,"geteuid",create=True,return_value=0), \
                 patch.object(s.p.subprocess,"check_output",return_value=model), \
                 self.assertRaisesRegex(RuntimeError,"F008"):
                s.p.check_model()

    def test_negotiation_only_commits_the_verified_payload(self):
        for payload in (5120, 1024):
            controls = []
            def control(fd, data, selector, read):
                controls.append((selector, read))
                if read:
                    data[2], data[3] = 3, 6
                    struct.pack_into("<I",data,4,666667)
                    struct.pack_into("<I",data,22,payload)
            with patch.dict(sys.modules, {"fcntl":Mock()}), patch.object(s.p,"usb_control",control):
                if payload == 5120:
                    self.assertEqual(s.p.negotiate(5,26,{(3,6)})[1], 5120)
                    self.assertEqual(controls[-1], (2, False))
                else:
                    with self.assertRaisesRegex(RuntimeError, "maximum payload"):
                        s.p.negotiate(5,26,{(3,6)})
                    self.assertNotIn((2,False),controls)

    def test_print_or_heater_blocks_trial(self):
        import json
        status = dict(webhooks=dict(state="ready"), print_stats=dict(state="complete"),
                      idle_timeout=dict(state="Ready"),motor_control=dict(motor_ready=True),
                      pause_resume=dict(is_paused=False),virtual_sdcard=dict(is_active=False),
                      extruder=dict(target=0), heater_bed=dict(target=0))
        status["heater_generic chamber_heater"] = dict(target=0)
        def fake(*args, **kwargs):
            return BytesIO(json.dumps({"result":{"status":status}}).encode())
        with patch.object(s.p,"urlopen",fake):
            s.p.idle()
            for obj,key,value in [("extruder","target",140),("print_stats","state","printing"),
                                  ("virtual_sdcard","is_active",True),("pause_resume","is_paused",True)]:
                with patch.dict(status[obj], {key:value}),self.assertRaises(RuntimeError):
                    s.p.idle()

    def test_recovery_rejects_changed_pid_and_unknown_process(self):
        for during in ({}, {42:123}, {45:123}, {42:201}, {42:102,90:30}):
            with patch.object(s,"rtc_processes",return_value={42:102,10:200}), \
                 patch.object(s.p,"stock",return_value=(Path("3"),Path("10"))), \
                 patch.object(s.os,"pidfd_open",create=True) as op, self.assertRaises(RuntimeError):
                s.reconcile(during)
            op.assert_not_called()

    def test_only_confirmed_idle_duplicate_can_be_retired(self):
        with patch.object(s,"rtc_processes",return_value={42:102,10:200}), \
             patch.object(s.p,"stock",return_value=(Path("3"),Path("10"))), \
             patch.object(s,"guard"), patch.object(s,"check_listeners") as check, \
             patch.object(s.os,"pidfd_open",create=True,return_value=55) as op, \
             patch.object(s.signal,"pidfd_send_signal",create=True) as stop, \
             patch.object(s.select,"select",return_value=([55],[],[])), \
             patch.object(s.os,"close"), patch.object(Path,"read_bytes",return_value=b"/usr/bin/webrtc_local\0"):
            s.reconcile({42:102})
            self.assertEqual(check.call_count, 2)
            check.assert_called_with({42:102,10:200}, retained=10, allow_viewers=False)
            op.assert_called_once_with(42)
            stop.assert_called_once_with(55,s.signal.SIGTERM)
            check.side_effect = RuntimeError("viewer")
            with self.assertRaises(RuntimeError):
                s.reconcile({42:102})
            self.assertEqual(stop.call_count,1)

    def test_menu_routing(self):
        bash = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
        if not Path(bash).exists():
            self.skipTest("bash required")
        script = r"""
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/menus/extras.sh"
ui_heading() { echo "$1"; }
ui_menu_item() { echo "$1 $2"; }
is_cartographer() { test "$CARTO" = 1; }
is_stock_probe() { test "$CARTO" = 0; }
extra_state() { :; }
has_legacy_axis_twist() { return 1; }
carto_plate_workflow_state() { :; }
is_nozzle_usb_cartographer() { return 1; }
state_not_installed() { :; }
clear() { :; }
read_prompt() { read -r "$1" || exit 5; }
press_enter() { :; }
confirm() { read -r a && test "$a" = y; }
chamber_camera_action() { echo "ACTION $1"; }
migration_mark_component_current() { echo "MARK $1"; }
menu_extras
"""
        for carto in ("0","1"):
            for model in ("F008","F012",""):
                plus = model == "F008"
                proc = subprocess.run([bash,"-c",script],cwd=ROOT,
                    input=b"12\n1\ny\n2\n2\n4\n3\nn\n3\ny\n0\n0\n" if plus else b"12\n0\n",
                    env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(), CARTO=carto, K2_PRINTER_MODEL=model),
                    capture_output=True,timeout=12)
                proc.stdout = proc.stdout.decode()
                self.assertEqual(proc.returncode,0,(proc.stdout,proc.stderr))
                self.assertEqual("12 Stock Chamber Camera Optimization" in proc.stdout,plus)
                self.assertEqual(proc.stdout.count("ACTION diagnostics"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION trial"), 0)
                self.assertEqual(proc.stdout.count("ACTION install"), int(plus))
                self.assertEqual(proc.stdout.count("MARK stock-chamber-camera"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION remove"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION performance"), 2*int(plus))


if __name__ == "__main__":
    unittest.main()
