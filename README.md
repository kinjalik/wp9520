# WP9520

Асинхронная Python-библиотека и CLI для прямой печати на VSON WP9520 по Bluetooth LE. Использует Bleak для подключения и Pillow для растеризации. Нужен Python 3.10 или новее.

## Установка и запуск

```powershell
python -m pip install .
wp9520 scan
wp9520 status
wp9520 text "Привет, WP9520!"
wp9520 image label.png --density normal --dither
```

Для выбора конкретного принтера укажи адрес перед подкомандой, например `wp9520 --address AA:BB:CC:DD:EE:FF status`. Для текста можно задать шрифт через `--font`. На Windows используется Arial. На других системах для кириллицы укажи файл шрифта с поддержкой кириллицы.

## Из Python

```python
import asyncio

from PIL import Image
from wp9520 import Density, Printer, discover


async def main():
    devices = await discover()
    if len(devices) != 1:
        raise RuntimeError(f"Ожидался один WP9520, найдено {len(devices)}")

    async with Printer(devices[0]) as printer:
        print(await printer.status())
        await printer.print_text("WP9520", density=Density.DARK)
        with Image.open("label.png") as image:
            await printer.print_image(image, dither=True)


asyncio.run(main())
```

Библиотека рассчитана на сплошную термоленту и головку шириной 384 точки. Плотности `LIGHT`, `NORMAL` и `DARK` соответствуют значениям 19, 27 и 39. Для текста и изображений по умолчанию добавляется 120 пустых строк после последней чёрной точки, или 15 мм. Протяжку можно задать через `feed_rows` или `--feed`. Для готового однобитного растра есть метод `print_raster()`, принимающий по 48 байт на строку со старшим битом слева и единицей для чёрной точки.

Перед подключением закрой iLabel, если телефон уже подключён к принтеру. Команды CLI обращаются к устройству напрямую через BLE.

## Выпуск на PyPI

Перед первым релизом создай [pending Trusted Publisher](https://pypi.org/manage/account/publishing/) для проекта `wp9520`. Укажи владельца `kinjalik`, репозиторий `wp9520`, workflow `publish.yml` и окружение `pypi`.

GitHub Actions собирает и проверяет wheel и sdist при обновлении `main` и в pull request. Публикация запускается при отправке тега, совпадающего с версией в `pyproject.toml`.

```sh
git tag v0.1.0
git push origin v0.1.0
```

После выпуска пакет устанавливается командой `python -m pip install wp9520`.
