import asyncio
import struct
import sys
from dataclasses import dataclass
from enum import IntEnum

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from PIL import Image, ImageDraw, ImageFont, ImageOps

SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
TX = "0000fff1-0000-1000-8000-00805f9b34fb"
RX = "0000fff4-0000-1000-8000-00805f9b34fb"
WIDTH = 384
ROW_BYTES = WIDTH // 8
CUT_FEED = 120


class PrinterError(RuntimeError):
    """The printer did not accept or complete an operation."""


class Density(IntEnum):
    LIGHT = 19
    NORMAL = 27
    DARK = 39


@dataclass(frozen=True)
class Status:
    width_mm: int
    width_dots: int
    state: int
    flags: tuple[int, ...]
    raw: bytes

    @property
    def idle(self) -> bool:
        return self.state == 0

    @property
    def overheated(self) -> bool:
        return self.flags[1] == 1


async def discover(timeout: float = 6) -> list[BLEDevice]:
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    return [
        device
        for device, advertisement in devices.values()
        if (advertisement.local_name or device.name or "").upper().startswith(("9520#", "WP9520"))
    ]


def _raster(image: Image.Image, dither: bool) -> bytes:
    image = ImageOps.exif_transpose(image).convert("RGBA")
    background = Image.new("RGBA", image.size, "white")
    background.alpha_composite(image)
    background.thumbnail((WIDTH, 65535), Image.Resampling.LANCZOS)
    gray = background.convert("L")
    # Pillow packs mode 1 MSB-first. Inversion makes its set bits print black.
    ink = ImageOps.invert(gray)
    if dither:
        mask = ink.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    else:
        mask = ink.point(lambda value: 255 if value > 127 else 0, mode="1")
    bounds = mask.getbbox()
    if bounds is None:
        raise ValueError("The image has no printable pixels")
    page = Image.new("1", (WIDTH, bounds[3]))
    page.paste(mask, ((WIDTH - mask.width) // 2, 0))
    return page.tobytes()


class Printer:
    """One asynchronous BLE connection to a 384-dot WP9520."""

    def __init__(self, device: BLEDevice | str, *, timeout: float = 6):
        self._client = BleakClient(device, timeout=timeout)
        self._timeout = timeout
        self._packets: asyncio.Queue[bytes] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._tx = None

    async def __aenter__(self) -> "Printer":
        await self._client.connect()
        try:
            service = self._client.services.get_service(SERVICE)
            tx = service.get_characteristic(TX) if service else None
            rx = service.get_characteristic(RX) if service else None
            if tx is None or rx is None:
                raise PrinterError("WP9520 BLE service or characteristics are missing")
            await self._client.start_notify(rx, self._on_packet)
            self._tx = tx
            self._clear_packets()
        except BaseException:
            await self._client.disconnect()
            raise
        return self

    async def __aexit__(self, *exc_info) -> None:
        self._tx = None
        await self._client.disconnect()

    def _on_packet(self, _characteristic, data: bytearray) -> None:
        self._packets.put_nowait(bytes(data))

    def _clear_packets(self) -> None:
        while not self._packets.empty():
            self._packets.get_nowait()

    async def _send(self, packet: bytes) -> None:
        if self._tx is None or not self._client.is_connected:
            raise PrinterError("Connect with 'async with Printer(...)' first")
        # A GATT response gives raster writes backpressure across BLE backends.
        response = packet[0] == 3 and "write" in self._tx.properties
        await self._client.write_gatt_char(self._tx, packet, response=response)

    async def _receive(self, *opcodes: int, timeout: float | None = None) -> bytes:
        async def matching_packet() -> bytes:
            while True:
                packet = await self._packets.get()
                if packet and packet[0] in opcodes:
                    return packet

        try:
            return await asyncio.wait_for(matching_packet(), self._timeout if timeout is None else timeout)
        except asyncio.TimeoutError as exc:
            expected = ", ".join(f"{opcode:02X}" for opcode in opcodes)
            raise PrinterError(f"No printer reply ({expected})") from exc

    async def _status(self) -> Status:
        await self._send(b"\x01")
        reply = await self._receive(0x01)
        if len(reply) < 10:
            raise PrinterError(f"Truncated status: {reply.hex(' ')}")
        width_mm, width_dots, state = struct.unpack_from("<HHB", reply, 1)
        return Status(width_mm, width_dots, state, tuple(reply[6:10]), reply)

    async def status(self) -> Status:
        async with self._lock:
            return await self._status()

    async def print_text(
        self, text: str, *, font: str | None = None, font_size: int = 28,
        density: Density = Density.DARK, feed_rows: int = CUT_FEED,
    ) -> None:
        if not text.strip() or font_size <= 0:
            raise ValueError("Provide text and a positive font size")
        if font is None and sys.platform == "win32":
            font = "arial.ttf"
        face = ImageFont.truetype(font, font_size) if font else ImageFont.load_default(size=font_size)
        draw = ImageDraw.Draw(Image.new("L", (1, 1)))
        left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=face)
        image = Image.new("L", (right - left + 24, bottom - top + 8), 255)
        ImageDraw.Draw(image).multiline_text((12 - left, 8 - top), text, fill=0, font=face)
        await self.print_image(image, density=density, feed_rows=feed_rows)

    async def print_image(
        self, image: Image.Image, *, density: Density = Density.DARK,
        feed_rows: int = CUT_FEED, dither: bool = False,
    ) -> None:
        await self.print_raster(
            _raster(image, dither), density=density, feed_rows=feed_rows,
        )

    async def print_raster(
        self, raster: bytes, *, density: Density = Density.DARK, feed_rows: int = CUT_FEED,
    ) -> None:
        """Print MSB-first raster rows of 48 bytes each on continuous media."""
        density = Density(density)
        raster = bytes(raster)
        if not raster or len(raster) % ROW_BYTES or not 0 <= feed_rows <= 65534:
            raise ValueError("Provide complete 48-byte rows and valid blank feed")
        height = len(raster) // ROW_BYTES + feed_rows
        if height > 65535:
            raise ValueError("The job exceeds the 65535-row protocol limit")
        raster += bytes(feed_rows * ROW_BYTES)

        async with self._lock:
            status = await self._status()
            if status.width_dots != WIDTH or not status.idle or any(status.flags):
                raise PrinterError(f"Printer is not ready: {status}")
            self._clear_packets()
            await self._send(b"\x04")
            await self._receive(0x04)
            await asyncio.sleep(0.3)
            await self._send(struct.pack("<BHHBBB", 2, height, 0, 0, 1, density))
            await self._send_rows(raster, height)
            await asyncio.sleep(1.8)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 9
            cooling_deadline = None
            while loop.time() < deadline:
                status = await self._status()
                if any(status.flags[:1] + status.flags[2:]):
                    raise PrinterError(f"Printer reported an error: {status}")
                if status.overheated:
                    if cooling_deadline is None:
                        cooling_deadline = loop.time() + 90
                    deadline = cooling_deadline
                elif status.idle:
                    return
                await asyncio.sleep(0.75)
            if status.overheated:
                raise PrinterError("Printer did not cool down")
            raise PrinterError("Printer did not return to idle")

    async def _send_rows(self, raster: bytes, height: int) -> None:
        row = 0
        paused = True
        cooling_deadline = None
        furthest_row = 0
        retries = 0
        last_reply = b""
        opcodes = (0xA5, 0xA4, 0xA7, 0xA8, 0xD1, 0xD2)
        while True:
            if paused or cooling_deadline is not None or row == height or not self._packets.empty():
                try:
                    if cooling_deadline is not None:
                        remaining = cooling_deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            raise PrinterError("Printer did not cool down")
                        packet = await self._receive(*opcodes, timeout=remaining)
                    elif row == height:
                        packet = await asyncio.wait_for(self._packets.get(), 0.5)
                    elif paused:
                        packet = await self._receive(*opcodes)
                    else:
                        packet = self._packets.get_nowait()
                except asyncio.TimeoutError:
                    return
                except PrinterError as exc:
                    raise PrinterError(
                        f"{exc} at raster row {row}; last reply: {last_reply.hex(' ')}"
                    ) from exc
                if not packet or packet[0] not in opcodes:
                    continue
                last_reply = packet
                if packet[0] == 0xA5 and len(packet) >= 6:
                    ready, offset = struct.unpack_from("<HH", packet, 1)
                    row, paused = offset, ready == 0
                elif packet[0] == 0xA4 and len(packet) >= 4:
                    row = struct.unpack_from("<H", packet, 1)[0]
                    paused = False
                    await asyncio.sleep(0.1)
                elif packet[0] == 0xA7:
                    paused = True
                elif packet[0] == 0xA8:
                    paused = False
                elif packet[0] == 0xD2 and len(packet) >= 2 and packet[1] in (0, 1):
                    if packet[1] == 1:
                        if cooling_deadline is None:
                            cooling_deadline = asyncio.get_running_loop().time() + 90
                    else:
                        cooling_deadline = None
                        paused = False
                else:
                    raise PrinterError(f"Unexpected print reply: {packet.hex(' ')}")
                if row > furthest_row:
                    raise PrinterError(f"Unexpected raster offset: {row}")
                if row < furthest_row:
                    retries += 1
                    if retries > 3:
                        raise PrinterError(f"Repeated retransmission at raster row {row}")
            if row < height and not paused and cooling_deadline is None and self._packets.empty():
                if row % 500 == 0:
                    # Match iLabel's initial and periodic BLE pacing.
                    await asyncio.sleep(2)
                    if not self._packets.empty():
                        continue
                offset = row * ROW_BYTES
                await self._send(struct.pack("<BHB", 3, row, 1) + raster[offset:offset + ROW_BYTES])
                row += 1
                if row > furthest_row:
                    furthest_row = row
                    retries = 0
