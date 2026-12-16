"""CI-safe tests for T8 3D mesh parsing, NJCM/POF0, GRND collision, inject_mesh, and mld_build."""

from __future__ import annotations

import base64
import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import mld  # noqa: E402
from soa import content_build  # noqa: E402


def _make_base_mld() -> mld.MldFile:
    box = mld.build_box_hit_volume(1.0, 1.0, 1.0)
    tex_data = struct.pack(">I", 0) + b"\x00" * 28
    base = mld.MldFile(
        objects=[
            mld.MldObject(
                index=0,
                id=4002,
                name="goscript",
                position=(10.0, 0.0, 20.0),
                scale=(2.0, 2.0, 2.0),
                models=[0],
                motions=[],
                texlists=[None],
            )
        ],
        model_data=box,
        tex_data=tex_data,
    )
    return mld.loads(mld.dumps(base))


def test_primitives_and_mesh_json_parsing():
    spec = {
        "name": "test_sanctum",
        "materials": {
            "crystal": {"diffuse": "#44CCFF", "unlit": True, "translucent": False},
        },
        "parts": [
            {
                "name": "deck",
                "primitive": "platform",
                "top_y": 0.0,
                "height": 4.0,
                "radius": 20.0,
                "segments": 8,
                "center_color": "#6080B0",
                "edge_color": "#203050",
                "collision": "floor",
                "encounter_zone": 0,
            },
            {
                "name": "monolith",
                "primitive": "crystal_spire",
                "material": "crystal",
                "radius": 3.0,
                "height": 14.0,
                "bottom_color": "#104090",
                "top_color": "#E0FFFF",
                "collision": "wall",
            },
            {"name": "pillar", "primitive": "pillar", "radius": 2.0, "height": 10.0},
            {"name": "shard", "primitive": "octahedron", "radius": 2.0, "height": 5.0},
            {"name": "steps", "primitive": "stairs", "steps": 4, "width": 4.0, "height": 4.0},
            {
                "name": "cube",
                "primitive": "box",
                "size": [2.0, 3.0, 4.0],
                "color": [1.0, 0.5, 0.25],
            },
            {
                "name": "quad_floor",
                "vertices": [
                    [-5.0, 0.0, -5.0],
                    [5.0, 0.0, -5.0],
                    [5.0, 0.0, 5.0],
                    [-5.0, 0.0, 5.0],
                ],
                "faces": [[0, 3, 2, 1]],
                "color": "#AABBCC",
                "collision": "floor",
                "encounter_zone": 3,
            },
        ],
    }
    mesh = mld.parse_mesh_json(spec)
    assert mesh.name == "test_sanctum"
    assert len(mesh.parts) == 7
    assert mesh.parts[0].colors is not None
    assert mesh.parts[1].material.unlit is True
    assert mesh.parts[6].triangles == [(0, 3, 2), (0, 2, 1)]
    assert mesh.parts[6].encounter_zone == 3
    assert mesh.parts[5].colors is not None and mesh.parts[5].colors[0] == (255, 128, 64, 255)


def test_parse_obj_and_mtl_with_quads_and_negative_indices(tmp_path: Path):
    mtl_file = tmp_path / "stone.mtl"
    mtl_file.write_text(
        "newmtl glow\nKd 0.2 0.8 1.0\nKa 1.0 1.0 1.0\nd 0.5\n",
        encoding="utf-8",
    )
    obj_text = (
        "mtllib stone.mtl\n"
        "o altar\n"
        "v -1.0 0.0 -1.0 0.9 0.8 0.7\n"
        "v 1.0 0.0 -1.0 0.9 0.8 0.7\n"
        "v 1.0 0.0 1.0 0.1 0.2 0.3\n"
        "v -1.0 0.0 1.0 0.1 0.2 0.3\n"
        "vn 0.0 1.0 0.0\n"
        "vt 0.0 0.0\n"
        "usemtl glow\n"
        "f -4/1/1 -1/1/1 -2/1/1 -3/1/1\n"
    )
    mesh = mld.parse_obj(obj_text, base_dir=tmp_path, default_collision="floor")
    assert len(mesh.parts) == 1
    part = mesh.parts[0]
    assert part.material.name == "glow"
    assert part.material.translucent is True
    assert part.material.diffuse[3] == 128
    assert part.triangles == [(0, 1, 2), (0, 2, 3)]
    assert part.colors is not None
    assert part.collision == "floor"


def test_parse_gltf_embedded_and_external_buffers(tmp_path: Path):
    # Single CCW +Y triangle + normals + COLOR_0
    positions = struct.pack("<9f", -2.0, 0.0, 2.0, 2.0, 0.0, 2.0, 0.0, 0.0, -2.0)
    normals = struct.pack("<9f", 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0)
    colors = struct.pack("<12B", 255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255)
    indices = struct.pack("<3H", 0, 1, 2)
    blob = positions + normals + colors + indices
    b64 = base64.b64encode(blob).decode("ascii")

    gltf_doc = {
        "asset": {"version": "2.0"},
        "buffers": [
            {"uri": f"data:application/octet-stream;base64,{b64}", "byteLength": len(blob)}
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 36},
            {"buffer": 0, "byteOffset": 72, "byteLength": 12},
            {"buffer": 0, "byteOffset": 84, "byteLength": 6},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
            {
                "bufferView": 2,
                "componentType": 5121,
                "count": 3,
                "type": "VEC4",
                "normalized": True,
            },
            {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "materials": [
            {"name": "crystal", "pbrMetallicRoughness": {"baseColorFactor": [0.4, 0.8, 1.0, 1.0]}}
        ],
        "nodes": [{"name": "shard", "mesh": 0, "translation": [1.0, 2.0, 3.0]}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2},
                        "indices": 3,
                        "material": 0,
                    }
                ]
            }
        ],
    }
    mesh = mld.parse_gltf(gltf_doc, base_dir=tmp_path)
    assert len(mesh.parts) == 1
    p = mesh.parts[0]
    assert p.translation == (1.0, 2.0, 3.0)
    assert p.colors == [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255)]
    assert p.triangles == [(0, 1, 2)]

    # Path traversal check on external gltf buffer
    gltf_doc["buffers"] = [{"uri": "../escape.bin", "byteLength": 12}]
    with pytest.raises(mld.MldError, match="escapes base directory"):
        mld.parse_gltf(gltf_doc, base_dir=tmp_path)


def test_njcm_v29_and_v2a_with_pof0_inspection():
    colored = mld.parse_mesh_json(
        {
            "name": "colored",
            "parts": [
                {
                    "name": "spire",
                    "primitive": "octahedron",
                    "radius": 2.0,
                    "height": 6.0,
                    "top_color": "#FFFFFF",
                    "mid_color": "#3399FF",
                    "bottom_color": "#112244",
                }
            ],
        }
    )
    chunk_2a = mld.build_njcm_model(colored)
    assert len(chunk_2a) % mld.ALIGN_BYTES == 0
    info_2a = mld.inspect_njcm(chunk_2a)
    assert info_2a["node_count"] == 2
    assert info_2a["total_vertices"] == 24
    assert all(not n["hidden"] for n in info_2a["nodes"][1:])
    assert info_2a["nodes"][1]["model"]["vertex_types"] == [0x2A]
    # Root child (+0x2C), leaf model (+0x38), model vlist (+0x68), model plist (+0x6C)
    assert info_2a["pof0_offsets"] == [0x2C, 0x38, 0x68, 0x6C]

    plain = mld.parse_mesh_json(
        {
            "name": "plain",
            "vertices": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]],
            "faces": [[0, 1, 2]],
            "material": {"diffuse": "#FF8800", "double_sided": True},
        }
    )
    chunk_29 = mld.build_njcm_model(plain)
    info_29 = mld.inspect_njcm(chunk_29)
    assert info_29["total_vertices"] == 3
    assert info_29["nodes"][1]["model"]["vertex_types"] == [0x29]


def test_grnd_collision_and_encounter_zones():
    mesh = mld.parse_mesh_json(
        {
            "name": "arena",
            "parts": [
                {
                    "name": "safe_floor",
                    "primitive": "platform",
                    "top_y": 0.0,
                    "height": 4.0,
                    "radius": 16.0,
                    "segments": 8,
                    "collision": "floor",
                    "encounter_zone": 0,
                },
                {
                    "name": "danger_zone_pad",
                    "vertices": [
                        [-2.0, 0.0, -2.0],
                        [2.0, 0.0, -2.0],
                        [2.0, 0.0, 2.0],
                        [-2.0, 0.0, 2.0],
                    ],
                    "faces": [[0, 3, 2, 1]],
                    "collision": "floor",
                    "encounter_zone": 5,
                },
                {
                    "name": "pillar_wall",
                    "primitive": "box",
                    "center": [10.0, 2.0, 0.0],
                    "size": [2.0, 4.0, 2.0],
                    "collision": "wall",
                },
            ],
        }
    )
    grnd = mld.build_grnd_chunk(mesh, cell_size=16.0, margin=8.0)
    assert len(grnd) % mld.ALIGN_BYTES == 0
    ginfo = mld.inspect_grnd(grnd)
    assert ginfo["group_count"] == 1
    assert ginfo["non_empty_cells"] > 0
    assert ginfo["encounter_zones"] == [0, 5]
    # 8 top floor tris + 2 quad pad tris + 4 vertical box wall sides (2 tris each = 8) = 18 tris
    assert ginfo["unique_tri_refs"] == 18


def test_inject_mesh_relocates_tex_offset_and_detects_conflicts(tmp_path: Path):
    base = _make_base_mld()
    mesh_file = tmp_path / "spire.mesh.json"
    mesh_file.write_text(
        json.dumps(
            {
                "name": "spire",
                "parts": [{"name": "core", "primitive": "crystal_spire", "color": "#55DDFF"}],
            }
        ),
        encoding="utf-8",
    )

    patched = mld.apply_deltas(
        base,
        [
            {
                "operations": [
                    {
                        "op": "inject_mesh",
                        "id": 499,
                        "name": "fldIsland",
                        "mesh": "spire.mesh.json",
                        "position": [750.0, 0.0, 2650.0],
                        "params": [0, 0, 0, 0, 0, 0, 0, 0],
                    }
                ]
            }
        ],
        base_dir=tmp_path,
    )
    assert mld.validate(patched) == []
    assert patched.tex_list_offset > base.tex_list_offset
    assert patched.tex_data == base.tex_data
    spire_obj = next(o for o in patched.objects if o.id == 499)
    assert spire_obj.name == "fldIsland"
    assert spire_obj.position == (750.0, 0.0, 2650.0)
    assert spire_obj.models[0] is not None
    nj = mld.inspect_njcm(patched.model_data, spire_obj.models[0])
    assert nj["total_vertices"] > 0

    # Duplicate ID rejected
    with pytest.raises(mld.MldConflictError, match="499"):
        mld.apply_deltas(
            patched,
            [
                {
                    "operations": [
                        {"op": "inject_mesh", "id": 499, "name": "wall", "mesh": "spire.mesh.json"}
                    ]
                }
            ],
            base_dir=tmp_path,
        )


def test_build_mld_standalone_and_cli(tmp_path: Path):
    mesh_file = tmp_path / "chamber.mesh.json"
    mesh_file.write_text(
        json.dumps(
            {
                "name": "chamber",
                "parts": [
                    {
                        "name": "floor",
                        "primitive": "platform",
                        "radius": 24.0,
                        "height": 4.0,
                        "top_y": 0.0,
                        "color": "#3366AA",
                        "collision": "floor",
                    },
                    {
                        "name": "crystal",
                        "primitive": "crystal_spire",
                        "center": [0.0, 0.0, -10.0],
                        "color": "#66EEFF",
                        "collision": "wall",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    spec_file = tmp_path / "room.json"
    spec_file.write_text(
        json.dumps(
            {
                "mesh": "chamber.mesh.json",
                "objects": [
                    {
                        "id": 3001,
                        "name": "goscript",
                        "position": [0.0, 2.0, -10.0],
                        "scale": [8.0, 6.0, 8.0],
                        "params": [0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0],
                        "hit_volume": "box",
                    },
                    {
                        "id": 6001,
                        "name": "goscript",
                        "position": [0.0, 2.0, 15.0],
                        "hit_volume": "box",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out_mld = tmp_path / "custom.mld"
    rc = mld.main(["build", str(spec_file), "-o", str(out_mld)])
    assert rc == 0
    parsed = mld.loads(out_mld.read_bytes())
    assert mld.validate(parsed) == []
    assert parsed.tex_names == []
    g_obj = next(o for o in parsed.objects if o.name == "ground")
    w_obj = next(o for o in parsed.objects if o.name == "wall")
    assert g_obj.motions[0] is not None
    assert w_obj.models[0] is not None
    assert w_obj.index in g_obj.list_0c
    assert mld.inspect_grnd(parsed.model_data, g_obj.motions[0])["unique_tri_refs"] > 0
    assert mld.inspect_njcm(parsed.model_data, w_obj.models[0])["total_vertices"] > 0
    assert {o.id for o in parsed.objects} >= {0, 1001, 3001, 6001}


def test_content_build_mld_build_and_security(tmp_path: Path):
    data_dir = tmp_path / "data"
    (data_dir / "field").mkdir(parents=True)
    # Minimal placeholder disc tree
    (data_dir / "field" / "a001a.mld").write_bytes(mld.dumps(_make_base_mld()))

    mod_dir = tmp_path / "mod_a"
    (mod_dir / "meshes").mkdir(parents=True)
    (mod_dir / "mod.ini").write_text("id=test-t8\nname=T8 Mod\n", encoding="utf-8")
    (mod_dir / "meshes" / "room.mesh.json").write_text(
        json.dumps(
            {
                "name": "mini",
                "parts": [
                    {
                        "name": "floor",
                        "primitive": "platform",
                        "top_y": 0.0,
                        "radius": 12.0,
                        "color": "#4488CC",
                        "collision": "floor",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "room_build.json").write_text(
        json.dumps(
            {
                "mesh": "meshes/room.mesh.json",
                "objects": [{"id": 6001, "name": "goscript", "hit_volume": "box"}],
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "content.json").write_text(
        json.dumps(
            {
                "version": 1,
                "operations": [
                    {"op": "mld_build", "src": "room_build.json", "dst": "field/a950a.mld"}
                ],
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "staged"
    res = content_build.stage_mods([mod_dir], data_path=data_dir, out_root=out_dir, targets=())
    assert "add field/a950a.mld gen/field/a950a.mld" in res.mods[0].files_txt_lines
    built = mld.loads((out_dir / "mod_a" / "gen" / "field" / "a950a.mld").read_bytes())
    assert mld.validate(built) == []

    # Reject escaping mesh path
    (mod_dir / "room_build.json").write_text(
        json.dumps({"mesh": "../outside.mesh.json"}), encoding="utf-8"
    )
    with pytest.raises(content_build.ContentBuildError, match="escapes base directory"):
        content_build.stage_mods(
            [mod_dir], data_path=data_dir, out_root=tmp_path / "s2", targets=()
        )
