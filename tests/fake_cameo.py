"""A Cameo that can be switched off, behind the real transports' library calls: bleak's scanner and
client for ``BleTransport``, libusb's context and handle for ``UsbTransport``. The transports and
everything above them run as they do on the machine; only bleak and libusb are stood in for.

The machine answers as the dry run's stand-in does (``driver.DRY_ANSWERS``) and, like the real one,
says "moving" after each piece of a cut and then "ready". ``late`` makes it answer "ready" once before
it starts on a piece, as the machine did 7 times in 2138 pieces up to 2026-12-13."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from types import SimpleNamespace

import usb1
from bleak.exc import BleakError

from mtgproxy.cameo import driver
from mtgproxy.cameo.transport import BleTransport

STATUS = b"\x1b\x05"


class Off(Exception):
    """The Cameo went off as this arrived."""


class Cameo:
    def __init__(
        self,
        off_at: int | None = None,
        late: bool = False,
        loaded: bool = True,
        off_on: bytes | None = None,
        unload_at: int | None = None,
    ):
        self.on = True
        self.off_at = off_at  # the piece of a cut it goes off at, as it arrives
        self.off_on = off_on  # a command it goes off at, as it arrives (b"TB123": during the scan)
        self.unload_at = unload_at  # the piece of a cut during which the mat comes out
        self.late = late
        self.loaded = loaded
        self.pieces: list[bytes] = []  # every piece of a cut that arrived
        self.finished: list[bytes] = []  # the pieces it has cut through, in order
        self.pending: bytes | None = None  # a piece it holds and hasn't started
        self.running: bytes | None = None  # the piece it is cutting
        self.overlaps = 0  # pieces that arrived while one still waited unstarted
        self.answers = dict(driver.DRY_ANSWERS)

    def switch_off(self) -> None:
        self.on, self.pending, self.running, self.loaded = False, None, None, False

    def switch_on(self) -> None:
        self.on = True  # the mat comes out at power-off: it has to be loaded again

    def take(self, data: bytes) -> list[bytes]:
        """What the machine answers to ``data``. Off raises Off."""
        if not self.on:
            raise Off
        if self.off_on is not None and self.off_on in data:
            self.off_on = None
            self.switch_off()
            raise Off
        if b"D" in data and data[:1] in (b"M", b"D"):  # a piece of a cut
            if self.off_at is not None and len(self.pieces) + 1 >= self.off_at:
                self.switch_off()
                raise Off
            self.pieces.append(data)
            if self.pending is not None or self.running is not None:
                self.overlaps += 1
            if self.unload_at is not None and len(self.pieces) >= self.unload_at:
                self.unload_at, self.loaded = None, False  # out mid-piece: it isn't cut
                return []
            if self.late:
                self.pending = data
            else:
                self.running = data
        out = []
        for cmd in data.split(b"\x03"):
            if cmd.startswith(STATUS):
                out.append(self._status())
                continue
            for prefix, reply in self.answers.items():
                if prefix != STATUS and cmd.startswith(prefix):
                    out.append(reply)
                    break
        return out

    def _status(self) -> bytes:
        if self.running is not None:  # one poll sees it cutting, the next sees it done
            self.finished.append(self.running)
            self.running = None
            return b"1\x03"
        if self.pending is not None:  # "ready" once, then it starts
            self.running, self.pending = self.pending, None
            return b"0\x03"
        return b"0\x03" if self.loaded else b"2\x03"


# --- Bluetooth: bleak's scanner and client -------------------------------------------------------
class BleakStandIn:
    """bleak's BleakScanner and BleakClient as BleTransport uses them, wired to ``cameo``: found by
    name while it is on; what is written to its WRITE characteristic goes to it and its answers come
    back as READ notifications. When it goes off, the write raises bleak's "disconnected" and the link
    calls its disconnected callback, as bleak does; a write after that raises "Service Discovery has not
    been performed yet", bleak's error on a client whose link is gone."""

    def __init__(self, cameo: Cameo):
        self.cameo = cameo
        self.connects = 0
        stand_in = self

        class Scanner:
            @staticmethod
            async def find_device_by_filter(match, timeout):
                await asyncio.sleep(0)
                if not cameo.on:
                    return None
                dev = SimpleNamespace(name="CAMEO 5 ALPHA", address="AA:BB")
                return dev if match(dev, SimpleNamespace(local_name="CAMEO 5 ALPHA")) else None

        class Client:
            def __init__(self, dev, disconnected_callback):
                self.gone = disconnected_callback
                self.is_connected = False
                self.mtu_size = 185
                self.notify = {}
                self.services = SimpleNamespace(get_service=lambda uuid: object())

            async def connect(self):
                stand_in.connects += 1
                self.is_connected = True

            async def start_notify(self, char, callback):
                self.notify[char] = callback

            async def write_gatt_char(self, char, data, response=True):
                if not self.is_connected:
                    raise BleakError("Service Discovery has not been performed yet")
                if char != BleTransport.WRITE:
                    return
                try:
                    replies = cameo.take(bytes(data))
                except Off:
                    self.is_connected = False
                    self.gone(self)
                    raise BleakError("disconnected") from None
                for r in replies:
                    self.notify[BleTransport.READ](None, bytearray(r))

            async def disconnect(self):
                self.is_connected = False

        self.Scanner, self.Client = Scanner, Client

    def install(self, monkeypatch) -> BleakStandIn:
        import bleak

        monkeypatch.setattr(bleak, "BleakScanner", self.Scanner)
        monkeypatch.setattr(bleak, "BleakClient", self.Client)
        monkeypatch.setattr(BleTransport, "SETTLE_S", 0.0)
        return self


# --- USB: libusb's context and device handle -----------------------------------------------------
class UsbStandIn:
    """libusb's context and device handle as UsbTransport uses them, wired to ``cameo``: no device
    while it is off; a write to a device that went off raises LIBUSB_ERROR_NO_DEVICE, and so do the
    reader thread's reads and releasing the interface, as libusb does."""

    def __init__(self, cameo: Cameo):
        self.cameo = cameo

        class Handle:
            def __init__(self):
                self.replies: deque[bytes] = deque()
                self.gone = False

            def claimInterface(self, n):
                pass

            def bulkWrite(self, ep, data, timeout=0):
                if self.gone:
                    raise usb1.USBErrorNoDevice()
                try:
                    self.replies.extend(cameo.take(bytes(data)))
                except Off:
                    self.gone = True
                    raise usb1.USBErrorNoDevice() from None

            def bulkRead(self, ep, size, timeout=0):
                if self.replies:
                    return self.replies.popleft()
                if self.gone:
                    raise usb1.USBErrorNoDevice()
                time.sleep(0.002)
                raise usb1.USBErrorTimeout()

            def releaseInterface(self, n):
                if self.gone:
                    raise usb1.USBErrorNoDevice()

            def close(self):
                pass

        class Context:
            def openByVendorIDAndProductID(self, vid, pid):
                return Handle() if cameo.on else None

            def close(self):
                pass

        self.Context = Context

    def install(self, monkeypatch) -> UsbStandIn:
        monkeypatch.setattr(usb1, "USBContext", self.Context)
        return self
