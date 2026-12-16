"""Unit and optional local-disc tests for tools/mld.py."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import mld  # noqa: E402
from soa import aklz  # noqa: E402

FIELD_DIR = ROOT / "extracted" / "field"


def _aklz_wrap_literals(payload: bytes) -> bytes:
    """Wrap raw payload as a literal-only AKLZ container for testing."""
    body = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        body.append((1 << len(chunk)) - 1)
        body.extend(chunk)
    return aklz.MAGIC + struct.pack(">fI", 0.5, len(payload)) + bytes(body)


def _make_synthetic_tex_data(names: list[str]) -> bytes:
    """Build a synthetic 32-byte-aligned texture directory + dummy payloads."""
    out = bytearray(struct.pack(">I", len(names)))
    payloads = bytearray()
    for i, name in enumerate(names):
        nb = name.encode("ascii")
        assert len(nb) < mld.TEX_NAME_LEN
        entry = nb + b"\x00" * (mld.TEX_NAME_LEN - len(nb))
        tex_size = 0x40 * (i + 1)
        entry += struct.pack(">3I", 0, 0x80000000, tex_size)
        out.extend(entry)
        payloads.extend(bytes([0x10 + i]) * tex_size)
    out.extend(payloads)
    while len(out) % mld.ALIGN_BYTES != 0:
        out.append(0)
    return bytes(out)


def _make_synthetic_mld() -> bytes:
    """Build a realistic synthetic NMLD container with multiple object types."""
    box0 = mld.build_box_hit_volume(0.5, 0.5, 0.5)
    box1 = mld.build_box_hit_volume(1.0, 2.0, 1.0)
    model_data = box0 + box1
    tex_data = _make_synthetic_tex_data(["kmp_test0", "npc_tex0"])

    objects = [
        mld.MldObject(
            index=0,
            id=51000,
            raw_id=-14536,
            name="fldShip",
            position=(0.0, 0.0, 0.0),
            rotation=(0.0, 180.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            params=[0, 0, 0, 0, 0, 0, 0, 0],
            models=[0],
            motions=[None],
            texlists=[0, len(box0)],
        ),
        mld.MldObject(
            index=1,
            id=6000,
            name="goscript",
            position=(10.0, 0.0, 20.0),
            rotation=(0.0, 45.0, 0.0),
            scale=(5.0, 4.0, 1.0),
            params=[0] * 8,
            models=[len(box0)],
        ),
        mld.MldObject(
            index=2,
            id=6001,
            name="goscript",
            position=(30.0, 0.0, 40.0),
            rotation=(0.0, 90.0, 0.0),
            scale=(8.0, 4.0, 2.0),
            params=[0] * 8,
            models=[len(box0)],
        ),
        mld.MldObject(
            index=3,
            id=1,
            name="ground",
            list_08=[4],
            list_0c=[1, 2, 0x80000BB8],
            params=[0] * 10,
            models=[0],
        ),
        mld.MldObject(
            index=4,
            id=2,
            name="ground",
            list_08=[3],
            list_0c=[3],
            params=[0] * 10,
            models=[0],
        ),
        mld.MldObject(
            index=5,
            id=4110,
            name="treasure",
            position=(50.0, 2.0, -10.0),
            rotation=(0.0, 0.0, 0.0),
            scale=(1.0, 1.0, 1.0),
            params=[0xFFFFFFFF, 0, 0, 0, 0, 1, 0, 0, 36],
            models=[0],
            textures=[mld.MldTextureRef(name="kmp_test0", unk=0, flag=0)],
        ),
    ]
    return mld.dumps(mld.MldFile(objects=objects, model_data=model_data, tex_data=tex_data))


def test_synthetic_round_trip_and_aklz() -> None:
    raw = _make_synthetic_mld()
    parsed = mld.loads(raw)
    assert mld.validate(parsed) == []
    assert len(parsed.objects) == 6
    assert parsed.objects[0].id == 51000
    assert parsed.objects[0].effective_raw_id() == -14536
    assert parsed.objects[5].params[8] == 36
    assert parsed.tex_names == ["kmp_test0", "npc_tex0"]
    assert mld.dumps(parsed) == raw

    # AKLZ-wrapped input parses identically and dumps uncompressed NMLD.
    wrapped = _aklz_wrap_literals(raw)
    from_aklz = mld.loads(wrapped)
    assert mld.dumps(from_aklz) == raw

    # Dump JSON schema check
    dumped = mld.dump_json(parsed)
    assert dumped["format"] == "NMLD"
    assert dumped["header"]["object_count"] == 6
    assert dumped["objects"][0]["raw_id"] == -14536
    assert "raw_id" not in dumped["objects"][1]
    assert "NMLD: 6 objects" in mld.summarize(parsed)


def test_box_hit_volume_layout() -> None:
    chunk = mld.build_box_hit_volume(1.5, 2.0, 2.5)
    assert len(chunk) % mld.ALIGN_BYTES == 0
    njcm_off, total_size, njtl_off, zero = struct.unpack_from(">4I", chunk, 0)
    assert njcm_off == 0x10
    assert total_size == len(chunk)
    assert njtl_off == 0 and zero == 0
    assert chunk[0x10:0x14] == b"NJCM"
    body_size = struct.unpack_from(">I", chunk, 0x14)[0]
    pof0_off = 0x18 + body_size
    assert chunk[pof0_off : pof0_off + 4] == b"POF0"
    # Root child pointer and child model pointer
    assert struct.unpack_from(">I", chunk, 0x18 + 0x2C)[0] == 0x34
    model_off = struct.unpack_from(">I", chunk, 0x18 + 0x34 + 0x04)[0]
    assert model_off == 0x68
    vlist_off = struct.unpack_from(">I", chunk, 0x18 + model_off)[0]
    # First vertex x == -1.5
    vx0 = struct.unpack_from(">f", chunk, 0x18 + vlist_off + 8)[0]
    assert vx0 == pytest.approx(-1.5)


def test_patch_add_modify_remove_and_offsets() -> None:
    raw = _make_synthetic_mld()
    base = mld.loads(raw)
    old_model_off = base.model_data_offset
    old_tex_off = base.tex_list_offset

    delta = {
        "kind": "mld_delta",
        "operations": [
            {"op": "clear_triggers", "id_range": [6000, 6999]},
            {
                "op": "modify",
                "match": {"id": 4110},
                "position": [99.0, 12.5, -42.0],
                "params_patch": {"8": 77},
            },
            {
                "op": "add",
                "id": 4099,
                "name": "fldName",
                "position": [1234.0, 50.0, -567.0],
                "rotation": [0.0, 90.0, 0.0],
                "scale": [25.0, 25.0, 25.0],
                "params": [0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0],
                "hit_volume": "box",
            },
            {
                "op": "add",
                "id": 6001,
                "name": "goscript",
                "position": [15.0, 0.0, 25.0],
                "scale": [12.0, 8.0, 12.0],
                "params": [0] * 8,
                "hit_volume": {"shape": "box", "half_extents": [1.0, 1.0, 1.0]},
            },
        ],
    }

    patched_bytes = mld.patch_bytes(raw, [delta])
    patched = mld.loads(patched_bytes)
    assert mld.validate(patched) == []

    # 6 base - 2 cleared triggers + 2 added = 6 objects
    assert len(patched.objects) == 6
    assert [o.index for o in patched.objects] == [0, 1, 2, 3, 4, 5]
    assert patched.model_data_offset % mld.ALIGN_BYTES == 0
    assert patched.tex_list_offset % mld.ALIGN_BYTES == 0
    assert patched.model_data_offset != old_model_off or patched.tex_list_offset > old_tex_off

    # Check ground list_08/list_0c remapping after removing indices 1 and 2 (6000, 6001):
    # old index 3 -> new index 1, old index 4 -> new index 2, tagged 0x80000BB8 preserved.
    g0 = patched.objects[1]
    g1 = patched.objects[2]
    assert g0.name == "ground" and g0.list_08 == [2] and g0.list_0c == [0x80000BB8]
    assert g1.name == "ground" and g1.list_08 == [1] and g1.list_0c == [1]

    # Modified chest
    chest = patched.objects[3]
    assert chest.id == 4110
    assert chest.position == pytest.approx((99.0, 12.5, -42.0))
    assert chest.params[8] == 77

    # Added fldName 4099 & goscript 6001
    fn = patched.objects[4]
    assert fn.id == 4099 and fn.name == "fldName"
    assert fn.position == pytest.approx((1234.0, 50.0, -567.0))
    assert len(fn.models) == 1 and fn.models[0] is not None
    assert patched.model_data[fn.models[0] + 0x10 : fn.models[0] + 0x14] == b"NJCM"

    boss = patched.objects[5]
    assert boss.id == 6001 and boss.name == "goscript"
    assert len(boss.models) == 1 and boss.models[0] is not None
    assert patched.model_data[boss.models[0] + 0x10 : boss.models[0] + 0x14] == b"NJCM"

    # Verify raw 0x68-byte entry on disk for fldName 4099
    entry_off = mld.HEADER_SIZE + 4 * mld.ENTRY_SIZE
    raw_entry = patched_bytes[entry_off : entry_off + mld.ENTRY_SIZE]
    assert struct.unpack_from(">2I", raw_entry, 0) == (4, 4099)
    assert raw_entry[0x24:0x38].startswith(b"fldName\x00")
    assert struct.unpack_from(">3f", raw_entry, 0x44) == pytest.approx((1234.0, 50.0, -567.0))
    assert struct.unpack_from(">3f", raw_entry, 0x50) == pytest.approx((0.0, 90.0, 0.0))
    assert struct.unpack_from(">3f", raw_entry, 0x5C) == pytest.approx((25.0, 25.0, 25.0))
    # Entry's +0x14 models pointer must point to shifted model_data_offset + fn.models[0]
    p14 = struct.unpack_from(">I", raw_entry, 0x14)[0]
    cnt14, abs_m0 = struct.unpack_from(">2I", patched_bytes, p14)
    assert cnt14 == 1
    assert abs_m0 == patched.model_data_offset + fn.models[0]


def test_patch_disjoint_deltas_and_model_from_id() -> None:
    raw = _make_synthetic_mld()
    d1 = {"operations": [{"op": "modify", "match": {"id": 4110}, "position": [1.0, 2.0, 3.0]}]}
    d2 = {
        "operations": [
            {"op": "modify", "match": {"id": 4110}, "params_patch": {"8": 99}},
            {
                "op": "add",
                "id": 4111,
                "name": "treasure",
                "model_from_id": 4110,
                "params": [0xFFFFFFFF, 0, 0, 0, 0, 1, 0, 0, 37],
            },
        ]
    }
    patched = mld.loads(mld.patch_bytes(raw, [d1, d2]))
    chest0 = next(o for o in patched.objects if o.id == 4110)
    chest1 = next(o for o in patched.objects if o.id == 4111)
    assert chest0.position == pytest.approx((1.0, 2.0, 3.0))
    assert chest0.params[8] == 99
    assert chest1.models == chest0.models


def test_conflict_detection() -> None:
    raw = _make_synthetic_mld()
    base = mld.loads(raw)

    # 1. Two deltas modify same field of same object
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [
                {"operations": [{"op": "modify", "match": {"id": 4110}, "position": [1, 0, 0]}]},
                {"operations": [{"op": "modify", "match": {"id": 4110}, "position": [2, 0, 0]}]},
            ],
        )

    # 2. Remove vs Modify
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [
                {"operations": [{"op": "remove", "match": {"id": 6000}}]},
                {"operations": [{"op": "modify", "match": {"id": 6000}, "scale": [2, 2, 2]}]},
            ],
        )

    # 3. Modify vs Remove
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [
                {"operations": [{"op": "modify", "match": {"id": 6000}, "scale": [2, 2, 2]}]},
                {"operations": [{"op": "clear_triggers", "id_range": [6000, 6999]}]},
            ],
        )

    # 4. Double remove of same base object
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [
                {"operations": [{"op": "remove", "match": {"id": 6000}}]},
                {"operations": [{"op": "remove", "match": {"id": 6000}}]},
            ],
        )

    # 5. Duplicate added id across two deltas
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [
                {"operations": [{"op": "add", "id": 4099, "name": "fldName"}]},
                {"operations": [{"op": "add", "id": 4099, "name": "fldName"}]},
            ],
        )

    # 6. Adding an id that already exists in base
    with pytest.raises(mld.MldConflictError):
        mld.apply_deltas(
            base,
            [{"operations": [{"op": "add", "id": 6001, "name": "goscript"}]}],
        )


def test_malformed_inputs_and_shorthand_modify_id() -> None:
    with pytest.raises(mld.MldError):
        mld.loads(b"NOT_AN_MLD" * 4)

    raw = _make_synthetic_mld()
    # Shorthand match_id + new id replacement
    patched = mld.loads(
        mld.patch_bytes(
            raw,
            [{"modify": [{"match_id": 6001, "id": 6099, "name": "goscript"}]}],
        )
    )
    assert any(o.id == 6099 for o in patched.objects)
    assert not any(o.id == 6001 for o in patched.objects)


def test_cli_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base_path = tmp_path / "base.mld"
    base_path.write_bytes(_aklz_wrap_literals(_make_synthetic_mld()))
    json_path = tmp_path / "dump.json"
    delta_path = tmp_path / "delta.json"
    out_path = tmp_path / "patched.mld"

    assert mld.main(["validate", str(base_path)]) == 0
    assert mld.main(["inspect", str(base_path)]) == 0
    captured = capsys.readouterr()
    assert "NMLD: 6 objects" in captured.out

    assert mld.main(["dump", str(base_path), "--out", str(json_path)]) == 0
    dumped = json.loads(json_path.read_text(encoding="utf-8"))
    assert dumped["header"]["object_count"] == 6

    delta_path.write_text(
        json.dumps(
            {
                "add": [
                    {
                        "id": 4099,
                        "name": "fldName",
                        "position": [100.0, 20.0, 300.0],
                        "hit_volume": "box",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert mld.main(["patch", str(base_path), str(delta_path), "--out", str(out_path)]) == 0
    assert mld.main(["validate", str(out_path)]) == 0
    patched = mld.load(out_path)
    assert len(patched.objects) == 7
    assert patched.objects[-1].id == 4099


@pytest.mark.skipif(not FIELD_DIR.is_dir(), reason="extracted/field/ not present on disk")
def test_real_disc_round_trip_and_patching(tmp_path: Path) -> None:
    # 1. Exact byte-for-byte round-trip of real field/world MLDs
    for name in ("a099a.mld", "a101b.mld", "fiel33a.mld"):
        raw_comp = (FIELD_DIR / name).read_bytes()
        raw_dec = aklz.maybe_decompress(raw_comp)
        parsed = mld.loads(raw_comp)
        assert mld.validate(parsed) == []
        assert mld.dumps(parsed) == raw_dec

    # 2. Patch a new Sky Island fldName landing point id=4099 into a099a.mld
    a099_delta = {
        "operations": [
            {
                "op": "add",
                "id": 4099,
                "name": "fldName",
                "position": [1500.0, 10.0, -1200.0],
                "rotation": [0.0, 0.0, 0.0],
                "scale": [30.0, 30.0, 30.0],
                "params": [0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0],
                "hit_volume": "box",
            }
        ]
    }
    a099_out = tmp_path / "a099a_patched.mld"
    a099_out.write_bytes(mld.patch_bytes((FIELD_DIR / "a099a.mld").read_bytes(), [a099_delta]))
    a099_re = mld.load(a099_out)
    assert mld.validate(a099_re) == []
    assert len(a099_re.objects) == 41
    assert a099_re.objects[-1].id == 4099
    assert a099_re.objects[-1].name == "fldName"
    assert a099_re.objects[0].id == 51000
    assert a099_re.objects[0].effective_raw_id() == -14536

    # 3. Clear 6000..6999 triggers and add custom 6001 boss trigger into a101b.mld
    a101_delta = {
        "operations": [
            {"op": "clear_triggers", "id_range": [6000, 6999]},
            {
                "op": "add",
                "id": 6001,
                "name": "goscript",
                "position": [0.0, 72.0, 200.0],
                "rotation": [0.0, 0.0, 0.0],
                "scale": [20.0, 16.0, 20.0],
                "params": [0] * 8,
                "hit_volume": "box",
            },
        ]
    }
    a101_out = tmp_path / "a101b_patched.mld"
    a101_out.write_bytes(mld.patch_bytes((FIELD_DIR / "a101b.mld").read_bytes(), [a101_delta]))
    a101_re = mld.load(a101_out)
    assert mld.validate(a101_re) == []
    goscripts = [o for o in a101_re.objects if o.name == "goscript" and 6000 <= o.id <= 6999]
    assert [o.id for o in goscripts] == [6001]
    assert goscripts[0].position == pytest.approx((0.0, 72.0, 200.0))
