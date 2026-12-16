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
import copy
import json
import math
import struct
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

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


def validate(mld: MldFile) -> list[str]:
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
        parse_tex_directory_names(mld.tex_data)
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

    # Ensure model_buf is 32-byte aligned before appending new NJCM chunk
    pad_len = _align_up(len(model_buf), ALIGN_BYTES) - len(model_buf)
    if pad_len:
        model_buf.extend(b"\x00" * pad_len)
    rel_off = len(model_buf)
    model_buf.extend(build_box_hit_volume(*extents))
    hv_cache[extents] = rel_off
    return rel_off


def _resolve_model_refs(
    spec: Mapping[str, Any],
    base_objects_by_uid: Mapping[int, MldObject],
    model_buf: bytearray,
    hv_cache: dict[tuple[float, float, float], int],
) -> list[int | None] | None:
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


def apply_deltas(mld: MldFile, deltas: Sequence[Mapping[str, Any]]) -> MldFile:
    """Apply one or more JSON delta specs to a copy of ``mld``.

    Detects conflicting edits across deltas (e.g. modifying a removed object,
    two deltas removing the same base object, two deltas modifying the same
    field of the same object, or adding duplicate non-zero object ids) and
    raises :class:`MldConflictError`.
    """
    model_buf = bytearray(mld.model_data)
    hv_cache: dict[tuple[float, float, float], int] = {}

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
        ops = _normalize_operations(delta)
        for op in ops:
            kind = op.get("op")
            if kind not in ("add", "modify", "remove", "clear_triggers"):
                raise MldError(f"unsupported delta operation {kind!r}")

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
                            if fk in ("models", "model_from_id", "model_from_index", "hit_volume")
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
                        patch_spec, base_snapshot, model_buf, hv_cache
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

                resolved_models = _resolve_model_refs(op, base_snapshot, model_buf, hv_cache)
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
    out_mld = MldFile(
        objects=final_objects,
        model_data=bytes(model_buf),
        tex_data=mld.tex_data,
        meta_padding=mld.meta_padding if not any_changed else None,
    )
    raw = dumps(out_mld)
    return loads(raw)


def patch_bytes(base_data: bytes, deltas: Sequence[Mapping[str, Any]]) -> bytes:
    """Parse ``base_data``, apply ``deltas``, and return uncompressed ``NMLD`` bytes."""
    base = loads(base_data)
    patched = apply_deltas(base, deltas)
    return dumps(patched)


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
    mld = load(args.base, data_root=args.data)
    deltas = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.deltas]
    patched = apply_deltas(mld, deltas)
    out_bytes = dumps(patched)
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
    p_pat.add_argument("--out", "-o", type=Path, required=True, help="output uncompressed .mld")
    p_pat.set_defaults(func=_cmd_patch)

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
