#!/usr/bin/env python3
"""Field and world-map MLD scene-object container inspector & patcher (T8/N8).

Reads, validates, dumps, and patches Skies of Arcadia Legends ``.mld`` files
(``/field/aNNNx.mld``, ``/field/fielRCx.mld``, and sub-models loaded by op 23).

Binary container layout (big-endian, optionally AKLZ-wrapped on disc):

  Header (0x18 bytes):
    +0x00  u32  obj_count          Number of 0x68-byte scene-object entries
    +0x04  u32  obj_table_offset   Always 0x18
    +0x08  u32  obj_data_offset    0x18 + obj_count * 0x68 (per-object metadata)
    +0x0C  u32  model_data_offset  32-byte aligned start of NJTL/NJCM model chunks
    +0x10  u32  tex_list_offset    32-byte aligned start of texture directory
    +0x14  4B   magic              b"NMLD"

  Each 0x68-byte (104-byte) scene-object entry (relocated by fn_801DAEB8):
    +0x00  u32       index         Sequential 0..obj_count-1 (fn_8010062C hint)
    +0x04  i32/u32   tblId         Object id (fn_8010A278 masks & 0xFFFF)
    +0x08  u32 ptr   list_08       -> [u32 count, u32...] (ground neighbor indices)
    +0x0C  u32 ptr   list_0c       -> [u32 count, u32...] (ground PVS / visibility)
    +0x10  u32 ptr   params        -> [u32 count, u32...] (functionParameters)
    +0x14  u32 ptr   models        -> [u32 count, u32...] (offsets into model_data)
    +0x18  u32 ptr   motions       -> [u32 count, u32...] (offsets into model_data)
    +0x1C  u32 ptr   texlists      -> [u32 count, u32...] (offsets into model_data)
    +0x20  u32 ptr   textures      -> {u32 entries_ptr, u32 count} + refs + 32B names
    +0x24  char[20]  name          Type string (fn_80100E68 / 0x802E2888)
    +0x38  u32[3]    unk38_40      Runtime scratch (0 on disc)
    +0x44  f32[3]    position      (x, y, z)
    +0x50  f32[3]    rotation      (rx, ry, rz) in degrees
    +0x5C  f32[3]    scale         (sx, sy, sz)

Outputs are emitted uncompressed in big-endian NMLD format, accepted directly
by ``fn_801C65BC`` (akFio raw path).

CLI examples:
    python tools/mld.py inspect extracted/field/a099a.mld
    python tools/mld.py dump extracted/field/a101b.mld --out a101b.json
    python tools/mld.py patch extracted/field/a099a.mld delta.json --out a099a.mld
    python tools/mld.py validate extracted/field/a101b.mld
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import math
import re
import struct
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import gvr  # noqa: E402
from soa import aklz  # noqa: E402
from soa import disc as disc_mod  # noqa: E402

HEADER_SIZE = 0x18
ENTRY_SIZE = 0x68
MAGIC = b"NMLD"
ALIGN_BYTES = 32
GAP_PATTERN = b"GAP "
NAME_FIELD_LEN = 20
TEX_NAME_LEN = 32
TEX_DIR_ENTRY_SIZE = 0x2C
TEX_REF_ENTRY_SIZE = 12


class MldError(Exception):
    """Raised when an MLD container or delta spec is malformed."""


class MldConflictError(MldError):
    """Raised when delta specs conflict with each other or the base MLD."""


@dataclass
class MldTextureRef:
    """An entry in a scene object's ``+0x20`` texture reference block."""

    name: str
    unk: int = 0
    flag: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "unk": self.unk, "flag": self.flag}

    @classmethod
    def from_dict(cls, obj: Mapping[str, Any]) -> MldTextureRef:
        name = str(obj["name"])
        if len(name.encode("ascii")) >= TEX_NAME_LEN:
            raise MldError(f"texture name {name!r} exceeds {TEX_NAME_LEN - 1} ASCII bytes")
        return cls(
            name=name,
            unk=int(obj.get("unk", 0)) & 0xFFFFFFFF,
            flag=int(obj.get("flag", 0)) & 0xFFFFFFFF,
        )


@dataclass
class MldObject:
    """A single ``0x68``-byte scene object entry and its metadata block."""

    index: int
    id: int
    name: str
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    params: list[int] = field(default_factory=list)
    list_08: list[int] = field(default_factory=list)
    list_0c: list[int] = field(default_factory=list)
    # Offsets relative to model_data_offset (None represents a NULL pointer 0 on disc).
    models: list[int | None] = field(default_factory=list)
    motions: list[int | None] = field(default_factory=list)
    texlists: list[int | None] = field(default_factory=list)
    textures: list[MldTextureRef] = field(default_factory=list)
    raw_id: int | None = None
    unk38: int = 0
    unk3c: int = 0
    unk40: int = 0

    def effective_raw_id(self) -> int:
        return self.id if self.raw_id is None else self.raw_id

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "index": self.index,
            "id": self.id,
            "name": self.name,
            "position": list(self.position),
            "rotation": list(self.rotation),
            "scale": list(self.scale),
            "params": list(self.params),
            "list_08": list(self.list_08),
            "list_0c": list(self.list_0c),
            "models": list(self.models),
            "motions": list(self.motions),
            "texlists": list(self.texlists),
            "textures": [t.to_dict() for t in self.textures],
        }
        raw = self.effective_raw_id()
        if raw != self.id:
            out["raw_id"] = raw
        if self.unk38 or self.unk3c or self.unk40:
            out["unk38"] = self.unk38
            out["unk3c"] = self.unk3c
            out["unk40"] = self.unk40
        return out


@dataclass
class MldFile:
    """Parsed uncompressed ``NMLD`` container."""

    objects: list[MldObject]
    model_data: bytes
    tex_data: bytes
    obj_table_offset: int = HEADER_SIZE
    obj_data_offset: int = HEADER_SIZE
    model_data_offset: int = HEADER_SIZE
    tex_list_offset: int = HEADER_SIZE
    magic: bytes = MAGIC
    meta_padding: bytes | None = None

    @property
    def tex_names(self) -> list[str]:
        return parse_tex_directory_names(self.tex_data)


def _align_up(value: int, align: int = ALIGN_BYTES) -> int:
    return (value + align - 1) & ~(align - 1)


def _gap_pad(length: int) -> bytes:
    if length <= 0:
        return b""
    reps = (length + len(GAP_PATTERN) - 1) // len(GAP_PATTERN)
    return (GAP_PATTERN * reps)[:length]


def _read_u32(buf: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(buf):
        raise MldError(f"u32 read out of bounds at 0x{offset:x} (len=0x{len(buf):x})")
    return struct.unpack_from(">I", buf, offset)[0]


def _read_i32(buf: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(buf):
        raise MldError(f"i32 read out of bounds at 0x{offset:x} (len=0x{len(buf):x})")
    return struct.unpack_from(">i", buf, offset)[0]


def _read_u32_list(buf: bytes, offset: int) -> tuple[list[int], int]:
    count = _read_u32(buf, offset)
    end = offset + 4 + count * 4
    if end > len(buf):
        raise MldError(
            f"u32 list at 0x{offset:x} (count={count}) overflows buffer (len=0x{len(buf):x})"
        )
    items = list(struct.unpack_from(f">{count}I", buf, offset + 4)) if count else []
    return items, end


def parse_tex_directory_names(tex_data: bytes) -> list[str]:
    """Read texture names from the ``[tex_list_offset, end)`` directory."""
    if len(tex_data) < 4:
        return []
    count = struct.unpack_from(">I", tex_data, 0)[0]
    if 4 + count * TEX_DIR_ENTRY_SIZE > len(tex_data):
        raise MldError(
            f"texture directory count={count} overflows tex_data (len=0x{len(tex_data):x})"
        )
    names: list[str] = []
    for k in range(count):
        base = 4 + k * TEX_DIR_ENTRY_SIZE
        raw_name = tex_data[base : base + TEX_NAME_LEN].split(b"\x00", 1)[0]
        names.append(raw_name.decode("ascii", errors="replace"))
    return names


def parse_tex_directory(tex_data: bytes) -> list[tuple[str, bytes]]:
    """Decode ``[tex_list_offset, end)`` into ``[(name, gvr_bytes), ...]``."""
    if len(tex_data) < 4:
        return []
    count = struct.unpack_from(">I", tex_data, 0)[0]
    dir_end = 4 + count * TEX_DIR_ENTRY_SIZE
    if dir_end > len(tex_data):
        raise MldError(
            f"texture directory count={count} overflows tex_data (len=0x{len(tex_data):x})"
        )
    if count == 0:
        return []
    cur = dir_end
    while cur < len(tex_data) and tex_data[cur] == 0:
        cur += 1
    out: list[tuple[str, bytes]] = []
    for k in range(count):
        base = 4 + k * TEX_DIR_ENTRY_SIZE
        raw_name = tex_data[base : base + TEX_NAME_LEN].split(b"\x00", 1)[0]
        name = raw_name.decode("ascii", errors="replace")
        _u0, _u1, sz = struct.unpack_from(">III", tex_data, base + TEX_NAME_LEN)
        if sz == 0 or cur + sz > len(tex_data):
            raise MldError(
                f"texture[{k}] {name!r} size={sz} at 0x{cur:x} overflows tex_data "
                f"(len=0x{len(tex_data):x})"
            )
        out.append((name, tex_data[cur : cur + sz]))
        cur += sz
    return out


def build_tex_data(entries: Sequence[tuple[str, bytes]], *, validate_gvr: bool = True) -> bytes:
    """Serialize ``[(name, gvr_bytes), ...]`` into a ``[tex_list_offset, end)`` block."""
    if not entries:
        return struct.pack(">I", 0) + b"\x00" * (ALIGN_BYTES - 4)
    buf = bytearray(struct.pack(">I", len(entries)))
    seen_low: set[str] = set()
    blobs: list[bytes] = []
    for idx, (name, raw_gvr) in enumerate(entries):
        nb = name.encode("ascii")
        if not nb or len(nb) >= TEX_NAME_LEN:
            raise MldError(
                f"texture[{idx}] name {name!r} must be 1..{TEX_NAME_LEN - 1} ASCII bytes"
            )
        low = name.lower()
        if low in seen_low:
            raise MldConflictError(f"duplicate texture name {name!r} in MLD tex_data")
        seen_low.add(low)
        if validate_gvr:
            try:
                gvr.parse_gvr_header(raw_gvr)
            except gvr.GvrError as exc:
                raise MldError(f"texture[{idx}] {name!r} invalid GVR payload: {exc}") from exc
        elif not raw_gvr:
            raise MldError(f"texture[{idx}] {name!r} has empty payload")
        buf.extend(nb + b"\x00" * (TEX_NAME_LEN - len(nb)))
        buf.extend(struct.pack(">III", 0, 0x80000000, len(raw_gvr)))
        blobs.append(raw_gvr)
    pad_len = _align_up(len(buf), ALIGN_BYTES) - len(buf)
    if pad_len:
        buf.extend(b"\x00" * pad_len)
    for blob in blobs:
        buf.extend(blob)
    return bytes(buf)


def replace_texture_in_tex_data(tex_data: bytes, target: str | int, new_gvr: bytes) -> bytes:
    """Replace an embedded GVR texture by name or index inside an NMLD ``tex_data`` block."""
    entries = parse_tex_directory(tex_data)
    if not entries:
        raise MldError("MLD contains no embedded textures to replace")
    hit_idx: int | None = None
    if isinstance(target, int):
        if not (0 <= target < len(entries)):
            raise MldError(f"texture index {target} out of range 0..{len(entries) - 1}")
        hit_idx = target
    else:
        want = str(target).lower()
        for i, (nm, _) in enumerate(entries):
            if nm.lower() == want:
                hit_idx = i
                break
        if hit_idx is None:
            raise MldError(f"texture {target!r} not found in MLD")
    entries[hit_idx] = (entries[hit_idx][0], new_gvr)
    return build_tex_data(entries)


def replace_texture(
    target_mld: MldFile | bytes,
    target: str | int,
    new_gvr: bytes,
) -> MldFile | bytes:
    """Replace an embedded GVR texture inside an NMLD or raw/AKLZ bchara MLD container."""
    try:
        gvr.parse_gvr_header(new_gvr)
    except gvr.GvrError as exc:
        raise MldError(f"invalid replacement GVR payload: {exc}") from exc

    if isinstance(target_mld, MldFile):
        new_tex = replace_texture_in_tex_data(target_mld.tex_data, target, new_gvr)
        return loads(
            dumps(
                MldFile(
                    objects=copy.deepcopy(target_mld.objects),
                    model_data=target_mld.model_data,
                    tex_data=new_tex,
                    meta_padding=target_mld.meta_padding,
                )
            )
        )

    raw = aklz.maybe_decompress(bytes(target_mld))
    if len(raw) >= HEADER_SIZE and raw[0x14:0x18] == MAGIC:
        mf = loads(raw)
        new_tex = replace_texture_in_tex_data(mf.tex_data, target, new_gvr)
        return dumps(
            MldFile(
                objects=mf.objects,
                model_data=mf.model_data,
                tex_data=new_tex,
                meta_padding=mf.meta_padding,
            )
        )

    # Non-NMLD (e.g. battle/bchara MG/MB MLD): locate embedded GCIX/GVRT by index and swap
    # in place when byte lengths match so internal offset tables stay invariant.
    if not isinstance(target, int):
        raise MldError("non-NMLD container texture replacement requires integer GVR index")
    spans: list[tuple[int, int]] = []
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
        dsz = struct.unpack_from("<I", raw, gvrt_off + 4)[0]
        end = gvrt_off + 8 + dsz
        if end <= len(raw):
            spans.append((start, end))
        pos = gvrt_off + 4
    if not (0 <= target < len(spans)):
        raise MldError(f"GVR index {target} out of range (found {len(spans)} GVRT chunk(s))")
    s0, s1 = spans[target]
    if len(new_gvr) != (s1 - s0):
        raise MldError(
            f"in-place bchara GVR[{target}] length mismatch: old={s1 - s0}B new={len(new_gvr)}B"
        )
    out = bytearray(raw)
    out[s0:s1] = new_gvr
    return bytes(out)


def loads(raw_data: bytes) -> MldFile:
    """Parse an MLD payload (decompressed automatically if AKLZ-wrapped)."""
    data = aklz.maybe_decompress(raw_data)
    if len(data) < HEADER_SIZE:
        raise MldError(f"MLD too short ({len(data)} bytes < {HEADER_SIZE})")

    obj_count, tbl_off, obj_data_off, model_off, tex_off = struct.unpack_from(">5I", data, 0)
    magic = data[0x14:0x18]
    if magic != MAGIC:
        raise MldError(f"unexpected MLD magic {magic!r}, expected {MAGIC!r}")
    if tbl_off != HEADER_SIZE:
        raise MldError(f"unexpected obj_table_offset 0x{tbl_off:x}, expected 0x{HEADER_SIZE:x}")
    expected_obj_data = tbl_off + obj_count * ENTRY_SIZE
    if expected_obj_data > len(data):
        raise MldError(f"object table overflows file (count={obj_count}, len=0x{len(data):x})")
    if obj_data_off < expected_obj_data or obj_data_off > model_off:
        raise MldError(
            f"invalid obj_data_offset 0x{obj_data_off:x} "
            f"(expected >= 0x{expected_obj_data:x}, <= model_off=0x{model_off:x})"
        )
    if model_off > tex_off or tex_off > len(data):
        raise MldError(
            f"invalid section offsets model=0x{model_off:x} tex=0x{tex_off:x} len=0x{len(data):x}"
        )

    model_size = tex_off - model_off

    def to_rel(ptr: int, label: str) -> int | None:
        if ptr == 0:
            return None
        if ptr < model_off or ptr >= tex_off:
            raise MldError(f"{label} pointer 0x{ptr:x} outside [0x{model_off:x}, 0x{tex_off:x})")
        return ptr - model_off

    objects: list[MldObject] = []
    max_meta_end = obj_data_off
    for i in range(obj_count):
        base = tbl_off + i * ENTRY_SIZE
        entry = data[base : base + ENTRY_SIZE]
        idx = struct.unpack_from(">I", entry, 0x00)[0]
        raw_id = struct.unpack_from(">i", entry, 0x04)[0]
        p08, p0c, p10, p14, p18, p1c, p20 = struct.unpack_from(">7I", entry, 0x08)
        name_raw = entry[0x24 : 0x24 + NAME_FIELD_LEN]
        name = name_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        unk38, unk3c, unk40 = struct.unpack_from(">3I", entry, 0x38)
        pos = struct.unpack_from(">3f", entry, 0x44)
        rot = struct.unpack_from(">3f", entry, 0x50)
        scl = struct.unpack_from(">3f", entry, 0x5C)

        list_08, e08 = _read_u32_list(data, p08) if p08 else ([], obj_data_off)
        list_0c, e0c = _read_u32_list(data, p0c) if p0c else ([], obj_data_off)
        params, e10 = _read_u32_list(data, p10) if p10 else ([], obj_data_off)
        raw_models, e14 = _read_u32_list(data, p14) if p14 else ([], obj_data_off)
        raw_motions, e18 = _read_u32_list(data, p18) if p18 else ([], obj_data_off)
        raw_texlists, e1c = _read_u32_list(data, p1c) if p1c else ([], obj_data_off)

        models = [to_rel(p, f"obj[{i}].models") for p in raw_models]
        motions = [to_rel(p, f"obj[{i}].motions") for p in raw_motions]
        texlists = [to_rel(p, f"obj[{i}].texlists") for p in raw_texlists]

        textures: list[MldTextureRef] = []
        e20 = obj_data_off
        if p20:
            fp = _read_u32(data, p20)
            c20 = _read_u32(data, p20 + 4)
            e20 = p20 + 8
            if c20 > 0:
                if fp < obj_data_off or fp + c20 * TEX_REF_ENTRY_SIZE > model_off:
                    raise MldError(
                        f"obj[{i}].textures entries_ptr=0x{fp:x} (count={c20}) out of range"
                    )
                e20 = max(e20, fp + c20 * TEX_REF_ENTRY_SIZE)
                for k in range(c20):
                    sp, unk, flag = struct.unpack_from(">3I", data, fp + k * TEX_REF_ENTRY_SIZE)
                    if sp:
                        if sp < obj_data_off or sp + TEX_NAME_LEN > model_off:
                            raise MldError(f"obj[{i}].textures[{k}] name_ptr=0x{sp:x} out of range")
                        tname = (
                            data[sp : sp + TEX_NAME_LEN]
                            .split(b"\x00", 1)[0]
                            .decode("ascii", errors="replace")
                        )
                        e20 = max(e20, sp + TEX_NAME_LEN)
                    else:
                        tname = ""
                    textures.append(MldTextureRef(name=tname, unk=unk, flag=flag))

        max_meta_end = max(max_meta_end, e08, e0c, e10, e14, e18, e1c, e20)
        obj_id = raw_id & 0xFFFF
        objects.append(
            MldObject(
                index=idx,
                id=obj_id,
                raw_id=raw_id if raw_id != obj_id else None,
                name=name,
                position=(float(pos[0]), float(pos[1]), float(pos[2])),
                rotation=(float(rot[0]), float(rot[1]), float(rot[2])),
                scale=(float(scl[0]), float(scl[1]), float(scl[2])),
                params=params,
                list_08=list_08,
                list_0c=list_0c,
                models=models,
                motions=motions,
                texlists=texlists,
                textures=textures,
                unk38=unk38,
                unk3c=unk3c,
                unk40=unk40,
            )
        )

    meta_padding = data[max_meta_end:model_off] if max_meta_end <= model_off else b""
    model_data = data[model_off:tex_off]
    tex_data = data[tex_off:]

    # Sanity-check any relative offsets we didn't catch against model_size
    for obj in objects:
        for lst in (obj.models, obj.motions, obj.texlists):
            for rel in lst:
                if rel is not None and not (0 <= rel < model_size):
                    raise MldError(f"relative offset 0x{rel:x} outside model_data")

    return MldFile(
        objects=objects,
        model_data=model_data,
        tex_data=tex_data,
        obj_table_offset=tbl_off,
        obj_data_offset=obj_data_off,
        model_data_offset=model_off,
        tex_list_offset=tex_off,
        magic=magic,
        meta_padding=meta_padding,
    )


def _resolve_input_bytes(path_arg: str | Path, data_root: Path | None = None) -> bytes:
    p = Path(path_arg)
    if p.is_file():
        return p.read_bytes()
    if data_root is not None:
        rel = str(path_arg).replace("\\", "/").lstrip("/")
        if "/" not in rel:
            if not rel.lower().endswith(".mld"):
                rel = f"field/a{rel}.mld" if not rel.startswith("a") else f"field/{rel}.mld"
            else:
                rel = f"field/{rel}"
        with disc_mod.open_data(data_root) as src:
            return src.read_path(rel)
    raise FileNotFoundError(f"MLD file not found: {path_arg}")


def load(path_arg: str | Path, *, data_root: Path | None = None) -> MldFile:
    """Load and parse an MLD from a host file path or disc extraction/ISO."""
    return loads(_resolve_input_bytes(path_arg, data_root=data_root))


def dumps(mld: MldFile) -> bytes:
    """Serialize an :class:`MldFile` to uncompressed big-endian ``NMLD`` bytes."""
    obj_count = len(mld.objects)
    tbl_off = HEADER_SIZE
    obj_data_off = tbl_off + obj_count * ENTRY_SIZE

    meta_buf = bytearray()
    entry_table = bytearray(obj_count * ENTRY_SIZE)

    # First pass builds the sequential metadata pool and records each entry's
    # pointers relative to obj_data_off; model/motion/texlist entries are patched
    # once model_data_offset is known.
    model_ptr_patch_sites: list[tuple[int, int]] = []  # (meta_offset, rel_in_model_data)
    sentinel_fp_sites: list[int] = []  # meta_offset of empty p20 entries_ptr

    for i, obj in enumerate(mld.objects):
        name_bytes = obj.name.encode("ascii")
        if len(name_bytes) >= NAME_FIELD_LEN:
            raise MldError(
                f"object[{i}] name {obj.name!r} exceeds {NAME_FIELD_LEN - 1} ASCII bytes"
            )

        def write_u32_list(vals: Sequence[int]) -> int:
            ptr = obj_data_off + len(meta_buf)
            meta_buf.extend(struct.pack(">I", len(vals)))
            if vals:
                meta_buf.extend(struct.pack(f">{len(vals)}I", *(v & 0xFFFFFFFF for v in vals)))
            return ptr

        def write_rel_list(rels: Sequence[int | None], obj_idx: int = i) -> int:
            ptr = obj_data_off + len(meta_buf)
            meta_buf.extend(struct.pack(">I", len(rels)))
            for rel in rels:
                if rel is not None:
                    if rel < 0 or rel >= len(mld.model_data):
                        raise MldError(
                            f"object[{obj_idx}] model_data relative offset 0x{rel:x} "
                            f"out of bounds (len=0x{len(mld.model_data):x})"
                        )
                    model_ptr_patch_sites.append((len(meta_buf), rel))
                meta_buf.extend(b"\x00\x00\x00\x00")
            return ptr

        p08 = write_u32_list(obj.list_08)
        p0c = write_u32_list(obj.list_0c)
        p10 = write_u32_list(obj.params)
        p14 = write_rel_list(obj.models)
        p18 = write_rel_list(obj.motions)
        p1c = write_rel_list(obj.texlists)

        p20 = obj_data_off + len(meta_buf)
        c20 = len(obj.textures)
        if c20 == 0:
            # On disc, empty p20 has entries_ptr pointing immediately after the 8-byte header
            # (which equals model_data_offset on the final object).
            fp = obj_data_off + len(meta_buf) + 8
            if i == obj_count - 1:
                sentinel_fp_sites.append(len(meta_buf))
            meta_buf.extend(struct.pack(">2I", fp, 0))
        else:
            fp = obj_data_off + len(meta_buf) + 8
            meta_buf.extend(struct.pack(">2I", fp, c20))
            str_base = obj_data_off + len(meta_buf) + c20 * TEX_REF_ENTRY_SIZE
            for k, tref in enumerate(obj.textures):
                sp = str_base + k * TEX_NAME_LEN
                meta_buf.extend(struct.pack(">3I", sp, tref.unk, tref.flag))
            for tref in obj.textures:
                tb = tref.name.encode("ascii")
                if len(tb) >= TEX_NAME_LEN:
                    raise MldError(f"texture name {tref.name!r} too long")
                meta_buf.extend(tb + b"\x00" * (TEX_NAME_LEN - len(tb)))

        raw_id = obj.effective_raw_id()
        eb = i * ENTRY_SIZE
        struct.pack_into(">I", entry_table, eb + 0x00, obj.index & 0xFFFFFFFF)
        struct.pack_into(">i", entry_table, eb + 0x04, raw_id)
        struct.pack_into(">7I", entry_table, eb + 0x08, p08, p0c, p10, p14, p18, p1c, p20)
        entry_table[eb + 0x24 : eb + 0x24 + NAME_FIELD_LEN] = name_bytes + b"\x00" * (
            NAME_FIELD_LEN - len(name_bytes)
        )
        struct.pack_into(">3I", entry_table, eb + 0x38, obj.unk38, obj.unk3c, obj.unk40)
        struct.pack_into(">3f", entry_table, eb + 0x44, *obj.position)
        struct.pack_into(">3f", entry_table, eb + 0x50, *obj.rotation)
        struct.pack_into(">3f", entry_table, eb + 0x5C, *obj.scale)

    meta_end = obj_data_off + len(meta_buf)
    if mld.meta_padding is not None and (meta_end + len(mld.meta_padding)) % ALIGN_BYTES == 0:
        pad = mld.meta_padding
    else:
        aligned = _align_up(meta_end, ALIGN_BYTES)
        pad = _gap_pad(aligned - meta_end)

    model_off = meta_end + len(pad)
    for meta_off, rel in model_ptr_patch_sites:
        struct.pack_into(">I", meta_buf, meta_off, model_off + rel)

    # Note: on disc, the last entry's empty p20 entries_ptr points to meta_end + 8
    # (which equals model_off when pad == b"", or meta_end when GAP padding follows).
    # In a099a.mld (which has 24 bytes of GAP padding), the last entry's p20 fp is
    # 0x2d88 = meta_end (not model_off!), so keeping fp = meta_off_of_p20 + 8 preserves
    # exact byte-for-byte identity with a099a.mld!
    _ = sentinel_fp_sites

    tex_off = model_off + len(mld.model_data)
    header = struct.pack(">5I4s", obj_count, tbl_off, obj_data_off, model_off, tex_off, MAGIC)
    return header + bytes(entry_table) + bytes(meta_buf) + pad + mld.model_data + mld.tex_data


def validate(mld: MldFile, *, check_gvr: bool = False) -> list[str]:
    """Validate structural invariants of an :class:`MldFile`. Returns error strings."""
    errors: list[str] = []
    if mld.magic != MAGIC:
        errors.append(f"bad magic {mld.magic!r}")
    if mld.obj_table_offset != HEADER_SIZE:
        errors.append(f"obj_table_offset=0x{mld.obj_table_offset:x} != 0x{HEADER_SIZE:x}")
    expected_obj_data = HEADER_SIZE + len(mld.objects) * ENTRY_SIZE
    if mld.obj_data_offset != expected_obj_data:
        errors.append(
            f"obj_data_offset=0x{mld.obj_data_offset:x} != expected 0x{expected_obj_data:x}"
        )
    if mld.model_data_offset % ALIGN_BYTES != 0:
        errors.append(
            f"model_data_offset=0x{mld.model_data_offset:x} is not {ALIGN_BYTES}-byte aligned"
        )
    if mld.tex_list_offset % ALIGN_BYTES != 0:
        errors.append(
            f"tex_list_offset=0x{mld.tex_list_offset:x} is not {ALIGN_BYTES}-byte aligned"
        )
    for i, obj in enumerate(mld.objects):
        if len(obj.name.encode("ascii", errors="replace")) >= NAME_FIELD_LEN:
            errors.append(f"object[{i}] name {obj.name!r} too long")
        for kind, lst in (
            ("models", obj.models),
            ("motions", obj.motions),
            ("texlists", obj.texlists),
        ):
            for k, rel in enumerate(lst):
                if rel is not None and not (0 <= rel < len(mld.model_data)):
                    errors.append(f"object[{i}].{kind}[{k}] rel=0x{rel:x} outside model_data")
    try:
        entries = parse_tex_directory(mld.tex_data)
        for idx_t, (tname, tblob) in enumerate(entries):
            if check_gvr or tblob[:4] in (b"GCIX", b"GBIX", b"GVRT"):
                try:
                    gvr.parse_gvr_header(tblob)
                except gvr.GvrError as exc:
                    errors.append(f"tex_data[{idx_t}] {tname!r}: {exc}")
    except MldError as exc:
        errors.append(str(exc))
    return errors


def dump_json(mld: MldFile) -> dict[str, Any]:
    """Convert an :class:`MldFile` into a git-safe JSON-serializable dict."""
    total_size = mld.tex_list_offset + len(mld.tex_data)
    return {
        "format": mld.magic.decode("ascii", errors="replace"),
        "header": {
            "object_count": len(mld.objects),
            "obj_table_offset": mld.obj_table_offset,
            "obj_data_offset": mld.obj_data_offset,
            "model_data_offset": mld.model_data_offset,
            "tex_list_offset": mld.tex_list_offset,
            "model_data_size": len(mld.model_data),
            "tex_data_size": len(mld.tex_data),
            "total_size": total_size,
        },
        "textures": mld.tex_names,
        "objects": [obj.to_dict() for obj in mld.objects],
    }


def summarize(mld: MldFile) -> str:
    """Return a concise human-readable summary of chunks and 0x68 scene objects."""
    total = mld.tex_list_offset + len(mld.tex_data)
    lines = [
        f"NMLD: {len(mld.objects)} objects, {len(mld.tex_names)} textures, {total} bytes",
        f"  header: obj_table=0x{mld.obj_table_offset:x} obj_data=0x{mld.obj_data_offset:x} "
        f"model_data=0x{mld.model_data_offset:x} (0x{len(mld.model_data):x} B) "
        f"tex_list=0x{mld.tex_list_offset:x} (0x{len(mld.tex_data):x} B)",
    ]
    for obj in mld.objects:
        px, py, pz = obj.position
        rx, ry, rz = obj.rotation
        sx, sy, sz = obj.scale
        lines.append(
            f"  [{obj.index:3d}] id={obj.id:5d} {obj.name:<15s} "
            f"pos=({px:.2f}, {py:.2f}, {pz:.2f}) "
            f"rot=({rx:.1f}, {ry:.1f}, {rz:.1f}) "
            f"scale=({sx:.2f}, {sy:.2f}, {sz:.2f}) "
            f"params={len(obj.params)} models={len(obj.models)}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Minimal Ninja NJCM hit-volume chunk builder (for fn_801C7D0C / fn_80222C80)
# ---------------------------------------------------------------------------


def _encode_pof0(offsets_from_njcm_base: Sequence[int]) -> bytes:
    """Encode big-endian POF0 pointer relocation stream (fn_801C8828)."""
    out = bytearray()
    prev = 0
    for off in offsets_from_njcm_base:
        if off % 4 != 0 or off < prev:
            raise MldError(f"invalid POF0 offset 0x{off:x} after 0x{prev:x}")
        diff_words = (off - prev) // 4
        if diff_words < 0x40:
            out.append(0x40 | diff_words)
        elif diff_words < 0x4000:
            val = 0x8000 | diff_words
            out.extend(struct.pack(">H", val))
        else:
            val = 0xC0000000 | diff_words
            out.extend(struct.pack(">I", val))
        prev = off
    while len(out) % 4 != 0:
        out.append(0)
    return bytes(out)


def build_box_hit_volume(hx: float = 0.5, hy: float = 0.5, hz: float = 0.5) -> bytes:
    """Build a minimal 32-byte-aligned NJCM box hit-volume model chunk.

    Accepted by ``fn_801DA51C`` (POF0 relocation), ``fn_801DA4D0``, and
    ``fn_801C7D0C`` (box hit shape from 8 corner vertices, ``plist = 0xFF``).
    """
    if hx <= 0 or hy <= 0 or hz <= 0:
        raise MldError(f"hit_volume half_extents must be positive, got {(hx, hy, hz)}")

    # Root NJS_OBJECT (52 B) -> child NJS_OBJECT (52 B) -> NJS_CNK_MODEL (24 B)
    root_off = 0x00
    child_off = 0x34
    model_off = 0x68
    vlist_off = 0x80

    # Ninja vertex chunk type 0x29 (NJ_CHUNK_VOR_VN: pos f32[3] + normal f32[3])
    # Header word: (word_count=49, chunk_type=0x29), then u16 count=8, u16 base=0
    inv_sqrt3 = 1.0 / math.sqrt(3.0)
    vlist = bytearray(struct.pack(">4H", 49, 0x0029, 8, 0))
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                vlist.extend(
                    struct.pack(
                        ">6f",
                        sx * hx,
                        sy * hy,
                        sz * hz,
                        sx * inv_sqrt3,
                        sy * inv_sqrt3,
                        sz * inv_sqrt3,
                    )
                )
    vlist.extend(struct.pack(">I", 0x000000FF))  # end of vlist

    plist_off = vlist_off + len(vlist)
    plist = struct.pack(">I", 0x000000FF)  # end of plist -> kind 0 (box) in fn_801C7D0C

    njcm_body_size = plist_off + len(plist)

    root_obj = struct.pack(
        ">2I3f3i3f2I",
        0x0000000F,  # evalflags: hidden root
        0,  # model
        0.0,
        0.0,
        0.0,
        0,
        0,
        0,
        1.0,
        1.0,
        1.0,
        child_off,
        0,
    )
    child_obj = struct.pack(
        ">2I3f3i3f2I",
        0x00000017,  # evalflags: hidden + model
        model_off,
        0.0,
        0.0,
        0.0,
        0,
        0,
        0,
        1.0,
        1.0,
        1.0,
        0,
        0,
    )
    radius = math.sqrt(hx * hx + hy * hy + hz * hz)
    njs_model = struct.pack(
        ">2I4f",
        vlist_off,
        plist_off,
        0.0,
        0.0,
        0.0,
        radius,
    )

    # Relocated fields relative to njcm_base:
    # root.child (+0x2C), child.model (+0x34+0x04=0x38), model.vlist (+0x68), model.plist (+0x6C)
    pof0_payload = _encode_pof0(
        [root_off + 0x2C, child_off + 0x04, model_off + 0x00, model_off + 0x04]
    )
    pof0_chunk = b"POF0" + struct.pack(">I", len(pof0_payload)) + pof0_payload
    njcm_chunk = (
        b"NJCM"
        + struct.pack(">I", njcm_body_size)
        + root_obj
        + child_obj
        + njs_model
        + bytes(vlist)
        + plist
        + pof0_chunk
    )

    unpadded_total = 16 + len(njcm_chunk)
    total_size = _align_up(unpadded_total, ALIGN_BYTES)
    wrapper = struct.pack(">4I", 0x10, total_size, 0, 0)
    return wrapper + njcm_chunk + b"\x00" * (total_size - unpadded_total)


# ---------------------------------------------------------------------------
# T8: Custom 3D Mesh Parser, Vertex-Colored NJCM & Walkable GRND Compiler
# ---------------------------------------------------------------------------

VALID_COLLISION_MODES = ("none", "floor", "wall", "both")


@dataclass(frozen=True)
class MeshMaterial:
    """Material settings for a Ninja Chunk part (vertex-lit or UV-textured)."""

    name: str = "default"
    diffuse: tuple[int, int, int, int] = (255, 255, 255, 255)
    ambient: tuple[int, int, int, int] = (255, 255, 255, 255)
    unlit: bool = False
    double_sided: bool = False
    translucent: bool = False
    texture: str | None = None
    wrap_u: str = "repeat"
    wrap_v: str = "repeat"
    filter_mode: str = "bilinear"
    uv_scale: int = 256


@dataclass
class MeshPart:
    """A single sub-mesh compiled to one ``NJS_CNK_OBJECT``/``NJS_CNK_MODEL``."""

    name: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    normals: list[tuple[float, float, float]] | None = None
    colors: list[tuple[int, int, int, int]] | None = None
    uvs: list[tuple[float, float]] | None = None
    material: MeshMaterial = field(default_factory=MeshMaterial)
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    visible: bool = True
    collision: str = "none"
    encounter_zone: int = 0


@dataclass
class MeshData:
    """In-memory 3D mesh composed of one or more :class:`MeshPart` objects."""

    name: str = "custom_mesh"
    parts: list[MeshPart] = field(default_factory=list)
    textures: dict[str, bytes] = field(default_factory=dict)


def _clamp_u8(val: float) -> int:
    return max(0, min(255, int(round(val))))


def _parse_rgba(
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
        raise MldError(f"invalid hex color {val!r}; expected RRGGBB or RRGGBBAA")
    if isinstance(val, (list, tuple)) and len(val) in (3, 4):
        is_float_norm = any(isinstance(c, float) for c in val) and max(float(c) for c in val) <= 1.0
        scale = 255.0 if is_float_norm else 1.0
        r = _clamp_u8(float(val[0]) * scale)
        g = _clamp_u8(float(val[1]) * scale)
        b = _clamp_u8(float(val[2]) * scale)
        a = _clamp_u8(float(val[3]) * scale) if len(val) == 4 else 255
        return (r, g, b, a)
    raise MldError(f"invalid RGBA color {val!r}")


def _bams_deg(deg: float) -> int:
    """Convert angle in degrees into signed 32-bit Ninja BAMS."""
    val = int(round((deg % 360.0) * (65536.0 / 360.0))) & 0xFFFF
    return val - 0x10000 if val >= 0x8000 else val


def _triangulate_face(indices: Sequence[int], n_verts: int) -> list[tuple[int, int, int]]:
    if len(indices) < 3:
        return []
    resolved: list[int] = []
    for raw_i in indices:
        idx = int(raw_i)
        if idx < 0:
            idx += n_verts
        if idx < 0 or idx >= n_verts:
            raise MldError(f"face index {raw_i} out of range for {n_verts} vertices")
        resolved.append(idx)
    out: list[tuple[int, int, int]] = []
    v0 = resolved[0]
    for k in range(1, len(resolved) - 1):
        i1, i2 = resolved[k], resolved[k + 1]
        if len({v0, i1, i2}) == 3:
            out.append((v0, i1, i2))
    return out


def _cross(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> tuple[float, float, float]:
    abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    acx, acy, acz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return (
        aby * acz - abz * acy,
        abz * acx - abx * acz,
        abx * acy - aby * acx,
    )


def _normalize(
    v: tuple[float, float, float], fallback: tuple[float, float, float] = (0.0, 1.0, 0.0)
) -> tuple[float, float, float]:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length <= 1e-12:
        return fallback
    inv = 1.0 / length
    return (v[0] * inv, v[1] * inv, v[2] * inv)


def _compute_vertex_normals(
    vertices: Sequence[tuple[float, float, float]],
    triangles: Sequence[tuple[int, int, int]],
) -> list[tuple[float, float, float]]:
    acc = [[0.0, 0.0, 0.0] for _ in vertices]
    for i0, i1, i2 in triangles:
        nx, ny, nz = _cross(vertices[i0], vertices[i1], vertices[i2])
        for idx in (i0, i1, i2):
            acc[idx][0] += nx
            acc[idx][1] += ny
            acc[idx][2] += nz
    return [_normalize((n[0], n[1], n[2])) for n in acc]


def _rotate_euler_xyz(
    v: tuple[float, float, float], rot_deg: tuple[float, float, float]
) -> tuple[float, float, float]:
    x, y, z = v
    rx, ry, rz = (math.radians(a) for a in rot_deg)
    if rx:
        cx, sx = math.cos(rx), math.sin(rx)
        y, z = y * cx - z * sx, y * sx + z * cx
    if ry:
        cy, sy = math.cos(ry), math.sin(ry)
        x, z = x * cy + z * sy, -x * sy + z * cy
    if rz:
        cz, sz = math.cos(rz), math.sin(rz)
        x, y = x * cz - y * sz, x * sz + y * cz
    return (x, y, z)


def _transform_point(
    v: tuple[float, float, float],
    translation: tuple[float, float, float],
    rotation: tuple[float, float, float],
    scale: tuple[float, float, float],
) -> tuple[float, float, float]:
    sx, sy, sz = v[0] * scale[0], v[1] * scale[1], v[2] * scale[2]
    rx, ry, rz = _rotate_euler_xyz((sx, sy, sz), rotation)
    return (rx + translation[0], ry + translation[1], rz + translation[2])


def _resolve_mesh_path(path_arg: str | Path, *, base_dir: Path | None = None) -> Path:
    raw = Path(path_arg)
    if base_dir is not None:
        if raw.is_absolute():
            raise MldError(f"mesh path {path_arg!r} must be relative when base_dir is set")
        root = base_dir.resolve()
        cand = (root / raw).resolve()
        try:
            cand.relative_to(root)
        except ValueError as exc:
            raise MldError(f"mesh path {path_arg!r} escapes base directory {root}") from exc
    else:
        cand = raw
    if not cand.is_file():
        raise MldError(f"mesh file not found: {cand}")
    return cand


VALID_WRAP_MODES = ("repeat", "clamp", "mirror")
VALID_FILTER_MODES = ("bilinear", "nearest")


def _parse_material(spec: Any, registry: Mapping[str, MeshMaterial] | None = None) -> MeshMaterial:
    if spec is None:
        return MeshMaterial()
    if isinstance(spec, str):
        if registry and spec in registry:
            return registry[spec]
        raise MldError(f"unknown material reference {spec!r}")
    if not isinstance(spec, Mapping):
        raise MldError(f"material spec must be an object or name, got {type(spec).__name__}")
    diff = _parse_rgba(spec.get("diffuse", spec.get("color")), (255, 255, 255, 255))
    amb = _parse_rgba(spec.get("ambient"), (255, 255, 255, 255))
    translucent = bool(spec.get("translucent", diff[3] < 255))
    raw_tex = spec.get("texture")
    tex_name: str | None = None
    if raw_tex is not None and str(raw_tex).strip():
        tex_name = str(raw_tex).strip()
        if len(tex_name.encode("ascii")) >= TEX_NAME_LEN:
            raise MldError(f"material texture name {tex_name!r} exceeds {TEX_NAME_LEN - 1} bytes")
    wrap_u = str(spec.get("wrap_u", spec.get("wrap", "repeat"))).lower()
    wrap_v = str(spec.get("wrap_v", spec.get("wrap", "repeat"))).lower()
    if wrap_u not in VALID_WRAP_MODES or wrap_v not in VALID_WRAP_MODES:
        raise MldError(f"invalid wrap mode ({wrap_u!r}, {wrap_v!r}); expected {VALID_WRAP_MODES}")
    filter_mode = str(spec.get("filter", spec.get("filter_mode", "bilinear"))).lower()
    if filter_mode not in VALID_FILTER_MODES:
        raise MldError(f"invalid filter mode {filter_mode!r}; expected {VALID_FILTER_MODES}")
    uv_scale = int(spec.get("uv_scale", 256))
    if uv_scale not in (256, 1024):
        raise MldError(f"material uv_scale must be 256 or 1024, got {uv_scale}")
    return MeshMaterial(
        name=str(spec.get("name", "material")),
        diffuse=diff,
        ambient=amb,
        unlit=bool(spec.get("unlit", False)),
        double_sided=bool(spec.get("double_sided", False)),
        translucent=translucent,
        texture=tex_name,
        wrap_u=wrap_u,
        wrap_v=wrap_v,
        filter_mode=filter_mode,
        uv_scale=uv_scale,
    )


def _append_flat_quad(
    verts: list[tuple[float, float, float]],
    norms: list[tuple[float, float, float]],
    cols: list[tuple[int, int, int, int]],
    tris: list[tuple[int, int, int]],
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    c0: tuple[int, int, int, int],
    c1: tuple[int, int, int, int],
    c2: tuple[int, int, int, int],
    c3: tuple[int, int, int, int],
    *,
    uvs: list[tuple[float, float]] | None = None,
    uv0: tuple[float, float] = (0.0, 1.0),
    uv1: tuple[float, float] = (1.0, 1.0),
    uv2: tuple[float, float] = (1.0, 0.0),
    uv3: tuple[float, float] = (0.0, 0.0),
) -> None:
    """Append CCW quad (p0, p1, p2, p3) with shared crisp flat normal."""
    n = _normalize(_cross(p0, p1, p2))
    base = len(verts)
    verts.extend((p0, p1, p2, p3))
    norms.extend((n, n, n, n))
    cols.extend((c0, c1, c2, c3))
    if uvs is not None:
        uvs.extend((uv0, uv1, uv2, uv3))
    tris.append((base, base + 1, base + 2))
    tris.append((base, base + 2, base + 3))


def _append_flat_tri(
    verts: list[tuple[float, float, float]],
    norms: list[tuple[float, float, float]],
    cols: list[tuple[int, int, int, int]],
    tris: list[tuple[int, int, int]],
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    c0: tuple[int, int, int, int],
    c1: tuple[int, int, int, int],
    c2: tuple[int, int, int, int],
    *,
    uvs: list[tuple[float, float]] | None = None,
    uv0: tuple[float, float] = (0.0, 1.0),
    uv1: tuple[float, float] = (1.0, 1.0),
    uv2: tuple[float, float] = (0.5, 0.0),
) -> None:
    n = _normalize(_cross(p0, p1, p2))
    base = len(verts)
    verts.extend((p0, p1, p2))
    norms.extend((n, n, n))
    cols.extend((c0, c1, c2))
    if uvs is not None:
        uvs.extend((uv0, uv1, uv2))
    tris.append((base, base + 1, base + 2))


def _parse_uv_tile(raw: Any) -> tuple[float, float]:
    if raw is None:
        return (1.0, 1.0)
    if isinstance(raw, (int, float)):
        v = float(raw)
        return (v, v)
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (float(raw[0]), float(raw[1]))
    raise MldError(f"uv_tile must be a number or [u, v], got {raw!r}")


def _build_primitive_geometry(
    spec: Mapping[str, Any],
    *,
    with_uvs: bool = False,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[tuple[int, int, int, int]] | None,
    list[tuple[float, float]] | None,
    list[tuple[int, int, int]],
]:
    kind = str(spec["primitive"]).strip().lower()
    cx, cy, cz = _vec3(spec.get("center", (0.0, 0.0, 0.0)), "primitive center")
    base_col = _parse_rgba(spec.get("color"), (220, 225, 240, 255))
    top_col = _parse_rgba(spec.get("top_color"), base_col)
    bot_col = _parse_rgba(spec.get("bottom_color"), base_col)
    side_col = _parse_rgba(spec.get("side_color"), base_col)
    use_colors = any(
        k in spec
        for k in ("color", "top_color", "bottom_color", "side_color", "center_color", "edge_color")
    )
    tu, tv = _parse_uv_tile(spec.get("uv_tile"))
    uv_buf: list[tuple[float, float]] | None = [] if with_uvs else None

    verts: list[tuple[float, float, float]] = []
    norms: list[tuple[float, float, float]] = []
    cols: list[tuple[int, int, int, int]] = []
    tris: list[tuple[int, int, int]] = []

    if kind in ("box", "cube"):
        raw_sz = spec.get("size", (1.0, 1.0, 1.0))
        if isinstance(raw_sz, (int, float)):
            w = h = d = float(raw_sz)
        else:
            w, h, d = _vec3(raw_sz, "box size")
        if "bottom_y" in spec:
            cy = float(spec["bottom_y"]) + h * 0.5
        hx, hy, hz = w * 0.5, h * 0.5, d * 0.5
        x0, x1 = cx - hx, cx + hx
        y0, y1 = cy - hy, cy + hy
        z0, z1 = cz - hz, cz + hz
        q_uv = {
            "uvs": uv_buf,
            "uv0": (0.0, tv),
            "uv1": (tu, tv),
            "uv2": (tu, 0.0),
            "uv3": (0.0, 0.0),
        }
        # Six outward-facing CCW quads
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x0, y1, z1),
            (x1, y1, z1),
            (x1, y1, z0),
            (x0, y1, z0),
            top_col,
            top_col,
            top_col,
            top_col,
            **q_uv,
        )  # +Y
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x0, y0, z0),
            (x1, y0, z0),
            (x1, y0, z1),
            (x0, y0, z1),
            bot_col,
            bot_col,
            bot_col,
            bot_col,
            **q_uv,
        )  # -Y
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x0, y0, z1),
            (x1, y0, z1),
            (x1, y1, z1),
            (x0, y1, z1),
            side_col,
            side_col,
            top_col,
            top_col,
            **q_uv,
        )  # +Z
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x1, y0, z0),
            (x0, y0, z0),
            (x0, y1, z0),
            (x1, y1, z0),
            side_col,
            side_col,
            top_col,
            top_col,
            **q_uv,
        )  # -Z
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x1, y0, z1),
            (x1, y0, z0),
            (x1, y1, z0),
            (x1, y1, z1),
            side_col,
            side_col,
            top_col,
            top_col,
            **q_uv,
        )  # +X
        _append_flat_quad(
            verts,
            norms,
            cols,
            tris,
            (x0, y0, z0),
            (x0, y0, z1),
            (x0, y1, z1),
            (x0, y1, z0),
            side_col,
            side_col,
            top_col,
            top_col,
            **q_uv,
        )  # -X

    elif kind in ("platform", "octagon", "disc", "cylinder", "pillar", "cone"):
        segs = max(3, int(spec.get("segments", 8 if kind in ("platform", "octagon") else 12)))
        if "radius" in spec:
            r_top = float(spec.get("radius_top", spec["radius"]))
            r_bot = float(spec.get("radius_bottom", spec["radius"]))
        else:
            r_top = float(spec.get("radius_top", 4.0))
            r_bot = float(spec.get("radius_bottom", 0.0 if kind == "cone" else r_top))
        height = float(spec.get("height", spec.get("thickness", 2.0)))
        if "top_y" in spec:
            y_top = float(spec["top_y"])
            y_bot = y_top - height
        elif "bottom_y" in spec:
            y_bot = float(spec["bottom_y"])
            y_top = y_bot + height
        else:
            y_top = cy + height * 0.5
            y_bot = cy - height * 0.5
        center_col = _parse_rgba(spec.get("center_color"), top_col)
        edge_col = _parse_rgba(spec.get("edge_color"), top_col)
        caps = bool(spec.get("caps", True))
        angle_off = math.radians(float(spec.get("angle_offset", 0.0)))

        top_ring = [
            (
                cx + r_top * math.cos(angle_off + 2.0 * math.pi * i / segs),
                y_top,
                cz + r_top * math.sin(angle_off + 2.0 * math.pi * i / segs),
            )
            for i in range(segs)
        ]
        bot_ring = [
            (
                cx + r_bot * math.cos(angle_off + 2.0 * math.pi * i / segs),
                y_bot,
                cz + r_bot * math.sin(angle_off + 2.0 * math.pi * i / segs),
            )
            for i in range(segs)
        ]

        def cap_uv(pt: tuple[float, float, float], r_cap: float) -> tuple[float, float]:
            denom = max(1e-6, 2.0 * r_cap)
            return (
                ((pt[0] - cx) / denom + 0.5) * tu,
                ((pt[2] - cz) / denom + 0.5) * tv,
            )

        side_uv_tile = _parse_uv_tile(spec.get("side_uv_tile", spec.get("uv_tile")))
        stu, stv = side_uv_tile

        # Note: cos(t), sin(t) advances CW viewed from +Y (since +X right, +Z down-screen),
        # so (center, ring[(i+1)%n], ring[i]) produces +Y outward CCW normal!
        if caps and r_top > 1e-6:
            c_top = (cx, y_top, cz)
            uv_c = cap_uv(c_top, r_top)
            for i in range(segs):
                ni = (i + 1) % segs
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    c_top,
                    top_ring[ni],
                    top_ring[i],
                    center_col,
                    edge_col,
                    edge_col,
                    uvs=uv_buf,
                    uv0=uv_c,
                    uv1=cap_uv(top_ring[ni], r_top),
                    uv2=cap_uv(top_ring[i], r_top),
                )
        if caps and r_bot > 1e-6:
            c_bot = (cx, y_bot, cz)
            uv_cb = cap_uv(c_bot, r_bot)
            for i in range(segs):
                ni = (i + 1) % segs
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    c_bot,
                    bot_ring[i],
                    bot_ring[ni],
                    bot_col,
                    bot_col,
                    bot_col,
                    uvs=uv_buf,
                    uv0=uv_cb,
                    uv1=cap_uv(bot_ring[i], r_bot),
                    uv2=cap_uv(bot_ring[ni], r_bot),
                )
        # Side skirt (CCW outward)
        for i in range(segs):
            ni = (i + 1) % segs
            u0_s = (i / segs) * stu
            u1_s = ((i + 1) / segs) * stu
            if r_top <= 1e-6:
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    bot_ring[i],
                    bot_ring[ni],
                    (cx, y_top, cz),
                    bot_col,
                    bot_col,
                    top_col,
                    uvs=uv_buf,
                    uv0=(u0_s, stv),
                    uv1=(u1_s, stv),
                    uv2=(0.5 * (u0_s + u1_s), 0.0),
                )
            elif r_bot <= 1e-6:
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    top_ring[ni],
                    top_ring[i],
                    (cx, y_bot, cz),
                    top_col,
                    top_col,
                    bot_col,
                    uvs=uv_buf,
                    uv0=(u1_s, 0.0),
                    uv1=(u0_s, 0.0),
                    uv2=(0.5 * (u0_s + u1_s), stv),
                )
            else:
                _append_flat_quad(
                    verts,
                    norms,
                    cols,
                    tris,
                    bot_ring[i],
                    bot_ring[ni],
                    top_ring[ni],
                    top_ring[i],
                    side_col,
                    side_col,
                    edge_col,
                    edge_col,
                    uvs=uv_buf,
                    uv0=(u0_s, stv),
                    uv1=(u1_s, stv),
                    uv2=(u1_s, 0.0),
                    uv3=(u0_s, 0.0),
                )

    elif kind in ("crystal_spire", "obelisk", "pyramid"):
        segs = max(3, int(spec.get("segments", 6 if kind == "crystal_spire" else 4)))
        r = float(spec.get("radius", 6.0))
        h = float(spec.get("height", 24.0))
        taper = float(spec.get("taper", 0.55))
        base_y = float(spec.get("bottom_y", cy))
        base_h = float(spec.get("base_height", h * 0.28))
        mid_col = _parse_rgba(spec.get("mid_color"), side_col)
        y_bot = base_y
        y_mid = base_y + base_h
        y_tip = base_y + h
        r_mid = r * taper

        bot_ring = [
            (
                cx + r * math.cos(2.0 * math.pi * i / segs),
                y_bot,
                cz + r * math.sin(2.0 * math.pi * i / segs),
            )
            for i in range(segs)
        ]
        mid_ring = [
            (
                cx + r_mid * math.cos(2.0 * math.pi * i / segs),
                y_mid,
                cz + r_mid * math.sin(2.0 * math.pi * i / segs),
            )
            for i in range(segs)
        ]
        tip = (cx, y_tip, cz)
        c_bot = (cx, y_bot, cz)

        for i in range(segs):
            ni = (i + 1) % segs
            u0_c, u1_c = (i / segs) * tu, ((i + 1) / segs) * tu
            _append_flat_quad(
                verts,
                norms,
                cols,
                tris,
                bot_ring[i],
                bot_ring[ni],
                mid_ring[ni],
                mid_ring[i],
                bot_col,
                bot_col,
                mid_col,
                mid_col,
                uvs=uv_buf,
                uv0=(u0_c, tv),
                uv1=(u1_c, tv),
                uv2=(u1_c, tv * 0.45),
                uv3=(u0_c, tv * 0.45),
            )
            _append_flat_tri(
                verts,
                norms,
                cols,
                tris,
                mid_ring[i],
                mid_ring[ni],
                tip,
                mid_col,
                mid_col,
                top_col,
                uvs=uv_buf,
                uv0=(u0_c, tv * 0.45),
                uv1=(u1_c, tv * 0.45),
                uv2=(0.5 * (u0_c + u1_c), 0.0),
            )
            if kind == "crystal_spire" or bool(spec.get("pointed_bottom", kind == "crystal_spire")):
                bot_tip = (cx, y_bot - h * 0.35, cz)
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    bot_ring[ni],
                    bot_ring[i],
                    bot_tip,
                    bot_col,
                    bot_col,
                    top_col,
                    uvs=uv_buf,
                    uv0=(u1_c, 0.0),
                    uv1=(u0_c, 0.0),
                    uv2=(0.5 * (u0_c + u1_c), tv),
                )
            else:
                _append_flat_tri(
                    verts,
                    norms,
                    cols,
                    tris,
                    c_bot,
                    bot_ring[i],
                    bot_ring[ni],
                    bot_col,
                    bot_col,
                    bot_col,
                    uvs=uv_buf,
                    uv0=(0.5 * tu, 0.5 * tv),
                    uv1=(u0_c, tv),
                    uv2=(u1_c, tv),
                )

    elif kind in ("octahedron", "diamond"):
        r = float(spec.get("radius", 4.0))
        h = float(spec.get("height", r * 2.4))
        hy = h * 0.5
        mid_col = _parse_rgba(spec.get("mid_color"), side_col)
        ring = [(cx + r, cy, cz), (cx, cy, cz + r), (cx - r, cy, cz), (cx, cy, cz - r)]
        top = (cx, cy + hy, cz)
        bot = (cx, cy - hy, cz)
        for i in range(4):
            ni = (i + 1) % 4
            _append_flat_tri(
                verts,
                norms,
                cols,
                tris,
                ring[i],
                ring[ni],
                top,
                mid_col,
                mid_col,
                top_col,
                uvs=uv_buf,
                uv0=(0.0, tv),
                uv1=(tu, tv),
                uv2=(0.5 * tu, 0.0),
            )
            _append_flat_tri(
                verts,
                norms,
                cols,
                tris,
                ring[ni],
                ring[i],
                bot,
                mid_col,
                mid_col,
                bot_col,
                uvs=uv_buf,
                uv0=(tu, 0.0),
                uv1=(0.0, 0.0),
                uv2=(0.5 * tu, tv),
            )

    elif kind == "stairs":
        w = float(spec.get("width", 8.0))
        h = float(spec.get("height", 6.0))
        d = float(spec.get("depth", 12.0))
        steps = max(1, int(spec.get("steps", 6)))
        direction = str(spec.get("direction", "+z")).lower()
        base_y = float(spec.get("bottom_y", cy))
        step_h = h / steps
        step_d = d / steps
        hx = w * 0.5
        hz0 = cz - d * 0.5
        for s_idx in range(steps):
            sy0 = base_y + s_idx * step_h
            sy1 = sy0 + step_h
            sz0 = hz0 + s_idx * step_d
            sz1 = sz0 + step_d
            box_verts, box_norms, box_cols, box_uvs, box_tris = _build_primitive_geometry(
                {
                    "primitive": "box",
                    "center": (cx, (base_y + sy1) * 0.5, (sz0 + sz1) * 0.5),
                    "size": (w, sy1 - base_y, step_d),
                    "top_color": top_col,
                    "bottom_color": bot_col,
                    "side_color": side_col,
                    "color": base_col,
                    "uv_tile": (tu, tv),
                },
                with_uvs=with_uvs,
            )
            rot_deg = {"+z": 0.0, "-z": 180.0, "+x": -90.0, "-x": 90.0}.get(direction, 0.0)
            v_off = len(verts)
            for bv, bn in zip(box_verts, box_norms, strict=True):
                if rot_deg:
                    rel = (bv[0] - cx, bv[1] - base_y, bv[2] - cz)
                    rx, ry, rz = _rotate_euler_xyz(rel, (0.0, rot_deg, 0.0))
                    verts.append((rx + cx, ry + base_y, rz + cz))
                    norms.append(_rotate_euler_xyz(bn, (0.0, rot_deg, 0.0)))
                else:
                    verts.append(bv)
                    norms.append(bn)
            if box_cols is not None:
                cols.extend(box_cols)
            if uv_buf is not None and box_uvs is not None:
                uv_buf.extend(box_uvs)
            tris.extend((a + v_off, b + v_off, c + v_off) for a, b, c in box_tris)
        _ = hx
    else:
        raise MldError(f"unsupported procedural primitive {kind!r}")

    return verts, norms, (cols if use_colors else None), uv_buf, tris


def _compile_texture_map(raw_textures: Any, *, base_dir: Path | None = None) -> dict[str, bytes]:
    if raw_textures is None:
        return {}
    if not isinstance(raw_textures, Mapping):
        raise MldError("textures mapping must be a JSON object")
    out: dict[str, bytes] = {}
    for t_name, t_spec in raw_textures.items():
        nm = str(t_name).strip()
        if not nm or len(nm.encode("ascii")) >= TEX_NAME_LEN:
            raise MldError(f"texture name {t_name!r} must be 1..{TEX_NAME_LEN - 1} ASCII bytes")
        try:
            if isinstance(t_spec, (str, Path)):
                path = _resolve_mesh_path(t_spec, base_dir=base_dir)
                doc = json.loads(path.read_text(encoding="utf-8"))
                out[nm] = gvr.build_from_spec(doc, base_dir=path.parent)
            elif isinstance(t_spec, Mapping):
                out[nm] = gvr.build_from_spec(t_spec, base_dir=base_dir)
            else:
                raise MldError(f"texture {nm!r}: expected recipe dict or path to .gvr.json")
        except (gvr.GvrError, json.JSONDecodeError) as exc:
            raise MldError(f"texture {nm!r}: {exc}") from exc
    return out


def _parse_json_part(
    spec: Mapping[str, Any],
    default_name: str,
    materials: Mapping[str, MeshMaterial],
) -> MeshPart:
    name = str(spec.get("name", default_name))
    mat = _parse_material(spec.get("material"), materials)
    collision = str(spec.get("collision", "none")).lower()
    if collision not in VALID_COLLISION_MODES:
        raise MldError(f"part {name!r}: invalid collision mode {collision!r}")
    enc_zone = int(spec.get("encounter_zone", 0))
    if not (0 <= enc_zone <= 15):
        raise MldError(f"part {name!r}: encounter_zone must be 0..15, got {enc_zone}")

    translation = _vec3(spec.get("translation", (0.0, 0.0, 0.0)), f"part {name!r} translation")
    rotation = _vec3(spec.get("rotation", (0.0, 0.0, 0.0)), f"part {name!r} rotation")
    scale = _vec3(spec.get("scale", (1.0, 1.0, 1.0)), f"part {name!r} scale")
    visible = bool(spec.get("visible", True))

    if "primitive" in spec:
        want_uvs = mat.texture is not None or "uv_tile" in spec or "uvs" in spec
        verts, norms, cols, prim_uvs, tris = _build_primitive_geometry(spec, with_uvs=want_uvs)
        raw_uvs = spec.get("uvs")
        if raw_uvs is not None:
            if len(raw_uvs) != len(verts):
                raise MldError(f"part {name!r}: uvs count != vertices count")
            uvs: list[tuple[float, float]] | None = [(float(u[0]), float(u[1])) for u in raw_uvs]
        else:
            uvs = prim_uvs
    else:
        raw_verts = spec.get("vertices")
        if not isinstance(raw_verts, list) or not raw_verts:
            raise MldError(f"part {name!r} requires 'vertices' or 'primitive'")
        verts = [_vec3(v, f"part {name!r} vertex") for v in raw_verts]

        tris = []
        raw_tris = spec.get("triangles")
        raw_faces = spec.get("faces")
        if raw_tris is not None:
            for tri in raw_tris:
                tris.extend(_triangulate_face(tri, len(verts)))
        if raw_faces is not None:
            for face in raw_faces:
                tris.extend(_triangulate_face(face, len(verts)))
        if not tris:
            raise MldError(f"part {name!r} has no triangles/faces")

        raw_norms = spec.get("normals")
        if raw_norms is not None:
            if len(raw_norms) != len(verts):
                raise MldError(f"part {name!r}: normals count != vertices count")
            norms = [_normalize(_vec3(n, "normal")) for n in raw_norms]
        else:
            norms = _compute_vertex_normals(verts, tris)

        raw_cols = spec.get("colors")
        if raw_cols is not None:
            if len(raw_cols) != len(verts):
                raise MldError(f"part {name!r}: colors count != vertices count")
            cols = [_parse_rgba(c) for c in raw_cols]
        elif "color" in spec:
            c = _parse_rgba(spec["color"])
            cols = [c] * len(verts)
        else:
            cols = None

        raw_uvs = spec.get("uvs")
        if raw_uvs is not None:
            if len(raw_uvs) != len(verts):
                raise MldError(f"part {name!r}: uvs count != vertices count")
            uvs = [(float(u[0]), float(u[1])) for u in raw_uvs]
        elif mat.texture is not None:
            tu, tv = _parse_uv_tile(spec.get("uv_tile"))
            # Default world XZ planar projection if custom vertex part omitted uvs
            uvs = [(v[0] * 0.05 * tu, v[2] * 0.05 * tv) for v in verts]
        else:
            uvs = None

    return MeshPart(
        name=name,
        vertices=verts,
        triangles=tris,
        normals=norms,
        colors=cols,
        uvs=uvs,
        material=mat,
        translation=translation,
        rotation=rotation,
        scale=scale,
        visible=visible,
        collision=collision,
        encounter_zone=enc_zone,
    )


def parse_mesh_json(data: Mapping[str, Any], *, base_dir: Path | None = None) -> MeshData:
    """Parse a declarative ``.mesh.json`` 3D geometry spec into :class:`MeshData`."""
    if not isinstance(data, Mapping):
        raise MldError("mesh JSON spec must be an object")
    mesh_name = str(data.get("name", "custom_mesh"))
    textures = _compile_texture_map(data.get("textures"), base_dir=base_dir)
    materials: dict[str, MeshMaterial] = {}
    for m_name, m_spec in data.get("materials", {}).items():
        mat = _parse_material(m_spec)
        materials[str(m_name)] = MeshMaterial(
            name=str(m_name),
            diffuse=mat.diffuse,
            ambient=mat.ambient,
            unlit=mat.unlit,
            double_sided=mat.double_sided,
            translucent=mat.translucent,
            texture=mat.texture,
            wrap_u=mat.wrap_u,
            wrap_v=mat.wrap_v,
            filter_mode=mat.filter_mode,
            uv_scale=mat.uv_scale,
        )

    raw_parts = data.get("parts")
    if raw_parts is None:
        raw_parts = [data]
    if not isinstance(raw_parts, list) or not raw_parts:
        raise MldError("mesh JSON spec must contain at least one part")

    parts = [
        _parse_json_part(p, f"{mesh_name}_part{idx}", materials) for idx, p in enumerate(raw_parts)
    ]
    return MeshData(name=mesh_name, parts=parts, textures=textures)


def _parse_mtl(mtl_text: str) -> dict[str, MeshMaterial]:
    mats: dict[str, MeshMaterial] = {}
    cur_name: str | None = None
    diffuse = [255, 255, 255, 255]
    ambient = [255, 255, 255, 255]

    def flush() -> None:
        if cur_name is None:
            return
        alpha = diffuse[3]
        mats[cur_name] = MeshMaterial(
            name=cur_name,
            diffuse=(diffuse[0], diffuse[1], diffuse[2], alpha),
            ambient=(ambient[0], ambient[1], ambient[2], 255),
            translucent=alpha < 255,
        )

    for raw_ln in mtl_text.splitlines():
        line = raw_ln.split("#", 1)[0].strip()
        if not line:
            continue
        toks = line.split()
        cmd = toks[0]
        if cmd == "newmtl" and len(toks) >= 2:
            flush()
            cur_name = toks[1]
            diffuse = [255, 255, 255, 255]
            ambient = [255, 255, 255, 255]
        elif cmd == "Kd" and len(toks) >= 4:
            diffuse[0] = _clamp_u8(float(toks[1]) * 255.0)
            diffuse[1] = _clamp_u8(float(toks[2]) * 255.0)
            diffuse[2] = _clamp_u8(float(toks[3]) * 255.0)
        elif cmd == "Ka" and len(toks) >= 4:
            ambient[0] = _clamp_u8(float(toks[1]) * 255.0)
            ambient[1] = _clamp_u8(float(toks[2]) * 255.0)
            ambient[2] = _clamp_u8(float(toks[3]) * 255.0)
        elif cmd == "d" and len(toks) >= 2:
            diffuse[3] = _clamp_u8(float(toks[1]) * 255.0)
    flush()
    return mats


def parse_obj(
    text: str,
    *,
    base_dir: Path | None = None,
    mtl_text: str | None = None,
    name: str = "obj_mesh",
    default_collision: str = "none",
    default_encounter_zone: int = 0,
) -> MeshData:
    """Parse ASCII Wavefront ``.obj`` text into :class:`MeshData`."""
    positions: list[tuple[float, float, float]] = []
    v_colors: list[tuple[int, int, int, int] | None] = []
    texcoords: list[tuple[float, float]] = []
    normals: list[tuple[float, float, float]] = []
    materials: dict[str, MeshMaterial] = _parse_mtl(mtl_text) if mtl_text else {}

    # Track per-(group, material) indexed vertices cleanly
    groups: list[tuple[str, str, list[list[tuple[int, int | None, int | None]]]]] = []
    cur_group = name
    cur_mtl = "default"
    cur_faces: list[list[tuple[int, int | None, int | None]]] = []

    def commit_group() -> None:
        if cur_faces:
            groups.append((cur_group, cur_mtl, list(cur_faces)))
            cur_faces.clear()

    for raw_ln in text.splitlines():
        line = raw_ln.split("#", 1)[0].strip()
        if not line:
            continue
        toks = line.split()
        cmd = toks[0]
        if cmd == "v" and len(toks) >= 4:
            positions.append((float(toks[1]), float(toks[2]), float(toks[3])))
            if len(toks) >= 7:
                c = _parse_rgba([float(toks[4]), float(toks[5]), float(toks[6])])
                v_colors.append(c)
            else:
                v_colors.append(None)
        elif cmd == "vt" and len(toks) >= 3:
            texcoords.append((float(toks[1]), float(toks[2])))
        elif cmd == "vn" and len(toks) >= 4:
            normals.append(_normalize((float(toks[1]), float(toks[2]), float(toks[3]))))
        elif cmd in ("o", "g") and len(toks) >= 2:
            new_grp = "_".join(toks[1:])
            if new_grp != cur_group:
                commit_group()
                cur_group = new_grp
        elif cmd == "mtllib" and len(toks) >= 2 and base_dir is not None and mtl_text is None:
            mtl_path = _resolve_mesh_path(toks[1], base_dir=base_dir)
            materials.update(_parse_mtl(mtl_path.read_text(encoding="utf-8")))
        elif cmd == "usemtl" and len(toks) >= 2:
            new_mtl = toks[1]
            if new_mtl != cur_mtl:
                commit_group()
                cur_mtl = new_mtl
        elif cmd == "f" and len(toks) >= 4:
            face: list[tuple[int, int | None, int | None]] = []
            for corner in toks[1:]:
                pieces = corner.split("/")
                vi_raw = int(pieces[0])
                vi = vi_raw - 1 if vi_raw > 0 else len(positions) + vi_raw
                if not (0 <= vi < len(positions)):
                    raise MldError(f"OBJ vertex index {vi_raw} out of bounds")
                ti: int | None = None
                ni: int | None = None
                if len(pieces) >= 2 and pieces[1]:
                    ti_raw = int(pieces[1])
                    ti = ti_raw - 1 if ti_raw > 0 else len(texcoords) + ti_raw
                    if not (0 <= ti < len(texcoords)):
                        raise MldError(f"OBJ texcoord index {ti_raw} out of bounds")
                if len(pieces) >= 3 and pieces[2]:
                    ni_raw = int(pieces[2])
                    ni = ni_raw - 1 if ni_raw > 0 else len(normals) + ni_raw
                    if not (0 <= ni < len(normals)):
                        raise MldError(f"OBJ normal index {ni_raw} out of bounds")
                face.append((vi, ti, ni))
            cur_faces.append(face)
    commit_group()

    if not groups:
        raise MldError(f"OBJ {name!r} contains no faces")

    parts: list[MeshPart] = []
    for g_idx, (grp_name, mtl_name, faces) in enumerate(groups):
        vmap: dict[tuple[int, int | None, int | None], int] = {}
        p_verts: list[tuple[float, float, float]] = []
        p_norms: list[tuple[float, float, float]] = []
        p_uvs: list[tuple[float, float]] = []
        p_cols: list[tuple[int, int, int, int]] = []
        has_all_norms = True
        has_any_uv = False
        has_any_col = False
        p_tris: list[tuple[int, int, int]] = []

        for face in faces:
            loop_idxs: list[int] = []
            for key in face:
                if key not in vmap:
                    vi, ti, ni = key
                    vmap[key] = len(p_verts)
                    p_verts.append(positions[vi])
                    if ni is not None:
                        p_norms.append(normals[ni])
                    else:
                        has_all_norms = False
                    if ti is not None:
                        has_any_uv = True
                        p_uvs.append(texcoords[ti])
                    else:
                        p_uvs.append((0.0, 0.0))
                    if v_colors[vi] is not None:
                        has_any_col = True
                        p_cols.append(v_colors[vi] or (255, 255, 255, 255))
                    else:
                        p_cols.append((255, 255, 255, 255))
                loop_idxs.append(vmap[key])
            p_tris.extend(_triangulate_face(loop_idxs, len(p_verts)))

        if not has_all_norms:
            p_norms = _compute_vertex_normals(p_verts, p_tris)
        mat = materials.get(mtl_name, MeshMaterial(name=mtl_name))
        parts.append(
            MeshPart(
                name=f"{grp_name}_{g_idx}" if len(groups) > 1 else grp_name,
                vertices=p_verts,
                triangles=p_tris,
                normals=p_norms,
                colors=p_cols if has_any_col else None,
                uvs=p_uvs if has_any_uv else None,
                material=mat,
                collision=default_collision,
                encounter_zone=default_encounter_zone,
            )
        )
    return MeshData(name=name, parts=parts)


def _read_gltf_buffer(buf_spec: Mapping[str, Any], *, base_dir: Path | None) -> bytes:
    uri = buf_spec.get("uri")
    if not isinstance(uri, str) or not uri:
        raise MldError("glTF buffer requires a non-empty 'uri'")
    if uri.startswith("data:"):
        m = re.match(r"^data:[^;,]+(?:;[^;,]+)*;base64,(.*)$", uri, re.DOTALL)
        if not m:
            raise MldError("only base64 glTF data URIs are supported")
        return base64.b64decode(m.group(1))
    if base_dir is None:
        raise MldError(f"cannot resolve external glTF buffer {uri!r} without base_dir")
    return _resolve_mesh_path(uri, base_dir=base_dir).read_bytes()


def _read_gltf_accessor(
    doc: Mapping[str, Any],
    buffers: Sequence[bytes],
    accessor_idx: int,
) -> list[tuple[float, ...]]:
    acc = doc["accessors"][accessor_idx]
    bv = doc["bufferViews"][int(acc["bufferView"])]
    buf = buffers[int(bv["buffer"])]
    base_off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    count = int(acc["count"])
    comp_type = int(acc["componentType"])
    acc_type = str(acc["type"])
    num_comps = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc_type]
    fmt_map = {
        5120: ("b", 1),
        5121: ("B", 1),
        5122: ("h", 2),
        5123: ("H", 2),
        5125: ("I", 4),
        5126: ("f", 4),
    }
    if comp_type not in fmt_map:
        raise MldError(f"unsupported glTF accessor componentType {comp_type}")
    ch, csize = fmt_map[comp_type]
    stride = int(bv.get("byteStride") or (csize * num_comps))
    norm = bool(acc.get("normalized", False))
    denom = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}.get(comp_type, 1.0)
    out: list[tuple[float, ...]] = []
    for k in range(count):
        off = base_off + k * stride
        vals = struct.unpack_from(f"<{num_comps}{ch}", buf, off)
        if norm and comp_type != 5126:
            out.append(tuple(max(0.0, float(v) / denom) for v in vals))
        else:
            out.append(tuple(float(v) for v in vals))
    return out


def parse_gltf(
    data: Mapping[str, Any],
    *,
    base_dir: Path | None = None,
    name: str = "gltf_mesh",
    default_collision: str = "none",
    default_encounter_zone: int = 0,
) -> MeshData:
    """Parse ASCII ``.gltf`` JSON (with data-URI or relative buffers) into :class:`MeshData`."""
    if not isinstance(data, Mapping) or "meshes" not in data or "accessors" not in data:
        raise MldError("invalid glTF JSON: missing 'meshes' or 'accessors'")
    raw_buffers = [_read_gltf_buffer(b, base_dir=base_dir) for b in data.get("buffers", [])]
    parts: list[MeshPart] = []

    raw_mats = data.get("materials", [])
    parsed_mats: list[MeshMaterial] = []
    for idx, gm in enumerate(raw_mats):
        pbr = gm.get("pbrMetallicRoughness", {})
        bcf = pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])
        rgba = tuple(_clamp_u8(float(c) * 255.0) for c in bcf[:4])
        alpha_mode = str(gm.get("alphaMode", "OPAQUE")).upper()
        parsed_mats.append(
            MeshMaterial(
                name=str(gm.get("name", f"mat_{idx}")),
                diffuse=(rgba[0], rgba[1], rgba[2], rgba[3]),
                ambient=(255, 255, 255, 255),
                double_sided=bool(gm.get("doubleSided", False)),
                translucent=(alpha_mode == "BLEND" or rgba[3] < 255),
            )
        )

    def emit_mesh(
        mesh_idx: int,
        label: str,
        trans: tuple[float, float, float],
        scl: tuple[float, float, float],
    ) -> None:
        gm = data["meshes"][mesh_idx]
        for p_idx, prim in enumerate(gm.get("primitives", [])):
            attrs = prim["attributes"]
            if "POSITION" not in attrs:
                continue
            pos_rows = _read_gltf_accessor(data, raw_buffers, int(attrs["POSITION"]))
            verts = [(r[0], r[1], r[2]) for r in pos_rows]
            if "indices" in prim:
                idx_rows = _read_gltf_accessor(data, raw_buffers, int(prim["indices"]))
                raw_idx = [int(r[0]) for r in idx_rows]
            else:
                raw_idx = list(range(len(verts)))
            if len(raw_idx) % 3 != 0:
                raise MldError(f"glTF primitive index count {len(raw_idx)} is not divisible by 3")
            tris = [(raw_idx[k], raw_idx[k + 1], raw_idx[k + 2]) for k in range(0, len(raw_idx), 3)]
            if "NORMAL" in attrs:
                n_rows = _read_gltf_accessor(data, raw_buffers, int(attrs["NORMAL"]))
                norms = [_normalize((r[0], r[1], r[2])) for r in n_rows]
            else:
                norms = _compute_vertex_normals(verts, tris)
            cols = None
            if "COLOR_0" in attrs:
                c_rows = _read_gltf_accessor(data, raw_buffers, int(attrs["COLOR_0"]))
                cols = []
                for cr in c_rows:
                    scale_c = 255.0 if max(cr) <= 1.0 else 1.0
                    r_b = _clamp_u8(cr[0] * scale_c)
                    g_b = _clamp_u8(cr[1] * scale_c)
                    b_b = _clamp_u8(cr[2] * scale_c)
                    a_b = _clamp_u8(cr[3] * scale_c) if len(cr) >= 4 else 255
                    cols.append((r_b, g_b, b_b, a_b))
            uvs = None
            if "TEXCOORD_0" in attrs:
                uv_rows = _read_gltf_accessor(data, raw_buffers, int(attrs["TEXCOORD_0"]))
                uvs = [(r[0], r[1]) for r in uv_rows]
            mat_idx = prim.get("material")
            mat = parsed_mats[int(mat_idx)] if mat_idx is not None else MeshMaterial()
            parts.append(
                MeshPart(
                    name=f"{label}_{p_idx}",
                    vertices=verts,
                    triangles=tris,
                    normals=norms,
                    colors=cols,
                    uvs=uvs,
                    material=mat,
                    translation=trans,
                    scale=scl,
                    collision=default_collision,
                    encounter_zone=default_encounter_zone,
                )
            )

    nodes = data.get("nodes", [])
    if nodes:
        for n_idx, node in enumerate(nodes):
            if "mesh" in node:
                tr = _vec3(node.get("translation", (0.0, 0.0, 0.0)), "node.translation")
                sc = _vec3(node.get("scale", (1.0, 1.0, 1.0)), "node.scale")
                emit_mesh(int(node["mesh"]), str(node.get("name", f"node_{n_idx}")), tr, sc)
    else:
        for m_idx in range(len(data["meshes"])):
            emit_mesh(m_idx, f"{name}_{m_idx}", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))

    if not parts:
        raise MldError(f"glTF {name!r} produced zero drawable primitives")
    return MeshData(name=name, parts=parts)


def load_mesh(src: Any, *, base_dir: Path | None = None) -> MeshData:
    """Load :class:`MeshData` from a ``.mesh.json``, ``.obj``, ``.gltf``, dict, or object."""
    if isinstance(src, MeshData):
        return src
    if isinstance(src, Mapping):
        if "meshes" in src and "accessors" in src:
            return parse_gltf(src, base_dir=base_dir, name=str(src.get("name", "gltf_mesh")))
        return parse_mesh_json(src, base_dir=base_dir)
    if isinstance(src, (str, Path)):
        raw_str = str(src)
        if "\n" not in raw_str and not raw_str.lstrip().startswith("{"):
            path = _resolve_mesh_path(raw_str, base_dir=base_dir)
            text = path.read_text(encoding="utf-8")
            low = path.name.lower()
            eff_base = path.parent if base_dir is None else base_dir
            if low.endswith(".gltf"):
                return parse_gltf(json.loads(text), base_dir=eff_base, name=path.stem)
            if low.endswith(".json"):
                doc = json.loads(text)
                return parse_mesh_json(doc, base_dir=eff_base)
            return parse_obj(text, base_dir=eff_base, name=path.stem)
        stripped = raw_str.lstrip()
        if stripped.startswith("{"):
            doc = json.loads(stripped)
            return load_mesh(doc, base_dir=base_dir)
        return parse_obj(raw_str, base_dir=base_dir)
    raise MldError(f"unsupported mesh source {type(src).__name__}")


def _encode_njcm_vlist(
    verts: Sequence[tuple[float, float, float]],
    norms: Sequence[tuple[float, float, float]],
    cols: Sequence[tuple[int, int, int, int]] | None,
) -> bytes:
    """Encode Ninja Chunk vlist (0x2A with RGBA8 vertex color or 0x29 normals-only)."""
    if len(verts) != len(norms):
        raise MldError("vertex and normal array length mismatch")
    if cols is not None and len(cols) != len(verts):
        raise MldError("vertex and color array length mismatch")

    buf = bytearray()
    chunk_type = 0x002A if cols is not None else 0x0029
    words_per_vert = 7 if cols is not None else 6
    max_per_chunk = min(len(verts), (0xFFFF - 1) // words_per_vert)
    base = 0
    while base < len(verts):
        cnt = min(max_per_chunk, len(verts) - base)
        word_count = 1 + cnt * words_per_vert
        buf.extend(struct.pack(">4H", word_count, chunk_type, cnt, 0))
        for k in range(base, base + cnt):
            x, y, z = verts[k]
            nx, ny, nz = norms[k]
            if cols is not None:
                r, g, b, a = cols[k]
                buf.extend(struct.pack(">6f4B", x, y, z, nx, ny, nz, r, g, b, a))
            else:
                buf.extend(struct.pack(">6f", x, y, z, nx, ny, nz))
        base += cnt
    buf.extend(struct.pack(">I", 0x000000FF))
    return bytes(buf)


def _build_njtl_chunk(tex_names: Sequence[str]) -> bytes:
    """Build a relocated-ready ``NJTL`` + ``POF0`` texture-name table chunk."""
    count = len(tex_names)
    entries_off = 8
    str_cursor = entries_off + count * 12
    str_offs: list[int] = []
    str_blob = bytearray()
    for tname in tex_names:
        tb = tname.encode("ascii")
        if not tb or len(tb) >= TEX_NAME_LEN:
            raise MldError(f"NJTL texture name {tname!r} invalid length")
        str_offs.append(str_cursor + len(str_blob))
        str_blob.extend(tb + b"\x00")
    while (str_cursor + len(str_blob)) % 4 != 0:
        str_blob.append(0)

    body = bytearray(struct.pack(">2I", entries_off, count))
    pof0_sites = [0]
    for k, so in enumerate(str_offs):
        body.extend(struct.pack(">3I", so, 0, 0))
        pof0_sites.append(entries_off + k * 12)
    body.extend(str_blob)
    pof0_payload = _encode_pof0(pof0_sites)
    pof0_chunk = b"POF0" + struct.pack(">I", len(pof0_payload)) + pof0_payload
    raw = b"NJTL" + struct.pack(">I", len(body)) + bytes(body) + pof0_chunk
    pad = (-len(raw)) % 16
    return raw + (b"\x00" * pad)


def _encode_tiny_tid(mat: MeshMaterial, tid: int) -> tuple[int, int]:
    """Encode ``NJ_CHUNK_TINY_TID`` (0x08) matching ``fn_8029D0F4`` wrap & TID bits."""
    head = 0x0408
    if mat.wrap_u == "clamp":
        head |= 0x2000
    elif mat.wrap_u == "mirror":
        head |= 0x8000
    if mat.wrap_v == "clamp":
        head |= 0x1000
    elif mat.wrap_v == "mirror":
        head |= 0x4000
    filt_flag = 0x4000 if mat.filter_mode == "bilinear" else 0x0000
    return head, filt_flag | (tid & 0x1FFF)


def _encode_njcm_plist(part: MeshPart, tex_index_map: Mapping[str, int] | None = None) -> bytes:
    """Encode Ninja Chunk plist (0x13 mat + optional TINY_TID 0x08 + 0x40/0x41/0x42 + 0x00FF)."""
    buf = bytearray()
    mat = part.material
    blend = 0x25 if mat.translucent else 0x08  # (SRC_ALPHA,INV_SRC_ALPHA) vs (ONE,ZERO)
    buf.extend(struct.pack(">2H", (blend << 8) | 0x13, 4))
    # If vertex colors carry per-vertex shading (0x2A), material diffuse/ambient stay neutral white
    diff = (255, 255, 255, 255) if part.colors is not None else mat.diffuse
    amb = (255, 255, 255, 255) if part.colors is not None else mat.ambient
    buf.extend(struct.pack(">4B4B", *diff, *amb))

    textured = mat.texture is not None
    if textured:
        if tex_index_map is None or mat.texture not in tex_index_map:
            raise MldError(
                f"part {part.name!r} references texture {mat.texture!r} not in NJTL list"
            )
        if part.uvs is None or len(part.uvs) != len(part.vertices):
            raise MldError(f"textured part {part.name!r} is missing matching UVs")
        tid = tex_index_map[mat.texture]
        head, arg = _encode_tiny_tid(mat, tid)
        buf.extend(struct.pack(">2H", head, arg))

    tris = list(part.triangles)
    if mat.double_sided:
        tris.extend((i0, i2, i1) for i0, i1, i2 in part.triangles)

    # Emit -3 (0xFFFD) per CCW triangle in chunk batches respecting u16 limits.
    fst = 0x02  # IgnoreSpecular for crisp vertex/material lighting
    if mat.unlit:
        fst |= 0x01
    if mat.translucent or (part.colors is not None and any(c[3] < 255 for c in part.colors)):
        fst |= 0x08

    if textured:
        op = 0x42 if mat.uv_scale == 1024 else 0x41
        uv_mult = float(mat.uv_scale)
        uvs = part.uvs or []
        max_tris_per_chunk = 3200
        pos = 0
        while pos < len(tris):
            batch = tris[pos : pos + max_tris_per_chunk]
            # 1 u16 strip_count + 10 halfwords per -3 UV tri (count + 3*(idx, u, v))
            len_hw = 1 + 10 * len(batch)
            buf.extend(struct.pack(">3H", (fst << 8) | op, len_hw, len(batch)))
            for i0, i1, i2 in batch:
                u0, v0 = uvs[i0]
                u1, v1 = uvs[i1]
                u2, v2 = uvs[i2]
                buf.extend(
                    struct.pack(
                        ">hHhhHhhHhh",
                        -3,
                        i0,
                        max(-32768, min(32767, int(round(u0 * uv_mult)))),
                        max(-32768, min(32767, int(round(v0 * uv_mult)))),
                        i1,
                        max(-32768, min(32767, int(round(u1 * uv_mult)))),
                        max(-32768, min(32767, int(round(v1 * uv_mult)))),
                        i2,
                        max(-32768, min(32767, int(round(u2 * uv_mult)))),
                        max(-32768, min(32767, int(round(v2 * uv_mult)))),
                    )
                )
            pos += len(batch)
    else:
        max_tris_per_chunk = 3500
        pos = 0
        while pos < len(tris):
            batch = tris[pos : pos + max_tris_per_chunk]
            # 1 u16 strip_count + 4 u16 per -3 tri = 1 + 4*N halfwords
            len_hw = 1 + 4 * len(batch)
            buf.extend(struct.pack(">3H", (fst << 8) | 0x40, len_hw, len(batch)))
            for i0, i1, i2 in batch:
                buf.extend(struct.pack(">h3H", -3, i0, i1, i2))
            pos += len(batch)

    buf.extend(struct.pack(">H", 0x00FF))
    if len(buf) % 4 != 0:
        buf.extend(b"\x00" * (4 - (len(buf) % 4)))
    return bytes(buf)


def build_njcm_model(
    mesh: MeshData | Mapping[str, Any] | str | Path,
    *,
    base_dir: Path | None = None,
    tex_names: Sequence[str] | None = None,
) -> bytes:
    """Compile a visual :class:`MeshData` into a 32-byte-aligned NJTL+NJCM chunk."""
    m = load_mesh(mesh, base_dir=base_dir)
    visible_parts = [p for p in m.parts if p.visible]
    if not visible_parts:
        raise MldError(f"mesh {m.name!r} has no visible parts for NJCM")

    used_tex = list(
        dict.fromkeys(p.material.texture for p in visible_parts if p.material.texture is not None)
    )
    njtl_names = list(tex_names) if tex_names is not None else used_tex
    tex_index_map = {name: i for i, name in enumerate(njtl_names)}
    njtl_chunk = _build_njtl_chunk(njtl_names) if njtl_names else b""

    # Layout inside NJCM body (relative to body start after 'NJCM'+u32):
    #   root NJS_CNK_OBJECT (0x34) -> part[0..k-1] NJS_CNK_OBJECT chain (0x34 each)
    #   -> k * NJS_CNK_MODEL (0x18 each) -> k * (vlist + plist)
    n = len(visible_parts)
    root_off = 0x00
    parts_off = 0x34
    models_off = parts_off + n * 0x34
    data_cursor = models_off + n * 0x18

    part_blobs: list[tuple[int, int, bytes, bytes, tuple[float, float, float], float]] = []
    for part in visible_parts:
        verts = part.vertices
        norms = (
            part.normals
            if part.normals is not None
            else _compute_vertex_normals(verts, part.triangles)
        )
        cols = part.colors
        # Compute local bounding sphere
        cx = sum(v[0] for v in verts) / len(verts)
        cy = sum(v[1] for v in verts) / len(verts)
        cz = sum(v[2] for v in verts) / len(verts)
        radius = max(
            math.sqrt((v[0] - cx) ** 2 + (v[1] - cy) ** 2 + (v[2] - cz) ** 2) for v in verts
        )
        vlist = _encode_njcm_vlist(verts, norms, cols)
        plist = _encode_njcm_plist(part, tex_index_map if used_tex else None)
        v_off = data_cursor
        p_off = v_off + len(vlist)
        data_cursor = p_off + len(plist)
        part_blobs.append((v_off, p_off, vlist, plist, (cx, cy, cz), max(radius, 0.1)))

    body = bytearray()
    pof0_sites: list[int] = []

    # Root node (0x0F: hidden container pointing child to parts_off)
    body.extend(
        struct.pack(
            ">2I3f3i3f2I",
            0x0000000F,
            0,
            0.0,
            0.0,
            0.0,
            0,
            0,
            0,
            1.0,
            1.0,
            1.0,
            parts_off,
            0,
        )
    )
    pof0_sites.append(root_off + 0x2C)

    for idx, part in enumerate(visible_parts):
        p_off = parts_off + idx * 0x34
        m_off = models_off + idx * 0x18
        sib_off = parts_off + (idx + 1) * 0x34 if idx + 1 < n else 0
        tx, ty, tz = part.translation
        rx, ry, rz = (_bams_deg(a) for a in part.rotation)
        sx, sy, sz = part.scale
        evalflags = 0x00000010  # NJD_EVAL_BREAK on leaf/part
        if tx == 0.0 and ty == 0.0 and tz == 0.0:
            evalflags |= 0x01
        if rx == 0 and ry == 0 and rz == 0:
            evalflags |= 0x02
        if sx == 1.0 and sy == 1.0 and sz == 1.0:
            evalflags |= 0x04
        body.extend(
            struct.pack(
                ">2I3f3i3f2I",
                evalflags,
                m_off,
                tx,
                ty,
                tz,
                rx,
                ry,
                rz,
                sx,
                sy,
                sz,
                0,
                sib_off,
            )
        )
        pof0_sites.append(p_off + 0x04)
        if sib_off:
            pof0_sites.append(p_off + 0x30)

    for idx, (v_off, p_off, _vl, _pl, (cx, cy, cz), radius) in enumerate(part_blobs):
        m_off = models_off + idx * 0x18
        body.extend(struct.pack(">2I4f", v_off, p_off, cx, cy, cz, radius))
        pof0_sites.append(m_off + 0x00)
        pof0_sites.append(m_off + 0x04)

    for _v_off, _p_off, vlist, plist, _ctr, _rad in part_blobs:
        body.extend(vlist)
        body.extend(plist)

    pof0_sites.sort()
    pof0_payload = _encode_pof0(pof0_sites)
    pof0_chunk = b"POF0" + struct.pack(">I", len(pof0_payload)) + pof0_payload
    njcm_chunk = b"NJCM" + struct.pack(">I", len(body)) + bytes(body) + pof0_chunk

    njtl_off = 0x10 if njtl_chunk else 0
    njcm_off = 0x10 + len(njtl_chunk)
    unpadded_total = njcm_off + len(njcm_chunk)
    total_size = _align_up(unpadded_total, ALIGN_BYTES)
    wrapper = struct.pack(">4I", njcm_off, total_size, njtl_off, 0)
    return wrapper + njtl_chunk + njcm_chunk + b"\x00" * (total_size - unpadded_total)


def _decode_pof0(payload: bytes) -> list[int]:
    """Decode big-endian POF0 relocation offsets relative to chunk body base."""
    out: list[int] = []
    pos = 0
    cur = 0
    while pos < len(payload):
        b0 = payload[pos]
        tag = b0 & 0xC0
        if tag == 0x00:
            break
        if tag == 0x40:
            diff = b0 & 0x3F
            pos += 1
        elif tag == 0x80:
            val = struct.unpack_from(">H", payload, pos)[0]
            diff = val & 0x3FFF
            pos += 2
        else:
            val = struct.unpack_from(">I", payload, pos)[0]
            diff = val & 0x3FFFFFFF
            pos += 4
        cur += diff * 4
        out.append(cur)
    return out


def _parse_njtl_names_from_model_data(data: bytes, njtl_abs: int) -> list[str]:
    if njtl_abs + 8 > len(data) or data[njtl_abs : njtl_abs + 4] != b"NJTL":
        return []
    njtl_body_sz = struct.unpack_from(">I", data, njtl_abs + 4)[0]
    njtl_body = data[njtl_abs + 8 : njtl_abs + 8 + njtl_body_sz]
    if len(njtl_body) < 8:
        return []
    entries_off, count = struct.unpack_from(">2I", njtl_body, 0)
    names: list[str] = []
    for k in range(count):
        if entries_off + k * 12 + 4 > len(njtl_body):
            break
        str_off = struct.unpack_from(">I", njtl_body, entries_off + k * 12)[0]
        if 0 <= str_off < len(njtl_body):
            raw_nm = njtl_body[str_off:].split(b"\x00", 1)[0]
            names.append(raw_nm.decode("ascii", errors="replace"))
    return names


def _parse_plist_summary(body: bytes, plist_off: int) -> tuple[list[int], list[int]]:
    texture_ids: list[int] = []
    strip_opcodes: list[int] = []
    pos = plist_off
    while pos + 2 <= len(body):
        head = struct.unpack_from(">H", body, pos)[0]
        op = head & 0xFF
        if op == 0xFF:
            break
        if op == 0x00:
            pos += 2
            continue
        if op <= 0x0F:
            if pos + 4 > len(body):
                break
            arg = struct.unpack_from(">H", body, pos + 2)[0]
            if op == 0x08:
                texture_ids.append(arg & 0x1FFF)
            pos += 4
            continue
        if pos + 4 > len(body):
            break
        len_hw = struct.unpack_from(">H", body, pos + 2)[0]
        if op in (0x40, 0x41, 0x42):
            strip_opcodes.append(op)
        pos += 4 + len_hw * 2
    return texture_ids, strip_opcodes


def inspect_njcm(data: bytes, offset: int = 0) -> dict[str, Any]:
    """Parse and summarize a wrapped ``NJCM`` (plus optional ``NJTL``) chunk at ``offset``."""
    hdr_off, total_sz, njtl_rel, _u3 = struct.unpack_from(">4I", data, offset)
    texlist = _parse_njtl_names_from_model_data(data, offset + njtl_rel) if njtl_rel else []
    njcm_off = offset + hdr_off
    magic = data[njcm_off : njcm_off + 4]
    if magic != b"NJCM":
        raise MldError(f"expected NJCM at 0x{njcm_off:x}, got {magic!r}")
    body_sz = struct.unpack_from(">I", data, njcm_off + 4)[0]
    body_start = njcm_off + 8
    body = data[body_start : body_start + body_sz]
    pof0_off = body_start + body_sz
    pof0_offsets: list[int] = []
    if pof0_off + 8 <= len(data) and data[pof0_off : pof0_off + 4] == b"POF0":
        pof0_sz = struct.unpack_from(">I", data, pof0_off + 4)[0]
        pof0_offsets = _decode_pof0(data[pof0_off + 8 : pof0_off + 8 + pof0_sz])

    visited: set[int] = set()
    nodes: list[dict[str, Any]] = []
    total_verts = 0

    def walk(node_off: int) -> None:
        nonlocal total_verts
        if node_off in visited or node_off + 0x34 > len(body):
            return
        visited.add(node_off)
        evalflags, model_off = struct.unpack_from(">2I", body, node_off)
        pos = struct.unpack_from(">3f", body, node_off + 0x08)
        child_off, sib_off = struct.unpack_from(">2I", body, node_off + 0x2C)
        model_info: dict[str, Any] | None = None
        if model_off:
            vlist_off, plist_off, cx, cy, cz, rad = struct.unpack_from(">2I4f", body, model_off)
            vcnt = 0
            vtypes: list[int] = []
            vp = vlist_off
            while vp + 4 <= len(body):
                wcnt, vt = struct.unpack_from(">2H", body, vp)
                if (vt & 0xFF) == 0xFF:
                    break
                cnt = struct.unpack_from(">H", body, vp + 4)[0]
                vcnt += cnt
                vtypes.append(vt & 0xFF)
                vp += 4 + wcnt * 4
            total_verts += vcnt
            tids, strip_ops = _parse_plist_summary(body, plist_off)
            model_info = {
                "vlist_off": vlist_off,
                "plist_off": plist_off,
                "center": (cx, cy, cz),
                "radius": rad,
                "vertex_count": vcnt,
                "vertex_types": vtypes,
                "texture_ids": tids,
                "strip_opcodes": strip_ops,
            }
        nodes.append(
            {
                "offset": node_off,
                "evalflags": evalflags,
                "hidden": bool(evalflags & 0x08),
                "position": pos,
                "model": model_info,
            }
        )
        if child_off:
            walk(child_off)
        if sib_off:
            walk(sib_off)

    walk(0)
    return {
        "total_size": total_sz,
        "body_size": body_sz,
        "njtl_off": njtl_rel,
        "texlist": texlist,
        "node_count": len(nodes),
        "total_vertices": total_verts,
        "pof0_offsets": pof0_offsets,
        "nodes": nodes,
    }


def build_grnd_chunk(
    mesh: MeshData | Mapping[str, Any] | str | Path,
    *,
    base_dir: Path | None = None,
    cell_size: float = 16.0,
    margin: float = 16.0,
) -> bytes:
    """Compile walkable floor and wall triangles of ``mesh`` into a ``GRND`` chunk."""
    m = load_mesh(mesh, base_dir=base_dir)
    csize = max(1, int(round(cell_size)))

    pool_verts: list[tuple[float, float, float]] = []
    # list of (v0, v1, v2, attr)
    grnd_tris: list[tuple[int, int, int, int]] = []

    for part in m.parts:
        mode = part.collision.lower()
        if mode == "none":
            continue
        if mode not in VALID_COLLISION_MODES:
            raise MldError(f"invalid collision mode {part.collision!r}")

        t_verts = [
            _transform_point(v, part.translation, part.rotation, part.scale) for v in part.vertices
        ]
        zone = part.encounter_zone & 0x0F

        for i0, i1, i2 in part.triangles:
            p0, p1, p2 = t_verts[i0], t_verts[i1], t_verts[i2]
            n = _normalize(_cross(p0, p1, p2), fallback=(0.0, 0.0, 0.0))
            if n == (0.0, 0.0, 0.0):
                continue
            ny = n[1]
            is_wall = abs(ny) < 0.5
            is_floor_surface = abs(ny) >= 0.5

            # Keep upper walkable triangles and orient normal +Y so player stands above it;
            # skip downward underside faces (ny < 0.25) so floor thickness doesn't invert.
            skip_floor = mode == "floor" and (not is_floor_surface or ny < 0.25)
            skip_wall = mode == "wall" and not is_wall
            skip_both = mode == "both" and is_floor_surface and ny < 0.25
            if skip_floor or skip_wall or skip_both:
                continue

            a0, a1, a2 = p0, p1, p2
            # Guarantee non-negative attr & positive +Y winding on floor surfaces.
            if not is_wall and _cross(a0, a1, a2)[1] < 0.0:
                a1, a2 = a2, a1

            b_idx = len(pool_verts)
            pool_verts.extend((a0, a1, a2))
            grnd_tris.append((b_idx, b_idx + 1, b_idx + 2, zone))

    if not grnd_tris:
        raise MldError(f"mesh {m.name!r} produced zero collision triangles")

    min_x = math.floor(min(v[0] for v in pool_verts) - margin)
    max_x = math.ceil(max(v[0] for v in pool_verts) + margin)
    min_z = math.floor(min(v[2] for v in pool_verts) - margin)
    max_z = math.ceil(max(v[2] for v in pool_verts) + margin)

    nx = max(1, int(math.ceil((max_x - min_x) / csize)))
    nz = max(1, int(math.ceil((max_z - min_z) / csize)))
    cell_count = nx * nz
    buckets: list[list[int]] = [[] for _ in range(cell_count)]

    for t_idx, (i0, i1, i2, _attr) in enumerate(grnd_tris):
        xs = (pool_verts[i0][0], pool_verts[i1][0], pool_verts[i2][0])
        zs = (pool_verts[i0][2], pool_verts[i1][2], pool_verts[i2][2])
        gx0 = max(0, min(nx - 1, int(math.floor((min(xs) - min_x) / csize))))
        gx1 = max(0, min(nx - 1, int(math.floor((max(xs) - min_x) / csize))))
        gz0 = max(0, min(nz - 1, int(math.floor((min(zs) - min_z) / csize))))
        gz1 = max(0, min(nz - 1, int(math.floor((max(zs) - min_z) / csize))))
        for gz in range(gz0, gz1 + 1):
            row = gz * nx
            for gx in range(gx0, gx1 + 1):
                buckets[row + gx].append(t_idx)

    # GRND body layout (relative to body_start = GRND_base + 16, where +8..+16 are 8 zero bytes):
    #   gn (0x1C bytes at body_off=0): groups_rel, cells_rel, min_x, min_z, nx, nz, cell_w, cell_d, group_count, cell_count
    #   groups (1 * 0x18 = 0x18 bytes)
    #   cells (cell_count * 8 bytes)
    #   refs (for each non-empty cell: len(bucket) * 4 bytes >2H(0, tri_idx*3))
    #   vertices (len(pool_verts) * 12 bytes >3f)
    #   tris (len(grnd_tris) * 12 bytes >6H)
    gn_size = 0x1C
    group_size = 0x18
    groups_off = gn_size
    cells_off = groups_off + group_size
    refs_off = cells_off + cell_count * 8

    refs_buf = bytearray()
    cells_buf = bytearray()
    for cell_idx, bucket in enumerate(buckets):
        cell_off = cells_off + cell_idx * 8
        if bucket:
            ref_abs = refs_off + len(refs_buf)
            rel_from_cell_p4 = ref_abs - (cell_off + 4)
            cells_buf.extend(struct.pack(">iI", len(bucket), rel_from_cell_p4))
            for t_idx in bucket:
                refs_buf.extend(struct.pack(">2H", 0, t_idx * 3))
        else:
            cells_buf.extend(struct.pack(">iI", 0, 0))

    verts_off = refs_off + len(refs_buf)
    verts_buf = bytearray()
    for vx, vy, vz in pool_verts:
        verts_buf.extend(struct.pack(">3f", vx, vy, vz))

    tris_off = verts_off + len(verts_buf)
    tris_buf = bytearray()
    for i0, i1, i2, attr in grnd_tris:
        tris_buf.extend(struct.pack(">6H", i0 * 3, 0, i1 * 3, 0, i2 * 3, attr & 0x7FFF))

    # Build gn header & Group[0] (note relative offsets: groups_rel rel to gn+0, cells_rel rel to gn+4)
    gn_buf = struct.pack(
        ">2I2f6h",
        groups_off - 0x00,
        cells_off - 0x04,
        float(min_x),
        float(min_z),
        nx,
        nz,
        csize,
        csize,
        1,
        cell_count,
    )
    grp_buf = struct.pack(
        ">3f3I",
        0.0,
        0.0,
        0.0,
        verts_off - (groups_off + 0x0C),
        tris_off - (groups_off + 0x10),
        0,
    )

    body = (
        gn_buf + grp_buf + bytes(cells_buf) + bytes(refs_buf) + bytes(verts_buf) + bytes(tris_buf)
    )
    chunk_len = 8 + len(body)
    raw = b"GRND" + struct.pack(">I", chunk_len) + (b"\x00" * 8) + body
    padded_len = _align_up(len(raw), ALIGN_BYTES)
    return raw + b"\x00" * (padded_len - len(raw))


def inspect_grnd(data: bytes, offset: int = 0) -> dict[str, Any]:
    """Parse and summarize a ``GRND`` collision chunk starting at ``offset``."""
    magic = data[offset : offset + 4]
    if magic != b"GRND":
        raise MldError(f"expected GRND at 0x{offset:x}, got {magic!r}")
    chunk_len = struct.unpack_from(">I", data, offset + 4)[0]
    gn = offset + 16
    grp_rel, cells_rel, min_x, min_z, nx, nz, cw, cd, gc, cc = struct.unpack_from(
        ">2I2f6h", data, gn
    )
    grp_base = gn + grp_rel
    cells_base = gn + 4 + cells_rel

    non_empty = 0
    tri_refs: set[tuple[int, int]] = set()
    zones: set[int] = set()
    for idx in range(cc):
        c_off = cells_base + idx * 8
        cnt, rrel = struct.unpack_from(">iI", data, c_off)
        if cnt > 0:
            non_empty += 1
            r_base = c_off + 4 + rrel
            for k in range(cnt):
                gi, ti = struct.unpack_from(">2H", data, r_base + k * 4)
                tri_refs.add((gi, ti))
                g_off = grp_base + gi * 0x18
                _vrel, trel, _ = struct.unpack_from(">3I", data, g_off + 0x0C)
                t_off = g_off + 0x10 + trel + ti * 4
                attr = struct.unpack_from(">H", data, t_off + 10)[0]
                zones.add(attr & 0x0F)

    return {
        "chunk_length": chunk_len,
        "min_x": min_x,
        "min_z": min_z,
        "nx": nx,
        "nz": nz,
        "cell_width": cw,
        "cell_depth": cd,
        "group_count": gc,
        "cell_count": cc,
        "non_empty_cells": non_empty,
        "unique_tri_refs": len(tri_refs),
        "encounter_zones": sorted(zones),
    }


def _append_model_chunk(model_buf: bytearray, chunk: bytes) -> int:
    pad = _align_up(len(model_buf), ALIGN_BYTES) - len(model_buf)
    if pad:
        model_buf.extend(b"\x00" * pad)
    rel = len(model_buf)
    model_buf.extend(chunk)
    return rel


def _merge_compiled_textures(
    tex_map: dict[str, bytes],
    extra: Mapping[str, bytes],
    *,
    source_label: str,
) -> None:
    by_low = {k.lower(): k for k in tex_map}
    for name, raw in extra.items():
        low = name.lower()
        if low in by_low:
            prev_key = by_low[low]
            if tex_map[prev_key] != raw:
                raise MldConflictError(
                    f"conflicting GVR texture {name!r} from {source_label} vs existing {prev_key!r}"
                )
            continue
        tex_map[name] = raw
        by_low[low] = name


def _validate_mesh_textures_exist(mesh_data: MeshData, tex_names: set[str]) -> None:
    for part in mesh_data.parts:
        if (
            part.visible
            and part.material.texture is not None
            and part.material.texture not in tex_names
        ):
            raise MldError(
                f"mesh {mesh_data.name!r} part {part.name!r} references missing texture "
                f"{part.material.texture!r}"
            )


def build_mld(spec: Mapping[str, Any], *, base_dir: Path | None = None) -> MldFile:
    """Compile a standalone ``NMLD`` container from scratch with zero base disc file."""
    if not isinstance(spec, Mapping):
        raise MldError("build_mld spec must be a JSON object")

    model_buf = bytearray()
    hv_cache: dict[tuple[float, float, float], int] = {}
    objects: list[MldObject] = []
    seen_non_zero_ids: set[int] = set()
    tex_map: dict[str, bytes] = _compile_texture_map(spec.get("textures"), base_dir=base_dir)

    def register_id(obj_id: int) -> None:
        if obj_id != 0:
            if obj_id in seen_non_zero_ids:
                raise MldConflictError(f"build_mld defines duplicate object id={obj_id}")
            seen_non_zero_ids.add(obj_id)

    has_mesh = "mesh" in spec and spec["mesh"] is not None
    ground_idx: int | None = None
    ground_grnd_rel: int | None = None
    wall_indices: list[int] = []

    raw_objects = list(spec.get("objects", []))
    loaded_submeshes: dict[int, MeshData] = {}
    mesh_data: MeshData | None = None
    if has_mesh:
        mesh_data = load_mesh(spec["mesh"], base_dir=base_dir)
        _merge_compiled_textures(tex_map, mesh_data.textures, source_label="spec.mesh")
    for obj_i, raw_obj in enumerate(raw_objects):
        if "mesh" in raw_obj and raw_obj["mesh"] is not None:
            sub = load_mesh(raw_obj["mesh"], base_dir=base_dir)
            _merge_compiled_textures(tex_map, sub.textures, source_label=f"objects[{obj_i}].mesh")
            loaded_submeshes[obj_i] = sub

    known_tex_names = set(tex_map.keys())
    if mesh_data is not None:
        _validate_mesh_textures_exist(mesh_data, known_tex_names)
    for sub in loaded_submeshes.values():
        _validate_mesh_textures_exist(sub, known_tex_names)

    if mesh_data is not None:
        has_col = any(p.collision != "none" for p in mesh_data.parts)
        has_vis = any(p.visible for p in mesh_data.parts)

        if has_col or spec.get("ground") is not None:
            ground_spec = spec.get("ground") or {}
            ground_id = int(ground_spec.get("id", 0)) & 0xFFFF
            register_id(ground_id)
            if has_col:
                grnd_bytes = build_grnd_chunk(
                    mesh_data,
                    cell_size=float(ground_spec.get("cell_size", 16.0)),
                    margin=float(ground_spec.get("margin", 16.0)),
                )
                ground_grnd_rel = _append_model_chunk(model_buf, grnd_bytes)
            ground_idx = len(objects)
            objects.append(
                MldObject(
                    index=ground_idx,
                    id=ground_id,
                    name=str(ground_spec.get("name", "ground")),
                    position=_vec3(ground_spec.get("position", (0.0, 0.0, 0.0)), "ground.position"),
                    rotation=_vec3(ground_spec.get("rotation", (0.0, 0.0, 0.0)), "ground.rotation"),
                    scale=_vec3(ground_spec.get("scale", (1.0, 1.0, 1.0)), "ground.scale"),
                    params=[int(v) & 0xFFFFFFFF for v in ground_spec.get("params", [])],
                    models=[None],
                    motions=[ground_grnd_rel] if ground_grnd_rel is not None else [None],
                    texlists=[None],
                )
            )

        if has_vis:
            vis_spec = spec.get("visual_object") or {}
            vis_id = int(vis_spec.get("id", 1001)) & 0xFFFF
            register_id(vis_id)
            njcm_bytes = build_njcm_model(mesh_data)
            njcm_rel = _append_model_chunk(model_buf, njcm_bytes)
            w_idx = len(objects)
            wall_indices.append(w_idx)
            objects.append(
                MldObject(
                    index=w_idx,
                    id=vis_id,
                    name=str(vis_spec.get("name", "wall")),
                    position=_vec3(
                        vis_spec.get("position", (0.0, 0.0, 0.0)), "visual_object.position"
                    ),
                    rotation=_vec3(
                        vis_spec.get("rotation", (0.0, 0.0, 0.0)), "visual_object.rotation"
                    ),
                    scale=_vec3(vis_spec.get("scale", (1.0, 1.0, 1.0)), "visual_object.scale"),
                    params=[int(v) & 0xFFFFFFFF for v in vis_spec.get("params", [])],
                    models=[njcm_rel],
                    motions=[],
                    texlists=[None],
                )
            )

    for obj_i, raw_obj in enumerate(raw_objects):
        if "id" not in raw_obj or "name" not in raw_obj:
            raise MldError("build_mld object entry requires 'id' and 'name'")
        obj_id = int(raw_obj["id"]) & 0xFFFF
        register_id(obj_id)
        obj_name = str(raw_obj["name"])
        if len(obj_name.encode("ascii")) >= NAME_FIELD_LEN:
            raise MldError(f"object name {obj_name!r} too long")

        models_list: list[int | None] = []
        motions_list: list[int | None] = [
            None if v is None else int(v) for v in raw_obj.get("motions", [])
        ]
        if obj_i in loaded_submeshes:
            sub_mesh = loaded_submeshes[obj_i]
            if any(p.visible for p in sub_mesh.parts):
                models_list.append(_append_model_chunk(model_buf, build_njcm_model(sub_mesh)))
            if any(p.collision != "none" for p in sub_mesh.parts):
                motions_list = [_append_model_chunk(model_buf, build_grnd_chunk(sub_mesh))]
        elif "hit_volume" in raw_obj and raw_obj["hit_volume"] not in (None, False):
            models_list = [_resolve_hit_volume_spec(raw_obj["hit_volume"], model_buf, hv_cache)]
        elif "models" in raw_obj:
            models_list = [None if v is None else int(v) for v in raw_obj["models"]]

        o_idx = len(objects)
        if obj_name in ("wall", "mapDrawMod") and ground_idx is not None:
            wall_indices.append(o_idx)
        objects.append(
            MldObject(
                index=o_idx,
                id=obj_id,
                raw_id=int(raw_obj["raw_id"]) if "raw_id" in raw_obj else None,
                name=obj_name,
                position=_vec3(raw_obj.get("position", (0.0, 0.0, 0.0)), "position"),
                rotation=_vec3(raw_obj.get("rotation", (0.0, 0.0, 0.0)), "rotation"),
                scale=_vec3(raw_obj.get("scale", (1.0, 1.0, 1.0)), "scale"),
                params=[int(v) & 0xFFFFFFFF for v in raw_obj.get("params", [])],
                list_08=[int(v) & 0xFFFFFFFF for v in raw_obj.get("list_08", [])],
                list_0c=[int(v) & 0xFFFFFFFF for v in raw_obj.get("list_0c", [])],
                models=models_list,
                motions=motions_list,
                texlists=[
                    None if v is None else int(v)
                    for v in raw_obj.get("texlists", [None] if models_list else [])
                ],
                textures=[MldTextureRef.from_dict(t) for t in raw_obj.get("textures", [])],
            )
        )

    if ground_idx is not None and wall_indices and not objects[ground_idx].list_0c:
        objects[ground_idx].list_0c = wall_indices

    if not objects:
        raise MldError("build_mld spec produced zero objects")

    tex_data = build_tex_data(list(tex_map.items()))
    out = MldFile(objects=objects, model_data=bytes(model_buf), tex_data=tex_data)
    return loads(dumps(out))


def build_mld_bytes(spec: Mapping[str, Any], *, base_dir: Path | None = None) -> bytes:
    """Compile a standalone ``NMLD`` spec directly to uncompressed bytes."""
    return dumps(build_mld(spec, base_dir=base_dir))


# ---------------------------------------------------------------------------
# Delta patching & conflict detection
# ---------------------------------------------------------------------------


def _normalize_operations(delta: Mapping[str, Any]) -> list[dict[str, Any]]:
    if "operations" in delta:
        ops = delta["operations"]
        if not isinstance(ops, list):
            raise MldError("delta 'operations' must be a list")
        return [dict(op) for op in ops]

    out: list[dict[str, Any]] = []
    for key, op_name in (("remove", "remove"), ("modify", "modify"), ("add", "add")):
        if key in delta:
            items = delta[key]
            if not isinstance(items, list):
                raise MldError(f"delta '{key}' must be a list")
            for item in items:
                d = dict(item)
                d.setdefault("op", op_name)
                out.append(d)
    if not out and delta:
        raise MldError("delta spec must define 'operations' or 'add'/'modify'/'remove'")
    return out


def _build_selector(op: Mapping[str, Any]) -> dict[str, Any]:
    if "match" in op and isinstance(op["match"], Mapping):
        return dict(op["match"])
    sel: dict[str, Any] = {}
    for k in ("index", "id", "id_range", "name", "name_prefix"):
        if k in op:
            sel[k] = op[k]
    for mk, sk in (
        ("match_index", "index"),
        ("match_id", "id"),
        ("match_id_range", "id_range"),
        ("match_name", "name"),
        ("match_name_prefix", "name_prefix"),
    ):
        if mk in op:
            sel[sk] = op[mk]
    return sel


def _matches(obj: MldObject, sel: Mapping[str, Any]) -> bool:
    if not sel:
        return False
    if "index" in sel and obj.index != int(sel["index"]):
        return False
    if "id" in sel and obj.id != (int(sel["id"]) & 0xFFFF):
        return False
    if "id_range" in sel:
        lo, hi = sel["id_range"]
        if not (int(lo) <= obj.id <= int(hi)):
            return False
    if "name" in sel and obj.name != str(sel["name"]):
        return False
    return not ("name_prefix" in sel and not obj.name.startswith(str(sel["name_prefix"])))


def _resolve_hit_volume_spec(
    hv: Any,
    model_buf: bytearray,
    hv_cache: dict[tuple[float, float, float], int],
) -> int:
    if hv is True or hv == "box":
        extents = (0.5, 0.5, 0.5)
    elif isinstance(hv, Mapping):
        shape = hv.get("shape", "box")
        if shape != "box":
            raise MldError(f"unsupported hit_volume shape {shape!r}")
        raw_ext = hv.get("half_extents", (0.5, 0.5, 0.5))
        if len(raw_ext) != 3:
            raise MldError("hit_volume.half_extents must have 3 floats")
        extents = (float(raw_ext[0]), float(raw_ext[1]), float(raw_ext[2]))
    else:
        raise MldError(f"invalid hit_volume value: {hv!r}")

    if extents in hv_cache:
        return hv_cache[extents]

    rel_off = _append_model_chunk(model_buf, build_box_hit_volume(*extents))
    hv_cache[extents] = rel_off
    return rel_off


def _resolve_model_refs(
    spec: Mapping[str, Any],
    base_objects_by_uid: Mapping[int, MldObject],
    model_buf: bytearray,
    hv_cache: dict[tuple[float, float, float], int],
    *,
    base_dir: Path | None = None,
) -> list[int | None] | None:
    if "mesh" in spec and spec["mesh"] not in (None, False):
        njcm_bytes = build_njcm_model(spec["mesh"], base_dir=base_dir)
        rel = _append_model_chunk(model_buf, njcm_bytes)
        return [rel]
    if "hit_volume" in spec and spec["hit_volume"] not in (None, False):
        rel = _resolve_hit_volume_spec(spec["hit_volume"], model_buf, hv_cache)
        return [rel]
    if "model_from_id" in spec:
        tid = int(spec["model_from_id"]) & 0xFFFF
        matches = [o for o in base_objects_by_uid.values() if o.id == tid]
        if not matches:
            raise MldError(f"model_from_id={tid} not found in base MLD")
        return list(matches[0].models)
    if "model_from_index" in spec:
        idx = int(spec["model_from_index"])
        matches = [o for o in base_objects_by_uid.values() if o.index == idx]
        if not matches:
            raise MldError(f"model_from_index={idx} not found in base MLD")
        return list(matches[0].models)
    if "models" in spec:
        return [None if v is None else int(v) for v in spec["models"]]
    return None


def _vec3(val: Any, field_name: str) -> tuple[float, float, float]:
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        raise MldError(f"{field_name} must be a 3-element float list, got {val!r}")
    return (float(val[0]), float(val[1]), float(val[2]))


def _compile_gvr_spec(val: Any, *, base_dir: Path | None) -> bytes:
    if isinstance(val, (bytes, bytearray)):
        raw = bytes(val)
        try:
            gvr.parse_gvr_header(raw)
        except gvr.GvrError as exc:
            raise MldError(f"invalid GVR bytes: {exc}") from exc
        return raw
    if isinstance(val, (str, Path)):
        path = _resolve_mesh_path(val, base_dir=base_dir)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            return gvr.build_from_spec(doc, base_dir=path.parent)
        except (json.JSONDecodeError, gvr.GvrError) as exc:
            raise MldError(f"invalid GVR recipe {path}: {exc}") from exc
    if isinstance(val, Mapping):
        try:
            return gvr.build_from_spec(val, base_dir=base_dir)
        except gvr.GvrError as exc:
            raise MldError(f"invalid inline GVR recipe: {exc}") from exc
    raise MldError(
        f"expected .gvr.json path, recipe object, or GVR bytes, got {type(val).__name__}"
    )


def apply_deltas(
    mld: MldFile,
    deltas: Sequence[Mapping[str, Any]],
    *,
    base_dir: Path | None = None,
    delta_base_dirs: Sequence[Path | None] | None = None,
) -> MldFile:
    """Apply one or more JSON delta specs to a copy of ``mld``.

    Detects conflicting edits across deltas (e.g. modifying a removed object,
    two deltas removing the same base object, two deltas modifying the same
    field of the same object, or adding duplicate non-zero object ids) and
    raises :class:`MldConflictError`.
    """
    model_buf = bytearray(mld.model_data)
    hv_cache: dict[tuple[float, float, float], int] = {}
    tex_entries: list[tuple[str, bytes]] = parse_tex_directory(mld.tex_data)
    tex_dirty = False
    tex_edited_by_delta: dict[str, int] = {}

    def merge_delta_textures(
        extra_map: Mapping[str, bytes], *, allow_overwrite: bool, d_idx: int
    ) -> None:
        nonlocal tex_dirty
        by_low = {nm.lower(): idx for idx, (nm, _) in enumerate(tex_entries)}
        for nm, blob in extra_map.items():
            low = nm.lower()
            if low in by_low:
                idx = by_low[low]
                if tex_entries[idx][1] == blob:
                    continue
                if not allow_overwrite:
                    raise MldConflictError(
                        f"delta[{d_idx}] defines texture {nm!r} already in MLD with different bytes"
                    )
                prev_d = tex_edited_by_delta.get(low)
                if prev_d is not None and prev_d != d_idx:
                    raise MldConflictError(
                        f"delta[{d_idx}] and delta[{prev_d}] both overwrite texture {nm!r}"
                    )
                tex_entries[idx] = (tex_entries[idx][0], blob)
                tex_edited_by_delta[low] = d_idx
                tex_dirty = True
            else:
                tex_entries.append((nm, blob))
                by_low[low] = len(tex_entries) - 1
                tex_edited_by_delta[low] = d_idx
                tex_dirty = True

    # Track objects with stable synthetic UIDs so base-index matches remain stable
    # while still detecting cross-delta conflicts on the exact same base entry.
    next_uid = 0
    records: list[tuple[int, MldObject]] = []
    base_uids: set[int] = set()
    base_snapshot: dict[int, MldObject] = {}
    for obj in mld.objects:
        c = copy.deepcopy(obj)
        records.append((next_uid, c))
        base_uids.add(next_uid)
        base_snapshot[next_uid] = copy.deepcopy(obj)
        next_uid += 1

    # Conflict trackers keyed by uid (for base objects) or object id (for adds).
    removed_by_delta: dict[int, int] = {}  # uid -> delta_idx
    modified_fields_by_delta: dict[tuple[int, str], int] = {}  # (uid, field_key) -> delta_idx
    added_ids_by_delta: dict[int, int] = {}  # obj_id -> delta_idx (non-zero ids)

    any_removed = False
    any_changed = False
    removed_orig_indices: set[int] = set()

    for d_idx, delta in enumerate(deltas):
        d_base = delta_base_dirs[d_idx] if delta_base_dirs is not None else base_dir
        ops = _normalize_operations(delta)
        for op in ops:
            kind = op.get("op")
            if kind not in (
                "add",
                "modify",
                "remove",
                "clear_triggers",
                "inject_mesh",
                "replace_texture",
            ):
                raise MldError(f"unsupported delta operation {kind!r}")

            if kind == "replace_texture":
                if not tex_entries:
                    raise MldError("replace_texture target MLD contains no embedded textures")
                hit_idx: int | None = None
                if "index" in op:
                    t_idx = int(op["index"])
                    if not (0 <= t_idx < len(tex_entries)):
                        raise MldError(
                            f"replace_texture index {t_idx} out of range 0..{len(tex_entries) - 1}"
                        )
                    hit_idx = t_idx
                else:
                    t_name = op.get("name", op.get("texture"))
                    if not t_name:
                        raise MldError("replace_texture requires 'name', 'texture', or 'index'")
                    want_low = str(t_name).lower()
                    for k_i, (nm, _) in enumerate(tex_entries):
                        if nm.lower() == want_low:
                            hit_idx = k_i
                            break
                    if hit_idx is None:
                        if op.get("allow_missing", False):
                            continue
                        raise MldError(f"replace_texture could not find texture {t_name!r}")

                orig_name = tex_entries[hit_idx][0]
                canon_low = orig_name.lower()
                prev_d = tex_edited_by_delta.get(canon_low)
                if prev_d is not None and prev_d != d_idx:
                    raise MldConflictError(
                        f"delta[{d_idx}] and delta[{prev_d}] both edit texture {orig_name!r}"
                    )
                src_val = op.get("gvr", op.get("spec", op.get("src")))
                if src_val is None:
                    raise MldError("replace_texture requires 'gvr', 'spec', or 'src'")
                new_blob = _compile_gvr_spec(src_val, base_dir=d_base)
                tex_entries[hit_idx] = (orig_name, new_blob)
                tex_edited_by_delta[canon_low] = d_idx
                tex_dirty = True
                any_changed = True
                continue

            if kind == "clear_triggers":
                sel: dict[str, Any] = {
                    "id_range": op.get("id_range", [6000, 6999]),
                }
                if "name" in op:
                    if op["name"] is not None:
                        sel["name"] = op["name"]
                else:
                    sel["name"] = "goscript"
                targets = [(uid, obj) for uid, obj in records if _matches(obj, sel)]
                if not targets and not op.get("allow_missing", True):
                    raise MldError(f"clear_triggers matched no objects: {sel}")
                target_uids = {uid for uid, _ in targets}
                for uid, obj in targets:
                    if uid in base_uids:
                        removed_by_delta[uid] = d_idx
                        removed_orig_indices.add(obj.index)
                # Check if a prior delta modified any of these removed objects
                for (m_uid, _fk), prev_d in modified_fields_by_delta.items():
                    if m_uid in target_uids and prev_d != d_idx:
                        raise MldConflictError(
                            f"delta[{d_idx}] removes object uid={m_uid} modified by delta[{prev_d}]"
                        )
                if targets:
                    any_removed = True
                    any_changed = True
                records = [(uid, obj) for uid, obj in records if uid not in target_uids]
                continue

            if kind == "remove":
                sel = _build_selector(op)
                if not sel:
                    raise MldError("remove operation requires a match selector")
                # Check if a prior delta already removed this exact selector on base
                already_removed = [
                    uid
                    for uid, prev_d in removed_by_delta.items()
                    if prev_d != d_idx and _matches(base_snapshot[uid], sel)
                ]
                targets = [(uid, obj) for uid, obj in records if _matches(obj, sel)]
                if already_removed and not targets:
                    raise MldConflictError(
                        f"delta[{d_idx}] removes {sel} already removed by delta[{removed_by_delta[already_removed[0]]}]"
                    )
                if not targets:
                    if op.get("allow_missing", False):
                        continue
                    raise MldError(f"remove matched no objects: {sel}")
                if len(targets) > 1 and not op.get("multi", False) and "id_range" not in sel:
                    raise MldError(
                        f"remove selector {sel} matched {len(targets)} objects; set multi=true"
                    )
                target_uids = {uid for uid, _ in targets}
                for (m_uid, _fk), prev_d in modified_fields_by_delta.items():
                    if m_uid in target_uids and prev_d != d_idx:
                        raise MldConflictError(
                            f"delta[{d_idx}] removes object uid={m_uid} modified by delta[{prev_d}]"
                        )
                for uid, obj in targets:
                    if uid in base_uids:
                        removed_by_delta[uid] = d_idx
                        removed_orig_indices.add(obj.index)
                    if obj.id != 0 and obj.id in added_ids_by_delta:
                        del added_ids_by_delta[obj.id]
                records = [(uid, obj) for uid, obj in records if uid not in target_uids]
                any_removed = True
                any_changed = True
                continue

            if kind == "modify":
                sel = _build_selector(op)
                if not sel:
                    raise MldError("modify operation requires a match selector")
                removed_hits = [
                    uid
                    for uid, prev_d in removed_by_delta.items()
                    if prev_d != d_idx and _matches(base_snapshot[uid], sel)
                ]
                targets = [(uid, obj) for uid, obj in records if _matches(obj, sel)]
                if removed_hits and not targets:
                    raise MldConflictError(
                        f"delta[{d_idx}] modifies {sel} removed by delta[{removed_by_delta[removed_hits[0]]}]"
                    )
                if not targets:
                    if op.get("allow_missing", False):
                        continue
                    raise MldError(f"modify matched no objects: {sel}")
                if len(targets) > 1 and not op.get("multi", False):
                    raise MldError(
                        f"modify selector {sel} matched {len(targets)} objects; set multi=true"
                    )

                patch_spec = op.get("set", op)
                use_set = patch_spec is not op
                explicit_match = "match" in op
                selector_only = set()
                if not use_set and not explicit_match:
                    for sk in ("id", "name", "index"):
                        if sk in op and f"match_{sk}" not in op:
                            selector_only.add(sk)

                mod_fields = [
                    k
                    for k in (
                        "id",
                        "raw_id",
                        "name",
                        "position",
                        "rotation",
                        "scale",
                        "params",
                        "list_08",
                        "list_0c",
                        "models",
                        "model_from_id",
                        "model_from_index",
                        "hit_volume",
                        "mesh",
                        "motions",
                        "texlists",
                        "textures",
                    )
                    if k in patch_spec and k not in selector_only
                ]
                if "new_id" in patch_spec:
                    mod_fields.append("id")
                if "new_name" in patch_spec:
                    mod_fields.append("name")

                for uid, obj in targets:
                    for fk in mod_fields:
                        canon_fk = (
                            "models"
                            if fk
                            in ("models", "model_from_id", "model_from_index", "hit_volume", "mesh")
                            else fk
                        )
                        prev_d = modified_fields_by_delta.get((uid, canon_fk))
                        if prev_d is not None and prev_d != d_idx:
                            raise MldConflictError(
                                f"delta[{d_idx}] and delta[{prev_d}] both modify "
                                f"'{canon_fk}' on object id={obj.id} (index={obj.index})"
                            )
                        modified_fields_by_delta[(uid, canon_fk)] = d_idx

                    if "params_patch" in patch_spec:
                        pp = patch_spec["params_patch"]
                        if not isinstance(pp, Mapping):
                            raise MldError("params_patch must be a mapping of index -> value")
                        if (uid, "params") in modified_fields_by_delta and modified_fields_by_delta[
                            (uid, "params")
                        ] != d_idx:
                            raise MldConflictError(
                                f"delta[{d_idx}] conflicts with full 'params' edit on id={obj.id}"
                            )
                        for p_k, p_v in pp.items():
                            pi = int(p_k)
                            pk_key = f"params[{pi}]"
                            prev_d = modified_fields_by_delta.get((uid, pk_key))
                            if prev_d is not None and prev_d != d_idx:
                                raise MldConflictError(
                                    f"delta[{d_idx}] and delta[{prev_d}] both modify "
                                    f"'{pk_key}' on object id={obj.id}"
                                )
                            modified_fields_by_delta[(uid, pk_key)] = d_idx
                            while len(obj.params) <= pi:
                                obj.params.append(0)
                            obj.params[pi] = int(p_v) & 0xFFFFFFFF

                    if "new_id" in patch_spec:
                        obj.id = int(patch_spec["new_id"]) & 0xFFFF
                        obj.raw_id = None
                    elif "id" in patch_spec and "id" not in selector_only:
                        obj.id = int(patch_spec["id"]) & 0xFFFF
                        obj.raw_id = None
                    if "raw_id" in patch_spec:
                        obj.raw_id = int(patch_spec["raw_id"])
                        obj.id = obj.raw_id & 0xFFFF
                    if "new_name" in patch_spec:
                        new_name = str(patch_spec["new_name"])
                        if len(new_name.encode("ascii")) >= NAME_FIELD_LEN:
                            raise MldError(f"object name {new_name!r} too long")
                        obj.name = new_name
                    elif "name" in patch_spec and "name" not in selector_only:
                        new_name = str(patch_spec["name"])
                        if len(new_name.encode("ascii")) >= NAME_FIELD_LEN:
                            raise MldError(f"object name {new_name!r} too long")
                        obj.name = new_name
                    if "position" in patch_spec:
                        obj.position = _vec3(patch_spec["position"], "position")
                    if "rotation" in patch_spec:
                        obj.rotation = _vec3(patch_spec["rotation"], "rotation")
                    if "scale" in patch_spec:
                        obj.scale = _vec3(patch_spec["scale"], "scale")
                    if "params" in patch_spec:
                        obj.params = [int(v) & 0xFFFFFFFF for v in patch_spec["params"]]
                    if "list_08" in patch_spec:
                        obj.list_08 = [int(v) & 0xFFFFFFFF for v in patch_spec["list_08"]]
                    if "list_0c" in patch_spec:
                        obj.list_0c = [int(v) & 0xFFFFFFFF for v in patch_spec["list_0c"]]
                    resolved_models = _resolve_model_refs(
                        patch_spec, base_snapshot, model_buf, hv_cache, base_dir=d_base
                    )
                    if resolved_models is not None:
                        obj.models = resolved_models
                    if "motions" in patch_spec:
                        obj.motions = [None if v is None else int(v) for v in patch_spec["motions"]]
                    if "texlists" in patch_spec:
                        obj.texlists = [
                            None if v is None else int(v) for v in patch_spec["texlists"]
                        ]
                    if "textures" in patch_spec:
                        obj.textures = [MldTextureRef.from_dict(t) for t in patch_spec["textures"]]
                any_changed = True
                continue

            if kind == "inject_mesh":
                if "mesh" not in op:
                    raise MldError("inject_mesh operation requires 'mesh'")
                mesh_data = load_mesh(op["mesh"], base_dir=d_base)
                has_vis = any(p.visible for p in mesh_data.parts)
                has_col = any(p.collision != "none" for p in mesh_data.parts)
                if not has_vis and not has_col:
                    raise MldError("inject_mesh mesh has neither visible parts nor collision parts")

                extra_tex: dict[str, bytes] = dict(mesh_data.textures)
                raw_op_tex = op.get("textures")
                obj_tex_refs: list[MldTextureRef] = []
                if isinstance(raw_op_tex, Mapping):
                    compiled_op_tex = _compile_texture_map(raw_op_tex, base_dir=d_base)
                    _merge_compiled_textures(
                        extra_tex, compiled_op_tex, source_label="inject_mesh.textures"
                    )
                elif isinstance(raw_op_tex, list):
                    obj_tex_refs = [MldTextureRef.from_dict(t) for t in raw_op_tex]
                if extra_tex:
                    merge_delta_textures(
                        extra_tex,
                        allow_overwrite=bool(op.get("overwrite_textures", False)),
                        d_idx=d_idx,
                    )
                _validate_mesh_textures_exist(mesh_data, {nm for nm, _ in tex_entries})

                njcm_rel: int | None = None
                if has_vis:
                    njcm_rel = _append_model_chunk(model_buf, build_njcm_model(mesh_data))
                grnd_rel: int | None = None
                if has_col and bool(op.get("inject_collision", True)):
                    grnd_rel = _append_model_chunk(
                        model_buf,
                        build_grnd_chunk(
                            mesh_data,
                            cell_size=float(op.get("cell_size", 16.0)),
                            margin=float(op.get("margin", 16.0)),
                        ),
                    )

                if bool(op.get("spawn", True)):
                    if "id" not in op or "name" not in op:
                        raise MldError("inject_mesh with spawn=true requires 'id' and 'name'")
                    new_id = int(op["id"]) & 0xFFFF
                    new_name = str(op["name"])
                    if len(new_name.encode("ascii")) >= NAME_FIELD_LEN:
                        raise MldError(f"object name {new_name!r} too long")
                    allow_dup = bool(op.get("allow_duplicate_id", False))
                    if not allow_dup and new_id != 0:
                        if new_id in added_ids_by_delta:
                            raise MldConflictError(
                                f"delta[{d_idx}] inject_mesh adds duplicate object id={new_id}"
                            )
                        if any(o.id == new_id for _u, o in records):
                            raise MldConflictError(
                                f"delta[{d_idx}] inject_mesh adds object id={new_id} already in MLD"
                            )
                    vis_obj = MldObject(
                        index=len(records),
                        id=new_id,
                        raw_id=int(op["raw_id"]) if "raw_id" in op else None,
                        name=new_name,
                        position=_vec3(op.get("position", (0.0, 0.0, 0.0)), "position"),
                        rotation=_vec3(op.get("rotation", (0.0, 0.0, 0.0)), "rotation"),
                        scale=_vec3(op.get("scale", (1.0, 1.0, 1.0)), "scale"),
                        params=[int(v) & 0xFFFFFFFF for v in op.get("params", [])],
                        models=[njcm_rel] if njcm_rel is not None else [None],
                        motions=[None if v is None else int(v) for v in op.get("motions", [])],
                        texlists=[
                            None if v is None else int(v) for v in op.get("texlists", [None])
                        ],
                        textures=obj_tex_refs,
                    )
                    records.append((next_uid, vis_obj))
                    if new_id != 0:
                        added_ids_by_delta[new_id] = d_idx
                    next_uid += 1

                if grnd_rel is not None:
                    col_id = int(op.get("collision_id", 0)) & 0xFFFF
                    if col_id != 0 and any(o.id == col_id for _u, o in records):
                        raise MldConflictError(
                            f"delta[{d_idx}] inject_mesh collision_id={col_id} already in MLD"
                        )
                    if not bool(op.get("spawn", True)) or grnd_rel is not None:
                        # Attach to a dedicated ground entry when requested (collision_id default unused unless has_col)
                        col_obj = MldObject(
                            index=len(records),
                            id=col_id,
                            name=str(op.get("collision_name", "ground")),
                            position=_vec3(op.get("position", (0.0, 0.0, 0.0)), "position"),
                            rotation=_vec3(op.get("rotation", (0.0, 0.0, 0.0)), "rotation"),
                            scale=_vec3(op.get("scale", (1.0, 1.0, 1.0)), "scale"),
                            models=[None],
                            motions=[grnd_rel],
                            texlists=[None],
                        )
                        records.append((next_uid, col_obj))
                        if col_id != 0:
                            added_ids_by_delta[col_id] = d_idx
                        next_uid += 1
                any_changed = True
                continue

            if kind == "add":
                if "id" not in op or "name" not in op:
                    raise MldError("add operation requires 'id' and 'name'")
                new_id = int(op["id"]) & 0xFFFF
                raw_id = int(op["raw_id"]) if "raw_id" in op else None
                new_name = str(op["name"])
                if len(new_name.encode("ascii")) >= NAME_FIELD_LEN:
                    raise MldError(f"object name {new_name!r} too long")

                allow_dup = bool(op.get("allow_duplicate_id", False))
                if not allow_dup and new_id != 0:
                    if new_id in added_ids_by_delta:
                        prev_d = added_ids_by_delta[new_id]
                        raise MldConflictError(
                            f"delta[{d_idx}] adds duplicate object id={new_id} "
                            f"(already added by delta[{prev_d}])"
                        )
                    existing = [o for _u, o in records if o.id == new_id]
                    if existing:
                        raise MldConflictError(
                            f"delta[{d_idx}] adds object id={new_id} which already exists in base MLD"
                        )

                resolved_models = _resolve_model_refs(
                    op, base_snapshot, model_buf, hv_cache, base_dir=d_base
                )
                new_obj = MldObject(
                    index=len(records),
                    id=new_id,
                    raw_id=raw_id,
                    name=new_name,
                    position=_vec3(op.get("position", (0.0, 0.0, 0.0)), "position"),
                    rotation=_vec3(op.get("rotation", (0.0, 0.0, 0.0)), "rotation"),
                    scale=_vec3(op.get("scale", (1.0, 1.0, 1.0)), "scale"),
                    params=[int(v) & 0xFFFFFFFF for v in op.get("params", [])],
                    list_08=[int(v) & 0xFFFFFFFF for v in op.get("list_08", [])],
                    list_0c=[int(v) & 0xFFFFFFFF for v in op.get("list_0c", [])],
                    models=resolved_models if resolved_models is not None else [],
                    motions=[None if v is None else int(v) for v in op.get("motions", [])],
                    texlists=[None if v is None else int(v) for v in op.get("texlists", [])],
                    textures=[MldTextureRef.from_dict(t) for t in op.get("textures", [])],
                )
                insert_at = op.get("insert_at")
                if insert_at is None:
                    records.append((next_uid, new_obj))
                else:
                    idx_ins = int(insert_at)
                    records.insert(idx_ins, (next_uid, new_obj))
                    any_removed = True  # triggers re-index
                if new_id != 0:
                    added_ids_by_delta[new_id] = d_idx
                next_uid += 1
                any_changed = True

    # Renumber indices sequentially and remap ground list_08/list_0c index references
    # if any object was removed or inserted mid-table.
    old_count = len(mld.objects)
    final_objects: list[MldObject] = []
    if any_removed:
        old_to_new_idx: dict[int, int] = {}
        for new_i, (uid, obj) in enumerate(records):
            if uid in base_uids:
                old_to_new_idx[obj.index] = new_i
            obj.index = new_i
            final_objects.append(obj)

        for uid, obj in records:
            if uid in base_uids and obj.list_08:
                obj.list_08 = [
                    old_to_new_idx[v]
                    for v in obj.list_08
                    if v not in removed_orig_indices and v in old_to_new_idx
                ]
            if uid in base_uids and obj.list_0c:
                remapped_0c: list[int] = []
                for v in obj.list_0c:
                    if v < old_count:
                        if v in old_to_new_idx:
                            remapped_0c.append(old_to_new_idx[v])
                    else:
                        remapped_0c.append(v)
                obj.list_0c = remapped_0c
    else:
        for new_i, (_uid, obj) in enumerate(records):
            obj.index = new_i
            final_objects.append(obj)

    # Recompute header offsets so caller gets an immediately consistent MldFile.
    validate_entries = all(b[:4] in (b"GCIX", b"GBIX", b"GVRT") for _, b in tex_entries)
    out_tex_data = (
        build_tex_data(tex_entries, validate_gvr=validate_entries) if tex_dirty else mld.tex_data
    )
    out_mld = MldFile(
        objects=final_objects,
        model_data=bytes(model_buf),
        tex_data=out_tex_data,
        meta_padding=mld.meta_padding if (not any_changed and not tex_dirty) else None,
    )
    raw = dumps(out_mld)
    return loads(raw)


def patch_bytes(
    base_data: bytes,
    deltas: Sequence[Mapping[str, Any]],
    *,
    base_dir: Path | None = None,
    delta_base_dirs: Sequence[Path | None] | None = None,
) -> bytes:
    """Parse ``base_data``, apply ``deltas``, and return patched MLD bytes."""
    raw = aklz.maybe_decompress(base_data)
    if len(raw) >= HEADER_SIZE and raw[0x14:0x18] == MAGIC:
        base = loads(raw)
        patched = apply_deltas(base, deltas, base_dir=base_dir, delta_base_dirs=delta_base_dirs)
        return dumps(patched)

    # Allow texture-only delta patching on non-NMLD (e.g. battle/bchara) containers.
    all_ops: list[tuple[int, Path | None, Mapping[str, Any]]] = []
    for d_idx, delta in enumerate(deltas):
        d_base = delta_base_dirs[d_idx] if delta_base_dirs is not None else base_dir
        for op in _normalize_operations(delta):
            if op.get("op") != "replace_texture":
                raise MldError(
                    f"non-NMLD base only supports 'replace_texture' operations, got {op.get('op')!r}"
                )
            all_ops.append((d_idx, d_base, op))

    cur = raw
    edited_idx_by_delta: dict[int, int] = {}
    for d_idx, d_base, op in all_ops:
        if "index" not in op:
            raise MldError("non-NMLD replace_texture requires integer 'index'")
        t_idx = int(op["index"])
        prev_d = edited_idx_by_delta.get(t_idx)
        if prev_d is not None and prev_d != d_idx:
            raise MldConflictError(
                f"delta[{d_idx}] and delta[{prev_d}] both replace non-NMLD GVR index {t_idx}"
            )
        src_val = op.get("gvr", op.get("spec", op.get("src")))
        if src_val is None:
            raise MldError("replace_texture requires 'gvr', 'spec', or 'src'")
        new_blob = _compile_gvr_spec(src_val, base_dir=d_base)
        out_raw = replace_texture(cur, t_idx, new_blob)
        assert isinstance(out_raw, bytes)
        cur = out_raw
        edited_idx_by_delta[t_idx] = d_idx
    return cur


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cmd_inspect(args: argparse.Namespace) -> int:
    mld = load(args.input, data_root=args.data)
    if args.json:
        print(json.dumps(dump_json(mld), indent=2))
    else:
        print(summarize(mld))
    return 0


def _cmd_dump(args: argparse.Namespace) -> int:
    mld = load(args.input, data_root=args.data)
    text = json.dumps(dump_json(mld), indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


def _cmd_patch(args: argparse.Namespace) -> int:
    raw = _resolve_input_bytes(args.base, data_root=args.data)
    delta_paths = [Path(p) for p in args.deltas]
    deltas = [json.loads(p.read_text(encoding="utf-8")) for p in delta_paths]
    base_dirs = (
        [args.base_dir] * len(delta_paths)
        if args.base_dir is not None
        else [p.parent for p in delta_paths]
    )
    out_bytes = patch_bytes(raw, deltas, delta_base_dirs=base_dirs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(out_bytes)
    return 0


def _cmd_inject_mesh(args: argparse.Namespace) -> int:
    mld = load(args.base, data_root=args.data)
    mesh_path = Path(args.mesh)
    op: dict[str, Any] = {
        "op": "inject_mesh",
        "id": args.id,
        "name": args.name,
        "mesh": mesh_path.name if args.base_dir is not None else str(mesh_path),
        "position": [float(v) for v in args.position],
        "rotation": [float(v) for v in args.rotation],
        "scale": [float(v) for v in args.scale],
    }
    base_dir = args.base_dir if args.base_dir is not None else mesh_path.parent
    patched = apply_deltas(mld, [{"operations": [op]}], base_dir=base_dir)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(dumps(patched))
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    base_dir = args.base_dir if args.base_dir is not None else spec_path.parent
    out_bytes = build_mld_bytes(spec, base_dir=base_dir)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(out_bytes)
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    mld = load(args.input, data_root=args.data)
    errs = validate(mld)
    if errs:
        for e in errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"OK: {args.input} ({len(mld.objects)} objects, {len(mld.tex_names)} textures)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="summarize an MLD's chunks and 0x68 objects")
    p_ins.add_argument("input", help="path to .mld (or disc path / map id with --data)")
    p_ins.add_argument("--data", type=Path, help="extracted/ directory or disc.iso")
    p_ins.add_argument("--json", action="store_true", help="emit JSON instead of table")
    p_ins.set_defaults(func=_cmd_inspect)

    p_dmp = sub.add_parser("dump", help="dump MLD header, textures, and objects as JSON")
    p_dmp.add_argument("input", help="path to .mld (or disc path / map id with --data)")
    p_dmp.add_argument("--data", type=Path, help="extracted/ directory or disc.iso")
    p_dmp.add_argument("--out", "-o", type=Path, help="output JSON path (default stdout)")
    p_dmp.set_defaults(func=_cmd_dump)

    p_pat = sub.add_parser("patch", help="apply one or more JSON delta specs to a base MLD")
    p_pat.add_argument("base", help="path to base .mld (or disc path / map id with --data)")
    p_pat.add_argument("deltas", nargs="+", type=Path, help="JSON delta spec file(s)")
    p_pat.add_argument("--data", type=Path, help="extracted/ directory or disc.iso")
    p_pat.add_argument("--base-dir", type=Path, help="root directory for relative mesh files")
    p_pat.add_argument("--out", "-o", type=Path, required=True, help="output uncompressed .mld")
    p_pat.set_defaults(func=_cmd_patch)

    p_inj = sub.add_parser("inject-mesh", help="compile a 3D mesh and inject it into a base MLD")
    p_inj.add_argument("base", help="path to base .mld (or disc path / map id with --data)")
    p_inj.add_argument("mesh", type=Path, help="path to .mesh.json, .obj, or .gltf file")
    p_inj.add_argument("--id", type=int, default=900, help="0x68 scene object ID")
    p_inj.add_argument("--name", default="wall", help="0x68 handler name (wall/fldIsland/...)")
    p_inj.add_argument("--position", nargs=3, type=float, default=[0.0, 0.0, 0.0])
    p_inj.add_argument("--rotation", nargs=3, type=float, default=[0.0, 0.0, 0.0])
    p_inj.add_argument("--scale", nargs=3, type=float, default=[1.0, 1.0, 1.0])
    p_inj.add_argument("--data", type=Path, help="extracted/ directory or disc.iso")
    p_inj.add_argument("--base-dir", type=Path, help="root directory for relative mesh resources")
    p_inj.add_argument("--out", "-o", type=Path, required=True, help="output uncompressed .mld")
    p_inj.set_defaults(func=_cmd_inject_mesh)

    p_bld = sub.add_parser("build", help="compile a standalone MLD from a JSON/3D mesh build spec")
    p_bld.add_argument("spec", type=Path, help="path to JSON mld_build specification")
    p_bld.add_argument("--base-dir", type=Path, help="root directory for relative mesh files")
    p_bld.add_argument("--out", "-o", type=Path, required=True, help="output uncompressed .mld")
    p_bld.set_defaults(func=_cmd_build)

    p_val = sub.add_parser("validate", help="validate MLD header, alignment, and pointers")
    p_val.add_argument("input", help="path to .mld (or disc path / map id with --data)")
    p_val.add_argument("--data", type=Path, help="extracted/ directory or disc.iso")
    p_val.set_defaults(func=_cmd_validate)

    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
