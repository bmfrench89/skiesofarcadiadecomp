#!/usr/bin/env python3
"""GameCube ``.GVR`` (``GCIX``/``GVRT``) codec, procedural texture & boss nameplate compiler.

Supports decoding and encoding big-endian GameCube tiled ``GVR`` textures
(``RGB565``, ``RGB5A3``, ``RGBA8``, plus decoding of ``I4``/``I8``/``IA4``/``IA8``/``CMPR``)
and git-safe procedural synthesis from ``.gvr.json`` declarative recipes:

- ``nameplate``: crisp outlined Skies of Arcadia battle target nameplate
  matching the disc ``64x64`` ``RGB5A3`` layout (``32x32`` portrait emblem at
  top-left, rows ``32..47`` holding the first 64 px of name text, rows
  ``48..63`` cols ``0..31`` holding the next 32 px).
- ``stone_tiles``: seamless tileable temple stone masonry with bevels & runes.
- ``crystal_facets``: seamless toroidal Voronoi faceted crystal surfaces.
- ``runic_trim``: seamless architectural frieze with metallic rails & glyphs.
- ``starfield_inlay``: seamless celestial nebula & optional astrolabe inlay rings.

CLI examples:
    python tools/gvr.py inspect extracted/field/a028f.mld
    python tools/gvr.py build examples/mods/sky-sanctum/textures/stone_tiles.gvr.json -o out.gvr
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import struct
import sys
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# GVR pixel/data format codes (+0x0B of GVRT header), matching GX/tex.py/gxr_tev.c.
FMT_I4 = 0x00
FMT_I8 = 0x01
FMT_IA4 = 0x02
FMT_IA8 = 0x03
FMT_RGB565 = 0x04
FMT_RGB5A3 = 0x05
FMT_RGBA8 = 0x06
FMT_C4 = 0x08
FMT_C8 = 0x09
FMT_C14X2 = 0x0A
FMT_CMPR = 0x0E

FORMAT_NAME_TO_CODE: dict[str, int] = {
    "i4": FMT_I4,
    "i8": FMT_I8,
    "ia4": FMT_IA4,
    "ia8": FMT_IA8,
    "rgb565": FMT_RGB565,
    "rgb5a3": FMT_RGB5A3,
    "rgba8": FMT_RGBA8,
    "c4": FMT_C4,
    "c8": FMT_C8,
    "c14x2": FMT_C14X2,
    "cmpr": FMT_CMPR,
}

FORMAT_CODE_TO_NAME: dict[int, str] = {v: k for k, v in FORMAT_NAME_TO_CODE.items()}

ENCODABLE_FORMATS = (FMT_RGB565, FMT_RGB5A3, FMT_RGBA8)

# Tile geometry: (tile_w, tile_h, bytes_per_tile)
TILE_SPEC: dict[int, tuple[int, int, int]] = {
    FMT_I4: (8, 8, 32),
    FMT_I8: (8, 4, 32),
    FMT_IA4: (8, 4, 32),
    FMT_IA8: (4, 4, 32),
    FMT_RGB565: (4, 4, 32),
    FMT_RGB5A3: (4, 4, 32),
    FMT_RGBA8: (4, 4, 64),
    FMT_C4: (8, 8, 32),
    FMT_C8: (8, 4, 32),
    FMT_C14X2: (4, 4, 32),
    FMT_CMPR: (8, 8, 32),
}


class GvrError(Exception):
    """Raised when a GVR binary or recipe specification is malformed."""


@dataclass
class GvrImage:
    """Decoded GameCube GVR container."""

    width: int
    height: int
    fmt: int
    flags: int
    global_index: int
    header_kind: str
    payload: bytes
    rgba: bytes

    @property
    def format_name(self) -> str:
        return FORMAT_CODE_TO_NAME.get(self.fmt, f"0x{self.fmt:02x}")


# ---------------------------------------------------------------------------
# Helpers & Low-Level Color / PNG Utilities
# ---------------------------------------------------------------------------


def _clamp_u8(val: float) -> int:
    return max(0, min(255, int(round(val))))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t_clamped = max(0.0, min(1.0, t))
    return (
        _clamp_u8(_lerp(c0[0], c1[0], t_clamped)),
        _clamp_u8(_lerp(c0[1], c1[1], t_clamped)),
        _clamp_u8(_lerp(c0[2], c1[2], t_clamped)),
    )


def _parse_color(
    val: Any, default: tuple[int, int, int, int] = (255, 255, 255, 255)
) -> tuple[int, int, int, int]:
    if val is None:
        return default
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) == 6:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
        if len(s) == 8:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
        raise GvrError(f"invalid hex color {val!r}; expected #RRGGBB or #RRGGBBAA")
    if isinstance(val, (list, tuple)) and len(val) in (3, 4):
        is_float = any(isinstance(c, float) for c in val) and max(float(c) for c in val) <= 1.0
        scale = 255.0 if is_float else 1.0
        return (
            _clamp_u8(float(val[0]) * scale),
            _clamp_u8(float(val[1]) * scale),
            _clamp_u8(float(val[2]) * scale),
            _clamp_u8(float(val[3]) * scale) if len(val) == 4 else 255,
        )
    raise GvrError(f"invalid color {val!r}")


def resolve_format_code(fmt: str | int) -> int:
    """Resolve format name (``'rgb5a3'``) or integer code (``5``) to GX/GVR byte."""
    if isinstance(fmt, bool):
        raise GvrError(f"invalid texture format {fmt!r}")
    if isinstance(fmt, int):
        if fmt not in TILE_SPEC:
            raise GvrError(f"unsupported GVR format code 0x{fmt:02x}")
        return fmt
    key = str(fmt).strip().lower()
    if key.startswith("0x"):
        code = int(key, 16)
        if code not in TILE_SPEC:
            raise GvrError(f"unsupported GVR format code {fmt!r}")
        return code
    if key.isdigit():
        code = int(key)
        if code not in TILE_SPEC:
            raise GvrError(f"unsupported GVR format code {fmt!r}")
        return code
    if key in FORMAT_NAME_TO_CODE:
        return FORMAT_NAME_TO_CODE[key]
    raise GvrError(f"unknown GVR texture format {fmt!r}")


def texture_bytes(fmt: int, width: int, height: int) -> int:
    """Tiled byte count for base mip level matching ``runtime/gxr_tev.c``."""
    if fmt not in TILE_SPEC:
        raise GvrError(f"unsupported GVR format code 0x{fmt:02x}")
    tw, th, bpt = TILE_SPEC[fmt]
    return ((width + tw - 1) // tw) * ((height + th - 1) // th) * bpt


def runtime_source_hash(payload: bytes, tlut: bytes = b"") -> int:
    """Compute exact 64-bit texture source hash matching ``runtime/gxr_tev.c:source_hash``."""
    hash_p1 = 0x9E3779B185EBCA87
    hash_p2 = 0xC2B2AE3D27D4EB4F
    mask = 0xFFFFFFFFFFFFFFFF

    def rotl64(v: int, r: int) -> int:
        return ((v << r) | (v >> (64 - r))) & mask

    def fold(h: int, buf: bytes) -> int:
        n = len(buf)
        h0 = (h ^ hash_p1) & mask
        h1 = (h ^ hash_p2) & mask
        h2 = (h + n) & mask
        h3 = (h ^ 0x165667B19E3779F9) & mask
        pos = 0
        left = n
        while left >= 32:
            a, b, c, d = struct.unpack_from("<4Q", buf, pos)
            h0 = ((h0 ^ a) * hash_p1) & mask
            h1 = ((h1 ^ b) * hash_p1) & mask
            h2 = ((h2 ^ c) * hash_p1) & mask
            h3 = ((h3 ^ d) * hash_p1) & mask
            pos += 32
            left -= 32
        while left >= 8:
            (a,) = struct.unpack_from("<Q", buf, pos)
            h0 = ((h0 ^ a) * hash_p1) & mask
            pos += 8
            left -= 8
        if left:
            a = int.from_bytes(buf[pos:], "little")
            h1 = ((h1 ^ a) * hash_p1) & mask
        out = (rotl64(h0, 1) + rotl64(h1, 7) + rotl64(h2, 12) + rotl64(h3, 18) + n) & mask
        out ^= out >> 33
        out = (out * hash_p2) & mask
        out ^= out >> 29
        out = (out * hash_p1) & mask
        out ^= out >> 32
        return out

    hsh = fold(0x243F6A8885A308D3, payload)
    if tlut:
        hsh = fold(hsh, tlut)
    return hsh


def rgba_to_png(rgba: bytes, width: int, height: int) -> bytes:
    """Encode tight RGBA8 pixel bytes into a valid PNG image."""
    stride = width * 4
    if len(rgba) != stride * height:
        raise GvrError(f"RGBA buffer length {len(rgba)} != {width}x{height}*4 ({stride * height})")
    raw = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# GameCube Tiled Pixel Codec
# ---------------------------------------------------------------------------


def _decode_rgb565(v: int) -> tuple[int, int, int, int]:
    return (
        ((v >> 11) & 31) * 255 // 31,
        ((v >> 5) & 63) * 255 // 63,
        (v & 31) * 255 // 31,
        255,
    )


def _decode_rgb5a3(v: int) -> tuple[int, int, int, int]:
    if v & 0x8000:
        return (
            ((v >> 10) & 31) * 255 // 31,
            ((v >> 5) & 31) * 255 // 31,
            (v & 31) * 255 // 31,
            255,
        )
    return (
        ((v >> 8) & 15) * 17,
        ((v >> 4) & 15) * 17,
        (v & 15) * 17,
        ((v >> 12) & 7) * 255 // 7,
    )


def _encode_rgb565(r: int, g: int, b: int) -> int:
    r5 = (r * 31 + 127) // 255
    g6 = (g * 63 + 127) // 255
    b5 = (b * 31 + 127) // 255
    return ((r5 & 31) << 11) | ((g6 & 63) << 5) | (b5 & 31)


def _encode_rgb5a3(r: int, g: int, b: int, a: int) -> int:
    if a >= 246:
        r5 = (r * 31 + 127) // 255
        g5 = (g * 31 + 127) // 255
        b5 = (b * 31 + 127) // 255
        return 0x8000 | ((r5 & 31) << 10) | ((g5 & 31) << 5) | (b5 & 31)
    a3 = (a * 7 + 127) // 255
    r4 = (r * 15 + 127) // 255
    g4 = (g * 15 + 127) // 255
    b4 = (b * 15 + 127) // 255
    return ((a3 & 7) << 12) | ((r4 & 15) << 8) | ((g4 & 15) << 4) | (b4 & 15)


def decode_tiles(payload: bytes, width: int, height: int, fmt: int) -> bytes:
    """Decode base-level big-endian GameCube tiled pixels into flat RGBA8 bytes."""
    if width <= 0 or height <= 0:
        raise GvrError(f"invalid texture dimensions {width}x{height}")
    need = texture_bytes(fmt, width, height)
    if len(payload) < need:
        raise GvrError(
            f"GVR payload truncated: got {len(payload)} bytes, need {need} for "
            f"{width}x{height} fmt 0x{fmt:02x}"
        )

    out = bytearray(width * height * 4)
    tw, th, bpt = TILE_SPEC[fmt]
    tiles_w = (width + tw - 1) // tw

    if fmt == FMT_CMPR:
        for by in range((height + 7) // 8):
            for bx in range(tiles_w):
                blk = (by * tiles_w + bx) * 32
                for sub, (ox, oy) in enumerate(((0, 0), (4, 0), (0, 4), (4, 4))):
                    sub_off = blk + sub * 8
                    c0, c1 = struct.unpack_from(">HH", payload, sub_off)
                    p0 = _decode_rgb565(c0)
                    p1 = _decode_rgb565(c1)
                    if c0 > c1:
                        p2 = tuple((2 * a + b) // 3 for a, b in zip(p0, p1, strict=True))
                        p3 = tuple((a + 2 * b) // 3 for a, b in zip(p0, p1, strict=True))
                    else:
                        p2 = tuple((a + b) // 2 for a, b in zip(p0, p1, strict=True))
                        p3 = (0, 0, 0, 0)
                    pal = (p0, p1, p2, p3)
                    for y in range(4):
                        py = by * 8 + oy + y
                        if py >= height:
                            continue
                        row = payload[sub_off + 4 + y]
                        for x in range(4):
                            px = bx * 8 + ox + x
                            if px >= width:
                                continue
                            col = pal[(row >> (6 - 2 * x)) & 3]
                            dst = (py * width + px) * 4
                            out[dst : dst + 4] = bytes(col)
        return bytes(out)

    for ty in range((height + th - 1) // th):
        for tx in range(tiles_w):
            tile_off = (ty * tiles_w + tx) * bpt
            for iy in range(th):
                py = ty * th + iy
                if py >= height:
                    break
                for ix in range(tw):
                    px = tx * tw + ix
                    if px >= width:
                        break
                    if fmt == FMT_I4:
                        b = payload[tile_off + iy * 4 + ix // 2]
                        v = (b & 15) if (ix & 1) else (b >> 4)
                        rgba = (v * 17, v * 17, v * 17, v * 17)
                    elif fmt == FMT_I8:
                        v = payload[tile_off + iy * 8 + ix]
                        rgba = (v, v, v, v)
                    elif fmt == FMT_IA4:
                        v = payload[tile_off + iy * 8 + ix]
                        c = (v & 15) * 17
                        a = (v >> 4) * 17
                        rgba = (c, c, c, a)
                    elif fmt == FMT_IA8:
                        a = payload[tile_off + (iy * 4 + ix) * 2]
                        c = payload[tile_off + (iy * 4 + ix) * 2 + 1]
                        rgba = (c, c, c, a)
                    elif fmt == FMT_RGB565:
                        val = struct.unpack_from(">H", payload, tile_off + (iy * 4 + ix) * 2)[0]
                        rgba = _decode_rgb565(val)
                    elif fmt == FMT_RGB5A3:
                        val = struct.unpack_from(">H", payload, tile_off + (iy * 4 + ix) * 2)[0]
                        rgba = _decode_rgb5a3(val)
                    elif fmt == FMT_RGBA8:
                        p = tile_off + (iy * 4 + ix) * 2
                        rgba = (
                            payload[p + 1],
                            payload[p + 32],
                            payload[p + 33],
                            payload[p],
                        )
                    elif fmt == FMT_C4:
                        b = payload[tile_off + iy * 4 + ix // 2]
                        v = (b & 15) if (ix & 1) else (b >> 4)
                        rgba = (v * 17, v * 17, v * 17, 255)
                    elif fmt == FMT_C8:
                        v = payload[tile_off + iy * 8 + ix]
                        rgba = (v, v, v, 255)
                    elif fmt == FMT_C14X2:
                        val = (
                            struct.unpack_from(">H", payload, tile_off + (iy * 4 + ix) * 2)[0]
                            & 0x3FFF
                        )
                        c = (val * 255) // 0x3FFF
                        rgba = (c, c, c, 255)
                    else:
                        raise GvrError(f"unsupported decode format 0x{fmt:02x}")
                    dst = (py * width + px) * 4
                    out[dst : dst + 4] = bytes(rgba)
    return bytes(out)


def encode_tiles(rgba: bytes, width: int, height: int, fmt: int) -> bytes:
    """Encode flat RGBA8 bytes into big-endian GameCube tiled texture payload."""
    if width <= 0 or height <= 0:
        raise GvrError(f"invalid texture dimensions {width}x{height}")
    if len(rgba) != width * height * 4:
        raise GvrError(f"RGBA length {len(rgba)} != {width * height * 4}")
    if fmt not in ENCODABLE_FORMATS:
        raise GvrError(f"unsupported encode format 0x{fmt:02x}; supported: rgb565, rgb5a3, rgba8")

    tw, th, bpt = TILE_SPEC[fmt]
    tiles_w = (width + tw - 1) // tw
    tiles_h = (height + th - 1) // th
    out = bytearray(tiles_w * tiles_h * bpt)

    for ty in range(tiles_h):
        for tx in range(tiles_w):
            tile_off = (ty * tiles_w + tx) * bpt
            for iy in range(th):
                py = ty * th + iy
                for ix in range(tw):
                    px = tx * tw + ix
                    if px < width and py < height:
                        src = (py * width + px) * 4
                        r, g, b, a = rgba[src], rgba[src + 1], rgba[src + 2], rgba[src + 3]
                    else:
                        r, g, b, a = 0, 0, 0, 0
                    slot = iy * 4 + ix
                    if fmt == FMT_RGB565:
                        struct.pack_into(">H", out, tile_off + slot * 2, _encode_rgb565(r, g, b))
                    elif fmt == FMT_RGB5A3:
                        struct.pack_into(">H", out, tile_off + slot * 2, _encode_rgb5a3(r, g, b, a))
                    elif fmt == FMT_RGBA8:
                        p = tile_off + slot * 2
                        out[p] = a
                        out[p + 1] = r
                        out[p + 32] = g
                        out[p + 33] = b
    return bytes(out)


def parse_gvr_header(raw: bytes) -> tuple[str, int, int, int, int, int, bytes]:
    """Parse ``GCIX``/``GBIX`` + ``GVRT`` header, returning fields and payload."""
    if len(raw) < 16:
        raise GvrError(f"GVR data too short ({len(raw)} bytes)")
    pos = 0
    header_kind = "GVRT"
    global_index = 0
    magic = raw[:4]
    if magic in (b"GCIX", b"GBIX"):
        header_kind = magic.decode("ascii")
        extra = struct.unpack_from("<I", raw, 4)[0]
        hdr_len = 8 + extra
        if hdr_len not in (12, 16) or hdr_len + 16 > len(raw):
            raise GvrError(f"invalid {header_kind} header size {hdr_len} (raw={len(raw)})")
        global_index = struct.unpack_from(">I", raw, 8)[0]
        pos = hdr_len

    gvrt = raw[pos : pos + 16]
    if len(gvrt) < 16 or gvrt[:4] != b"GVRT":
        raise GvrError(f"expected GVRT chunk at 0x{pos:x}, got {gvrt[:4]!r}")
    data_size = struct.unpack_from("<I", gvrt, 4)[0]
    _reserved, flags, fmt, width, height = struct.unpack_from(">HBBHH", gvrt, 8)
    payload_off = pos + 16
    if data_size < 8:
        raise GvrError(f"invalid GVRT data_size {data_size}")
    expected_payload = data_size - 8
    payload = raw[payload_off : payload_off + expected_payload]
    if len(payload) < texture_bytes(fmt, width, height):
        raise GvrError(
            f"GVRT payload too short ({len(payload)} bytes) for {width}x{height} fmt 0x{fmt:02x}"
        )
    return header_kind, global_index, flags, fmt, width, height, payload


def decode_gvr(raw: bytes) -> GvrImage:
    """Decode a ``.gvr`` (``GCIX``/``GBIX`` + ``GVRT``) blob into RGBA8 pixels."""
    hdr_kind, gidx, flags, fmt, width, height, payload = parse_gvr_header(raw)
    rgba = decode_tiles(payload, width, height, fmt)
    return GvrImage(
        width=width,
        height=height,
        fmt=fmt,
        flags=flags,
        global_index=gidx,
        header_kind=hdr_kind,
        payload=payload,
        rgba=rgba,
    )


def encode_gvr(
    rgba: bytes,
    width: int,
    height: int,
    *,
    fmt: str | int = FMT_RGB5A3,
    global_index: int = 0,
    flags: int = 0,
    header_kind: str = "GCIX",
) -> bytes:
    """Encode tight RGBA8 bytes into a Skies-compatible ``GCIX``/``GBIX`` + ``GVRT`` blob."""
    fmt_code = resolve_format_code(fmt)
    if width <= 0 or height <= 0 or width > 1024 or height > 1024:
        raise GvrError(f"GVR dimensions must be 1..1024, got {width}x{height}")
    if width % 4 != 0 or height % 4 != 0:
        raise GvrError(f"GVR dimensions must be multiples of 4, got {width}x{height}")
    kind = header_kind.upper()
    if kind not in ("GCIX", "GBIX", "GVRT"):
        raise GvrError(f"unsupported GVR header kind {header_kind!r}")

    payload = encode_tiles(rgba, width, height, fmt_code)
    prefix = b""
    if kind in ("GCIX", "GBIX"):
        prefix = (
            kind.encode("ascii")
            + struct.pack("<I", 8)
            + struct.pack(">II", global_index & 0xFFFFFFFF, 0)
        )
    gvrt = (
        b"GVRT"
        + struct.pack("<I", len(payload) + 8)
        + struct.pack(">HBBHH", 0, flags & 0xFF, fmt_code & 0xFF, width, height)
    )
    return prefix + gvrt + payload


# ---------------------------------------------------------------------------
# Crisp Outlined Bitmap Font (Fits 96x16 Battle Nameplates)
# ---------------------------------------------------------------------------

# Compact 7-row variable-width (3..5 px wide) crisp pixel font for UI nameplates.
# Every letter fits comfortably with 1px spacing + 1px dark outline inside 96x16!
_GLYPHS_7: dict[str, tuple[str, ...]] = {
    "A": (
        ".##..",
        "#..#.",
        "#..#.",
        "####.",
        "#..#.",
        "#..#.",
        "#..#.",
    ),
    "B": (
        "###..",
        "#..#.",
        "#..#.",
        "###..",
        "#..#.",
        "#..#.",
        "###..",
    ),
    "C": (
        ".###.",
        "#....",
        "#....",
        "#....",
        "#....",
        "#....",
        ".###.",
    ),
    "D": (
        "###..",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        "###..",
    ),
    "E": (
        "####.",
        "#....",
        "#....",
        "###..",
        "#....",
        "#....",
        "####.",
    ),
    "F": (
        "####.",
        "#....",
        "#....",
        "###..",
        "#....",
        "#....",
        "#....",
    ),
    "G": (
        ".###.",
        "#....",
        "#....",
        "#.##.",
        "#..#.",
        "#..#.",
        ".###.",
    ),
    "H": (
        "#..#.",
        "#..#.",
        "#..#.",
        "####.",
        "#..#.",
        "#..#.",
        "#..#.",
    ),
    "I": (
        "###.",
        ".#..",
        ".#..",
        ".#..",
        ".#..",
        ".#..",
        "###.",
    ),
    "J": (
        "..##.",
        "...#.",
        "...#.",
        "...#.",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "K": (
        "#..#.",
        "#.#..",
        "##...",
        "#.#..",
        "#.#..",
        "#..#.",
        "#..#.",
    ),
    "L": (
        "#....",
        "#....",
        "#....",
        "#....",
        "#....",
        "#....",
        "####.",
    ),
    "M": (
        "#...#",
        "##.##",
        "#.#.#",
        "#...#",
        "#...#",
        "#...#",
        "#...#",
    ),
    "N": (
        "#..#.",
        "##.#.",
        "##.#.",
        "#.##.",
        "#.##.",
        "#..#.",
        "#..#.",
    ),
    "O": (
        ".##..",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "P": (
        "###..",
        "#..#.",
        "#..#.",
        "###..",
        "#....",
        "#....",
        "#....",
    ),
    "Q": (
        ".##..",
        "#..#.",
        "#..#.",
        "#..#.",
        "#.##.",
        ".###.",
        "...#.",
    ),
    "R": (
        "###..",
        "#..#.",
        "#..#.",
        "###..",
        "#.#..",
        "#..#.",
        "#..#.",
    ),
    "S": (
        ".###.",
        "#....",
        "#....",
        ".##..",
        "...#.",
        "...#.",
        "###..",
    ),
    "T": (
        "#####",
        "..#..",
        "..#..",
        "..#..",
        "..#..",
        "..#..",
        "..#..",
    ),
    "U": (
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "V": (
        "#...#",
        "#...#",
        "#...#",
        "#...#",
        ".#.#.",
        ".#.#.",
        "..#..",
    ),
    "W": (
        "#...#",
        "#...#",
        "#...#",
        "#...#",
        "#.#.#",
        "##.##",
        "#...#",
    ),
    "X": (
        "#..#.",
        "#..#.",
        ".##..",
        ".##..",
        ".##..",
        "#..#.",
        "#..#.",
    ),
    "Y": (
        "#...#",
        "#...#",
        ".#.#.",
        "..#..",
        "..#..",
        "..#..",
        "..#..",
    ),
    "Z": (
        "####.",
        "...#.",
        "..#..",
        ".#...",
        "#....",
        "#....",
        "####.",
    ),
    "0": (
        ".##..",
        "#..#.",
        "#.##.",
        "##.#.",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "1": (
        ".#..",
        "##..",
        ".#..",
        ".#..",
        ".#..",
        ".#..",
        "###.",
    ),
    "2": (
        ".##..",
        "#..#.",
        "...#.",
        "..#..",
        ".#...",
        "#....",
        "####.",
    ),
    "3": (
        "###..",
        "...#.",
        "...#.",
        ".##..",
        "...#.",
        "...#.",
        "###..",
    ),
    "4": (
        "#..#.",
        "#..#.",
        "#..#.",
        "####.",
        "...#.",
        "...#.",
        "...#.",
    ),
    "5": (
        "####.",
        "#....",
        "###..",
        "...#.",
        "...#.",
        "#..#.",
        ".##..",
    ),
    "6": (
        ".##..",
        "#....",
        "###..",
        "#..#.",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "7": (
        "####.",
        "...#.",
        "..#..",
        ".#...",
        ".#...",
        ".#...",
        ".#...",
    ),
    "8": (
        ".##..",
        "#..#.",
        "#..#.",
        ".##..",
        "#..#.",
        "#..#.",
        ".##..",
    ),
    "9": (
        ".##..",
        "#..#.",
        "#..#.",
        ".###.",
        "...#.",
        "...#.",
        ".##..",
    ),
    "-": (
        ".....",
        ".....",
        ".....",
        "###..",
        ".....",
        ".....",
        ".....",
    ),
    "'": (
        ".#.",
        ".#.",
        "#..",
        "...",
        "...",
        "...",
        "...",
    ),
    ":": (
        "...",
        ".#.",
        ".#.",
        "...",
        ".#.",
        ".#.",
        "...",
    ),
    "!": (
        ".#.",
        ".#.",
        ".#.",
        ".#.",
        ".#.",
        "...",
        ".#.",
    ),
    "&": (
        ".#...",
        "#.#..",
        ".#...",
        "#.#.#",
        "#..#.",
        "#..#.",
        ".##.#",
    ),
    " ": (
        "...",
        "...",
        "...",
        "...",
        "...",
        "...",
        "...",
    ),
}


def _glyph_width(ch: str) -> int:
    rows = _GLYPHS_7.get(ch.upper(), _GLYPHS_7[" "])
    cols = [x for r in rows for x, c in enumerate(r) if c == "#"]
    return (max(cols) + 1) if cols else 2


def render_bitmap_text_mask(
    text: str, max_w: int = 96, max_h: int = 16, *, scale_y: int = 1
) -> tuple[int, list[list[int]]]:
    """Render outlined bitmap text mask ``[y][x]`` with ``0=empty, 1=outline, 2..=fill``."""
    raw_up = text.upper()
    sx_scale = max(1, scale_y)
    advances: list[tuple[str, int]] = []
    for ch in raw_up:
        if ch == " ":
            advances.append((ch, 3 * sx_scale))
        else:
            advances.append((ch, (_glyph_width(ch) + 1) * sx_scale))

    # Measure total width; tighten spacing by 1*sx_scale only if needed to fit max_w - 2.
    total_w = sum(w for _, w in advances) + 2
    tight = total_w > max_w
    mask = [[0] * max_w for _ in range(max_h)]
    y_off = max(1, (max_h - 7 * scale_y) // 2)

    cx = 1
    for idx, (ch, adv) in enumerate(advances):
        rows = _GLYPHS_7.get(ch, _GLYPHS_7[" "])
        gw = (_glyph_width(ch) if ch != " " else 2) * sx_scale
        step = (gw if ch != " " else 2 * sx_scale) if tight and idx + 1 < len(advances) else adv
        if cx + gw + 1 > max_w:
            break
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit != "#":
                    continue
                for sy in range(scale_y):
                    yy = y_off + ry * scale_y + sy
                    for sx in range(sx_scale):
                        xx = cx + rx * sx_scale + sx
                        if 0 <= yy < max_h and 0 <= xx < max_w:
                            mask[yy][xx] = 2 + ry
        cx += step

    # Add crisp 8-neighbor outline (value 1) around foreground (value >= 2)
    out = [list(r) for r in mask]
    for y in range(max_h):
        for x in range(max_w):
            if mask[y][x] >= 2:
                continue
            hit = False
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < max_h and 0 <= nx < max_w and mask[ny][nx] >= 2:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                out[y][x] = 1
    return cx, out


def _draw_emblem_rgba(
    buf: bytearray,
    width: int,
    size: int,
    emblem: str,
    accent: tuple[int, int, int, int],
    secondary: tuple[int, int, int, int],
) -> None:
    """Draw a sharp 32x32 (scaled to ``size``) procedural portrait icon at top-left."""
    cx = (size - 1) * 0.5
    cy = (size - 1) * 0.5
    r_outer = size * 0.44
    r_inner = size * 0.36
    kind = emblem.lower()

    for y in range(size):
        for x in range(size):
            dx = (x - cx) / r_outer
            dy = (y - cy) / r_outer
            dist = math.hypot(x - cx, y - cy)
            dst = (y * width + x) * 4

            if dist > r_outer + 0.6:
                continue

            # Crisp dark border + silver/gold metallic badge rim
            if dist >= r_inner:
                rim_t = max(0.0, 1.0 - (dy * 0.5 + 0.5))
                if dist > r_outer - 1.1:
                    col = (12, 16, 28, 255)
                else:
                    col = (
                        _clamp_u8(_lerp(secondary[0] * 0.45, accent[0], rim_t)),
                        _clamp_u8(_lerp(secondary[1] * 0.45, accent[1], rim_t)),
                        _clamp_u8(_lerp(secondary[2] * 0.45, accent[2], rim_t)),
                        255,
                    )
                buf[dst : dst + 4] = bytes(col)
                continue

            # Deep celestial interior background gradient
            bg_r = _clamp_u8(_lerp(18, 8, (y / size)))
            bg_g = _clamp_u8(_lerp(28, 12, (y / size)))
            bg_b = _clamp_u8(_lerp(56, 24, (y / size)))
            r, g, b, a = bg_r, bg_g, bg_b, 255

            nx, ny = dx, dy
            # Emblem silhouette
            lit = 0.0
            if kind in ("warden", "wings"):
                # Winged crescent crest + central blade
                blade = abs(nx) < 0.13 and -0.72 < ny < 0.72
                wing_l = -0.72 < nx < -0.18 and abs(ny + nx * 0.35 + 0.05) < 0.24
                wing_r = 0.18 < nx < 0.72 and abs(ny - nx * 0.35 + 0.05) < 0.24
                gem = math.hypot(nx, ny + 0.05) < 0.25
                if gem:
                    lit = 1.0
                elif blade or wing_l or wing_r:
                    lit = 0.72 - abs(ny) * 0.2
            elif kind in ("sovereign", "crown"):
                # Astral Sovereign crown + 4-point singularity star
                star = (abs(nx) < 0.11 and abs(ny) < 0.72) or (abs(ny) < 0.11 and abs(nx) < 0.72)
                crown_pts = (
                    abs(nx) < 0.62
                    and 0.15 < ny < 0.56
                    or (abs(abs(nx) - 0.38) < 0.14 and -0.50 < ny < 0.25)
                    or (abs(nx) < 0.15 and -0.68 < ny < 0.25)
                )
                ring = 0.44 < math.hypot(nx, ny) < 0.58
                if math.hypot(nx, ny) < 0.22:
                    lit = 1.0
                elif star or crown_pts or ring:
                    lit = 0.78
            else:
                # Faceted elemental Prism Core diamond
                manh = abs(nx) + abs(ny)
                if manh < 0.68:
                    shade = 0.95 - (nx + ny) * 0.32
                    if manh < 0.26:
                        shade = 1.05
                    lit = max(0.35, min(1.0, shade))

            if lit > 0.0:
                hi = (255, 252, 236) if lit >= 0.95 else secondary[:3]
                base = accent[:3]
                blend = _lerp_rgb(base, hi, max(0.0, (lit - 0.45) / 0.55))
                r, g, b = blend
            buf[dst : dst + 4] = bytes((r, g, b, a))


def _synth_nameplate(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    """Synthesize a ``64x64`` (or scaled) Skies battle target nameplate RGBA8 buffer."""
    width = int(spec.get("width", 64))
    height = int(spec.get("height", 64))
    if width < 64 or height < 64 or width != height or width % 64 != 0:
        raise GvrError(
            f"nameplate dimensions must be a square multiple of 64, got {width}x{height}"
        )

    scale = width // 64
    text = str(spec.get("text", "WARDEN"))
    emblem = str(spec.get("emblem", "warden"))
    text_top = _parse_color(spec.get("text_color", "#FFFFFF"))[:3]
    text_bot = _parse_color(spec.get("text_bottom_color", "#D8ECFF"))[:3]
    outline_col = _parse_color(spec.get("outline_color", "#080C18"))
    accent = _parse_color(spec.get("accent_color", "#5AE4FF"))
    secondary = _parse_color(spec.get("secondary_color", "#FFE89A"))

    buf = bytearray(width * height * 4)

    # 1. Portrait emblem in top-left quadrant (32*scale x 32*scale)
    _draw_emblem_rgba(buf, width, 32 * scale, emblem, accent, secondary)

    # 2. Virtual 96x16 name strip split at col 64 into rows 32..47 and rows 48..63
    strip_w = 96 * scale
    strip_h = 16 * scale
    _end_x, mask = render_bitmap_text_mask(text, max_w=strip_w, max_h=strip_h, scale_y=scale)

    first_w = 64 * scale
    cont_w = 32 * scale
    for sy in range(strip_h):
        for sx in range(strip_w):
            v = mask[sy][sx]
            if v == 0:
                continue
            if v == 1:
                px_col = outline_col
            else:
                gt = max(0.0, min(1.0, (v - 2) / 6.0))
                rgb = _lerp_rgb(text_top, text_bot, gt)
                px_col = (rgb[0], rgb[1], rgb[2], 255)

            if sx < first_w:
                dx = sx
                dy = 32 * scale + sy
            else:
                dx = sx - first_w
                if dx >= cont_w:
                    continue
                dy = 48 * scale + sy
            dst = (dy * width + dx) * 4
            buf[dst : dst + 4] = bytes(px_col)

    return width, height, buf


# ---------------------------------------------------------------------------
# Procedural Seamless Field Surface Generators
# ---------------------------------------------------------------------------


def _hash_2d(ix: int, iy: int, seed: int) -> float:
    h = ((ix * 374761393) ^ (iy * 668265263) ^ (seed * 1442695041)) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def _synth_stone_tiles(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 128))
    height = int(spec.get("height", 128))
    tiles_x = max(1, int(spec.get("tiles_x", 4)))
    tiles_y = max(1, int(spec.get("tiles_y", 4)))
    seed = int(spec.get("seed", 101))
    base = _parse_color(spec.get("base_color", "#38527D"))[:3]
    hi_col = _parse_color(spec.get("highlight_color", "#668AC0"))[:3]
    grout = _parse_color(spec.get("grout_color", "#141D32"))[:3]
    rune = _parse_color(spec.get("accent_color", "#4FE3FF"))[:3]
    show_runes = bool(spec.get("runic_lines", True))

    buf = bytearray(width * height * 4)
    cell_w = width / tiles_x
    cell_h = height / tiles_y

    for y in range(height):
        for x in range(width):
            ty = int(y / cell_h) % tiles_y
            stagger = (cell_w * 0.5) if (ty & 1) else 0.0
            sx = (x + stagger) % width
            tx = int(sx / cell_w) % tiles_x
            fx = (sx % cell_w) / cell_w
            fy = (y % cell_h) / cell_h

            # Chamfered mortar border (periodic across tile boundaries)
            edge_dist = min(fx, 1.0 - fx, fy, 1.0 - fy)
            grain = (_hash_2d(x % width, y % height, seed) - 0.5) * 0.14
            tile_tint = (_hash_2d(tx, ty, seed + 7) - 0.5) * 0.18

            if edge_dist < 0.055:
                r, g, b = grout
            elif edge_dist < 0.11:
                # Top-left bright bevel vs bottom-right dark bevel
                bevel = 0.65 if (fx + fy < 1.0) else -0.45
                if bevel > 0:
                    r, g, b = _lerp_rgb(base, hi_col, bevel)
                else:
                    r, g, b = _lerp_rgb(base, grout, -bevel)
            else:
                t = max(0.0, min(1.0, 0.35 + tile_tint + grain))
                r, g, b = _lerp_rgb(base, hi_col, t)
                if show_runes:
                    # Subtle glowing arcane diamond circuit in alternating tiles
                    d = abs(fx - 0.5) + abs(fy - 0.5)
                    if abs(d - 0.27) < 0.025 and ((tx + ty) % 2 == 0):
                        r, g, b = _lerp_rgb((r, g, b), rune, 0.72)

            dst = (y * width + x) * 4
            buf[dst : dst + 4] = bytes((r, g, b, 255))
    return width, height, buf


def _synth_crystal_facets(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 128))
    height = int(spec.get("height", 128))
    cells = max(4, int(spec.get("cells", 14)))
    seed = int(spec.get("seed", 202))
    deep_col = _parse_color(spec.get("base_color", "#145A9E"))[:3]
    mid_col = _parse_color(spec.get("mid_color", "#3CC6FF"))[:3]
    ridge_col = _parse_color(spec.get("ridge_color", "#ECFFFF"))[:3]
    alpha = _clamp_u8(float(spec.get("alpha", 255)))

    rng = random.Random(seed)
    pts = [(rng.random(), rng.random(), rng.random()) for _ in range(cells)]
    buf = bytearray(width * height * 4)

    for y in range(height):
        v = y / height
        for x in range(width):
            u = x / width
            best_d1 = 1e9
            best_d2 = 1e9
            best_tone = 0.5
            for px, py, tone in pts:
                dx = abs(u - px)
                if dx > 0.5:
                    dx = 1.0 - dx
                dy = abs(v - py)
                if dy > 0.5:
                    dy = 1.0 - dy
                d = math.hypot(dx, dy)
                if d < best_d1:
                    best_d2 = best_d1
                    best_d1 = d
                    best_tone = tone
                elif d < best_d2:
                    best_d2 = d
            ridge = max(0.0, 1.0 - (best_d2 - best_d1) * 28.0)
            facet_col = _lerp_rgb(deep_col, mid_col, 0.25 + best_tone * 0.7)
            r, g, b = _lerp_rgb(facet_col, ridge_col, ridge**1.6)
            dst = (y * width + x) * 4
            buf[dst : dst + 4] = bytes((r, g, b, alpha))
    return width, height, buf


def _synth_runic_trim(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 128))
    height = int(spec.get("height", 64))
    seed = int(spec.get("seed", 303))
    slate = _parse_color(spec.get("base_color", "#202E4C"))[:3]
    gold = _parse_color(spec.get("trim_color", "#E5C668"))[:3]
    glow = _parse_color(spec.get("accent_color", "#52E8FF"))[:3]
    repeats = max(2, int(spec.get("repeats", 4)))

    buf = bytearray(width * height * 4)
    for y in range(height):
        v = y / height
        for x in range(width):
            u = x / width
            grain = (_hash_2d(x, y, seed) - 0.5) * 0.08
            r, g, b = _lerp_rgb(slate, (slate[0] + 24, slate[1] + 28, slate[2] + 40), 0.3 + grain)
            # Upper/lower metallic trim bands
            if 0.09 <= v < 0.17 or 0.83 <= v < 0.91:
                band_t = 0.7 if v < 0.5 else 0.45
                r, g, b = _lerp_rgb(slate, gold, band_t + grain)
            elif 0.22 <= v <= 0.78:
                # Repeating lunar chevron + crystal diamond frieze
                cell_u = (u * repeats) % 1.0
                cv = (v - 0.5) * 2.0  # -0.56..+0.56
                cu = (cell_u - 0.5) * 2.0
                diamond = abs(cu) * 0.75 + abs(cv)
                if 0.28 <= diamond <= 0.42 or abs(cv) < 0.07 and abs(cu) > 0.52:
                    r, g, b = _lerp_rgb(slate, glow, 0.9)
                elif diamond < 0.18:
                    r, g, b = _lerp_rgb(glow, (255, 255, 255), 0.6)
            dst = (y * width + x) * 4
            buf[dst : dst + 4] = bytes((r, g, b, 255))
    return width, height, buf


def _synth_starfield_inlay(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 128))
    height = int(spec.get("height", 128))
    seed = int(spec.get("seed", 404))
    bg_dark = _parse_color(spec.get("base_color", "#101B3C"))[:3]
    nebula = _parse_color(spec.get("nebula_color", "#2C6AB8"))[:3]
    gold = _parse_color(spec.get("ring_color", "#F0D37A"))[:3]
    star_col = _parse_color(spec.get("star_color", "#E6FCFF"))[:3]
    radial = bool(spec.get("radial", True))
    stars = max(8, int(spec.get("stars", 36)))

    rng = random.Random(seed)
    star_pts = [(rng.random(), rng.random(), 0.5 + 0.5 * rng.random()) for _ in range(stars)]
    buf = bytearray(width * height * 4)

    for y in range(height):
        v = y / height
        for x in range(width):
            u = x / width
            # Seamless sinusoidal cosmic nebula wave
            wave = (
                0.5
                + 0.28 * math.sin(2.0 * math.pi * (u + v) + 0.6)
                + 0.22 * math.cos(2.0 * math.pi * (2.0 * u - v))
            )
            r, g, b = _lerp_rgb(bg_dark, nebula, max(0.0, min(1.0, wave)))

            if radial:
                dist = math.hypot(u - 0.5, v - 0.5)
                ang = math.atan2(v - 0.5, u - 0.5)
                # Concentric golden astrolabe rings + 8 compass rays
                if abs(dist - 0.43) < 0.022 or abs(dist - 0.24) < 0.016:
                    r, g, b = _lerp_rgb((r, g, b), gold, 0.92)
                elif 0.24 < dist < 0.43 and abs(math.sin(ang * 4.0)) < 0.08:
                    r, g, b = _lerp_rgb((r, g, b), gold, 0.55)
                elif dist < 0.11:
                    r, g, b = _lerp_rgb(nebula, star_col, 1.0 - dist / 0.11)

            # Star glints
            for sx, sy, bright in star_pts:
                dx = abs(u - sx)
                if dx > 0.5:
                    dx = 1.0 - dx
                dy = abs(v - sy)
                if dy > 0.5:
                    dy = 1.0 - dy
                d_core = math.hypot(dx, dy)
                if d_core < 0.022 or (min(dx, dy) < 0.008 and max(dx, dy) < 0.036):
                    r, g, b = _lerp_rgb((r, g, b), star_col, min(1.0, bright))

            dst = (y * width + x) * 4
            buf[dst : dst + 4] = bytes((r, g, b, 255))
    return width, height, buf


def _synth_solid(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 16))
    height = int(spec.get("height", 16))
    col = _parse_color(spec.get("color", "#FFFFFFFF"))
    return width, height, bytearray(bytes(col) * (width * height))


def _synth_checker(spec: Mapping[str, Any]) -> tuple[int, int, bytearray]:
    width = int(spec.get("width", 32))
    height = int(spec.get("height", 32))
    cell = max(1, int(spec.get("cell_size", 8)))
    c0 = _parse_color(spec.get("color_a", "#FFFFFF"))
    c1 = _parse_color(spec.get("color_b", "#305090"))
    buf = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            c = c0 if (((x // cell) + (y // cell)) % 2 == 0) else c1
            dst = (y * width + x) * 4
            buf[dst : dst + 4] = bytes(c)
    return width, height, buf


def synthesize_rgba(spec: Mapping[str, Any]) -> tuple[int, int, bytes]:
    """Synthesize procedural RGBA8 pixels from a declarative texture recipe."""
    if not isinstance(spec, Mapping):
        raise GvrError("texture spec must be a JSON object")
    kind = str(spec.get("kind", spec.get("type", "stone_tiles"))).strip().lower()
    if kind == "nameplate":
        w, h, buf = _synth_nameplate(spec)
    elif kind == "stone_tiles":
        w, h, buf = _synth_stone_tiles(spec)
    elif kind == "crystal_facets":
        w, h, buf = _synth_crystal_facets(spec)
    elif kind == "runic_trim":
        w, h, buf = _synth_runic_trim(spec)
    elif kind == "starfield_inlay":
        w, h, buf = _synth_starfield_inlay(spec)
    elif kind == "solid":
        w, h, buf = _synth_solid(spec)
    elif kind == "checker":
        w, h, buf = _synth_checker(spec)
    else:
        raise GvrError(f"unsupported procedural texture kind {kind!r}")
    return w, h, bytes(buf)


def build_from_spec(
    spec: Mapping[str, Any] | str | Path,
    *,
    base_dir: Path | None = None,
) -> bytes:
    """Compile a declarative ``.gvr.json`` spec (dict or path) into big-endian GVR bytes."""
    loaded_spec: Mapping[str, Any]
    if isinstance(spec, (str, Path)):
        raw_p = Path(spec)
        if base_dir is not None:
            if raw_p.is_absolute():
                raise GvrError(f"texture path {spec!r} must be relative when base_dir is set")
            root = base_dir.resolve()
            cand = (root / raw_p).resolve()
            try:
                cand.relative_to(root)
            except ValueError as exc:
                raise GvrError(f"texture path {spec!r} escapes base directory {root}") from exc
        else:
            cand = raw_p
        if not cand.is_file():
            raise GvrError(f"texture recipe not found: {cand}")
        loaded_spec = json.loads(cand.read_text(encoding="utf-8"))
    elif isinstance(spec, Mapping):
        loaded_spec = spec
    else:
        raise GvrError(f"unsupported texture spec type {type(spec).__name__}")

    w, h, rgba = synthesize_rgba(loaded_spec)
    kind = str(loaded_spec.get("kind", loaded_spec.get("type", "stone_tiles"))).strip().lower()
    default_fmt = "rgb5a3" if kind in ("nameplate", "crystal_facets") else "rgb565"
    fmt = loaded_spec.get("format", default_fmt)
    global_index = int(loaded_spec.get("global_index", 0))
    return encode_gvr(rgba, w, h, fmt=fmt, global_index=global_index)


# ---------------------------------------------------------------------------
# Battle C Header / RGBA Constant Export (Zero Binary Game Data)
# ---------------------------------------------------------------------------


def format_nameplate_c_header(nameplates: Mapping[str, Mapping[str, Any]]) -> str:
    """Render deterministic UTF-8 C static RGBA8 arrays from nameplate recipes (optional utility)."""
    lines = [
        "/* Auto-generated from git-safe .gvr.json nameplate recipes (text-only RGBA8). */",
        "#ifndef SKY_SANCTUM_NAMEPLATES_H",
        "#define SKY_SANCTUM_NAMEPLATES_H",
        "#include <stdint.h>",
        "",
    ]
    for ident, spec in nameplates.items():
        w, h, rgba = synthesize_rgba(spec)
        lines.append(f"#define {ident.upper()}_W {w}u")
        lines.append(f"#define {ident.upper()}_H {h}u")
        lines.append(f"static const uint8_t {ident}[{w * h * 4}] = {{")
        for row_off in range(0, len(rgba), 24):
            vals = ",".join(f"{b}" for b in rgba[row_off : row_off + 24])
            lines.append(f"    {vals},")
        lines.append("};")
        lines.append("")
    lines.append("#endif")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _scan_embedded_gvrs(raw: bytes) -> list[tuple[int, GvrImage]]:
    """Scan an arbitrary container binary for embedded GCIX/GVRT textures."""
    out: list[tuple[int, GvrImage]] = []
    pos = 0
    while True:
        gvrt_off = raw.find(b"GVRT", pos)
        if gvrt_off < 0:
            break
        start = gvrt_off
        if gvrt_off >= 16 and raw[gvrt_off - 16 : gvrt_off - 12] in (b"GCIX", b"GBIX"):
            start = gvrt_off - 16
        elif gvrt_off >= 12 and raw[gvrt_off - 12 : gvrt_off - 8] in (b"GCIX", b"GBIX"):
            start = gvrt_off - 12
        try:
            img = decode_gvr(raw[start:])
            out.append((start, img))
        except GvrError:
            pass
        pos = gvrt_off + 4
    return out


def _cmd_inspect(args: argparse.Namespace) -> int:
    raw = args.input.read_bytes()
    try:
        from soa import aklz  # local import keeps module usable standalone

        raw = aklz.maybe_decompress(raw)
    except ImportError:
        pass

    if raw[:4] in (b"GCIX", b"GBIX", b"GVRT"):
        img = decode_gvr(raw)
        hsh = runtime_source_hash(img.payload[: texture_bytes(img.fmt, img.width, img.height)])
        print(
            f"{args.input.name}: {img.header_kind} {img.width}x{img.height} "
            f"fmt={img.format_name} (0x{img.fmt:02x}) flags=0x{img.flags:02x} "
            f"gid={img.global_index} payload={len(img.payload)}B hash=0x{hsh:016x}"
        )
        return 0

    # Check NMLD or raw binary scan
    if len(raw) >= 0x18 and raw[0x14:0x18] == b"NMLD":
        import mld

        mf = mld.loads(raw)
        entries = mld.parse_tex_directory(mf.tex_data)
        print(f"{args.input.name}: NMLD with {len(entries)} textures")
        for idx, (name, gbytes) in enumerate(entries):
            img = decode_gvr(gbytes)
            hsh = runtime_source_hash(img.payload[: texture_bytes(img.fmt, img.width, img.height)])
            print(
                f"  [{idx:3d}] {name:<16s} {img.width:4d}x{img.height:<4d} "
                f"{img.format_name:<7s} flags=0x{img.flags:02x} size={len(gbytes):6d} "
                f"hash=0x{hsh:016x}"
            )
        return 0

    found = _scan_embedded_gvrs(raw)
    print(f"{args.input.name}: found {len(found)} embedded GVRT blob(s)")
    for idx, (off, img) in enumerate(found):
        hsh = runtime_source_hash(img.payload[: texture_bytes(img.fmt, img.width, img.height)])
        print(
            f"  [{idx:2d}] @0x{off:06x} {img.header_kind} {img.width:4d}x{img.height:<4d} "
            f"{img.format_name:<7s} flags=0x{img.flags:02x} hash=0x{hsh:016x}"
        )
    _ = hashlib.sha256
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    spec_path = args.spec
    gvr_bytes = build_from_spec(spec_path)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(gvr_bytes)
    img = decode_gvr(gvr_bytes)
    if args.png is not None:
        args.png.parent.mkdir(parents=True, exist_ok=True)
        args.png.write_bytes(rgba_to_png(img.rgba, img.width, img.height))
    print(f"built {args.out} ({img.width}x{img.height}, {img.format_name}, {len(gvr_bytes)} bytes)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="inspect a .gvr or embedded GVRs in an .mld")
    p_ins.add_argument("input", type=Path, help="input .gvr or .mld path")
    p_ins.set_defaults(func=_cmd_inspect)

    p_bld = sub.add_parser("build", help="compile a .gvr.json procedural recipe to .gvr")
    p_bld.add_argument("spec", type=Path, help="path to .gvr.json specification")
    p_bld.add_argument("--out", "-o", type=Path, required=True, help="output .gvr path")
    p_bld.add_argument("--png", type=Path, help="optional PNG preview output path")
    p_bld.set_defaults(func=_cmd_build)

    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
