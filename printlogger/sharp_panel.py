"""Sharp remote panel. Only the Twisted thread touches the VNC transport."""
import threading
import time

from twisted.internet import reactor
from vncdotool import client
from vncdotool.const import Encoding
from vncdotool.cursor import CursorMode
from vncdotool.pixelformat import PIXEL_FORMATS


def display_visible(image):
    # The MX-M356NV can draw the surrounding hardware keys long before
    # activating the LCD. Never treat the bezel as evidence of a session.
    if image.size != (840, 670):
        return False
    low, high = image.crop((60, 120, 550, 420)).convert("L").getextrema()
    return high - low >= 45


class _PanelClient(client.VNCDoToolClient):
    def vncRequestPassword(self):
        self.factory.status("Waiting for login. Approve remote operation on the copier if prompted.")
        try:
            super().vncRequestPassword()
        finally:
            self.factory.password = None

    def commitUpdate(self, rectangles=None):
        # Some panels split the first screen across several updates. Display each
        # one as it arrives instead of blocking on a full-screen capture.
        if self.factory.ended:
            return
        if rectangles and self.screen is not None:
            self.factory.frame(self.screen)
        if self.factory.refresh is not None:
            self.factory.refresh.cancel()
        delay = .4 if self.factory.viewing else 1.5
        self.factory.refresh = reactor.callLater(delay, self.request_update)

    def request_update(self):
        self.factory.refresh = None
        self.framebufferUpdateRequest(incremental=self.factory.viewing)
        # An unanswered request never reaches commitUpdate. Retry until the
        # first visible image, then let the copier signal changes when idle.
        if not self.factory.viewing:
            self.factory.refresh = reactor.callLater(4, self.request_update)


class PanelConnection(client.VNCDoToolFactory):
    protocol = _PanelClient
    # Explicitly send SetPixelFormat even when ServerInit advertises this
    # same format. These are the settings verified on the MX-M356NV.
    pixel_format = PIXEL_FORMATS["bgrx8888"]
    encodings = [Encoding.HEXTILE, Encoding.RAW]
    cursor = CursorMode.SERVER
    pseudodesktop = qemu_extended_key = last_rect = False

    def __init__(self, host, password, events, *, require_display=False):
        super().__init__()
        self.host = self.tls_hostname = host
        self.password = password
        self.events = events
        self.require_display = require_display
        self.last_display = None
        self.connector = self.panel = None
        self.deadline = self.refresh = None
        self.viewing = self.ended = self.blank = False
        self.received_display = self.interrupted = False

    def start(self):
        # Keep one reactor for the app lifetime. Each login has a new factory.
        if not reactor.running:
            threading.Thread(target=reactor.run, kwargs={"installSignalHandlers": False},
                             daemon=True).start()
        reactor.callFromThread(self._connect)

    def disconnect(self):
        reactor.callFromThread(self._close, "Disconnected.")

    def tap(self, x, y):
        reactor.callFromThread(self._tap, x, y)

    def tap_if_unchanged(self, frame, x, y, deadline, cancelled):
        """Discard a queued logout if even one pixel changed during recognition."""
        def checked():
            if (self.viewing and not self.ended and self.panel.screen is not None and
                    self.panel.screen.size == frame.size and self.panel.screen.tobytes() == frame.tobytes()
                    and not cancelled.is_set() and time.monotonic() < deadline):
                self._tap(x, y)
                self.events.put(("tap", True))
            elif not self.ended:
                self.events.put(("tap", False))
        reactor.callFromThread(checked)

    def _tap(self, x, y):
        if self.viewing and not self.ended:
            self.panel.mouseMove(x, y)
            self.panel.mousePress(1)

    def _connect(self):
        self.deadline = reactor.callLater(60, self._close,
            "Login timed out. Approve remote operation on the copier when prompted.")
        self.connector = reactor.connectTCP(self.host, 5900, self, timeout=10)

    def _close(self, message):
        self._end(message)
        if self.connector:
            self.connector.disconnect()

    def _end(self, message):
        # Both the VNC protocol and the TCP connector report a lost connection.
        if self.ended:
            return
        self.ended = True
        self.password = self.panel = None
        self.last_display = None
        for timer in (self.deadline, self.refresh):
            if timer and timer.active():
                timer.cancel()
        self.events.put(("end", message))

    def status(self, message):
        if not self.ended:
            self.events.put(("status", message))

    def clientConnectionMade(self, protocol):
        if self.ended:
            return
        self.password = None
        self.panel = protocol
        self.deadline.cancel()
        self.deadline = reactor.callLater(60, self._close,
            "No panel image after login. Wake the copier and reconnect.")
        self.status("Login accepted. Waiting for the first panel image…")
        protocol.request_update()

    def frame(self, image):
        if self.require_display and not display_visible(image):
            self.last_display = None
            if self.viewing:
                self.viewing = False
                self.deadline = reactor.callLater(60, self._close, "The Sharp display stayed blank.")
            if not self.blank:
                self.blank = True
                self.events.put(("blank", "Wake the Sharp. The remote touchscreen is blank."
                                 if image.size == (840, 670) else "Unexpected panel dimensions."))
            return
        if not self.viewing:
            # A black startup image can precede approval or wake-up. Keep
            # requesting full frames until the panel is actually visible.
            if image.getbbox() is None:
                if not self.blank:
                    self.status("The copier sent a blank image. Wake the panel and approve access if prompted.")
                    self.blank = True
                return
            self.deadline.cancel()
            self.blank = False
            self.viewing = True
            self.received_display = True
        if self.require_display:
            # Identical VNC repaints must not restart the OCR quiet period.
            if self.last_display is not None and image == self.last_display:
                return
            self.last_display = image.copy()
            self.events.put(("frame", self.last_display))
        else:
            self.events.put(("frame", image.copy()))

    def clientConnectionFailed(self, connector, reason):
        if reason.check(client.AuthenticationError):
            self._end("Login rejected. Check the VNC password and remote operation approval on the copier.")
        elif reason.check(client.ProtocolError):
            self.interrupted = self.received_display
            self._end("VNC protocol error. Check remote operation settings and close other viewers.")
        else:
            self._end(f"Cannot connect to {self.host}:5900. Check the office network and remote operation settings.")

    def clientConnectionLost(self, connector, reason):
        if not self.ended:
            self.interrupted = self.received_display
        if self.viewing:
            self._end("The copier closed the connection. Select Connect to reopen the panel.")
        elif self.panel:
            self._end("Disconnected after login, before the first image. Close other viewers and check the copier.")
        else:
            self._end("Disconnected during login. Check the VNC password and approve access on the copier.")
