# WP9520

An asynchronous Python library and command-line tool for printing directly to the VSON WP9520 over Bluetooth LE. It uses Bleak for connectivity and Pillow for rasterization. Requires Python 3.10 or later.

## Installation and usage

```powershell
python -m pip install wp9520
wp9520 scan
wp9520 status
wp9520 text "Hello, WP9520!"
wp9520 image label.png --density normal --dither
```

To install from a local checkout, run `python -m pip install .`. To select a printer, pass its address before the subcommand, as in `wp9520 --address AA:BB:CC:DD:EE:FF status`. Use `--font` to select a font file. The default on Windows is Arial. On other platforms, provide a font file with Cyrillic glyphs when printing Cyrillic text.

## Python API

```python
import asyncio

from PIL import Image
from wp9520 import Density, Printer, discover


async def main():
    devices = await discover()
    if len(devices) != 1:
        raise RuntimeError(f"Expected one WP9520, found {len(devices)}")

    async with Printer(devices[0]) as printer:
        print(await printer.status())
        await printer.print_text("WP9520", density=Density.DARK)
        with Image.open("label.png") as image:
            await printer.print_image(image, dither=True)


asyncio.run(main())
```

The library supports continuous thermal paper and a 384-dot printhead. The `LIGHT`, `NORMAL`, and `DARK` density settings correspond to 19, 27, and 39. By default, text and image jobs feed 120 blank rows (15 mm) after the last black dot. Set `feed_rows` in Python or use `--feed` on the command line to change this. To send a prepared 1-bit image, use `print_raster()` with 48 bytes per row, the most significant bit on the left, and 1 for a black dot.

If your phone is connected to the printer, close iLabel before connecting. The CLI communicates directly with the printer over BLE.

## Publishing to PyPI

The PyPI Trusted Publisher for `wp9520` uses the GitHub owner `kinjalik`, repository `wp9520`, workflow `publish.yml`, and environment `pypi`.

GitHub Actions builds and checks the wheel and source distribution on pushes to `main` and on pull requests. To publish a release, update the version in `pyproject.toml`, commit it, and push the matching tag. For example:

```sh
git tag v0.1.2
git push origin v0.1.2
```
