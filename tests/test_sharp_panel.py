"""Exercise the actual VNC decoder with a simulated Sharp panel, offline."""
import importlib.util
from pathlib import Path
import queue
import struct
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch


# Build-SharpPanel installs its optional dependencies outside the main venv.
libs = Path(__file__).resolve().parents[1] / "build" / "sharp-libs"
with patch.object(sys, "path", [str(libs), *sys.path]):
    if importlib.util.find_spec("vncdotool") is None:
        raise unittest.SkipTest("Install utilities/requirements-sharp-panel.txt to test the Sharp viewer")
    from twisted.internet.task import Clock
    from twisted.internet.testing import StringTransport
    from printlogger.sharp_panel import PanelConnection


class SharpPanelTest(unittest.TestCase):
    def setUp(self):
        self.events = queue.Queue()
        self.clock = Clock()
        self.clock.running = True
        self.clock.callFromThread = lambda fn, *args: fn(*args)
        self.clock.connectTCP = Mock()
        self.enterContext(patch("printlogger.sharp_panel.reactor", self.clock))
        self.connection = PanelConnection("127.0.0.1", "test", self.events)
        self.connection.start()
        self.client = self.connection.buildProtocol(None)
        self.transport = StringTransport()
        self.client.makeConnection(self.transport)

    def sent(self):
        data = self.transport.value()
        self.transport.clear()
        return data

    def challenge(self):
        self.client.dataReceived(b"RFB 003.008\n")
        self.assertEqual(self.sent(), b"RFB 003.008\n")
        self.client.dataReceived(b"\x01\x02" + bytes(16))
        self.assertEqual(len(self.sent()), 17)
        self.assertEqual(self.events.get_nowait()[0], "status")
        self.assertIsNone(self.connection.password)

    def login(self):
        self.challenge()
        fmt = struct.pack("!BBBBHHHBBBxxx", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
        self.client.dataReceived(struct.pack("!IHH16sI", 0, 840, 670, fmt, 5) + b"Sharp")
        shared = b"\x01"
        # The real Sharp already advertises BGRX. It still needs the viewer
        # to send the explicit format before requesting a screen.
        set_format = struct.pack("!Bxxx16s", 0, fmt)
        hextile_raw = struct.pack("!BxHii", 2, 2, 5, 0)
        full = struct.pack("!BBHHHH", 3, 0, 0, 0, 840, 670)
        self.assertEqual(self.sent(), shared + set_format + hextile_raw + full)
        self.assertIn("Login accepted", self.events.get_nowait()[1])

    def test_partial_frames_idle_and_taps(self):
        self.login()
        self.connection.tap(50, 80)
        self.assertFalse(self.sent())
        rect = struct.pack("!BxHHHHHi", 0, 1, 10, 20, 1, 1, 0)
        self.client.dataReceived(rect + b"\x10\x20")
        self.assertTrue(self.events.empty())
        self.client.dataReceived(b"\x30\x00")
        action, first = self.events.get_nowait()
        self.assertEqual(action, "frame")
        self.assertEqual(first.size, (840, 670))
        self.clock.advance(1)
        self.assertEqual(self.sent(), struct.pack("!BBHHHH", 3, 1, 0, 0, 840, 670))
        self.clock.advance(120)
        self.assertTrue(self.events.empty())
        self.connection.tap(50, 80)
        self.assertEqual(self.sent(), b"".join(struct.pack("!BBHH", 5, mask, 50, 80)
                                               for mask in (0, 1, 0)))
        self.client.dataReceived(rect + b"\x00\x00\xFF\x00")
        self.assertEqual(first.getpixel((10, 20)), (48, 32, 16))
        self.assertEqual(self.events.get_nowait()[1].getpixel((10, 20)), (255, 0, 0))
        self.connection.disconnect()
        self.assertEqual(self.events.get_nowait(), ("end", "Disconnected."))
        self.assertFalse(self.clock.getDelayedCalls())

    def test_conditional_logout_rejects_stale_or_cancelled_frame(self):
        self.login()
        rect = struct.pack("!BxHHHHHi", 0, 1, 10, 20, 1, 1, 0)
        self.client.dataReceived(rect + b"\x10\x20\x30\0")
        frame = self.events.get_nowait()[1]
        self.client.dataReceived(rect + b"\0\0\xff\0")
        latest = self.events.get_nowait()[1]
        cancelled = threading.Event()
        future = time.monotonic() + 5
        self.connection.tap_if_unchanged(frame, 5, 7, future, cancelled)
        self.connection.tap_if_unchanged(latest, 5, 7, 0, cancelled)
        cancelled.set()
        self.connection.tap_if_unchanged(latest, 5, 7, future, cancelled)
        self.assertFalse(self.sent())
        cancelled.clear()
        self.connection.tap_if_unchanged(latest, 5, 7, future, cancelled)
        self.assertTrue(self.sent())
        self.connection.disconnect()

    def test_dark_lcd_with_keypad_keeps_requesting_full_frames(self):
        self.login()
        self.connection.require_display = True
        def pixel(x,y):
            rect = struct.pack("!BxHHHHHi", 0, 1, x, y, 1, 1, 0)
            self.client.dataReceived(rect + b"\xff\xff\xff\0")
        pixel(390,660)
        self.assertFalse(self.connection.viewing)
        self.assertEqual(self.events.get_nowait()[0], "blank")
        self.clock.advance(2)
        self.assertEqual(self.sent(), struct.pack("!BBHHHH",3,0,0,0,840,670))
        pixel(190,205)
        self.assertTrue(self.connection.viewing)
        self.assertEqual(self.events.get_nowait()[0], "frame")
        pixel(190,205)
        self.assertTrue(self.events.empty())
        pixel(191,205)
        self.assertEqual(self.events.get_nowait()[0], "frame")
        self.connection.disconnect()

    def test_rejected_login_shows_one_safe_error(self):
        self.challenge()
        self.client.dataReceived(struct.pack("!II", 1, 6) + b"secret")
        self.client.connectionLost()
        action, message = self.events.get_nowait()
        self.assertEqual(action, "end")
        self.assertIn("Login rejected", message)
        self.assertNotIn("secret", message)
        self.assertTrue(self.events.empty())
        self.assertFalse(self.clock.getDelayedCalls())

    def test_first_request_lost_while_copier_asks_for_approval(self):
        self.login()
        self.clock.advance(5)
        self.assertEqual(self.sent(), struct.pack("!BBHHHH", 3, 0, 0, 0, 840, 670))
        self.client.dataReceived(struct.pack("!BxHHHHHi", 0, 1, 0, 0, 1, 1, 0) + b"\xff\x80\x40\x00")
        self.assertEqual(self.events.get_nowait()[0], "frame")
        self.clock.advance(1)
        self.assertEqual(self.sent(), struct.pack("!BBHHHH", 3, 1, 0, 0, 840, 670))
        self.assertFalse(self.clock.getDelayedCalls())

    def test_blank_startup_image_requests_another_full_frame(self):
        self.login()
        rect = struct.pack("!BxHHHHHi", 0, 1, 0, 0, 840, 670, 0)
        self.client.dataReceived(rect + bytes(840 * 670 * 4))
        self.assertIn("blank image", self.events.get_nowait()[1])
        self.assertFalse(self.connection.viewing)
        self.clock.advance(2)
        self.assertEqual(self.sent(), struct.pack("!BBHHHH", 3, 0, 0, 0, 840, 670))
        self.client.dataReceived(rect + b"\x40\x80\xff\x00" * (840 * 670))
        self.assertEqual(self.events.get_nowait()[0], "frame")
        self.assertTrue(self.connection.viewing)

    def test_drop_before_first_frame_is_immediate(self):
        self.login()
        self.client.connectionLost()
        self.connection.clientConnectionLost(None, None)
        self.assertIn("after login", self.events.get_nowait()[1])
        self.assertTrue(self.events.empty())
        self.assertFalse(self.clock.getDelayedCalls())

    def test_cancel_during_login(self):
        self.connection.disconnect()
        self.clock.connectTCP.return_value.disconnect.assert_called_once()
        self.assertEqual(self.events.get_nowait(), ("end", "Disconnected."))
        self.assertIsNone(self.connection.password)
        self.assertFalse(self.clock.getDelayedCalls())

    def test_timeout_waiting_for_first_image_closes_connection(self):
        self.clock.advance(55)
        self.login()
        self.clock.advance(10)
        self.assertFalse(self.connection.ended)
        self.clock.advance(50)
        self.clock.connectTCP.return_value.disconnect.assert_called_once()
        self.assertIn("No panel image", self.events.get_nowait()[1])
        self.assertFalse(self.clock.getDelayedCalls())
