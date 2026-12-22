"""Read job settings from rendered output without changing the bytes sent to a printer."""
import mmap
from hashlib import blake2s
import re
import struct

from .core import positive

UEL = b"\x1b%-12345X"
REMOTE = b"\x1b(R\x08\0\0REMOTE1"
RASTER_MODES = (b"\x1b(R\x06\0\0ESCPR", b"\x1b(R\x07\0\0ESCPRJ")
PCL_SETTING = re.compile(rb'\x1b&l([0-9]+)([A-Z])')


def pjl_counts(data):
    # Only interpret PJL outside the printer-language payload.
    head = data[:65536].removeprefix(UEL)
    if not head.startswith(b"@PJL"):
        return None, None
    header = re.split(rb"(?im)^@PJL\s+ENTER\s+LANGUAGE\s*=", head, maxsplit=1)
    if len(header) != 2:
        return None, None
    values = re.findall(rb'(?im)^@PJL[ \t]+SET[ \t]+(?:QTY|COPIES)[ \t]*=[ \t]*(\d{1,7})[ \t]*\r?$', header[0])
    counts = {positive(int(v)) for v in values} - {None, 1}
    copies = counts.pop() if len(counts) == 1 else None
    if not copies and values and all(int(v) == 1 for v in values):
        copies = 1
    tail = data[-4096:]
    end = re.search(re.escape(UEL) + rb'@PJL SET ORIGINALCOUNTINFO=(\d{1,7})\r?\n@PJL EOJ[^\n]*\n' + re.escape(UEL) + rb'\Z', tail)
    return positive(int(end[1])) if end else None, copies


def language_copies(data):
    head = data[:65536]
    if head.startswith(UEL + b"@PJL"):
        language = re.search(rb'(?im)^@PJL ENTER LANGUAGE[ \t]*=[ \t]*(PCL|POSTSCRIPT)\r?\n', head)
        if not language:
            return None
        head = head[language.end():]
    if head.startswith(b"%!PS-Adobe-"):
        # Only accept explicit setup directives before the first DSC page.
        setup = head.split(b"%%Page:", 1)[0]
        match = re.search(rb'(?m)^(?:/#copies\s+(\d{1,7})\s+def|<<\s*/NumCopies\s+(\d{1,7})\s*>>\s*setpagedevice)\s*$', setup)
        if match:
            return positive(int(match[1] or match[2]))
    elif head.startswith((b"\x1bE", b"\x1b&l")):
        # Walk initial PCL settings only. Stop before text or binary raster commands.
        pos = 2 if head.startswith(b"\x1bE") else 0
        while match := PCL_SETTING.match(head,pos):
            if match[2] == b"X" and len(match[1]) <= 7:
                return positive(int(match[1]))
            if match[2] == b"W":
                break
            pos = match.end()
    return None


def record_page(signatures, data, start, end):
    # Limit memory on very large jobs. Page counting continues independently.
    if signatures is not None and len(signatures) < 8192:
        signatures.append(blake2s(memoryview(data)[start:end],digest_size=16).digest() if start is not None else None)


def escpr_counts(data, signatures=None):
    for mode in RASTER_MODES:
        start = data.find(mode, 0, 256 * 1024)
        if start >= 0:
            break
    else:
        return None, None
    i, pages, copies, page_start = start + len(mode), 0, None, None
    while i + 10 <= len(data) and data[i] == 27:
        size = struct.unpack_from("<I", data, i+2)[0]
        op = data[i+6:i+10]
        command_start = i
        i += 10 + size
        if i > len(data):
            break
        if op == b"sttp":
            if page_start is not None:
                break
            page_start = i
        elif op == b"endp":
            if page_start is None:
                break
            record_page(signatures, data, page_start, command_start)
            pages += 1
            page_start = None
        elif op == b"setc" and size == 1:
            copies = positive(data[i-1])
        elif op == b"endj":
            if page_start is None:
                return positive(pages), copies
            break
    return None, None


def epson_impressions(data, signatures=None):
    """Count ESC/P raster page ejects at command boundaries, skipping raster bytes."""
    start = data.find(REMOTE, 0, 128)
    if start < 0:
        return None
    i, pages, limit = start, 0, len(data)
    page_start = None
    while i < limit:
        command = data[i:i+2]
        if command == b"\x1b(":
            if page_start is None and data[i:i+5] == b"\x1b(D\x04\0":
                page_start = i
            size = struct.unpack_from("<H", data, i+3)[0]
            remote = data[i:i+len(REMOTE)] == REMOTE
            i += 5 + size
            if remote:
                while data[i:i+4] != b"\x1b\0\0\0":
                    size = struct.unpack_from("<H", data, i+2)[0]
                    i += 4 + size
                i += 4
        elif command == b"\x1bi":
            compression = data[i+3]
            width, height = struct.unpack_from("<HH", data, i+5)
            remaining = width * height
            i += 9
            if compression == 0:
                i += remaining
            elif compression == 1:
                while remaining > 0:
                    packet = data[i]
                    if packet <= 127:
                        remaining -= packet + 1
                        i += packet + 2
                    elif packet == 128:
                        i += 1
                    else:
                        remaining -= 257 - packet
                        i += 2
                if remaining:
                    return None
            else:
                return None
        elif data[i:i+6] == b"\x1b\x01@EJL":
            end = data.find(b"\x1b@", i+6, i+128)
            if end < 0:
                return None
            i = end
        elif command == b"\x1b@":
            i += 2
        elif command == b"\x1bU":
            i += 3
        elif data[i] in (0, 13, 12):
            if data[i] == 12:
                record_page(signatures, data, page_start, i)
                pages += 1
                page_start = None
            i += 1
        else:
            return None
    return positive(pages) if i == limit else None


def epson_counts(data, spool_pages, spool_copies, repeats):
    signatures = [] if not spool_copies or spool_copies == 1 else None
    total, hardware = escpr_counts(data, signatures)
    if hardware and hardware > 1:
        return total, hardware, None
    if total is None:
        if signatures is not None:
            signatures.clear()
        total = epson_impressions(data, signatures)
    if total is None:
        return None, None, None
    if repeats > 1:
        # Each LPR print command replays the complete rendered file.
        return total, None, None
    if spool_copies and spool_copies > 1:
        if total % spool_copies == 0:
            return total // spool_copies, spool_copies, None
        return None, spool_copies, None
    if signatures and len(signatures) == total and None not in signatures:
        distinct = len(set(signatures))
        if spool_pages == distinct and total > spool_pages and total % spool_pages == 0:
            factor = total // spool_pages
            collated = all(sig == signatures[i % spool_pages] for i,sig in enumerate(signatures))
            uncollated = all(sig == signatures[(i // factor)*factor] for i,sig in enumerate(signatures))
            if collated or uncollated:
                return spool_pages, factor, None
        # Different images corroborate a one-copy Windows job, even when its
        # TotalPages describes the full document before selection.
        if spool_copies == 1 and distinct == total:
            return total, 1, None
    if total == 1:
        return 1, spool_copies, None
    return None, None, total


def complete_counts(meta, path, repeats):
    meta["transportCopies"] = repeats
    spool_pages, spool_copies = positive(meta.get("pages")), positive(meta.get("copies"))
    pages = copies = impressions = None
    try:
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            pages, copies = pjl_counts(data)
            language = language_copies(data)
            if not copies or copies == 1:
                copies = language or copies
            if copies == 1 and (spool_copies or 1) == 1 and repeats == 1:
                # The application may already have rendered its own repetitions.
                # A one-copy printer command describes only the submitted stream.
                meta["suggestedCopies"] = 1
                if pages:
                    meta["suggestedPages"] = pages
                pages = copies = None
            if not (pages or copies) and "epson" in (meta.get("driver","") + " " + meta["printer"]).lower():
                pages, copies, impressions = epson_counts(data, spool_pages, spool_copies, repeats)
    except (OSError, ValueError, IndexError, struct.error):
        pass
    if repeats > 1:
        copies = positive(copies * repeats) if copies else max(spool_copies or 1, repeats)
    elif (not copies or copies == 1) and (spool_copies or 0) > 1:
        copies = spool_copies
    meta["pages"] = pages
    meta["copies"] = copies
    if impressions:
        meta["renderedImpressions"] = impressions
    else:
        if not pages and spool_pages:
            meta.setdefault("suggestedPages", spool_pages)
        if not copies and spool_copies == 1:
            meta["suggestedCopies"] = 1
