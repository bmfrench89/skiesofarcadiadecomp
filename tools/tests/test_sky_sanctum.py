"""Tests for I7 build-time content pipeline and Sky Sanctum expansion mod.

Synthetic tests run in CI with zero game data using ``discfixture`` and
minimal valid containers. Local-disc tests verify staging ``examples/mods/sky-sanctum``
against ``extracted/`` and are skipped cleanly when ``extracted/`` is absent.
"""

from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import evp  # noqa: E402
import guard  # noqa: E402
import gvr  # noqa: E402
import mld  # noqa: E402
import mod as kit  # noqa: E402
import sct  # noqa: E402
from soa import android_mods, content_build, elfcheck, modkit, toolchain  # noqa: E402

PROFILE = toolchain.profile(os.environ.get("SOA_CC"))
HAS_CC = toolchain.compiler_path(PROFILE) is not None
HAS_ANDROID_ROUTE = (
    toolchain.mingw_clang() is not None
    and android_mods.preflight_problem(android_mods.TARGETS["android-arm64"]) is None
)


def _minimal_mld() -> bytes:
    box = mld.build_box_hit_volume(0.5, 0.5, 0.5)
    tex = bytearray(struct.pack(">I", 0))
    while len(tex) % mld.ALIGN_BYTES != 0:
        tex.append(0)
    objs = [
        mld.MldObject(index=0, id=0, name="ground", models=[0]),
        mld.MldObject(index=1, id=6000, name="goscript", position=(1.0, 0.0, 1.0), models=[0]),
    ]
    return mld.dumps(mld.MldFile(objects=objs, model_data=box, tex_data=bytes(tex)))


def _minimal_sct(entries_list: list[tuple[str, list[int]]]) -> bytes:
    head = struct.pack(">III", 0, 0, len(entries_list))
    code = b""
    table = b""
    for name, words in entries_list:
        table += struct.pack(">I", len(code)) + name.encode("latin1").ljust(16, b"\0")
        code += b"".join(struct.pack(">I", w & 0xFFFFFFFF) for w in words)
    return head + table + code


def _sample_enemy(eid: int, name: str = "Foe", max_hp: int = 200) -> dict:
    return {
        "id": eid,
        "name": name,
        "record_size": 524,
        "width": 1,
        "depth": 1,
        "element": 0,
        "flags": 0x0FC7,
        "counter_pct": 0,
        "exp": 50,
        "gold": 25,
        "max_hp": max_hp,
        "unk_40": 18.0,
        "elements": [10, 10, 10, 10, 10, 10],
        "states": [100] * 15,
        "danger": 100,
        "effect": -1,
        "state": 0,
        "state_miss": 0,
        "level": 10,
        "will": 20,
        "vigor": 20,
        "agile": 15,
        "quick": 20,
        "attack": 50,
        "defense": 30,
        "mag_def": 30,
        "hit": 95,
        "dodge": 5,
        "drops": [],
        "ai": [
            {"type": "branch", "condition": 30, "target_task": 2},
            {"type": "action", "action": 550, "target": 2},
        ],
    }


def _minimal_evp() -> bytes:
    spec = {
        "kind": "evp",
        "enemies": [_sample_enemy(1, "BaseGuard", 100)],
        "events": [
            {
                "id": 0,
                "magic_exp": 2,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 1, "x": 5, "z": 2}],
                "initiative": 10,
                "defeat_rule": 0,
                "escape_rule": 1,
            }
        ],
    }
    return evp.build_evp(spec)


def _write_synthetic_disc_tree(root: Path) -> Path:
    data = root / "data"
    (data / "field").mkdir(parents=True)
    (data / "battle").mkdir(parents=True)
    (data / "field" / "a099a.mld").write_bytes(_minimal_mld())
    (data / "field" / "a101b.mld").write_bytes(_minimal_mld())
    base_sct = _minimal_sct([("init", [9, 0x04000000, 0x3F800000, 29, 12])])
    for ph in ("a", "b", "c"):
        (data / "field" / f"me099{ph}.sct").write_bytes(base_sct)
    (data / "battle" / "epevent.evp").write_bytes(_minimal_evp())
    return data


def _write_mod_ini(mod_dir: Path, mod_id: str) -> None:
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "mod.ini").write_text(
        f"manifest = 2\nid = {mod_id}\nversion = 1.0\nname = {mod_id}\napi = 1\n"
        f"dol_sha1 = {kit.dol_sha1()}\n",
        encoding="utf-8",
    )


def test_synthetic_content_pipeline_all_five_operations(tmp_path: Path):
    data = _write_synthetic_disc_tree(tmp_path)
    mod_dir = tmp_path / "mods_src" / "alpha"
    _write_mod_ini(mod_dir, "alpha")
    (mod_dir / "scripts").mkdir()
    (mod_dir / "maps").mkdir()
    (mod_dir / "encounters").mkdir()
    (mod_dir / "bosses").mkdir()

    (mod_dir / "scripts" / "island.txt").write_text(
        'M04099:\n    EVAL (1)\n    WARP "me360a.sct"\n    RETURN\n',
        encoding="utf-8",
    )
    (mod_dir / "scripts" / "me360a.txt").write_text(
        "init:\n    EVAL (1)\n    RETURN\n",
        encoding="utf-8",
    )
    (mod_dir / "maps" / "a099a_delta.json").write_text(
        json.dumps(
            {
                "kind": "mld_delta",
                "operations": [
                    {
                        "op": "add",
                        "id": 4099,
                        "name": "fldName",
                        "position": [10.0, 0.0, 20.0],
                        "scale": [5.0, 5.0, 5.0],
                        "hit_volume": "box",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "maps" / "a360a_delta.json").write_text(
        json.dumps(
            {
                "kind": "mld_delta",
                "operations": [
                    {"op": "clear_triggers", "id_range": [6000, 6999]},
                    {
                        "op": "add",
                        "id": 6001,
                        "name": "goscript",
                        "position": [2.0, 0.0, 3.0],
                        "hit_volume": "box",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "encounters" / "a360a_ep.json").write_text(
        json.dumps(
            {
                "kind": "enp",
                "record_size": 524,
                "enemies": [_sample_enemy(0, "Sentry", 150)],
                "formations": [{"id": 0, "initiative": 10, "magic_exp": 2, "enemies": [0]}],
                "ect": {
                    "kind": "ect",
                    "zones": [
                        {
                            "zone": 1,
                            "stage": 2,
                            "rate": 20,
                            "entries": [{"formation": 0, "weight": 100}],
                        },
                        *({"zone": z, "stage": 2, "rate": 0, "entries": []} for z in range(2, 9)),
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "bosses" / "boss.json").write_text(
        json.dumps(
            {
                "kind": "evp",
                "enemies": [_sample_enemy(247, "Warden", 5000)],
                "events": [
                    {
                        "id": 250,
                        "magic_exp": 10,
                        "party": [{"id": 0, "x": 4, "z": 8}],
                        "enemies": [{"id": 247, "x": 5, "z": 2}],
                        "initiative": 50,
                        "defeat_rule": 0,
                        "escape_rule": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (mod_dir / "content.json").write_text(
        json.dumps(
            {
                "version": 1,
                "operations": [
                    {"op": "sct_assemble", "src": "scripts/me360a.txt", "dst": "field/me360a.sct"},
                    {
                        "op": "sct_inject",
                        "base": "field/me099*.sct",
                        "patch": "scripts/island.txt",
                    },
                    {
                        "op": "mld_patch",
                        "base": "field/a099a.mld",
                        "deltas": ["maps/a099a_delta.json"],
                        "dst": "field/a099a.mld",
                    },
                    {
                        "op": "mld_patch",
                        "base": "field/a101b.mld",
                        "deltas": ["maps/a360a_delta.json"],
                        "dst": "field/a360a.mld",
                    },
                    {
                        "op": "enp_build",
                        "src": "encounters/a360a_ep.json",
                        "dst": "field/a360a_ep.enp",
                        "ect_dst": "field/a360a.ect",
                    },
                    {
                        "op": "evp_patch",
                        "deltas": ["bosses/boss.json"],
                        "dst": "battle/epevent.evp",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out_root = tmp_path / "staged"
    rc = kit.main(
        ["stage", str(mod_dir), "--data", str(data), "--out", str(out_root), "--target", "none"]
    )
    assert rc == 0

    staged = out_root / "alpha"
    ft_lines = (staged / "files.txt").read_text(encoding="utf-8").splitlines()
    assert "add field/me360a.sct gen/field/me360a.sct" in ft_lines
    assert "add field/a360a.mld gen/field/a360a.mld" in ft_lines
    assert "add field/a360a_ep.enp gen/field/a360a_ep.enp" in ft_lines
    assert "add field/a360a.ect gen/field/a360a.ect" in ft_lines
    assert "replace field/a099a.mld gen/field/a099a.mld" in ft_lines
    assert "replace battle/epevent.evp gen/battle/epevent.evp" in ft_lines
    for ph in ("a", "b", "c"):
        assert f"replace field/me099{ph}.sct gen/field/me099{ph}.sct" in ft_lines
        parsed_sct = (staged / "gen" / "field" / f"me099{ph}.sct").read_bytes()
        assert "M04099" in {n for _, n in sct.entries(parsed_sct)[1]}

    patched_mld = mld.loads((staged / "gen" / "field" / "a360a.mld").read_bytes())
    assert [o.id for o in patched_mld.objects] == [0, 6001]
    patched_evp = evp.parse_evp((staged / "gen" / "battle" / "epevent.evp").read_bytes())
    assert 247 in patched_evp.enemies and 250 in patched_evp.events
    assert patched_evp.enemies[247].max_hp == 5000


def test_multi_mod_staging_merges_disjoint_deltas_and_detects_conflicts(tmp_path: Path):
    data = _write_synthetic_disc_tree(tmp_path)

    mod_a = tmp_path / "src" / "mod-a"
    mod_b = tmp_path / "src" / "mod-b"
    _write_mod_ini(mod_a, "mod-a")
    _write_mod_ini(mod_b, "mod-b")

    (mod_a / "boss_a.json").write_text(
        json.dumps({"kind": "evp", "enemies": [_sample_enemy(247, "WardenA", 3000)]}),
        encoding="utf-8",
    )
    (mod_a / "isle_a.txt").write_text("M04098:\n    EVAL (1)\n    RETURN\n", encoding="utf-8")
    (mod_a / "map_a.json").write_text(
        json.dumps(
            {
                "kind": "mld_delta",
                "operations": [{"op": "add", "id": 4098, "name": "fldName", "hit_volume": "box"}],
            }
        ),
        encoding="utf-8",
    )
    (mod_a / "content.json").write_text(
        json.dumps(
            {
                "version": 1,
                "operations": [
                    {"op": "evp_patch", "deltas": ["boss_a.json"], "dst": "battle/epevent.evp"},
                    {"op": "sct_inject", "base": "field/me099a.sct", "patch": "isle_a.txt"},
                    {
                        "op": "mld_patch",
                        "base": "field/a099a.mld",
                        "deltas": ["map_a.json"],
                        "dst": "field/a099a.mld",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    (mod_b / "boss_b.json").write_text(
        json.dumps({"kind": "evp", "enemies": [_sample_enemy(249, "WardenB", 4000)]}),
        encoding="utf-8",
    )
    (mod_b / "isle_b.txt").write_text("M04099:\n    EVAL (1)\n    RETURN\n", encoding="utf-8")
    (mod_b / "map_b.json").write_text(
        json.dumps(
            {
                "kind": "mld_delta",
                "operations": [{"op": "add", "id": 4099, "name": "fldName", "hit_volume": "box"}],
            }
        ),
        encoding="utf-8",
    )
    (mod_b / "content.json").write_text(
        json.dumps(
            {
                "version": 1,
                "operations": [
                    {"op": "evp_patch", "deltas": ["boss_b.json"], "dst": "battle/epevent.evp"},
                    {"op": "sct_inject", "base": "field/me099a.sct", "patch": "isle_b.txt"},
                    {
                        "op": "mld_patch",
                        "base": "field/a099a.mld",
                        "deltas": ["map_b.json"],
                        "dst": "field/a099a.mld",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out_merged = tmp_path / "merged"
    res = content_build.stage_mods([mod_a, mod_b], data_path=data, out_root=out_merged, targets=())
    assert len(res.mods) == 2

    # Each destination path must be placed in exactly one mod's files.txt.
    all_lines = []
    for m in res.mods:
        all_lines.extend(m.files_txt_lines)
    placed_dsts = [ln.split()[1] for ln in all_lines]
    assert len(placed_dsts) == len(set(placed_dsts)) == 3

    evp_owner = next(
        m.staged_dir for m in res.mods if any("epevent.evp" in ln for ln in m.files_txt_lines)
    )
    merged_evp = evp.parse_evp((evp_owner / "gen" / "battle" / "epevent.evp").read_bytes())
    assert 1 in merged_evp.enemies and 247 in merged_evp.enemies and 249 in merged_evp.enemies

    # Conflict 1: both mods edit enemy id 247
    (mod_b / "boss_b.json").write_text(
        json.dumps({"kind": "evp", "enemies": [_sample_enemy(247, "Conflict", 9999)]}),
        encoding="utf-8",
    )
    with pytest.raises(content_build.ContentConflictError, match="247"):
        content_build.stage_mods(
            [mod_a, mod_b], data_path=data, out_root=tmp_path / "c1", targets=()
        )

    # Restore boss_b and trigger Conflict 2: both mods inject M04098 into me099a.sct
    (mod_b / "boss_b.json").write_text(
        json.dumps({"kind": "evp", "enemies": [_sample_enemy(249, "WardenB", 4000)]}),
        encoding="utf-8",
    )
    (mod_b / "isle_b.txt").write_text("M04098:\n    EVAL (1)\n    RETURN\n", encoding="utf-8")
    with pytest.raises(content_build.ContentConflictError, match="M04098"):
        content_build.stage_mods(
            [mod_a, mod_b], data_path=data, out_root=tmp_path / "c2", targets=()
        )

    # Restore isle_b and trigger Conflict 3: both mods add fldName id 4098 in a099a.mld
    (mod_b / "isle_b.txt").write_text("M04099:\n    EVAL (1)\n    RETURN\n", encoding="utf-8")
    (mod_b / "map_b.json").write_text(
        json.dumps(
            {
                "kind": "mld_delta",
                "operations": [{"op": "add", "id": 4098, "name": "fldName", "hit_volume": "box"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(content_build.ContentConflictError, match="4098"):
        content_build.stage_mods(
            [mod_a, mod_b], data_path=data, out_root=tmp_path / "c3", targets=()
        )


def test_content_pipeline_rejects_path_traversal(tmp_path: Path):
    data = _write_synthetic_disc_tree(tmp_path)
    mod_dir = tmp_path / "src" / "bad"
    _write_mod_ini(mod_dir, "bad")
    (tmp_path / "outside.txt").write_text("init:\n    RETURN\n", encoding="utf-8")
    (mod_dir / "content.json").write_text(
        json.dumps(
            {
                "version": 1,
                "operations": [
                    {"op": "sct_assemble", "src": "../../outside.txt", "dst": "field/me360a.sct"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(content_build.ContentBuildError, match="escapes mod directory"):
        content_build.stage_mods([mod_dir], data_path=data, out_root=tmp_path / "out", targets=())


_LOCAL_BUILD_SUFFIXES = frozenset({".dll", ".so", ".dylib", ".obj", ".o", ".lib", ".exp", ".pdb"})


def test_sky_sanctum_git_tree_is_text_only_and_passes_guard():
    mod_dir = ROOT / "examples" / "mods" / "sky-sanctum"
    assert (mod_dir / "mod.ini").is_file()
    assert (mod_dir / "content.json").is_file()
    assert (mod_dir / "mod.c").is_file()
    assert not (mod_dir / "files.txt").exists(), "files.txt must only be emitted to staged output"
    for p in mod_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(mod_dir)
        if "android" in rel.parts[:-1] or p.suffix.lower() in _LOCAL_BUILD_SUFFIXES:
            continue
        assert p.suffix.lower() not in guard.FORBIDDEN_SUFFIXES, p
        p.read_text(encoding="utf-8")


@pytest.mark.skipif(not HAS_CC, reason="no host C compiler available")
def test_sky_sanctum_native_phase_shifting_on_fake_guest(tmp_path: Path):
    mod_src = ROOT / "examples" / "mods" / "sky-sanctum"
    staged_mod = tmp_path / "mods" / "sky-sanctum"
    staged_mod.mkdir(parents=True)
    ini = (mod_src / "mod.ini").read_text(encoding="utf-8")
    (staged_mod / "mod.ini").write_text(modkit.swap_sha(ini, modkit.FAKE_SHA), encoding="utf-8")
    modkit.build_library(staged_mod, mod_src / "mod.c", PROFILE)

    exe, dol = kit.driver(PROFILE)

    actor = 0x80500000
    record = 0x80510000
    # Set scene=7 (battle), slot 4 actor id=247, actor ptr, HP=18000/18000, status=0
    script = (
        f"set 803475cc 7 "
        f"set 80309dcc 00000000 set 80309dd4 00f70000 "
        f"set 80309df4 {actor:x} "
        f"set {actor + 20:x} {18000:x} set {actor + 24:x} {18000:x} set {actor + 28:x} 0 "
        f"spawn {actor:x} {record:x} frame drawn "
        f"get {actor + 40:x} get {actor + 44:x} get {actor + 48:x} "
        # Drop HP to 50% (9000) -> Phase 2
        f"set {actor + 20:x} {9000:x} roundend 1 frame drawn "
        f"get {actor + 40:x} get {actor + 44:x} get {actor + 48:x} "
        # Drop HP to 15% (2700) -> Phase 3, rotating across rounds 2 and 3
        f"set {actor + 20:x} {2700:x} roundend 2 frame drawn "
        f"get {actor + 40:x} get {actor + 44:x} get {actor + 48:x} "
        f"roundend 3 "
        f"get {actor + 40:x} get {actor + 44:x} get {actor + 48:x} "
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOA_")}
    proc = __import__("subprocess").run(
        [str(exe), str(tmp_path / "mods"), str(dol)],
        input=script,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "loaded 1" in proc.stdout, proc.stderr
    assert "P1: AETHER SHIELD (SILVER/BLUE)" in proc.stdout
    assert "P2: OVERDRIVE (RED/YELLOW)" in proc.stdout
    assert "P3: PRISMATIC SHIFT" in proc.stdout

    # Element pairs (s16,s16) packed in 32-bit words at +40, +44, +48:
    # Phase 1: {15,12}, {12,3}, {12,2} -> 000F000C, 000C0003, 000C0002
    # Phase 2: {12,2}, {15,15}, {3,12} -> 000C0002, 000F000F, 0003000C
    # Phase 3 (round 2): {12,15}, {4,2}, {18,12} -> 000C000F, 00040002, 0012000C
    # Phase 3 (round 3): {2,18}, {12,12}, {4,15} -> 00020012, 000C000C, 0004000F
    elems = [
        ln.split("=", 1)[1]
        for ln in proc.stdout.splitlines()
        if ln.startswith(("80500028=", "8050002C=", "80500030="))
    ]
    assert elems == [
        "000F000C",
        "000C0003",
        "000C0002",
        "000C0002",
        "000F000F",
        "0003000C",
        "000C000F",
        "00040002",
        "0012000C",
        "00020012",
        "000C000C",
        "0004000F",
    ], proc.stdout


def test_sky_sanctum_nameplates_header_matches_recipes():
    mod_src = ROOT / "examples" / "mods" / "sky-sanctum"
    tex_dir = mod_src / "textures"
    specs = {
        "k_warden_nameplate": json.loads(
            (tex_dir / "warden_nameplate.tex.json").read_text(encoding="utf-8")
        ),
        "k_sovereign_nameplate": json.loads(
            (tex_dir / "sovereign_nameplate.tex.json").read_text(encoding="utf-8")
        ),
        "k_pyro_core_nameplate": json.loads(
            (tex_dir / "pyro_core_nameplate.tex.json").read_text(encoding="utf-8")
        ),
        "k_aero_core_nameplate": json.loads(
            (tex_dir / "aero_core_nameplate.tex.json").read_text(encoding="utf-8")
        ),
        "k_cryo_core_nameplate": json.loads(
            (tex_dir / "cryo_core_nameplate.tex.json").read_text(encoding="utf-8")
        ),
        "k_volt_core_nameplate": json.loads(
            (tex_dir / "volt_core_nameplate.tex.json").read_text(encoding="utf-8")
        ),
    }
    expected = gvr.format_nameplate_c_header(specs)
    actual = (mod_src / "nameplates.h").read_text(encoding="utf-8")
    assert actual == expected


@pytest.mark.skipif(not HAS_CC, reason="no host C compiler available")
def test_sky_sanctum_sovereign_x4_synergy_and_nameplate_provider_on_fake_guest(tmp_path: Path):
    mod_src = ROOT / "examples" / "mods" / "sky-sanctum"
    staged_mod = tmp_path / "mods" / "sky-sanctum"
    staged_mod.mkdir(parents=True)
    ini = (mod_src / "mod.ini").read_text(encoding="utf-8")
    (staged_mod / "mod.ini").write_text(modkit.swap_sha(ini, modkit.FAKE_SHA), encoding="utf-8")
    modkit.build_library(staged_mod, mod_src / "mod.c", PROFILE)

    exe, dol = kit.driver(PROFILE)

    boss = 0x80500000
    c_pyro = 0x80501000
    c_aero = 0x80502000
    c_cryo = 0x80503000
    c_volt = 0x80504000
    record = 0x80510000

    # Place 5 distinct enemy IDs: slots 4..8 = 249 (Sovereign), 30, 41, 89, 109
    script = (
        f"set 803475cc 7 "
        f"set 80309dd4 {(249 << 16) | 30:08x} "
        f"set 80309dd8 {(41 << 16) | 89:08x} "
        f"set 80309ddc {(109 << 16) | 0xFFFF:08x} "
        f"set 80309df4 {boss:x} set 80309df8 {c_pyro:x} set 80309dfc {c_aero:x} "
        f"set 80309e00 {c_cryo:x} set 80309e04 {c_volt:x} "
        f"set {boss + 20:x} {24000:x} set {boss + 24:x} {24000:x} set {boss + 28:x} 0 "
        f"set {c_pyro + 20:x} {3200:x} set {c_pyro + 24:x} {3200:x} set {c_pyro + 28:x} 0 "
        f"set {c_aero + 20:x} {3200:x} set {c_aero + 24:x} {3200:x} set {c_aero + 28:x} 0 "
        f"set {c_cryo + 20:x} {3200:x} set {c_cryo + 24:x} {3200:x} set {c_cryo + 28:x} 0 "
        f"set {c_volt + 20:x} {3200:x} set {c_volt + 24:x} {3200:x} set {c_volt + 28:x} 0 "
        f"spawn {boss:x} {record:x} spawn {c_pyro:x} {record:x} spawn {c_aero:x} {record:x} "
        f"spawn {c_cryo:x} {record:x} spawn {c_volt:x} {record:x} "
        f"frame drawn "
        f"get {boss + 40:x} get {boss + 44:x} get {boss + 48:x} "
        # Nameplates replaced when Sovereign (249) is active
        f"tex 4059dac6448b7ef7 64 64 tex 279abaef3649ec98 64 64 "
        # Destroy Pyro Prism Core -> Red multiplier flips from 2 to 18 (0x12)
        f"set {c_pyro + 20:x} 0 roundend 1 frame drawn "
        f"get {boss + 40:x} get {boss + 44:x} get {boss + 48:x} "
        # Destroy remaining 3 Prism Cores -> full vulnerability
        f"set {c_aero + 20:x} 0 set {c_cryo + 20:x} 0 set {c_volt + 20:x} 0 roundend 2 frame drawn "
        f"get {boss + 40:x} get {boss + 44:x} get {boss + 48:x} "
        # Switch out of battle (scene 7 -> 6) and start vanilla Boo (250) + Youjin (248) + Looper (30) fight:
        f"set 803475cc 6 safe "
        f"set 803475cc 7 safe "
        f"set 80309dd4 {(250 << 16) | 248:08x} set 80309dd8 {(30 << 16) | 0xFFFF:08x} "
        f"tex 4059dac6448b7ef7 64 64 tex e08b382789e17662 64 64 tex 279abaef3649ec98 64 64 "
        # Activate Aether Warden (247) -> MG119 nameplate swaps cleanly
        f"set 80309dd4 {(247 << 16) | 0xFFFF:08x} "
        f"tex e08b382789e17662 64 64 "
        # Out of battle -> nothing swapped
        f"set 803475cc 6 tex e08b382789e17662 64 64 "
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOA_")}
    proc = __import__("subprocess").run(
        [str(exe), str(tmp_path / "mods"), str(dol)],
        input=script,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ASTRAL SOVEREIGN  CORES:4/4 [PACV]" in proc.stdout
    assert "ASTRAL SOVEREIGN  CORES:3/4 [-ACV]" in proc.stdout
    assert "ASTRAL SOVEREIGN  CORES:0/4 [----]" in proc.stdout

    elems = [
        ln.split("=", 1)[1]
        for ln in proc.stdout.splitlines()
        if ln.startswith(("80500028=", "8050002C=", "80500030="))
    ]
    assert elems == [
        # 4/4 alive: {2, 2}, {2, 4}, {2, 3}
        "00020002",
        "00020004",
        "00020003",
        # Pyro down (3/4 alive): {2, 18}, {2, 4}, {2, 3}
        "00020012",
        "00020004",
        "00020003",
        # All 4 down (0/4 alive): {18, 18}, {18, 15}, {18, 15}
        "00120012",
        "0012000F",
        "0012000F",
    ], proc.stdout

    tex_lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("tex ")]
    assert len(tex_lines) == 7, tex_lines
    assert tex_lines[0].startswith("tex replaced 64x64")  # Sovereign (249)
    assert tex_lines[1].startswith("tex replaced 64x64")  # Pyro Core (30 w/ 249)
    assert tex_lines[2] == "tex kept (asked)"  # Vanilla Boo (250)
    assert tex_lines[3] == "tex kept (asked)"  # Vanilla Youjin (248)
    assert tex_lines[4] == "tex kept (asked)"  # Wild Looper (30 w/o 249)
    assert tex_lines[5].startswith("tex replaced 64x64")  # Aether Warden (247)
    assert tex_lines[6] == "tex kept (asked)"  # Out of battle (scene 6)


@pytest.mark.skipif(not (ROOT / "extracted").is_dir(), reason="no extracted/ directory here")
def test_sky_sanctum_stages_cleanly_against_extracted_disc(tmp_path: Path):
    targets = ["host"] if HAS_CC else []
    if HAS_ANDROID_ROUTE:
        targets.append("android-arm64")
    target_arg = ",".join(targets) if targets else "none"

    out_root = tmp_path / "staged-mods"
    rc = kit.main(
        [
            "stage",
            str(ROOT / "examples" / "mods" / "sky-sanctum"),
            "--data",
            str(ROOT / "extracted"),
            "--out",
            str(out_root),
            "--target",
            target_arg,
        ]
    )
    assert rc == 0

    staged = out_root / "sky-sanctum"
    ft = (staged / "files.txt").read_text(encoding="utf-8").splitlines()
    assert len(ft) == 41
    assert "replace battle/epevent.evp gen/battle/epevent.evp" in ft
    assert "replace field/a099a.mld gen/field/a099a.mld" in ft
    assert "add field/a360a.mld gen/field/a360a.mld" in ft
    assert "add field/me360a.sct gen/field/me360a.sct" in ft
    assert "add field/a360a_ep.enp gen/field/a360a_ep.enp" in ft
    assert "add field/a360a.ect gen/field/a360a.ect" in ft
    assert "add field/a360b.mld gen/field/a360b.mld" in ft
    assert "add field/me360b.sct gen/field/me360b.sct" in ft
    assert "add field/a360c.mld gen/field/a360c.mld" in ft
    assert "add field/me360c.sct gen/field/me360c.sct" in ft

    # Verify all 16 a099*.mld and me099*.sct phases were staged
    a099_lines = [ln for ln in ft if "field/a099" in ln]
    me099_lines = [ln for ln in ft if "field/me099" in ln]
    assert len(a099_lines) == 16
    assert len(me099_lines) == 16

    # Validate generated binaries including T8 3D Spire (a099*) and from-scratch 360c
    a099a = mld.loads((staged / "gen" / "field" / "a099a.mld").read_bytes())
    assert mld.validate(a099a) == []
    assert any(o.id == 4099 and o.name == "fldName" for o in a099a.objects)
    spire = next(o for o in a099a.objects if o.id == 499 and o.name == "fldIsland")
    assert spire.position == (750.0, 0.0, 2650.0)
    assert spire.models[0] is not None
    spire_nj = mld.inspect_njcm(a099a.model_data, spire.models[0])
    assert spire_nj["total_vertices"] > 50

    a360a = mld.loads((staged / "gen" / "field" / "a360a.mld").read_bytes())
    assert mld.validate(a360a) == []
    assert {3001, 6001, 6002} <= {o.id for o in a360a.objects}

    a360b = mld.loads((staged / "gen" / "field" / "a360b.mld").read_bytes())
    assert mld.validate(a360b) == []
    assert {3001, 6001, 6002, 6003} <= {o.id for o in a360b.objects}

    a360c = mld.loads((staged / "gen" / "field" / "a360c.mld").read_bytes())
    assert mld.validate(a360c, check_gvr=True) == []
    assert a360c.tex_names == ["aether_stone", "astral_inlay", "runic_trim", "aether_crystal"]
    assert {3001, 3002, 6001} <= {o.id for o in a360c.objects}
    c_ground = next(o for o in a360c.objects if o.name == "ground")
    c_wall = next(o for o in a360c.objects if o.name == "wall")
    assert c_ground.motions[0] is not None
    assert c_wall.models[0] is not None
    grnd_info = mld.inspect_grnd(a360c.model_data, c_ground.motions[0])
    assert grnd_info["unique_tri_refs"] > 10
    assert grnd_info["encounter_zones"] == [0]
    nj_info = mld.inspect_njcm(a360c.model_data, c_wall.models[0])
    assert nj_info["total_vertices"] > 100
    assert nj_info["texlist"] == ["aether_stone", "astral_inlay", "aether_crystal", "runic_trim"]
    assert any(
        0x41 in (n["model"]["strip_opcodes"] if n["model"] else []) for n in nj_info["nodes"]
    )
    assert any(0x2A in (n["model"]["vertex_types"] if n["model"] else []) for n in nj_info["nodes"])

    for sct_name in ("me360a.sct", "me360b.sct", "me360c.sct"):
        rep = sct.validate_script((staged / "gen" / "field" / sct_name).read_bytes())
        assert rep["errors"] == [], (sct_name, rep)

    patched_evp = evp.parse_evp((staged / "gen" / "battle" / "epevent.evp").read_bytes())
    assert 247 in patched_evp.enemies
    assert patched_evp.enemies[247].max_hp == 18000
    assert 250 in patched_evp.events
    assert 251 in patched_evp.events
    ev251_ids = [p.id for p in patched_evp.events[251].enemies if p.id != evp.EMPTY_SLOT_U8]
    assert set(ev251_ids) == {249, 30, 41, 89, 109}
    for eid in (249, 30, 41, 89, 109):
        assert eid in patched_evp.enemies

    if HAS_CC:
        lib_name = modkit.lib_name(PROFILE)
        assert (staged / lib_name).is_file()
        assert kit.machine_problem(staged / lib_name) is None
    if HAS_ANDROID_ROUTE:
        arm_so = staged / "android" / "arm64-v8a" / "mod.so"
        assert arm_so.is_file()
        assert elfcheck.read(arm_so).machine == elfcheck.EM_AARCH64
        assert (
            android_mods.android_library_problems(arm_so, android_mods.TARGETS["android-arm64"])
            == []
        )
