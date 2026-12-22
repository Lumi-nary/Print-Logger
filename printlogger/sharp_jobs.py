"""Local OCR for the eight visible rows on the MX-M356NV Completed screen."""
import csv
import datetime as dt
import hashlib
import re

from PIL import Image, ImageOps

HEADERS = ("Date (DD/MM)", "Time", "Type", "Label / address", "Count pair", "Unit", "Status", "OCR text")

# The MX-M356NV paints the list in fixed 8x16 cells. Each byte is one
# thresholded scan line, MSB first. Unmatched lettering uses Windows OCR.
_CELLS = {bytes.fromhex(bits): ch for ch, bits in {
    "0": "00384482828282828282828282443800",
    "1": "00103050101010101010101010107c00",
    "2": "0038448282020204040810204082fe00",
    "3": "00384482820204380402020282443800",
    "4": "00081818182828284848c8fe08081c00",
    "5": "00fe80808080b8c48202020282443800",
    "6": "003844828280b8c48282828282443800",
    "7": "00fe8282840404040808080808080800",
    "8": "00384482828244384482828282443800",
    "9": "0038448282828282463a020282443800",
    "C": "003a4442808080808080824244380000",
    "E": "00fc4442404048784840404244fc0000",
    "J": "000e0404040404040404c48484780000",
    "K": "00ee4444485050707048484444ee0000",
    "L": "00e04040404040404040404242fe0000",
    "M": "0082c6c6c6aaaaaaaa92929282820000",
    "O": "00384482828282828282828244380000",
    "P": "00f84442424244784040404040e00000",
    "S": "003a4682808060180402828264580000",
    "T": "00fe9292101010101010101010380000",
    "V": "00828282444444442828281010100000",
    "a": "0000000000007804047c84848a720000",
    "b": "00c040404040586442424242a4980000",
    "c": "0000000000003a468280808244380000",
    "d": "000404040404344c848484844a320000",
    "e": "000000000000304884fc808448300000",
    "g": "0000000000023a44444438407c82827c",
    "h": "00c04040404058644444444444ee0000",
    "i": "00003030000030101010101010380000",
    "l": "00301010101010101010101010380000",
    "m": "000000000000ec929292929292920000",
    "n": "000000000000bcc24242424242420000",
    "o": "00000000000038448282828244380000",
    "p": "00000000000098e442424264584040e0",
    "r": "000000000000d8644040404040e00000",
    "s": "000000000000748c80700804c4380000",
    "t": "00002020202078202020202424180000",
    "u": "0000000000008484848484844a320000",
    "y": "000000000000ee4444282810102020c0",
    "z": "000000000000fc840810204084fc0000",
    ":": "00000000001818000000000018180000",
    "/": "02020204040808101020204040808080",
    " ": "00000000000000000000000000000000",
}.items()}
PAGE_UP = (517, 307)
PAGE_DOWN = (517, 361)


def _cells(image, x, y, count):
    strip = image.crop((x, y, x+count*8, y+16)).convert("L").point(lambda p: 255 if p > 150 else 0, "1")
    return "".join(_CELLS.get(strip.crop((j, 0, j+8, 16)).tobytes(), "?")
                   for j in range(0, count*8, 8))


def _counter(image, y):
    for width in (1, 2, 3):
        value = _cells(image, 517 - 4*width, y, width)
        if value.isdecimal():
            return int(value)
    return 0


def completed_page(image, scan):
    """Only allow page turns on the requested, settled Complete list."""
    if image is None or image.size != (840, 670):
        return None
    # Check the active blue tab as well as its caption. Both tabs are visible.
    stripe, x, caption = ((175, 266), 203, "Scan to") if scan else ((45, 139), 65, "Print Job")
    if not all(image.getpixel((x, 118))[2] > 220 and image.getpixel((x, 118))[0] < 60
               for x in stripe):
        return None
    if _cells(image, x, 125, len(caption)) != caption or _cells(image, 566, 225, 8) != "Complete":
        return None
    if not (image.getpixel((557, 193))[0] > 160 and image.getpixel((555, 229))[0] < 30
            and image.getpixel((505, 243))[0] > 220):
        return None
    page, total = _counter(image, 223), _counter(image, 247)
    if not 1 <= page <= total:
        return None
    for (_, y), enabled in ((PAGE_UP, page > 1), (PAGE_DOWN, page < total)):
        if (image.getpixel((507, y))[0] > 150) != enabled:
            return None
    return page, total


def scan_page(image):
    return completed_page(image, True)


def page_digest(image, scan):
    # Adjacent pages can legitimately contain identical jobs. Include the
    # counter, but exclude the changing clock and pressed arrow highlights.
    key = hashlib.sha256(b"scan" if scan else b"print")
    key.update(image.crop((501, 223, 533, 263)).tobytes())
    key.update(image.crop((49, 183, 488, 450)).tobytes())
    return key.digest()


def row_image(image, i, scan):
    # Both Complete tabs use the same baseline and 34-pixel row spacing.
    y = 197 + 34*i
    return image.crop((49, y-14, 487, y+14))


def parse_row(text, scan):
    line = " ".join(text.split())
    match = re.search(r"(\d{1,2}:\d{2})\s*(\d{1,2}\s*/\s*\d{1,2})\s*(\d{1,3}\s*/\s*\d{1,3})", line)
    if not match:
        return ["", "", "Scan" if scan else "", "", "", "Pages" if scan else "Sets", "", line]
    stamp, day, pair = [s.replace(" ", "") for s in match.groups()]
    name = line[:match.start()].strip()
    kind = "Scan" if scan else ("Copy" if name.lower() == "copy" else "Print")
    status = line[match.end():].strip()
    status = {"0K": "OK", "Send 0K": "Send OK"}.get(status, status)
    return [day, stamp, kind, name, pair, "Pages" if scan else "Sets", status, line]


def valid(row):
    day, stamp, kind, name, pair, unit, status, _ = row
    try:
        dt.datetime.strptime(day + "/2000 " + stamp, "%d/%m/%Y %H:%M")
    except ValueError:
        return False
    return bool(name and status and "?" not in name + status and kind in ("Print", "Copy", "Scan")
                and re.fullmatch(r"\d{1,3}/\d{1,3}", pair)
                and unit == ("Pages" if kind == "Scan" else "Sets"))


def export_rows(stream, rows):
    writer = csv.writer(stream)
    writer.writerow(HEADERS)
    for row in rows:
        if not valid(row):
            raise ValueError("Review incomplete fields before export.")
        writer.writerow(["'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s for s in row])


async def read_rows(image, scan):
    engine = None

    async def recognize(strip):
        nonlocal engine
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter

        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
            if not engine:
                return ""
        gray = ImageOps.invert(ImageOps.grayscale(strip))
        if gray.getextrema()[1] - gray.getextrema()[0] < 45:
            return ""
        enlarged = ImageOps.autocontrast(gray).resize((4*gray.width, 4*gray.height), Image.Resampling.LANCZOS)
        rgba = ImageOps.expand(enlarged, 24, 255).convert("RGBA")
        writer = DataWriter()
        writer.write_bytes(rgba.tobytes())
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.BGRA8, *rgba.size)
        try:
            return (await engine.recognize_async(bitmap)).text
        finally:
            bitmap.close()
            writer.close()

    async def field(row, x, count):
        start = x - 49
        letters = _cells(row, start, 6, count).strip()
        if "?" not in letters:
            return letters
        text = (await recognize(row.crop((start-1, 2, start+8*count+1, 26)))).strip()
        # Prefer exact glyphs if OCR read the same number of letters.
        if len(text) == len(letters):
            return "".join(b if a == "?" else a for a, b in zip(letters, text))
        return text or letters

    result = []
    for i in range(8):
        row = row_image(image, i, scan)
        strip = row.crop((44, 1, row.width, 27))
        low, high = strip.convert("L").getextrema()
        if high - low < 45:
            continue
        # A missing name should never discard the timestamp and count.
        cells = _cells(row, 228-49, 6, 19)
        if cells[2] == ":" or cells[8] == "/" or cells[15] == "/":
            name = await field(row, 95, 16)
            status = await field(row, 388, 12)
            stamp, day, pair = cells[:5], cells[6:11], cells[12:]
            text = " ".join((name, stamp, day, pair, status))
            if status.casefold().replace("0", "o") == "send ok":
                status = "Send OK"
            elif status.casefold().replace("0", "o") == "ok":
                status = "OK"
            kind = "Scan" if scan else ("Copy" if name.casefold() == "copy" else "Print")
            result.append((i, [day, stamp, kind, name, pair, "Pages" if scan else "Sets", status, text]))
            continue
        result.append((i, parse_row(await recognize(strip), scan)))
    return result
