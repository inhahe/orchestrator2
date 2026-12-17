"""The images in a tool's result: what each is, and its bytes.

A tool's result can carry images beside its text -- a browser's screenshot
(Playwright's ``browser_take_screenshot``), a picture file read (Read of a
PNG) -- as content blocks of the Messages API's shape,
``{"type": "image", "source": {"type": "base64", "media_type": ..., "data": ...}}``,
live (the SDK hands the CLI's blocks on as dicts) and in a transcript alike.
A tab is sent what each one is (``describe``: its type, its size, its
dimensions) and fetches it only when its block is opened (``GET /api/image``),
as its own bytes: the hub keeps a live one's (``text_store.RESULT_IMAGES``)
and reads one in a history back from its transcript's record.

Only the four raster formats the Messages API takes are given out, each
known by how its bytes begin, whatever its block says it is: served from the
hub's own address, anything else -- an SVG, which can carry script -- would be
a page the hub vouches for.
"""

from __future__ import annotations

import base64
import binascii
import struct
from typing import Any

#: How much of an image's base64 is decoded to say what it is, without
#: decoding all of it (``describe_source``): first a little, where a PNG's,
#: a GIF's and a WebP's dimensions are; then, for one whose dimensions were
#: not in it, more -- a JPEG's come after its other markers, which a
#: camera's EXIF thumbnail can push some tens of kilobytes in -- and for a
#: GIF, whose second frame, if any, comes after its first one's data.
#: Multiples of 4, so each part decodes on its own.
_SNIFF_FIRST = 4 * 1024
_SNIFF_B64 = 256 * 1024

#: JPEG start-of-frame markers, which carry its dimensions: C0-CF but for
#: DHT (C4), JPG (C8) and DAC (CC).
_JPEG_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def key(tool_use_id: str, n: int) -> str:
    """What image *n* of the result of *tool_use_id* is kept and asked for
    under."""
    return f"{tool_use_id}.{n}"


def sources(content: Any) -> list[dict[str, Any]]:
    """The sources of the image blocks of a result's *content*, in order --
    an image is asked for by its place among them, so a block whose source is
    no dict still takes its place, as ``{}``.  *content* is a list of blocks
    (dicts, as the SDK and a transcript give them); anything else has none."""
    if not isinstance(content, list):
        return []
    return [b["source"] if isinstance(b.get("source"), dict) else {}
            for b in content if isinstance(b, dict) and b.get("type") == "image"]


def _base64_of(source: Any) -> str | None:
    if not isinstance(source, dict) or source.get("type") != "base64":
        return None
    data = source.get("data")
    return data if isinstance(data, str) else None


def decoded(source: Any) -> bytes | None:
    """The bytes of the image *source* (``sources``), or None for one that
    holds none."""
    data = _base64_of(source)
    if data is None:
        return None
    try:
        return base64.b64decode(data)
    except (binascii.Error, ValueError):
        return None


def image_type(data: bytes | None) -> str | None:
    """The media type of the image *data*, known by how it begins, if it is
    one a tab is given: PNG, JPEG, GIF or WebP.  None for anything else."""
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def dimensions(data: bytes) -> tuple[int, int] | None:
    """(width, height) of the image *data*, read from its header; None if
    they cannot be read from what is there."""
    try:
        kind = image_type(data)
        if kind == "image/png":
            if data[12:16] != b"IHDR":
                return None
            size = struct.unpack(">II", data[16:24])
        elif kind == "image/gif":
            size = struct.unpack("<HH", data[6:10])
        elif kind == "image/webp":
            size = _webp_size(data)
        elif kind == "image/jpeg":
            size = _jpeg_size(data)
        else:
            return None
    except struct.error:
        return None
    if size is None or size[0] <= 0 or size[1] <= 0:
        return None
    return size


def _webp_size(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8 ":          # lossy: after the frame tag and start code
        if data[23:26] != b"\x9d\x01\x2a":
            return None
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L":          # lossless: 14 bits each, less one
        if data[20:21] != b"\x2f" or len(data) < 25:
            return None
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":          # extended: the canvas, 24 bits each, less one
        if len(data) < 30:
            return None
        return (int.from_bytes(data[24:27], "little") + 1,
                int.from_bytes(data[27:30], "little") + 1)
    return None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                       # fill byte
            i += 1
            continue
        if marker in _JPEG_SOF:
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:   # no length follows
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2:i + 4])
        i += 2 + length
    return None


#: The application extensions a GIF that loops carries -- a browser's
#: (Netscape's) loop count, and the older ANIMEXTS -- right after its colour
#: table: within the first few hundred bytes.
_GIF_LOOPS = (b"NETSCAPE2.0", b"ANIMEXTS1.0")


def animated(data: bytes) -> bool:
    """Whether the image *data* -- all of it, or its start -- moves: one a
    page shows still, as its first frame (a decoded bitmap is one frame).
    A WebP whose extended header (VP8X) sets its animation flag; a PNG with
    an animation control chunk (acTL, an APNG) before its image data; a GIF
    with two frames or more -- or, for one whose start ends before that
    says, a looping extension."""
    kind = image_type(data)
    if kind == "image/webp":
        return data[12:16] == b"VP8X" and len(data) > 20 and bool(data[20] & 0x02)
    if kind == "image/png":
        return _png_chunk_before_data(data, b"acTL")
    if kind == "image/gif":
        frames = _gif_frames(data)
        if frames is None:
            return any(tag in data for tag in _GIF_LOOPS)
        return frames >= 2
    return False


def _png_chunk_before_data(data: bytes, kind: bytes) -> bool:
    """Whether the PNG *data* has a chunk of *kind* before its first image
    data (IDAT), as far as it goes."""
    i = 8
    while i + 8 <= len(data):
        (length,) = struct.unpack(">I", data[i:i + 4])
        chunk = data[i + 4:i + 8]
        if chunk == kind:
            return True
        if chunk == b"IDAT":
            return False
        i += 12 + length
    return False


def _gif_frames(data: bytes) -> int | None:
    """How many frames the GIF *data* has, counted to two; None if *data*
    ends before that is said (it is the start of one)."""
    if len(data) < 13:
        return None
    flags = data[10]
    i = 13 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0)
    frames = 0
    while i < len(data):
        block = data[i]
        if block == 0x3B:                         # the trailer
            return frames
        if block == 0x21:                         # an extension: its label, its sub-blocks
            i = _gif_past_sub_blocks(data, i + 2)
        elif block == 0x2C:                       # a frame: its descriptor, colour table, data
            if i + 10 > len(data):
                return None
            local = data[i + 9]
            i += 10 + (3 << ((local & 7) + 1) if local & 0x80 else 0)
            i = _gif_past_sub_blocks(data, i + 1)  # past the LZW minimum code size
            frames += 1
            if frames >= 2:
                return frames
        else:                                     # no block a GIF has: no more frames
            return frames
        if i is None:
            return None
    return None


def _gif_past_sub_blocks(data: bytes, i: int) -> int | None:
    """Where the sub-blocks of a GIF block starting at *i* end, past their
    terminator; None if *data* ends first."""
    while i < len(data):
        size = data[i]
        if size == 0:
            return i + 1
        i += size + 1
    return None


def describe(data: bytes | None) -> dict[str, Any] | None:
    """What a tab is told of the image *data* before it asks for it:
    ``type``, its media type; ``bytes``, its size; ``width`` and ``height``
    where its header says them; and ``animated``, for one that moves
    (``animated``).  None for data that is no image a tab is given
    (``image_type``)."""
    kind = image_type(data)
    if kind is None:
        return None
    about: dict[str, Any] = {"type": kind, "bytes": len(data)}
    size = dimensions(data)
    if size is not None:
        about["width"], about["height"] = size
    if animated(data):
        about["animated"] = True
    return about


def describe_source(source: Any) -> dict[str, Any] | None:
    """``describe`` of the image *source*, from its base64 without decoding
    all of it (``_SNIFF_B64``): what the history says of an image whose
    bytes stay in its transcript until a tab asks for them."""
    data = _base64_of(source)
    if data is None:
        return None
    about = None
    for size in (_SNIFF_FIRST, _SNIFF_B64):
        head = data[:size]
        try:
            about = describe(base64.b64decode(head))
        except (binascii.Error, ValueError):
            return None
        # More, for a GIF too: whether it moves is told by its frames, which
        # come after its first frame's data.
        if (about is None or len(head) == len(data)
                or ("width" in about and about["type"] != "image/gif")):
            break
    if about is not None:
        # Each 4 characters are 3 bytes, less what the padding stands for.
        body = data.rstrip("=")
        about["bytes"] = len(body) * 3 // 4
    return about
