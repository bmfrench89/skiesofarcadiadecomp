"""Unit and optional local-disc tests for tools/evp.py (T5)."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import evp  # noqa: E402
import guard  # noqa: E402
from soa import aklz  # noqa: E402


def _aklz_wrap_literals(payload: bytes) -> bytes:
    """Wrap raw payload as a literal-only AKLZ container for testing."""
    body = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        body.append((1 << len(chunk)) - 1)
        body.extend(chunk)
    return aklz.MAGIC + struct.pack(">fI", 0.1, len(payload)) + bytes(body)


def _make_std(smoves: list[int]) -> bytes:
    """Build a synthetic 3-digit .STD with 16-byte header and 24-byte action rows."""
    header = struct.pack(">IIII", 1, 0, len(smoves) + 1, 0)
    # Row 0: idle state 2; remaining rows: state 29 (S-move) with param = smove
    rows = bytearray(struct.pack(">hhhhIIhhhh", 2, 1, 8, 0, 0, 0xFFFF0000, 0, 0, 0, 0))
    for sm in smoves:
        row = bytearray(24)
        struct.pack_into(">h", row, 0, evp.STD_SMOVE_STATE)
        struct.pack_into(">h", row, 12, sm)
        rows.extend(row)
    return header + bytes(rows)


def _sample_enemy(
    eid: int,
    *,
    name: str = "TestFoe",
    max_hp: int = 500,
    exp: int = 120,
    gold: int = 80,
    ai: list[dict] | None = None,
    drops: list[dict] | None = None,
    record_size: int = 524,
) -> dict:
    return {
        "id": eid,
        "name": name,
        "record_size": record_size,
        "width": 2,
        "depth": 2,
        "element": 1,
        "flags": 0x0FC7,
        "counter_pct": 15,
        "exp": exp,
        "gold": gold,
        "max_hp": max_hp,
        "unk_40": 18.0,
        "elements": [10, 5, 15, 10, 10, 12],
        "states": [100, 50, 0, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100],
        "danger": 250,
        "effect": -1,
        "state": 0,
        "state_miss": 0,
        "level": 12,
        "will": 20,
        "vigor": 30,
        "agile": 18,
        "quick": 25,
        "attack": 75,
        "defense": 45,
        "mag_def": 40,
        "hit": 95,
        "dodge": 10,
        "drops": drops if drops is not None else [{"prob": 25, "amount": 1, "item": 240}],
        "ai": ai
        if ai is not None
        else [
            {"type": "branch", "condition": 1, "target_task": 3},
            {"type": "action", "action": 550, "target": 12},
            {"type": "action", "action": 551, "target": -1},
        ],
    }


def _sample_evp_spec() -> dict:
    return {
        "kind": "evp",
        "enemies": [
            _sample_enemy(10, name="軍艦兵", max_hp=120),
            _sample_enemy(128, name="BossOne", max_hp=2500, exp=500, gold=400),
        ],
        "events": [
            {
                "id": 0,
                "magic_exp": 4,
                "party": [
                    {"id": 0, "x": 4, "z": 8},
                    {"id": 1, "x": 6, "z": 8},
                ],
                "enemies": [
                    {"id": 10, "x": 3, "z": 3},
                    {"id": 128, "x": 5, "z": 2},
                ],
                "initiative": 128,
                "defeat_rule": 0,
                "escape_rule": 1,
            }
        ],
    }


def _sample_enp_spec(record_size: int = 524) -> dict:
    return {
        "kind": "enp",
        "record_size": record_size,
        "enemies": [
            _sample_enemy(0, name="Soldier", max_hp=58, record_size=record_size),
            _sample_enemy(1, name="Guard", max_hp=95, record_size=record_size),
        ],
        "formations": [
            {"id": 0, "initiative": 14, "magic_exp": 1, "enemies": [0]},
            {"id": 1, "initiative": 14, "magic_exp": 2, "enemies": [0, 1, 0]},
        ],
        "ect": {
            "kind": "ect",
            "zones": [
                {"zone": 1, "stage": 2, "rate": 0, "entries": []},
                {
                    "zone": 2,
                    "stage": 2,
                    "rate": 20,
                    "entries": [
                        {"formation": 0, "weight": 40},
                        {"formation": 1, "weight": 60},
                    ],
                },
            ],
        },
    }


# ---------------------------------------------------------------------------
# Synthetic byte-layout & round-trip tests
# ---------------------------------------------------------------------------


def test_evp_build_and_parse_exact_big_endian_layout():
    spec = _sample_evp_spec()
    raw = evp.build_evp(spec)
    assert not aklz.is_aklz(raw)

    # 200 directory entries (1600 B) + 256 events * 37 B (9472 B) + 2 * 524 B
    assert len(raw) == 1600 + 256 * 37 + 2 * 524

    # Directory pointers at +0 and +8, remaining 198 slots = (-1, 0xFFFFFFFF)
    assert struct.unpack_from(">iI", raw, 0) == (10, 0x2B40)
    assert struct.unpack_from(">iI", raw, 8) == (128, 0x2B40 + 524)
    assert struct.unpack_from(">iI", raw, 16) == (-1, 0xFFFFFFFF)
    assert struct.unpack_from(">iI", raw, 199 * 8) == (-1, 0xFFFFFFFF)

    # Event 0 (37 bytes @ 1600) and Event 1 filler (0xCD * 37 @ 1637)
    ev0 = raw[1600:1637]
    assert ev0[0] == 4  # magic_exp
    assert struct.unpack_from(">bbb", ev0, 1) == (0, 4, 8)
    assert struct.unpack_from(">bbb", ev0, 4) == (1, 6, 8)
    assert struct.unpack_from(">bbb", ev0, 7) == (-1, -1, -1)
    assert struct.unpack_from(">Bbb", ev0, 13) == (10, 3, 3)
    assert struct.unpack_from(">Bbb", ev0, 16) == (128, 5, 2)
    assert struct.unpack_from(">Bbb", ev0, 19) == (255, -1, -1)
    assert struct.unpack_from(">Bbb", ev0, 34) == (128, 0, 1)
    assert raw[1637 : 1637 + 37] == b"\xcd" * 37

    # Enemy 0 (id=10, 524 B @ 0x2B40): check Shift-JIS name, padding, stats, AI, FFFF tail
    rec0 = raw[0x2B40 : 0x2B40 + 524]
    assert rec0[:21] == ("軍艦兵".encode("cp932") + b"\x00").ljust(21, b"\xff")
    assert rec0[24:26] == b"\xff\xff"
    assert rec0[34:36] == b"\xff\xff"
    assert struct.unpack_from(">i", rec0, 36)[0] == 120
    assert struct.unpack_from(">f", rec0, 40)[0] == pytest.approx(18.0)
    assert rec0[91:92] == b"\xff"
    assert rec0[112:114] == b"\xff\xff"
    # 64 x 6B AI slots @ +138
    assert struct.unpack_from(">hhh", rec0, 138) == (0, 1, 3)
    assert struct.unpack_from(">hhh", rec0, 144) == (1, 550, 12)
    assert struct.unpack_from(">hhh", rec0, 150) == (1, 551, -1)
    assert struct.unpack_from(">hhh", rec0, 156) == (-1, -1, -1)
    assert struct.unpack_from(">hhh", rec0, 138 + 63 * 6) == (-1, -1, -1)
    assert rec0[522:524] == b"\xff\xff"

    # Boss ID >= 128 flag and AKLZ transparent parsing round-trip
    parsed = evp.parse_evp(_aklz_wrap_literals(raw))
    assert not parsed.enemies[10].is_boss
    assert parsed.enemies[128].is_boss
    assert parsed.enemies[128].max_hp == 2500
    assert evp.build_evp(evp.evp_to_dict(parsed)) == raw


def test_enp_and_ect_build_and_parse_exact_layout():
    spec = _sample_enp_spec(record_size=620)
    raw_enp = evp.build_enp(spec)
    raw_ect = evp.build_ect(spec, num_formations=2)

    assert not aklz.is_aklz(raw_enp)
    assert len(raw_enp) == 672 + 2 * 10 + 2 * 620
    assert len(raw_enp) <= evp.ENP_MAX_BYTES
    assert len(raw_ect) == 8 * 132 == 1056

    # Check ENP directory & formations
    assert struct.unpack_from(">iI", raw_enp, 0) == (0, 692)
    assert struct.unpack_from(">iI", raw_enp, 8) == (1, 692 + 620)
    assert struct.unpack_from(">iI", raw_enp, 16) == (-1, 0xFFFFFFFF)
    assert raw_enp[672:682] == bytes([14, 1, 0, 255, 255, 255, 255, 255, 255, 255])
    assert raw_enp[682:692] == bytes([14, 2, 0, 1, 0, 255, 255, 255, 255, 255])
    # 620-byte tail padding is 96 bytes of 0xFF
    assert raw_enp[692 + 524 : 692 + 620] == b"\xff" * 96

    # Check ECT zone 2 (offset 132): stage=2, rate=20, formation 0 -> 40, formation 1 -> 60
    assert struct.unpack_from(">HH", raw_ect, 132) == (2, 20)
    assert struct.unpack_from(">HH", raw_ect, 136) == (0, 40)
    assert struct.unpack_from(">HH", raw_ect, 140) == (1, 60)

    # Round-trip through AKLZ wrapper
    parsed_enp = evp.parse_enp(_aklz_wrap_literals(raw_enp))
    parsed_ect = evp.parse_ect(_aklz_wrap_literals(raw_ect))
    assert evp.build_enp(evp.enp_to_dict(parsed_enp)) == raw_enp
    assert evp.build_ect(evp.ect_to_dict(parsed_ect), num_formations=2) == raw_ect


# ---------------------------------------------------------------------------
# T5 validation refusals & warnings
# ---------------------------------------------------------------------------


def test_refuses_enp_over_8192_bytes():
    # 14 records of 620 bytes = 8,680 + 672 = 9,352 > 8,192
    enemies = [_sample_enemy(i, name=f"E{i}", record_size=620) for i in range(14)]
    spec = {
        "kind": "enp",
        "record_size": 620,
        "enemies": enemies,
        "formations": [{"id": 0, "initiative": 10, "magic_exp": 1, "enemies": [0]}],
    }
    with pytest.raises(evp.EvpError, match="8192"):
        evp.build_enp(spec)
    # Explicit override works
    assert len(evp.build_enp(spec, allow_oversize=True)) > 8192


def test_refuses_missing_enemy_id_from_directory():
    enp_spec = _sample_enp_spec()
    enp_spec["formations"][0]["enemies"] = [99]
    with pytest.raises(evp.EvpError, match="missing from enp directory"):
        evp.build_enp(enp_spec)

    evp_spec = _sample_evp_spec()
    evp_spec["events"][0]["enemies"].append({"id": 200, "x": 4, "z": 4})
    with pytest.raises(evp.EvpError, match="missing from evp directory"):
        evp.build_evp(evp_spec)


def test_refuses_over_84_directory_pairs_in_enp():
    enemies = [_sample_enemy(i, name=f"E{i}") for i in range(85)]
    spec = {"kind": "enp", "enemies": enemies, "formations": []}
    with pytest.raises(evp.EvpError, match="84"):
        evp.build_enp(spec)


def test_refuses_over_4_distinct_ids_until_x4():
    spec = _sample_enp_spec()
    spec["enemies"] = [_sample_enemy(i, name=f"E{i}") for i in range(5)]
    spec["formations"] = [{"id": 0, "initiative": 10, "magic_exp": 1, "enemies": [0, 1, 2, 3, 4]}]
    with pytest.raises(evp.EvpError, match="4-kind limit"):
        evp.build_enp(spec)
    assert len(evp.build_enp(spec, allow_many_kinds=True)) > 672


def test_refuses_over_7_enemies_in_event():
    spec = _sample_evp_spec()
    spec["events"][0]["enemies"] = [{"id": 10, "x": i, "z": 2} for i in range(8)]
    with pytest.raises(evp.EvpError, match="maximum is 7"):
        evp.build_evp(spec)


def test_refuses_summoned_id_from_another_file():
    # S-move 28 (Call Allies) summons enemy id 27
    spec = _sample_enp_spec()
    spec["enemies"][0]["ai"] = [{"type": "action", "action": 28, "target": -1}]
    with pytest.raises(evp.EvpError, match="summon S-move 28 calls enemy 27"):
        evp.build_enp(spec)

    # Adding enemy 27 makes it valid
    spec["enemies"].append(_sample_enemy(27, name="Summoned"))
    assert len(evp.build_enp(spec)) > 672


def test_refuses_drop_chance_105_or_more():
    spec = _sample_evp_spec()
    spec["enemies"][0]["drops"] = [{"prob": 105, "amount": 1, "item": 240}]
    with pytest.raises(evp.EvpError, match="prob 105"):
        evp.build_evp(spec)

    # 101..104 special probabilities are valid
    for p in (101, 102, 103, 104):
        spec["enemies"][0]["drops"] = [{"prob": p, "amount": 1, "item": 240}]
        assert len(evp.build_evp(spec)) > 0


def test_refuses_ai_without_guaranteed_action():
    # 1. Empty AI hits sentinel at task 1
    spec = _sample_evp_spec()
    spec["enemies"][0]["ai"] = []
    with pytest.raises(evp.EvpError, match="empty sentinel"):
        evp.build_evp(spec)

    # 2. Branch false arm falls off into sentinel
    spec["enemies"][0]["ai"] = [{"type": "branch", "condition": 1, "target_task": 2}]
    with pytest.raises(evp.EvpError, match="empty sentinel"):
        evp.build_evp(spec)

    # 3. Branch cycle with no action
    spec["enemies"][0]["ai"] = [
        {"type": "branch", "condition": 1, "target_task": 2},
        {"type": "branch", "condition": 2, "target_task": 1},
        {"type": "action", "action": 550, "target": 12},
    ]
    with pytest.raises(evp.EvpError, match="branch cycle"):
        evp.build_evp(spec)

    # 4. Condition 30 (Always) skips unreachable false branch
    spec["enemies"][0]["ai"] = [
        {"type": "branch", "condition": 30, "target_task": 2},
        {"type": "action", "action": 550, "target": 12},
    ]
    assert len(evp.build_evp(spec)) > 0


def test_refuses_smove_lacking_in_model_std(tmp_path: Path):
    bchara = tmp_path / "bchara"
    bchara.mkdir()
    (bchara / "mb000.std").write_bytes(_aklz_wrap_literals(_make_std([4])))
    (bchara / "mg119.std").write_bytes(_make_std([21, 250]))  # Boss 247 maps to MG119!

    spec = {
        "kind": "evp",
        "enemies": [
            _sample_enemy(0, ai=[{"type": "action", "action": 4, "target": 12}]),
            _sample_enemy(247, ai=[{"type": "action", "action": 250, "target": 12}]),
        ],
        "events": [
            {
                "id": 0,
                "magic_exp": 1,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 0, "x": 3, "z": 3}, {"id": 247, "x": 5, "z": 3}],
                "initiative": 100,
                "defeat_rule": 0,
                "escape_rule": 0,
            }
        ],
    }
    # Valid against STD files
    assert len(evp.build_evp(spec, bchara_dir=bchara)) > 0

    # Mutate boss 247 to use S-move 79, which MG119.STD lacks -> refused
    spec["enemies"][1]["ai"] = [{"type": "action", "action": 79, "target": 12}]
    with pytest.raises(evp.EvpError, match="mg119.std lacks"):
        evp.build_evp(spec, bchara_dir=bchara)


def test_refuses_ect_weights_not_summing_to_100():
    spec = _sample_enp_spec()
    spec["ect"]["zones"][1]["entries"] = [
        {"formation": 0, "weight": 40},
        {"formation": 1, "weight": 50},
    ]
    with pytest.raises(evp.EvpError, match="sum to 90, must equal 100"):
        evp.build_ect(spec, num_formations=2)


def test_warns_on_event_id_248_or_higher():
    spec = _sample_evp_spec()
    spec["events"][0]["id"] = 250
    warns: list[str] = []
    with pytest.warns(evp.EvpWarning, match="default STV voice bank"):
        evp.build_evp(spec, warnings_out=warns)
    assert any("250" in w for w in warns)


# ---------------------------------------------------------------------------
# Record-level delta merging & conflict detection
# ---------------------------------------------------------------------------


def test_patch_non_conflicting_deltas_coexist_and_preserve_base():
    base_bytes = evp.build_evp(_sample_evp_spec())

    delta_a = {
        "enemies": {
            "247": _sample_enemy(247, name="CustomBossA", max_hp=9000, exp=2000),
            # Partial field-level override on existing enemy 10 without shipping full record
            "10": {"max_hp": 333, "gold": 999},
        },
        "events": {
            "250": {
                "magic_exp": 10,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 247, "x": 4, "z": 3}],
                "initiative": 120,
                "defeat_rule": 1,
                "escape_rule": 1,
            }
        },
    }
    delta_b = {
        "enemies": {
            "135": _sample_enemy(135, name="CustomBossB", max_hp=12000, exp=3000),
        },
        "events": {
            "251": {
                "magic_exp": 20,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 135, "x": 5, "z": 3}],
                "initiative": 100,
                "defeat_rule": 0,
                "escape_rule": 0,
            }
        },
    }

    warns: list[str] = []
    with pytest.warns(evp.EvpWarning):
        patched_bytes = evp.patch_evp(
            base_bytes, [("modA", delta_a), ("modB", delta_b)], warnings_out=warns
        )

    patched = evp.parse_evp(patched_bytes)
    assert set(patched.enemies) == {10, 128, 247, 135}
    assert patched.enemies[10].max_hp == 333
    assert patched.enemies[10].gold == 999
    assert patched.enemies[10].exp == 120  # inherited from base!
    assert patched.enemies[128].max_hp == 2500  # untouched!
    assert patched.enemies[247].max_hp == 9000
    assert patched.enemies[135].max_hp == 12000
    assert set(patched.events) == {0, 250, 251}
    assert patched.events[250].enemies[0].id == 247
    assert patched.events[251].enemies[0].id == 135
    assert any("250" in w for w in warns)
    assert any("251" in w for w in warns)


def test_patch_detects_conflicting_enemy_and_event_ids():
    base_bytes = evp.build_evp(_sample_evp_spec())

    delta_1 = {"enemies": {"247": _sample_enemy(247, max_hp=5000)}}
    delta_2 = {"enemies": {"247": _sample_enemy(247, max_hp=8000)}}
    with pytest.raises(evp.EvpConflictError, match="conflicting enemy id 247"):
        evp.patch_evp(base_bytes, [("mod1", delta_1), ("mod2", delta_2)])

    ev_1 = {
        "events": {
            "250": {
                "magic_exp": 1,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 128, "x": 4, "z": 3}],
            }
        }
    }
    ev_2 = {
        "events": {
            "250": {
                "magic_exp": 2,
                "party": [{"id": 0, "x": 4, "z": 8}],
                "enemies": [{"id": 10, "x": 4, "z": 3}],
            }
        }
    }
    with pytest.raises(evp.EvpConflictError, match="conflicting event id 250"):
        evp.patch_evp(base_bytes, [("mod1", ev_1), ("mod2", ev_2)])


# ---------------------------------------------------------------------------
# Text spec formats (JSON, TOML, INI, TSV) & CLI tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["json", "toml", "ini"])
def test_text_format_roundtrips_and_is_git_safe(tmp_path: Path, fmt: str):
    enp_raw = evp.build_enp(_sample_enp_spec())
    enp_bin = tmp_path / "test_ep.enp"
    ect_bin = tmp_path / "test.ect"
    enp_bin.write_bytes(_aklz_wrap_literals(enp_raw))
    ect_bin.write_bytes(evp.build_ect(_sample_enp_spec(), num_formations=2))

    spec_path = tmp_path / f"spec.{fmt}"
    assert (
        evp.main(
            ["dump", str(enp_bin), "--ect", str(ect_bin), "--format", fmt, "--out", str(spec_path)]
        )
        == 0
    )
    assert guard.is_text(spec_path.read_bytes())

    out_enp = tmp_path / "rebuilt_ep.enp"
    out_ect = tmp_path / "rebuilt.ect"
    assert (
        evp.main(
            [
                "build",
                str(spec_path),
                "--kind",
                "enp",
                "--out",
                str(out_enp),
                "--ect-out",
                str(out_ect),
            ]
        )
        == 0
    )
    assert out_enp.read_bytes() == enp_raw
    assert out_ect.read_bytes() == ect_bin.read_bytes()


def test_tsv_format_roundtrip_and_cli_patch(tmp_path: Path):
    base_bin = tmp_path / "base.evp"
    base_bin.write_bytes(evp.build_evp(_sample_evp_spec()))

    tsv_path = tmp_path / "enemies.tsv"
    assert evp.main(["dump", str(base_bin), "--format", "tsv", "--out", str(tsv_path)]) == 0
    tsv_bytes = tsv_path.read_bytes()
    assert guard.is_text(tsv_bytes)

    parsed_tsv = evp.load_spec(tsv_path)
    assert [e["id"] for e in parsed_tsv["enemies"]] == [10, 128]
    assert parsed_tsv["enemies"][0]["name"] == "軍艦兵"

    delta_path = tmp_path / "boss_delta.toml"
    delta_path.write_text(
        "\n".join(
            [
                "[enemies.247]",
                'name = "SkyReaver"',
                "max_hp = 7777",
                "exp = 1500",
                "gold = 1200",
                "attack = 180",
                'ai = [{ type = "action", action = 550, target = 12 }]',
                "",
                "[events.250]",
                "magic_exp = 5",
                "initiative = 110",
                "defeat_rule = 0",
                "escape_rule = 1",
                "party = [{ id = 0, x = 4, z = 8 }]",
                "enemies = [{ id = 247, x = 4, z = 3 }]",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    out_evp = tmp_path / "patched.evp"
    assert evp.main(["patch", str(delta_path), "--base", str(base_bin), "--out", str(out_evp)]) == 0
    patched = evp.parse_evp(out_evp.read_bytes())
    assert 247 in patched.enemies and patched.enemies[247].max_hp == 7777
    assert 250 in patched.events and patched.events[250].enemies[0].id == 247


# ---------------------------------------------------------------------------
# Optional local-disc verification tests (auto-skipped in CI without game data)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not (ROOT / "extracted" / "battle" / "epevent.evp").is_file(),
    reason="requires local extracted/ game data",
)
def test_local_disc_epevent_and_enp_roundtrip_and_patch(tmp_path: Path):
    bchara = ROOT / "extracted" / "bchara"

    # 1. Real epevent.evp (AKLZ) -> parse -> rebuild with .STD checks -> byte-identical
    evp_raw = aklz.maybe_decompress((ROOT / "extracted" / "battle" / "epevent.evp").read_bytes())
    parsed_evp = evp.parse_evp(evp_raw)
    assert len(parsed_evp.enemies) == 146
    assert len(parsed_evp.events) == 250
    rebuilt_evp = evp.build_evp(evp.evp_to_dict(parsed_evp), bchara_dir=bchara)
    assert rebuilt_evp == evp_raw
    assert evp.parse_evp(rebuilt_evp) == parsed_evp

    # 2. Real .enp + .ect pairs (620B a101b and 524B a109b) -> byte-identical round-trip
    for map_id, want_rec_sz in (("a101b", 620), ("a109b", 524)):
        enp_disk = ROOT / "extracted" / "field" / f"{map_id}_ep.enp"
        ect_disk = ROOT / "extracted" / "field" / f"{map_id}.ect"
        enp_raw = aklz.maybe_decompress(enp_disk.read_bytes())
        ect_raw = aklz.maybe_decompress(ect_disk.read_bytes())

        parsed_enp = evp.parse_enp(enp_raw)
        parsed_ect = evp.parse_ect(ect_raw)
        assert parsed_enp.record_size == want_rec_sz

        # JSON dump -> load -> build round-trip in TempDirectory
        spec_json = tmp_path / f"{map_id}.json"
        spec_json.write_text(
            evp.dump_spec(evp.enp_to_dict(parsed_enp, ect=parsed_ect), fmt="json"),
            encoding="utf-8",
        )
        loaded_spec = evp.load_spec(spec_json)
        rebuilt_enp = evp.build_enp(loaded_spec, bchara_dir=bchara)
        rebuilt_ect = evp.build_ect(loaded_spec, num_formations=len(parsed_enp.formations))
        assert rebuilt_enp == enp_raw
        assert rebuilt_ect == ect_raw

    # 3. Patch custom boss id=247 (MG119.STD supports S-move 21) + event 250 into TempDirectory
    delta_file = tmp_path / "boss_247.json"
    delta_file.write_text(
        json.dumps(
            {
                "enemies": {
                    "247": _sample_enemy(
                        247,
                        name="Phantom247",
                        max_hp=18000,
                        exp=4000,
                        gold=3000,
                        ai=[
                            {"type": "branch", "condition": 1, "target_task": 3},
                            {"type": "action", "action": 550, "target": 12},
                            {"type": "action", "action": 21, "target": 12},
                        ],
                    )
                },
                "events": {
                    "250": {
                        "magic_exp": 8,
                        "party": [
                            {"id": 0, "x": 4, "z": 8},
                            {"id": 1, "x": 6, "z": 8},
                        ],
                        "enemies": [{"id": 247, "x": 4, "z": 3}],
                        "initiative": 128,
                        "defeat_rule": 0,
                        "escape_rule": 1,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    patched_out = tmp_path / "epevent_patched.evp"
    assert (
        evp.main(
            [
                "patch",
                str(delta_file),
                "--base",
                str(ROOT / "extracted"),
                "--out",
                str(patched_out),
            ]
        )
        == 0
    )
    patched_bytes = patched_out.read_bytes()
    assert not aklz.is_aklz(patched_bytes)
    patched = evp.parse_evp(patched_bytes)
    assert len(patched.enemies) == 147
    assert patched.enemies[247].max_hp == 18000
    assert patched.events[250].enemies[0].id == 247
    assert patched.enemies[128] == parsed_evp.enemies[128]
