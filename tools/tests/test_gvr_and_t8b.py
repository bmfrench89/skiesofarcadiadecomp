#!/usr/bin/env python3
"""CI-safe tests for tools/gvr.py and T8b UV-textured NJCM + MLD texture packing/patching."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import gvr  # noqa: E402
import mld  # noqa: E402
from soa import content_build  # noqa: E402


def _write_gvr_spec(path: Path, spec: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


def _make_fake_disc(root: Path, files: dict[str, bytes]) -> Path:
    disc_dir = root / "disc"
    for rel, blob in files.items():
        p = disc_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(blob)
    return disc_dir


def test_gvr_codec_roundtrip_rgb565_rgb5a3_rgba8() -> None:
    w, h = 16, 16
    rgba = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            i = (y * w + x) * 4
            alpha = 0 if (x == 0 and y == 0) else (128 if (x + y) % 5 == 0 else 255)
            rgba[i : i + 4] = bytes(((x * 17) & 0xFF, (y * 17) & 0xFF, ((x + y) * 8) & 0xFF, alpha))

    raw8 = gvr.encode_gvr(bytes(rgba), w, h, fmt=gvr.FMT_RGBA8, global_index=0x1234)
    dec8 = gvr.decode_gvr(raw8)
    assert (dec8.width, dec8.height, dec8.fmt, dec8.global_index) == (w, h, gvr.FMT_RGBA8, 0x1234)
    assert dec8.rgba == bytes(rgba)
    assert gvr.runtime_source_hash(dec8.payload) == gvr.runtime_source_hash(dec8.payload)

    raw5a3 = gvr.encode_gvr(bytes(rgba), w, h, fmt="rgb5a3")
    dec5a3 = gvr.decode_gvr(raw5a3)
    assert dec5a3.fmt == gvr.FMT_RGB5A3
    assert dec5a3.rgba[3] == 0  # alpha=0 preserved
    assert dec5a3.rgba[(14 * w + 15) * 4 + 3] == 255  # opaque preserved
    assert 96 <= dec5a3.rgba[(0 * w + 5) * 4 + 3] <= 160  # translucent channel quantized cleanly

    opaque = b"".join(
        bytes((248, 252, 248, 255) if (k % 3) else (16, 200, 120, 255)) for k in range(w * h)
    )
    raw565 = gvr.encode_gvr(opaque, w, h, fmt="rgb565")
    dec565 = gvr.decode_gvr(raw565)
    assert dec565.fmt == gvr.FMT_RGB565
    for idx in range(0, len(dec565.rgba), 4):
        assert dec565.rgba[idx + 3] == 255
        assert abs(dec565.rgba[idx] - opaque[idx]) <= 8


def test_gvr_nameplate_layout_and_c_header() -> None:
    spec = {
        "kind": "nameplate",
        "width": 64,
        "height": 64,
        "format": "rgb5a3",
        "text": "ASTRAL SOVEREIGN",
        "emblem": "sovereign",
        "accent_color": "#C478FF",
        "secondary_color": "#FFE87A",
    }
    blob = gvr.build_from_spec(spec)
    img = gvr.decode_gvr(blob)
    assert (img.width, img.height, img.fmt) == (64, 64, gvr.FMT_RGB5A3)
    assert len(blob) == 16 + 16 + 8192

    # Top-left 32x32 portrait medallion non-empty, top-right 32x32 strictly transparent
    tl_alpha = sum(1 for y in range(32) for x in range(32) if img.rgba[(y * 64 + x) * 4 + 3] > 0)
    tr_alpha = sum(
        1 for y in range(32) for x in range(32, 64) if img.rgba[(y * 64 + x) * 4 + 3] > 0
    )
    assert 500 <= tl_alpha <= 32 * 32
    assert tr_alpha == 0

    # Rows 32..47 hold first 64px of text; rows 48..63 cols 0..31 hold continuation ("IGN")
    row_32_47_nz = sum(
        1 for y in range(32, 48) for x in range(64) if img.rgba[(y * 64 + x) * 4 + 3] > 0
    )
    row_48_63_left_nz = sum(
        1 for y in range(48, 64) for x in range(32) if img.rgba[(y * 64 + x) * 4 + 3] > 0
    )
    row_48_63_right_nz = sum(
        1 for y in range(48, 64) for x in range(32, 64) if img.rgba[(y * 64 + x) * 4 + 3] > 0
    )
    assert row_32_47_nz > 100
    assert row_48_63_left_nz > 30
    assert row_48_63_right_nz == 0

    hdr = gvr.format_nameplate_c_header({"k_sovereign": spec})
    assert "#define K_SOVEREIGN_W 64u" in hdr
    assert "static const uint8_t k_sovereign[16384]" in hdr


def test_gvr_procedural_surfaces_and_cli(tmp_path: Path) -> None:
    specs = [
        {"kind": "stone_tiles", "width": 64, "height": 64, "format": "rgb565"},
        {"kind": "crystal_facets", "width": 64, "height": 64, "format": "rgb5a3"},
        {"kind": "runic_trim", "width": 64, "height": 64, "format": "rgb565"},
        {"kind": "starfield_inlay", "width": 64, "height": 64, "format": "rgb5a3"},
    ]
    for idx, sp in enumerate(specs):
        sp_path = _write_gvr_spec(tmp_path / f"tex_{idx}.gvr.json", sp)
        out_gvr = tmp_path / f"tex_{idx}.gvr"
        assert gvr.main(["build", str(sp_path), "-o", str(out_gvr)]) == 0
        assert gvr.main(["inspect", str(out_gvr)]) == 0
        dec = gvr.decode_gvr(out_gvr.read_bytes())
        assert (dec.width, dec.height) == (64, 64)
        # Ensure non-uniform synthesized texture (has pixel variety)
        assert len({dec.rgba[k : k + 4] for k in range(0, len(dec.rgba), 16)}) > 8


def test_njtl_and_njcm_uv_bytecode_opcodes_and_wrap_flags() -> None:
    mesh = mld.MeshData(
        name="two_tex",
        parts=[
            mld.MeshPart(
                name="p0_uvn",
                vertices=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)],
                triangles=[(0, 1, 2)],
                uvs=[(0.0, 0.0), (2.0, 0.0), (0.0, 2.0)],
                material=mld.MeshMaterial(
                    name="m0",
                    texture="tex_a",
                    wrap_u="mirror",
                    wrap_v="clamp",
                    filter_mode="bilinear",
                    uv_scale=256,
                ),
            ),
            mld.MeshPart(
                name="p1_uvh",
                vertices=[(0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 1.0)],
                triangles=[(0, 1, 2)],
                uvs=[(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)],
                material=mld.MeshMaterial(
                    name="m1",
                    texture="tex_b",
                    wrap_u="repeat",
                    wrap_v="mirror",
                    filter_mode="nearest",
                    uv_scale=1024,
                ),
            ),
        ],
    )
    chunk = mld.build_njcm_model(mesh)
    info = mld.inspect_njcm(chunk, 0)
    assert info["njtl_off"] == 0x10
    assert info["texlist"] == ["tex_a", "tex_b"]
    # node 0 is hidden root; node 1 -> p0_uvn, node 2 -> p1_uvh
    assert info["nodes"][1]["model"]["texture_ids"] == [0]
    assert info["nodes"][1]["model"]["strip_opcodes"] == [0x41]
    assert info["nodes"][2]["model"]["texture_ids"] == [1]
    assert info["nodes"][2]["model"]["strip_opcodes"] == [0x42]

    # Verify TINY_TID wrap/filter halfwords match fn_8029D0F4 bit tests
    hdr_off, _tot, njtl_off, _ = struct.unpack_from(">4I", chunk, 0)
    assert njtl_off == 0x10
    njcm_body = chunk[hdr_off + 8 :]
    p0_plist = info["nodes"][1]["model"]["plist_off"]
    # Skip 0x13 material (6 u16s = 12B), then TINY_TID (2 u16s)
    tid0_head, tid0_arg = struct.unpack_from(">2H", njcm_body, p0_plist + 12)
    assert (tid0_head & 0x00FF) == 0x08
    assert (tid0_head & 0x2000) == 0 and (tid0_head & 0x8000) != 0  # mirror U cleanly set
    assert (tid0_head & 0x1000) != 0  # clamp V set
    assert (tid0_arg & 0x4000) != 0 and (tid0_arg & 0x1FFF) == 0  # bilinear + tid 0


def test_mld_build_packs_gvr_recipes_and_preserves_untextured_0x40(tmp_path: Path) -> None:
    _write_gvr_spec(
        tmp_path / "textures" / "stone.gvr.json",
        {"kind": "stone_tiles", "width": 64, "height": 64, "format": "rgb565"},
    )
    _write_gvr_spec(
        tmp_path / "textures" / "trim.gvr.json",
        {"kind": "runic_trim", "width": 64, "height": 64, "format": "rgb5a3"},
    )
    textured_spec = {
        "name": "tex_room",
        "textures": {
            "stone_tx": "textures/stone.gvr.json",
            "trim_tx": "textures/trim.gvr.json",
        },
        "materials": {
            "m_stone": {"texture": "stone_tx", "wrap_u": "repeat", "wrap_v": "repeat"},
            "m_trim": {"texture": "trim_tx", "unlit": True},
        },
        "parts": [
            {
                "name": "floor_pad",
                "primitive": "platform",
                "material": "m_stone",
                "radius": 20.0,
                "height": 2.0,
                "collision": "floor",
            },
            {
                "name": "altar_pillar",
                "primitive": "pillar",
                "material": "m_trim",
                "center": [0.0, 0.0, -5.0],
                "height": 6.0,
                "collision": "wall",
            },
        ],
    }
    raw_mld = mld.build_mld_bytes({"mesh": textured_spec}, base_dir=tmp_path)
    parsed = mld.loads(raw_mld)
    assert mld.validate(parsed, check_gvr=True) == []
    assert parsed.tex_names == ["stone_tx", "trim_tx"]
    entries = mld.parse_tex_directory(parsed.tex_data)
    assert len(entries) == 2
    assert gvr.decode_gvr(entries[0][1]).width == 64

    wall = next(o for o in parsed.objects if o.name == "wall")
    assert wall.models[0] is not None
    nj = mld.inspect_njcm(parsed.model_data, wall.models[0])
    assert nj["texlist"] == ["stone_tx", "trim_tx"]
    assert nj["nodes"][1]["model"]["strip_opcodes"] == [0x41]

    # Untextured 0x40 mesh must still work untouched
    plain_mld = mld.loads(
        mld.build_mld_bytes(
            {
                "mesh": {
                    "name": "plain",
                    "parts": [
                        {
                            "name": "f",
                            "primitive": "box",
                            "size": [4.0, 1.0, 4.0],
                            "collision": "floor",
                        }
                    ],
                }
            }
        )
    )
    assert plain_mld.tex_names == []
    p_wall = next(o for o in plain_mld.objects if o.name == "wall")
    p_nj = mld.inspect_njcm(plain_mld.model_data, p_wall.models[0])
    assert p_nj["texlist"] == []
    assert p_nj["nodes"][1]["model"]["strip_opcodes"] == [0x40]

    # Dangling texture ref fails clearly
    with pytest.raises(mld.MldError, match="missing texture"):
        mld.build_mld(
            {
                "mesh": {
                    "parts": [
                        {
                            "name": "bad",
                            "primitive": "box",
                            "material": {"texture": "does_not_exist"},
                        }
                    ]
                }
            }
        )


def test_inject_mesh_textures_and_replace_texture_and_conflicts(tmp_path: Path) -> None:
    _write_gvr_spec(
        tmp_path / "a.gvr.json",
        {"kind": "stone_tiles", "width": 64, "height": 64, "format": "rgb565", "seed": 1},
    )
    _write_gvr_spec(
        tmp_path / "b.gvr.json",
        {"kind": "runic_trim", "width": 64, "height": 64, "format": "rgb565"},
    )
    _write_gvr_spec(
        tmp_path / "a_alt.gvr.json",
        {"kind": "stone_tiles", "width": 64, "height": 64, "format": "rgb565", "seed": 2},
    )

    base_bytes = mld.build_mld_bytes(
        {
            "textures": {"tex_a": "a.gvr.json"},
            "mesh": {
                "parts": [
                    {
                        "name": "deck",
                        "primitive": "platform",
                        "material": {"texture": "tex_a"},
                        "collision": "floor",
                    }
                ]
            },
        },
        base_dir=tmp_path,
    )

    # inject_mesh packing a new texture tex_b cleanly
    inj_delta = {
        "operations": [
            {
                "op": "inject_mesh",
                "id": 910,
                "name": "wall",
                "textures": {"tex_b": "b.gvr.json"},
                "mesh": {
                    "parts": [
                        {
                            "name": "pillar",
                            "primitive": "pillar",
                            "material": {"texture": "tex_b"},
                        }
                    ]
                },
            }
        ]
    }
    patched = mld.loads(mld.patch_bytes(base_bytes, [inj_delta], base_dir=tmp_path))
    assert patched.tex_names == ["tex_a", "tex_b"]
    assert mld.validate(patched, check_gvr=True) == []

    # Same texture name with conflicting bytes rejects unless overwrite_textures=True
    conflict_inj = {
        "operations": [
            {
                "op": "inject_mesh",
                "id": 911,
                "name": "wall",
                "textures": {"tex_a": "a_alt.gvr.json"},
                "mesh": {
                    "parts": [{"name": "p", "primitive": "box", "material": {"texture": "tex_a"}}]
                },
            }
        ]
    }
    with pytest.raises(mld.MldConflictError):
        mld.patch_bytes(base_bytes, [conflict_inj], base_dir=tmp_path)

    # replace_texture replaces named NMLD entry and rejects path traversal
    rep_bytes = mld.patch_bytes(
        base_bytes,
        [{"operations": [{"op": "replace_texture", "name": "tex_a", "src": "a_alt.gvr.json"}]}],
        base_dir=tmp_path,
    )
    rep_mld = mld.loads(rep_bytes)
    assert dict(mld.parse_tex_directory(rep_mld.tex_data))["tex_a"] == gvr.build_from_spec(
        json.loads((tmp_path / "a_alt.gvr.json").read_text(encoding="utf-8"))
    )
    with pytest.raises(mld.MldError, match="escapes"):
        mld.patch_bytes(
            base_bytes,
            [{"operations": [{"op": "replace_texture", "name": "tex_a", "src": "../evil.json"}]}],
            base_dir=tmp_path,
        )

    # Synthetic non-NMLD bchara container replace_texture (exact size match vs mismatch)
    g0 = gvr.encode_gvr(b"\x80" * (16 * 16 * 4), 16, 16, fmt=gvr.FMT_RGB5A3)
    g1 = gvr.encode_gvr(b"\x40" * (16 * 16 * 4), 16, 16, fmt=gvr.FMT_RGB5A3)
    fake_bchara = b"BCHR" + (b"\x00" * 12) + g0 + b"\xff" * 8
    swapped = mld.replace_texture(fake_bchara, 0, g1)
    assert isinstance(swapped, bytes)
    assert gvr._scan_embedded_gvrs(swapped)[0][1].payload == gvr.decode_gvr(g1).payload

    bad_size_g = gvr.encode_gvr(b"\x10" * (32 * 32 * 4), 32, 32, fmt=gvr.FMT_RGB5A3)
    with pytest.raises(mld.MldError, match="length mismatch"):
        mld.replace_texture(fake_bchara, 0, bad_size_g)

    # content_build multi-mod replace_texture: disjoint succeeds, overlapping raises ContentConflictError
    base_two_tex = mld.patch_bytes(base_bytes, [inj_delta], base_dir=tmp_path)
    disc_dir = _make_fake_disc(tmp_path, {"field/a028f.mld": base_two_tex})

    for mod_nm, tex_nm in (("mod-one", "tex_a"), ("mod-two", "tex_b")):
        md = tmp_path / "mods" / mod_nm
        md.mkdir(parents=True)
        (md / "mod.ini").write_text(
            f"manifest = 2\nid = {mod_nm}\nversion = 1.0\n", encoding="utf-8"
        )
        _write_gvr_spec(
            md / "new.gvr.json",
            {"kind": "crystal_facets", "width": 64, "height": 64, "format": "rgb5a3"},
        )
        (md / "delta.json").write_text(
            json.dumps(
                {"operations": [{"op": "replace_texture", "name": tex_nm, "src": "new.gvr.json"}]}
            ),
            encoding="utf-8",
        )
        (md / "content.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "operations": [
                        {
                            "op": "mld_patch",
                            "base": "field/a028f.mld",
                            "deltas": ["delta.json"],
                            "dst": "field/a028f.mld",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    res = content_build.stage_mods(
        [tmp_path / "mods" / "mod-one", tmp_path / "mods" / "mod-two"],
        data_path=disc_dir,
        out_root=tmp_path / "staged",
        targets=[],
        no_std_check=True,
    )
    assert len(res.mods) == 2

    # Make mod-two collide on tex_a
    (tmp_path / "mods" / "mod-two" / "delta.json").write_text(
        json.dumps(
            {"operations": [{"op": "replace_texture", "name": "tex_a", "src": "new.gvr.json"}]}
        ),
        encoding="utf-8",
    )
    with pytest.raises(content_build.ContentConflictError, match="tex_a"):
        content_build.stage_mods(
            [tmp_path / "mods" / "mod-one", tmp_path / "mods" / "mod-two"],
            data_path=disc_dir,
            out_root=tmp_path / "staged2",
            targets=[],
            no_std_check=True,
        )
