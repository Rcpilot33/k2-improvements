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


def mock_reader(usb):
    return patch.object(s.p, "mapped_reader",
                        return_value=contextlib.nullcontext((usb.ioctl, bytearray(8192))))


class MappedReaderTest(unittest.TestCase):
    def setUp(self):
        self.usb = s.p
        self.mapping = self.usb.mmap.mmap(-1, 8192)
        self.addCleanup(self.mapping.close)
        self.calls = []
        self.pending = None
        self.pointers = set()
        self.packet = b"\x02\x00"
        self.status = 0
        self.poll = Mock()
        self.poll.poll.return_value = [(7, 4)]
        select = Mock(POLLOUT=4, POLLERR=8, POLLHUP=16, POLLNVAL=32)
        select.poll.return_value = self.poll
        self.fcntl = Mock()
        self.fcntl.ioctl.side_effect = self.capabilities
        self.map = Mock(return_value=self.mapping)
        for patcher in (patch.dict(sys.modules, {"fcntl": self.fcntl}),
                        patch.object(self.usb, "STOP", False),
                        patch.object(self.usb, "select", select),
                        patch.object(self.usb.mmap, "mmap", self.map),
                        patch.object(self.usb, "_usb_ioctl", return_value=self.ioctl)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def capabilities(self, fd, request, caps, mutable):
        self.assertEqual((fd, request, mutable), (7, 0x8004551a, True))
        caps[0] = 0x20

    def ioctl(self, fd, request, arg):
        self.assertEqual(fd, 7)
        self.assertFalse(self.mapping.closed)
        self.calls.append(request)
        u = self.usb
        if request == u._SUBMIT:
            self.assertIsNone(self.pending)
            self.pending = arg
            urb = u._BulkUrb.from_address(arg)
            self.assertEqual((urb.type, urb.endpoint, urb.buffer_length), (3, 0x83, 8192))
            self.pointers.add((arg, urb.buffer))
        elif request == u._DISCARD:
            self.assertEqual(arg, self.pending)
        else:
            self.assertEqual(request, u._REAP)
            urb = u._BulkUrb.from_address(self.pending)
            urb.status = self.status
            urb.actual_length = len(self.packet)
            u.ctypes.memmove(urb.buffer, self.packet, len(self.packet))
            u.ctypes.cast(arg, u.ctypes.POINTER(u.ctypes.c_void_p))[0] = self.pending
            self.pending = None

    def test_reuse_across_full_short_and_empty_reads(self):
        u = self.usb
        arm32 = u.ctypes.sizeof(u.ctypes.c_void_p) == 4
        self.assertEqual(u._SUBMIT, 0x802c550a if arm32 else 0x8038550a)
        self.assertEqual(u._REAP, 0x4004550d if arm32 else 0x4008550d)
        with u.mapped_reader(7) as (read, buf):
            for i in range(3000):
                self.packet = (b"x"*5120, b"\x02\x00", b"")[i % 3]
                self.assertEqual(buf[:read()], self.packet)
        self.map.assert_called_once_with(7, 8192, access=u.mmap.ACCESS_WRITE)
        self.assertEqual(len(self.pointers), 1)
        self.assertEqual(self.calls, [u._SUBMIT, u._REAP] * 3000)
        self.assertTrue(self.mapping.closed)

    def test_unexpected_payload_size_fails_before_mapping(self):
        with self.assertRaisesRegex(RuntimeError, "negotiation changed"):
            s.sample(7, PERIOD, 4096, Mock())
        self.map.assert_not_called()

    def test_full_reader_drain_and_raw_delivery_share_the_mapping(self):
        packets = iter((b"\x02\x00", uvc(0, b"x"*5114, False), uvc(0, b"end")))
        def complete(timeout):
            self.packet = next(packets)
            return [(7, 4)]

        frames = []
        def consume(frame):
            frames.append(bytes(frame))
            self.usb.cancel()

        self.poll.poll.side_effect = complete
        with self.assertRaisesRegex(RuntimeError, "Cancelled"):
            s.sample(7, PERIOD, 5120, consume, continuous=True, raw_frames=True)
        self.assertEqual(frames, [b"x"*5114 + b"end"])
        self.assertEqual(len(self.pointers), 1)
        self.assertEqual(self.calls, [self.usb._SUBMIT, self.usb._REAP] * 3)
        self.assertTrue(self.mapping.closed)

    def test_unsupported_and_failed_mapping_never_submit(self):
        self.fcntl.ioctl.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "mmap support"), self.usb.mapped_reader(7):
            self.fail()
        self.map.assert_not_called()
        self.fcntl.ioctl.side_effect = self.capabilities
        self.map.side_effect = OSError("mapping failed")
        with self.assertRaisesRegex(OSError, "mapping failed"), self.usb.mapped_reader(7):
            self.fail()
        self.assertEqual(self.calls, [])

    def test_poll_retries_without_resubmitting(self):
        self.poll.poll.side_effect = [InterruptedError(), BlockingIOError(), [(7, 0x104)]]
        with self.usb.mapped_reader(7) as (read, buf):
            self.assertEqual(read(), 2)
        self.assertEqual(self.calls, [self.usb._SUBMIT, self.usb._REAP])

    def check_cancel(self, reason):
        u = self.usb
        with self.assertRaisesRegex(RuntimeError, reason), u.mapped_reader(7) as (read, buf):
            read()
        self.assertEqual(self.calls, [u._SUBMIT, u._DISCARD, u._REAP])
        self.assertTrue(self.mapping.closed)

    def test_timeout_discards(self):
        self.poll.poll.return_value = []
        self.check_cancel("timed out")

    def test_disconnect_discards(self):
        self.poll.poll.return_value = [(7, 12)]
        self.check_cancel("disconnected")

    def test_stop_discards(self):
        def interrupt(timeout):
            self.usb.cancel()
            raise InterruptedError()
        self.poll.poll.side_effect = interrupt
        self.check_cancel("Cancelled")

    def test_completion_racing_discard_still_reaped(self):
        self.poll.poll.return_value = []
        def race(fd, request, arg):
            self.ioctl(fd, request, arg)
            if request == self.usb._DISCARD:
                raise OSError("already completed")

        with patch.object(self.usb, "_usb_ioctl", return_value=race):
            self.check_cancel("timed out")

    def test_wrong_completion_is_discarded(self):
        u = self.usb
        def wrong(fd, request, arg):
            if request == u._REAP and self.calls == [u._SUBMIT]:
                self.calls.append(request)
                return
            self.ioctl(fd, request, arg)

        with patch.object(u, "_usb_ioctl", return_value=wrong), \
                self.assertRaisesRegex(RuntimeError, "Unexpected camera USB completion"), \
                u.mapped_reader(7) as (read, buf):
            read()
        self.assertEqual(self.calls, [u._SUBMIT, u._REAP, u._DISCARD, u._REAP])

    def test_oversized_completion_rejected(self):
        self.packet = b"x"*5121
        with self.assertRaisesRegex(RuntimeError, "USB length"), self.usb.mapped_reader(7) as (read, buf):
            read()
        self.assertEqual(self.calls, [self.usb._SUBMIT, self.usb._REAP])

    def test_invalid_completion_never_reaches_parser(self):
        self.status = -71
        with self.assertRaisesRegex(RuntimeError, "transfer failed"), self.usb.mapped_reader(7) as (read, buf):
            read()
        self.assertEqual(self.calls, [self.usb._SUBMIT, self.usb._REAP])
        self.assertTrue(self.mapping.closed)


class StreamTest(unittest.TestCase):
    def test_adapter_borrows_only_current_frame_and_reuses_storage(self):
        seen = []
        def receive(view):
            self.assertIsInstance(view, memoryview)
            self.assertIs(view.obj, stream.frame)
            seen.append(bytes(view))

        stream = s.Stream(5120, PERIOD, receive, continuous=True, raw_frames=True)
        storage = stream.frame
        packets = [b"a"*5000, b"b", b"c"*2500]
        for i, packet in enumerate(packets):
            feed(stream, uvc(i, packet), 10+i*PERIOD)
            feed(stream, b"\x02\x00", 10+i*PERIOD+.001)
            self.assertIs(stream.frame, storage)
            self.assertEqual(len(storage), 5000)
            self.assertEqual(stream.frame_size, 0)
        self.assertEqual(seen, packets)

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
            for _ in range(40000):
                i = st.counts.frames
                now = max(now, wake) + delays.pop(i+1, 0) + .0002
                payload = uvc(i) if now >= 100 + i*.066666 else b"\x02\x00"
                wake = now + feed(st, payload, now)
                if st.delivered == 9310:
                    break
        self.assertEqual(st.delivered, 9310)
        self.assertLessEqual(st.peak_queue, 1)
        self.assertLess(st.counts.reads, 4*st.delivered)
        self.assertEqual(len(st.frame_times), 8)
        self.assertNotIn("xyz", st.timing_summary())
        self.assertIn("66666", st.timing_summary())

    def test_hybrid_polls_only_after_idle_and_bounds_the_next_wake(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        self.assertEqual(feed(st, uvc(0), 10), 0)
        self.assertTrue(st.counts.check_queue)
        # A zero-length transfer does not prove the queue has drained.
        self.assertEqual(feed(st, b"", 10.0005), .002)
        self.assertTrue(st.counts.check_queue)
        self.assertAlmostEqual(feed(st, b"\x02\x00", 10.001), PERIOD-.003)
        self.assertFalse(st.counts.check_queue)
        self.assertEqual(feed(st, b"\x02\x00", 10.067), .002)
        # A 33 ms host delay cannot carry over into the next wake-up.
        self.assertEqual(feed(st, uvc(1), 10.100), 0)
        self.assertAlmostEqual(feed(st, b"\x02\x00", 10.101), 2*PERIOD-.103)
        self.assertEqual(feed(st, uvc(2), 10.135), 0)
        self.assertEqual(feed(st, uvc(3), 10.136), 0)
        self.assertAlmostEqual(feed(st, b"\x02\x00", 10.137), PERIOD-.003)
        self.assertEqual(st.queued, 0)
        self.assertEqual(st.counts.extra_frames, 1)

    def test_empty_inside_frame_does_not_schedule_a_long_sleep(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        feed(st, uvc(0), 10)
        self.assertEqual(feed(st, uvc(1, end=False), 10.003), 0)
        self.assertEqual(feed(st, uvc(1, b"", end=False), 10.004), .00025)
        self.assertTrue(st.counts.check_queue)
        self.assertEqual(feed(st, uvc(1, b""), 10.005), 0)
        self.assertEqual(st.delivered, 2)
        self.assertAlmostEqual(feed(st, b"\x02\x00", 10.006), PERIOD-.005)

    def test_early_queue_read_before_frame_44(self):
        # Replay paired and steady camera availability after an early frame.
        for paired in (False, True):
            with self.subTest(paired=paired):
                st = s.Stream(5120, PERIOD, Mock(), continuous=True)
                st.counts.frames = 38
                now = 10.
                wake = now + feed(st, uvc(38), now)
                origin = now + PERIOD
                for _ in range(2000):
                    i = st.counts.frames + 1
                    now = wake + .0002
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
                self.assertLessEqual(st.peak_queue, 2)
                self.assertLess(st.counts.max_gap, .14 if paired else .085)
                self.assertLess(st.counts.empty, 200)

    def test_rc1_host_delays_with_valid_camera_steps(self):
        # Reconstruct start times using recorded PTS-relative skews. Under
        # hybrid polling we now check for idle after every delivery.
        for end, skews in [
                (5908, [50, 50.3, 51.6, 52.8, 54.1, -10.7, 46.8, 50., 51.5]),
                (63252, [0, 12.3, 12.1, 12., 12., -53.3, -6.1, -3.1, -2.2]),
                (9, [40., 41.9, 42.8, 44.2, 45.7, 47.1, 48.6, 52.2, 129.1])]:
            with self.subTest(end=end):
                output = []
                st = s.Stream(5120, PERIOD, output.append, continuous=True)
                st.counts.frames = end-len(skews)
                for i, skew in enumerate(skews):
                    when = 10 + i*.066666 + skew/1000
                    feed(st, uvc(i), when)
                    if i != 4 or end == 9:
                        feed(st, b"\x02\x00", when+.001)
                self.assertEqual(st.late, 1)
                self.assertEqual([s.HEADER.unpack_from(r)[1] for r in output],
                                 list(range(end-8, end+1)))
                self.assertFalse(st.counts.check_queue)

    def test_repeated_host_gaps_with_idle_and_valid_frames_are_counted(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        for i, offset in enumerate((0, .125, .134, .26, .267, .400)):
            feed(st, uvc(i), 10+offset)
            feed(st, b"\x02\x00", 10+offset+.001)
        self.assertEqual(st.late, 3)
        self.assertEqual(st.delivered, 6)

    def test_silent_camera_still_stops_before_a_new_frame(self):
        for packet in (b"\x02\x00", uvc(1)):
            usb, clock = Mock(), Mock()
            clock.monotonic.return_value = 10.
            packets = iter([(10., uvc(0)), (10.451, packet)])
            def drain(read, buf, period, maximum):
                def receive(*args):
                    when, payload = next(packets)
                    clock.monotonic.return_value = when
                    buf[:len(payload)] = payload
                    return len(payload)
                usb.ioctl.side_effect = receive
                return 0
            output = []
            with mock_reader(usb), patch.object(s, "time", clock), \
                    patch.object(s.p, "drain", drain), self.assertRaisesRegex(s.FrameTimeout, "stopped producing") as fault:
                s.sample(0, PERIOD, 5120, output.append, continuous=True)
            self.assertEqual(fault.exception.delivered, 1)
            self.assertEqual(len(output), 1)

    def test_backlog_stop_records_timing_without_video_in_diagnostics(self):
        # Simulate sustained backlog after two good frames. Exercise the
        # actual continuous loop, boot-local failure log and option 4 output.
        clock = Mock()
        clock.monotonic.return_value = 10.
        usb = Mock()
        arrivals = iter(enumerate((10., 10.067, 10.075, 10.079)))

        def drain(read, buf, period, maximum):
            def receive(*args):
                i, when = next(arrivals)
                clock.monotonic.return_value = when
                payload = uvc(i, b"private-video")
                buf[:len(payload)] = payload
                return len(payload)
            usb.ioctl.side_effect = receive
            return 0

        output = BytesIO()
        with mock_reader(usb), patch.object(s, "time", clock), \
                patch.object(s.p, "drain", drain), self.assertRaisesRegex(RuntimeError, "No immediate idle") as exc:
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
            self.assertIn("next=payload n=19 header=6 flags=07 step_us=66666 toggle=1", report)
            self.assertIn("EOF_ms=0.00 probe_ms=4.00 age_ms=4.00 late=0 at=10.079000", report)
            self.assertIn("Recent frames", report)
            self.assertIn("8.0/0.0/66666/0/2", report)
            self.assertNotIn("private-video", report)

    def test_only_established_valid_stream_timing_errors_can_retry(self):
        for bad_pts in (False, True):
            clock, usb = Mock(), Mock()
            clock.monotonic.return_value = 10.
            packets = []
            for i in range(60):
                packets.append((10+i*PERIOD, uvc(i)))
                if i < 58:
                    packets.append((10+i*PERIOD+.001, b"\x02\x00"))
            # Start the three-frame burst at frame 59 so 60 frames have
            # been delivered when the held frame fails confirmation.
            packets.append((10+60*PERIOD, uvc(61 if bad_pts else 60)))
            packets.append((10+60*PERIOD+.001, uvc(61)))
            def drain(read, buf, period, maximum):
                def receive(*args):
                    when, payload = packets.pop(0)
                    clock.monotonic.return_value = when
                    buf[:len(payload)] = payload
                    return len(payload)
                usb.ioctl.side_effect = receive
                return 0
            output = []
            with mock_reader(usb), patch.object(s, "time", clock), \
                    patch.object(s.p, "drain", drain), self.assertRaises(RuntimeError) as exc:
                s.sample(0, PERIOD, 5120, output.append, continuous=True)
            self.assertEqual(len(output), 60)
            self.assertEqual(isinstance(exc.exception, s.TimingError), not bad_pts)
            if not bad_pts:
                self.assertEqual(exc.exception.delivered, 60)

    def test_rc1_frame_488586_needs_immediate_idle_before_delivery(self):
        # The log stops with two queued frames in 55.5 ms. Reconstruct
        # observed starts, then test both possibilities for the next read.
        for drained in (True, False):
            out = []
            st = s.Stream(5120, PERIOD, out.append, continuous=True)
            st.counts.frames = 488577
            pts = 0
            feed(st, uvc(488578, pts=pts), 10.)
            for number, (step, skew) in enumerate([
                    (66667, 8.8), (66668, 10.2), (66666, 11.6), (66666, 12.9),
                    (66666, 14.3), (66668, 45.76), (66666, 2.8), (66668, -32.06)], 488579):
                pts += step
                when = 10 + pts/1e6 + skew/1000
                if number <= 488584:
                    feed(st, b"\x02\x00", when-.001)
                if number == 488584:
                    opened = when
                feed(st, uvc(number, pts=pts), when)
            self.assertAlmostEqual(when-opened, .0555, delta=.0001)
            self.assertEqual((st.queued, st.delivered, st.late), (2, 8, 0))
            if drained:
                feed(st, b"\x02\x00", when+.001)
                self.assertEqual(st.confirmed_pairs, 1)
                self.assertEqual(s.HEADER.unpack_from(out[-1])[1], 488586)
                feed(st, uvc(488587, pts=pts+66666), when+PERIOD)
                self.assertEqual(st.delivered, 10)
            else:
                with self.assertRaisesRegex(s.TimingError, "No immediate idle"):
                    feed(st, uvc(488587, pts=pts+66666), when+.001)
                self.assertEqual(st.delivered, 8)

    def test_slow_eof_cannot_hide_two_queued_frames(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        feed(st, uvc(0), 10)
        feed(st, uvc(1), 10.044)
        feed(st, uvc(2, end=False), 10.060)
        feed(st, uvc(2), 10.085)
        with self.assertRaisesRegex(s.TimingError, "No immediate idle") as exc:
            feed(st, b"\x02\x00", 10.086)
        self.assertIn("next=idle n=2 header=2 flags=00 step_us=n/a", str(exc.exception))
        self.assertIn("EOF_ms=25.00 probe_ms=1.00 age_ms=26.00 late=1", str(exc.exception))
        self.assertEqual(st.delivered, 2)

    def test_queue_probe_timing_and_header_bounds(self):
        pts = 0xfffffff0
        idle = b"\x02\x00"
        for packet, wait, expected in [
                (idle, .0199, None),
                (idle, .0201, "next=idle"),
                (stock_packet(0x8f, pts+66666, b"x"), .001, "step_us=66666 toggle=1"),
                (stock_packet(0x8e, pts+133332, b"x"), .025, "step_us=133332 toggle=0"),
                (b"\x02\x04data", .001, "step_us=n/a"),
                (b"\x02\x04", .025, "step_us=n/a")]:
            with self.subTest(packet=packet, wait=wait):
                st = s.Stream(5120, PERIOD, Mock(), continuous=True)
                for i in range(3):
                    feed(st, uvc(i, pts=pts-(2-i)*66666), 10+i*.001)
                if expected is None:
                    feed(st, packet, 10.002+wait)
                    self.assertEqual((st.delivered, st.confirmed_pairs), (3, 1))
                    continue
                with self.assertRaises(s.TimingError) as exc:
                    feed(st, packet, 10.002+wait)
                self.assertIn(expected, str(exc.exception))
                self.assertIn("late=%d" % (wait >= .020), str(exc.exception))
                self.assertEqual((st.delivered, st.confirmed_pairs), (2, 0))

    def held_pair(self, output, eof, fid=0, pts=133332, raw=False):
        st = s.Stream(5120, PERIOD, lambda frame: output.append(bytes(frame)),
                      continuous=True, raw_frames=raw)
        feed(st, uvc(fid, pts=pts-133332), 9.950)
        feed(st, uvc(1-fid, pts=pts-66666), 9.980)
        feed(st, stock_packet(0x8c | fid, pts, b"sec"), 10.)
        feed(st, stock_packet(0x8e | fid, pts, b"ond"), 10.+eof)
        self.assertEqual(st.delivered, 2)
        return st

    def test_late_stock_idle_from_camera_diagnostics(self):
        # RC1 frames 48142 and 258725, RC2 frame 38600. Times in ms.
        for eof, age, flags in [(15.43, 20.74, 0x8c), (18.20, 20.78, 0x8d),
                                (29.46, 30.53, 0x8c)]:
            with self.subTest(age=age):
                output = []
                st = self.held_pair(output, eof/1000, 1-(flags & 1))
                feed(st, stock_packet(flags, 133332), 10.+age/1000)
                self.assertEqual((st.confirmed_pairs, st.late_idle_pairs, st.confirmed_triples),
                                 (1, 1, 0))
                self.assertEqual(output[-1][s.HEADER.size:], b"second")
                self.assertEqual(s.HEADER.unpack_from(output[-1])[-1], 10.+eof/1000)
                self.assertEqual(st.queued, 0)

    def test_extended_pair_requires_prompt_exact_idle_and_shared_deadline(self):
        idle = stock_packet(0x8d, 133332)
        for eof, age, packet in [
                (.030, .5*PERIOD, idle), (.015, .022, idle),
                (.018, .021, stock_packet(0x8c, 133332)),
                (.018, .021, stock_packet(0x8d, 133333)),
                (.018, .021, stock_packet(0x8f, 133332)),
                (.018, .021, stock_packet(0x8d, 199998, bytes(5108))),
                (.005, .010, stock_packet(0x8d, 199998, bytes(5107))),
                (.005, .010, stock_packet(0x8c, 199998, bytes(5108))),
                (.005, .010, stock_packet(0x8d, 199998+2000, bytes(5108)))]:
            with self.subTest(eof=eof, age=age, header=packet[:6]):
                output = []
                st = self.held_pair(output, eof)
                with self.assertRaises(s.TimingError):
                    feed(st, packet, 10.+age)
                self.assertEqual((len(output), st.confirmed_pairs, st.late_idle_pairs), (2, 0, 0))

    def test_rc2_third_payload_kept_once_and_published_in_order(self):
        # Frame 114877 had a full payload at 10.09 ms. The rest of the
        # third frame and its confirmation are simulated, including PTS wrap.
        for raw in (False, True):
            output = []
            pts = 0xfffffff0
            st = self.held_pair(output, .00547, pts=pts, raw=raw)
            buf = bytearray(8192)
            for age, flags, data in [(.01009, 0x8d, b"a"*5108), (.015, 0x8d, b"b"*5108),
                                     (.028, 0x8f, b"tail"), (.031, 0x8c, b"")]:
                self.assertEqual(len(output), 2)
                packet = stock_packet(flags, pts+66666, data)
                buf[:len(packet)] = packet
                st.feed(buf, len(packet), 10.+age)
            self.assertEqual((st.delivered, st.queued, st.peak_queue), (4, 0, 3))
            self.assertEqual((st.confirmed_pairs, st.late_idle_pairs, st.confirmed_triples),
                             (0, 0, 1))
            self.assertFalse(st.held)
            self.assertIsNone(st.held_eof)
            feed(st, uvc(4, b"next", pts=pts+133332), 10.070)
            if not raw:
                self.assertEqual(s.HEADER.unpack_from(output[2]),
                                 (b"K2CF", 3, pts, 6, 10., 10.+.00547))
                self.assertEqual(s.HEADER.unpack_from(output[3]),
                                 (b"K2CF", 4, 66650, 10220, 10.01009, 10.028))
            offset = 0 if raw else s.HEADER.size
            self.assertEqual([r[offset:] for r in output[2:]],
                             [b"second", b"a"*5108+b"b"*5108+b"tail", b"next"])

    def test_rc1_frame_17317_single_payload_third_frame(self):
        # Observed 488-byte read, 12-byte header, 8f, PTS +66666 at 1.31 ms.
        # Only metadata was recorded. Simulate the video and following idle.
        for fid in (0, 1):
            out = []
            pts = 0xfffffff0
            st = self.held_pair(out, 0, fid=fid, pts=pts, raw=True)
            data = b"\0\0\0\1\x41" + b"x"*471
            buf = bytearray(8192)
            buf[:488] = stock_packet(0x8e | (1-fid), pts+66666, data)
            self.assertEqual(st.feed(buf, 488, 10.00131), 0)
            self.assertEqual(len(out), 2)
            buf[:12] = stock_packet(0x8c | fid, pts+66666)
            st.feed(buf, 12, 10.002)
            self.assertEqual(out[2:], [b"second", data])
            self.assertEqual((st.confirmed_triples, st.peak_queue, st.delivered), (1, 3, 4))
            feed(st, stock_packet(0x8e | fid, pts+133332, b"next"), 10.07)
            self.assertEqual(out[4:], [b"next"])

    def test_single_payload_queue_still_needs_valid_eof_and_confirmation(self):
        for flags, step, age in [(0x8d, 66666, .001), (0x8e, 66666, .001),
                                 (0xcf, 66666, .001), (0x8f, 70000, .001),
                                 (0x8f, 66666, .021)]:
            out = []
            st = self.held_pair(out, 0, raw=True)
            with self.assertRaises(RuntimeError):
                feed(st, stock_packet(flags, 133332+step, bytes(476)), 10.+age)
            self.assertEqual(len(out), 2)
        for flags, pts, age in [(0x8d, 199998, .002), (0x8c, 199999, .002),
                                (0x8c, 199998, .010)]:
            out = []
            st = self.held_pair(out, 0, raw=True)
            feed(st, stock_packet(0x8f, 199998, bytes(476)), 10.00131)
            with self.assertRaises(s.TimingError):
                feed(st, stock_packet(flags, pts), 10.+age)
            self.assertEqual((len(out), st.confirmed_triples), (2, 0))

    def test_rc1_established_reader_resyncs_without_usb_or_webrtc_restart(self):
        # RC1 frame 15593. A fourth full payload followed the third EOF
        # with the expected FID toggle and timestamp. Simulate its tail.
        out = []
        st = self.held_pair(out, .001, fid=1, raw=True)
        st.delivered = 60
        feed(st, stock_packet(0x8c, 199998, b"a"*5108), 10.00218)
        feed(st, stock_packet(0x8e, 199998, b"3"), 10.00529)
        feed(st, stock_packet(0x8d, 266664, b"b"*5108), 10.01255)
        feed(st, stock_packet(0x8f, 266664, b"4"), 10.018)
        self.assertEqual(len(out), 2)
        feed(st, stock_packet(0x8c, 266664), 10.019)
        self.assertEqual(out[2:], [b"second", b"a"*5108+b"3", b"b"*5108+b"4"])
        self.assertEqual((st.resyncs, st.peak_queue, st.delivered), (1, 4, 63))
        self.assertFalse(st.held or st.resyncing or st.queued)
        feed(st, stock_packet(0x8e, 333330, b"next"), 10.070)
        self.assertEqual(out[-1], b"next")

    def test_established_resync_is_bounded_and_requires_valid_stock_packets(self):
        for case in ("early", "repeat", "deadline", "fifth", "stamp", "fid", "error", "short"):
            with self.subTest(case=case):
                out = []
                st = self.held_pair(out, .002, raw=True)
                st.delivered = 59 if case == "early" else 60
                st.last_resync = 1 if case == "repeat" else 0
                feed(st, stock_packet(0x8d, 199998, bytes(5108)), 10.009)
                feed(st, stock_packet(0x8f, 199998, b"3"), 10.011)
                flags = {"fid": 0x8d, "error": 0xcc}.get(case, 0x8c)
                fourth = stock_packet(flags, 266664 + (3000 if case == "stamp" else 0),
                                      bytes(5107 if case == "short" else 5108))
                with self.assertRaises(RuntimeError):
                    feed(st, fourth, 10.016)
                    feed(st, stock_packet(0x8e, 266664, b"4"), 10.022)
                    if case == "deadline":
                        feed(st, stock_packet(0x8d, 266664), 10.+PERIOD)
                    elif case == "fifth":
                        feed(st, stock_packet(0x8d, 333330, bytes(5108)), 10.023)
                self.assertEqual((len(out), st.resyncs), (2, 0))

    def test_rc1_late_idle_resync_requires_exact_timestamp(self):
        for stamp in (133332, 133333):
            out = []
            st = self.held_pair(out, .005, raw=True)
            st.delivered = 60
            if stamp == 133332:
                feed(st, stock_packet(0x8d, stamp), 10.03)
                self.assertEqual((out[-1], st.resyncs), (b"second", 1))
            else:
                with self.assertRaises(s.TimingError):
                    feed(st, stock_packet(0x8d, stamp), 10.03)
                self.assertEqual((len(out), st.resyncs), (2, 0))

    def test_invalid_third_or_fourth_frame_never_releases_either_held_frame(self):
        eof = stock_packet(0x8f, 199998, b"tail")
        idle = stock_packet(0x8c, 199998)
        for reads in [
                [(.015, b"")], [(.015, idle)], [(.015, stock_packet(0x8f, 199998))],
                [(.015, stock_packet(0x8e, 199998, b"x"))],
                [(.015, stock_packet(0x8f, 199999, b"x"))],
                [(.015, stock_packet(0xcf, 199998, b"x"))],
                [(.034, eof)], [(.031, eof), (.034, idle)], [(.015, eof), (.022, idle)],
                [(.015, eof), (.016, b"\x02\x00")],
                [(.015, eof), (.016, stock_packet(0x8c, 266664, bytes(5108)))]]:
            with self.subTest(age=reads[-1][0], header=reads[-1][1][:6]):
                output = []
                st = self.held_pair(output, .00547)
                feed(st, stock_packet(0x8d, 199998, bytes(5108)), 10.01009)
                with self.assertRaises(RuntimeError):
                    for age, packet in reads:
                        feed(st, packet, 10.+age)
                self.assertEqual((len(output), st.confirmed_pairs, st.confirmed_triples), (2, 0, 0))

    def test_ambiguous_second_queued_boundary_is_never_published(self):
        st = s.Stream(5120, PERIOD, Mock(), continuous=True)
        feed(st, uvc(0), 10)
        feed(st, uvc(1), 10.001)
        feed(st, stock_packet(140, 133332, bytes(5108)), 10.002)
        feed(st, stock_packet(141, 133332), 10.003)
        with self.assertRaisesRegex(s.TimingError, "Ambiguous boundary"):
            feed(st, stock_packet(143, 199998, b"next"), 10.005)
        self.assertEqual(st.delivered, 2)

    def test_two_rapid_frames_recover_after_isolated_late_read(self):
        for number, span, skew in [(752347, .0192, -.0106), (17830, .0115, -.0151)]:
            with self.subTest(frame=number):
                frames = []
                st = s.Stream(5120, PERIOD, frames.append, continuous=True)
                st.counts.frames = number - 4
                last = 3 * .066666 + skew
                for i, offset in enumerate((0, last-span, last-span+.003, last)):
                    feed(st, uvc(number-4+i), 10+offset)
                    if i == 0:
                        feed(st, b"\x02\x00", 10.0001)
                self.assertEqual((st.late, st.queued, st.delivered), (1, 2, 3))
                feed(st, b"\x02\x00", 10+last+.003)
                self.assertFalse(st.counts.check_queue)
                self.assertEqual(st.confirmed_pairs, 1)
                feed(st, uvc(number), 10+4*PERIOD)
                self.assertEqual([s.HEADER.unpack_from(r)[1] for r in frames],
                                 list(range(number-3, number+2)))

    def rc1_early_pair(self, output, last=3023):
        # RC1 option 4 at frame 3023. Reconstruct frame starts from PTS and
        # skew. Empty-header times and the split EOF at 3021 are synthetic.
        st = s.Stream(5120, PERIOD, output.append, continuous=True)
        st.counts.frames = 3014
        feed(st, uvc(3015), 10.)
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
        self.assertAlmostEqual(sum(row[0] for row in list(st.frame_times)[-2:]), 36.3, delta=.1)
        pause = feed(st, stock_packet(0x8c, 3023*66666), when+.001)
        self.assertAlmostEqual(pause, PERIOD-.003)
        self.assertFalse(st.counts.check_queue)
        self.assertEqual(st.confirmed_pairs, 1)
        self.assertEqual(s.HEADER.unpack_from(output[-1])[-1], when)
        # Next frame resumes the normal schedule after an idle interval.
        for number in range(3024, 3050):
            start = 10 + (number-3015)*.066666 - .004
            feed(st, b"\x02\x00", start-.001)
            feed(st, uvc(number), start)
        # Count both the initial gap and the 114.6 ms gap after the pair.
        self.assertEqual(st.late, 2)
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

    def test_bounded_reader_keeps_every_eighth_frame_check(self):
        for i in range(32):
            now = 10+i*PERIOD
            pause = feed(self.stream, uvc(i), now)
            self.assertEqual(self.stream.counts.check_queue, (i+1) % 8 == 0)
            if self.stream.counts.check_queue:
                self.assertEqual(pause, 0)
                pause = feed(self.stream, b"\x02\x00", now+.0001)
            self.assertGreater(pause, 0)
        self.assertEqual(self.stream.counts.checks, 4)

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
        self.assertEqual(st.late, 1)
        self.assertEqual([s.HEADER.unpack_from(item)[1] for item in frames], [1, 2, 3, 4])
        self.assertAlmostEqual(st.counts.max_gap, .125)
        feed(st, uvc(4), 10.2667)
        self.assertEqual(st.delivered, 5)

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
        self.assertFalse(st.pending_boundary)
        self.assertTrue(st.counts.check_queue)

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
    def test_decode_single_packet_queue_with_real_h264(self):
        from fractions import Fraction
        enc = av.CodecContext.create("libx264", "w")
        enc.width, enc.height, enc.pix_fmt = 1920, 1080, "yuv420p"
        enc.time_base = Fraction(1, 15)
        enc.options = {"preset": "ultrafast", "tune": "zerolatency", "threads": "1"}
        frame = av.VideoFrame.from_ndarray(np.full((1620, 1920), 128, dtype=np.uint8),
                                           format="yuv420p")
        self.stream = s.Stream(5120, PERIOD, self.output.write, continuous=True)
        for i, now in enumerate((9.85, 9.98, 10., 10.00131)):
            frame.pts = i
            packet, = enc.encode(frame)
            data = bytes(packet)
            if i == 3:
                self.assertLessEqual(len(data), 470)
                data += b"\0\0\0\1\x0c" + b"\xff"*(470-len(data)) + b"\x80"
            for off in range(0, len(data), 5108):
                flags = (0x8e if off+5108 >= len(data) else 0x8c) | (i % 2)
                feed(self.stream, stock_packet(flags, i*66666, data[off:off+5108]), now)
        self.assertEqual(self.stream.delivered, 2)
        feed(self.stream, stock_packet(0x8c, 199998), 10.003)
        self.assertEqual(self.stream.confirmed_triples, 1)
        self.output.write(s.HEADER.pack(b"K2CE", 4, 0, 0, 0, 0))
        self.output.seek(0)
        self.assertEqual(d.decode(self.output)["decoded"], 4)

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
        self.assertEqual(self.stream.counts.checks,count)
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
                reconcile.assert_called_once_with({456: 1234}, resume=True)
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

    def test_idle_allows_manual_heating_but_blocks_motion_print_pause_and_unready(self):
        import json
        status = dict(webhooks=dict(state="ready"), print_stats=dict(state="complete"),
                      idle_timeout=dict(state="Ready"),motor_control=dict(motor_ready=True),
                      pause_resume=dict(is_paused=False),virtual_sdcard=dict(is_active=False),
                      extruder=dict(target=210), heater_bed=dict(target=60))
        status["heater_generic chamber_heater"] = dict(target=45)
        def fake(*args, **kwargs):
            return BytesIO(json.dumps({"result":{"status":status}}).encode())
        with patch.object(s.p,"urlopen",fake):
            s.p.idle()
            for obj,key,value in [("idle_timeout","state","Printing"),("print_stats","state","printing"),
                                  ("motor_control","motor_ready",False),("print_stats","state","paused"),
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
                    input=b"4\n1\ny\n2\n2\n4\n3\nn\n3\ny\n0\n0\n" if plus else b"12\n0\n",
                    env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(), CARTO=carto, K2_PRINTER_MODEL=model),
                    capture_output=True,timeout=12)
                proc.stdout = proc.stdout.decode()
                self.assertEqual(proc.returncode,0,(proc.stdout,proc.stderr))
                self.assertEqual("4 Stock Chamber Camera Optimization" in proc.stdout,plus)
                self.assertEqual(proc.stdout.count("ACTION diagnostics"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION trial"), 0)
                self.assertEqual(proc.stdout.count("ACTION install"), int(plus))
                self.assertEqual(proc.stdout.count("MARK stock-chamber-camera"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION remove"), int(plus))
                self.assertEqual(proc.stdout.count("ACTION performance"), 2*int(plus))


if __name__ == "__main__":
    unittest.main()
