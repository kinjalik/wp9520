import argparse
import asyncio

from bleak.exc import BleakError
from PIL import Image

from .printer import CUT_FEED, Density, Printer, PrinterError, discover


async def _run(args: argparse.Namespace) -> None:
    if args.command == "scan":
        for device in await discover():
            print(f"{device.address}\t{device.name or 'WP9520'}")
        return

    address = args.address
    if address is None:
        devices = await discover()
        if len(devices) != 1:
            raise PrinterError(f"Found {len(devices)} printers. Run scan and specify --address.")
        address = devices[0]

    async with Printer(address) as printer:
        if args.command == "status":
            status = await printer.status()
            print(f"{status.width_mm} mm / {status.width_dots} dots, state={status.state}, flags={status.flags}")
            print(status.raw.hex(" "))
            return
        density = Density[args.density.upper()]
        if args.command == "text":
            await printer.print_text(args.text, font=args.font, font_size=args.size, density=density, feed_rows=args.feed)
        else:
            with Image.open(args.path) as image:
                await printer.print_image(image, density=density, feed_rows=args.feed, dither=args.dither)


def main() -> None:
    parser = argparse.ArgumentParser(description="Print on a WP9520 over Bluetooth LE")
    parser.add_argument("--address", help="BLE address or platform-specific device ID")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("scan", help="Discover nearby WP9520 printers")
    subcommands.add_parser("status", help="Read printer status")
    text = subcommands.add_parser("text", help="Print text")
    text.add_argument("text")
    text.add_argument("--font", help="Path to a TrueType font")
    text.add_argument("--size", type=int, default=28, help="Font size in dots")
    image = subcommands.add_parser("image", help="Print an image")
    image.add_argument("path")
    image.add_argument("--dither", action="store_true", help="Dither grayscale images")
    for subcommand in (text, image):
        subcommand.add_argument("--density", choices=("light", "normal", "dark"), default="dark")
        subcommand.add_argument("--feed", type=int, default=CUT_FEED, help="Blank rows after the image")
    try:
        asyncio.run(_run(parser.parse_args()))
    except (PrinterError, BleakError, OSError, ValueError) as exc:
        parser.exit(1, f"wp9520: {exc}\n")


if __name__ == "__main__":
    main()
