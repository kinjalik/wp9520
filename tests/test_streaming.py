import struct
import unittest
from unittest.mock import AsyncMock, call, patch

from wp9520.printer import ROW_BYTES, Printer


class RasterStreamingTest(unittest.IsolatedAsyncioTestCase):
    async def test_streams_with_ilabel_pacing_and_obeys_pause(self):
        printer = Printer("95:20:02:65:32:02")
        height = 512
        raster = bytes(range(256)) * (height * ROW_BYTES // 256)
        printer._packets.put_nowait(bytes.fromhex("a5 d6 00 00 00 00"))
        writes = []
        paused = False

        async def send(frame):
            nonlocal paused
            self.assertFalse(paused)
            row = len(writes)
            self.assertEqual(frame[:4], struct.pack("<BHB", 3, row, 1))
            self.assertEqual(frame[4:], raster[row * ROW_BYTES:(row + 1) * ROW_BYTES])
            writes.append(frame)
            if row == 199:
                paused = True
                printer._packets.put_nowait(b"\xa7")
                printer._packets.put_nowait(b"\xa8")

        receive = printer._receive

        async def resume(*opcodes):
            nonlocal paused
            packet = await receive(*opcodes)
            if packet == b"\xa8":
                paused = False
            return packet

        with (
            patch.object(printer, "_send", send),
            patch.object(printer, "_receive", resume),
            patch("wp9520.printer.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            await printer._send_rows(raster, height)

        self.assertEqual(sleep.await_args_list, [call(2), call(2)])
        self.assertEqual(len(writes), height)

    async def test_retransmits_rows_requested_after_last_write(self):
        printer = Printer("95:20:02:65:32:02")
        printer._packets.put_nowait(bytes.fromhex("a5 d6 00 00 00 00"))
        writes = []

        async def send(frame):
            writes.append(struct.unpack_from("<H", frame, 1)[0])
            if writes == [0, 1, 2]:
                printer._packets.put_nowait(bytes.fromhex("a4 01 00 00"))

        with (
            patch.object(printer, "_send", send),
            patch("wp9520.printer.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            await printer._send_rows(bytes(3 * ROW_BYTES), 3)

        self.assertEqual(writes, [0, 1, 2, 1, 2])
        self.assertEqual(sleep.await_args_list, [call(2), call(0.1)])

    async def test_waits_for_cooling_before_sending_more_rows(self):
        printer = Printer("95:20:02:65:32:02")
        printer._packets.put_nowait(bytes.fromhex("a5 d6 00 00 00 00"))
        writes = []
        receive = printer._receive
        cooled = False

        async def send(frame):
            if writes:
                self.assertTrue(cooled)
            writes.append(frame)
            if len(writes) == 1:
                printer._packets.put_nowait(b"\xd2\x01")
                printer._packets.put_nowait(b"\xa8")
                printer._packets.put_nowait(b"\xd2\x00")

        async def monitor(*opcodes, **kwargs):
            nonlocal cooled
            packet = await receive(*opcodes, **kwargs)
            if packet == b"\xd2\x00":
                cooled = True
            return packet

        with (
            patch.object(printer, "_send", send),
            patch.object(printer, "_receive", monitor),
            patch("wp9520.printer.asyncio.sleep", new_callable=AsyncMock),
        ):
            await printer._send_rows(bytes(2 * ROW_BYTES), 2)

        self.assertEqual(len(writes), 2)
