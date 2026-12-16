"""Tests for `tools/sct.py` T4 upgrades: desync fixes, DSL assembler, and label injector.

CI tests use synthetic in-memory/tempdir `.sct` binaries only (zero game data).
Local-disc tests at the bottom verify real `extracted/field/` scripts and are
skipped cleanly when `extracted/` is absent.
"""

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import sct  # noqa: E402
from soa import aklz, discfixture  # noqa: E402

END, FLOAT, EQ = 29, 0x04000000, 4


def _f(x: float) -> list[int]:
    return [FLOAT, struct.unpack(">I", struct.pack(">f", x))[0]]


def _build_raw(
    entries: list[tuple[str, list[int]]], tail: bytes = b"", w0: int = 0, w1: int = 0
) -> bytes:
    head = struct.pack(">III", w0, w1, len(entries))
    code, table = b"", b""
    for name, words in entries:
        table += struct.pack(">I", len(code)) + name.encode("latin1").ljust(16, b"\0")
        code += b"".join(struct.pack(">I", w & 0xFFFFFFFF) for w in words)
    return head + table + code + tail


def _bswap32(w: int) -> int:
    return struct.unpack("<I", struct.pack(">I", w & 0xFFFFFFFF))[0]


def test_schemas_cover_all_266_opcodes():
    assert len(sct.SCHEMAS) == sct.OPCODES
    for op in range(sct.OPCODES):
        assert op in sct.SCHEMAS
    # Op 13 is dispatched before the handler table in fn_80211298 as a 0-op prefix
    assert sct.SCHEMAS[13] == ("exprs", 0)
    # Op 25 is [count_expr, s32 str_off] per 0x8020A584 (not 3 words)
    assert sct.SCHEMAS[25] == ("expr_str",)
    # Op 213 consumes 1 + 8*2 = 17 expressions in ship battle scripts
    assert sct.SCHEMAS[213] == ("exprs", 17)
    # Op 265 is [expr, s32 msg_off] with no trailing expression
    assert sct.SCHEMAS[265] == ("msg_expr",)


def test_disassembler_decodes_str_choice_fork_loop_and_flt_min_without_desync():
    # Entry 0: ASYNC (13), LOAD_MLD (23), PRINT (24), SELECT (25), LOAD_SOUND (69),
    # WAIT_MLD (113), FREE_MLD (110), SHIPRETURN (257), MVR (34 with FLT_MIN), FORK (129),
    # FIN (118 with cnt=0x10000), OP_265, RET (12).
    # Build words carefully, patching self-relative string/msg offsets afterwards.
    e0: list[int] = [
        13,
        60,
        *_f(30),
        END,  # [13]ASYNC, [60]FADEOUT (30)
        23,
        0,  # [23]LOAD_MLD (str_off patched @ index 5)
        24,
        0,  # [24]PRINT (str_off patched @ index 7)
        25,
        *_f(2),
        END,
        0,  # [25]SELECT (2) (str_off patched @ index 12)
        69,
        0,  # [69]LOAD_SOUND (str_off patched @ index 14)
        113,
        0,  # [113]WAIT_MLD (str_off patched @ index 16)
        110,
        0,  # [110]FREE_MLD (str_off patched @ index 18)
        257,
        0,  # [257]SHIPRETURN (str_off patched @ index 20)
        # MVR (op 34, loop 1, 9): pre=1 expr, cnt=1, 9 exprs including FLT_MIN (0x00800000)
        34,
        *_f(10),
        END,
        1,
        sct.FLT_MIN,
        *_f(1),
        END,
        *_f(2),
        END,
        *_f(3),
        END,
        *_f(4),
        END,
        *_f(5),
        END,
        *_f(6),
        END,
        *_f(7),
        END,
        *_f(8),
        END,
        # FIN (op 118, loop 1, 1) with sentinel cnt=0x10000 -> 0 extra exprs
        118,
        0x5000000A,
        END,
        0x10000,
        # FORK (op 129): expr (2), byte_len=16 (4 words: FLAGSET 100 + RET)
        129,
        *_f(2),
        END,
        16,
        17,
        *_f(100),
        END,
        12,
        # OP_265: expr (1), msg_off (patched @ msg_word)
        265,
        *_f(1),
        END,
        0,
        12,
    ]
    msg_words = [9, *_f(1), END] + list(struct.unpack(">4I", b"Msg265 hello!\x00\x00\x00"))
    pool = b"sub.mld\x00Hello\x00A\\nB\x00e6a\x00sub2.mld\x00sub3.mld\x00back\x00"
    raw = bytearray(_build_raw([("main", e0), ("msg265", msg_words)], pool))
    base = 12 + 2 * 20

    def find_pool_off(needle: bytes) -> int:
        idx = raw.index(needle, base + 4 * (len(e0) + len(msg_words)))
        return idx

    str_slots = [
        (6, b"sub.mld\x00"),
        (8, b"Hello\x00"),
        (13, b"A\\nB\x00"),
        (15, b"e6a\x00"),
        (17, b"sub2.mld\x00"),
        (19, b"sub3.mld\x00"),
        (21, b"back\x00"),
    ]
    for w_idx, needle in str_slots:
        word_abs = base + 4 * w_idx
        struct.pack_into(">i", raw, word_abs, find_pool_off(needle) - word_abs)

    msg_word_idx = len(e0) - 2
    struct.pack_into(">i", raw, base + 4 * msg_word_idx, (4 * len(e0)) - (4 * msg_word_idx))

    d = bytes(raw)
    rep = sct.validate_script(d)
    assert rep["errors"] == [], rep
    lines = dict((n, ls) for n, _, _, ls in sct.script(d))
    assert not any("desynchronised" in ln or "???" in ln for ln in lines["main"][:-1]), lines[
        "main"
    ]
    joined = "\n".join(lines["main"])
    assert "[13]ASYNC" in joined
    assert '[23]LOAD_MLD "sub.mld"' in joined
    assert '[24]PRINT "Hello"' in joined
    assert '[25]SELECT (2) "A\\nB"' in joined
    assert '[69]LOAD_SOUND "e6a"' in joined
    assert "[34]MVR (10) cnt=1 (MINF)" in joined
    assert "[118]FIN (sys[10]) cnt=0x10000" in joined
    assert "[129]FORK (2) len=16" in joined
    assert "[17]FLAGSET (100)" in joined
    assert "[265] (1) @" in joined and '"Msg265 hello!"' in joined


def test_disassembler_decodes_little_endian_block_and_rejects_bad_targets():
    # Little-endian FLAGSET 50, GOTO -> +8, skipped NOP-like LE RET:
    # Each word is byte-swapped as stored in leftover LE script chunks.
    le_words = [
        _bswap32(17),
        _bswap32(FLOAT),
        _bswap32(struct.unpack(">I", struct.pack(">f", 50.0))[0]),
        _bswap32(END),
        _bswap32(10),
        _bswap32(4),  # GOTO -> next word (LE RET)
        _bswap32(12),
    ]
    d = _build_raw([("le_entry", le_words)])
    rep = sct.validate_script(d)
    assert rep["errors"] == [], rep
    lines = list(sct.script(d))[0][3]
    assert "[17]FLAGSET (50) (LE)" in lines[0]
    assert "[10]GOTO -> 00018 (LE)" in lines[1]
    assert "[12]RET (LE)" in lines[2]

    bad = bytearray(_build_raw([("bad_msg", [144, 0, 0x7FFFFFFF, 12])]))
    assert sct.validate_script(bytes(bad))["errors"]

    bad_jump = bytearray(_build_raw([("bad_jmp", [10, 0x40, 12])]))
    assert sct.validate_script(bytes(bad_jump))["errors"]


def test_widening_op25_schema_mutation_breaks_validation(monkeypatch):
    src = """
    menu:
        EVAL (1)
        SELECT (2) "Option A\\nOption B"
        RETURN
    """
    d = sct.assemble_text(src)
    assert sct.validate_script(d)["errors"] == []

    # Mutate op 25 schema to mimic SALSA's 4-byte-too-wide layout -> RET gets swallowed / fails
    monkeypatch.setitem(sct.SCHEMAS, 25, ("choice",))
    rep = sct.validate_script(d)
    assert rep["errors"], "mutated op 25 layout must fail structural validation"


def test_fork_with_nested_if_and_string_fixup_inside():
    src = """
    helper:
        FLAG_SET 300
        RETURN

    scene:
        EVAL (1)
        FORK (2) {
            IF_FLAG !24576 {
                LOAD_SOUND "e6a019"
            }
            RETURN
        }
        CALL helper
        RETURN
    """
    out = sct.assemble_text(src)
    rep = sct.validate_script(out)
    assert rep["errors"] == [], rep
    dis = {name: lines for name, _, _, lines in sct.script(out)}
    joined = "\n".join(dis["scene"])
    assert "[129]FORK (2)" in joined
    assert '[69]LOAD_SOUND "e6a019"' in joined
    assert "[11]CALL ->" in joined


def test_inject_message_override_updates_vanilla_callers():
    talk_w = [9, *_f(1), END, 144, 0, 0x7FFFFFFF, 12]
    msg_w = [9, *_f(1), END] + list(struct.unpack(">3I", b"Old\x7fText!\x00\x00\x00"))
    raw = bytearray(_build_raw([("talk", talk_w), ("M00040001", msg_w)]))
    base = 12 + 2 * 20
    # talk's MESSAGE rel word is at word index 5 (4*5 = 20); M00040001 starts at 4*8 = 32
    struct.pack_into(">i", raw, base + 20, 4 * len(talk_w) - 20)

    patched = sct.inject_bytes(
        bytes(raw),
        """
M00040001:
    EVAL "Replaced Isle Message!"
""",
    )
    assert sct.validate_script(patched)["errors"] == []
    dis = {name: lines for name, _, _, lines in sct.script(patched)}
    assert any('"Replaced Isle Message!"' in ln for ln in dis["talk"]), dis["talk"]


def test_assemble_custom_dungeon_script_roundtrip():
    src = """
    .header 0x07D20001 0x000E0000

    init:
        EVAL (1)
        LOAD_MLD "a360a_boss.mld"
        LOAD_SOUND "m5030000"
        EVENT_UNLOCK
        RETURN

    M03001:
        EVAL (1)
        EVENT_LOCK
        IF_FLAG !24576 {
            MSG "\\h(Vyse)A hidden Star Shard!\\e"
            CHOICE (2) "[Take it]\\n[Leave it]"
            SWITCH (sys[9]) 0->.take default->.leave
        } else {
            MSG "The chest is empty." (DEF)
            GOTO -> .done
        }
    .take:
        ITEM_ADD 240
        FLAG_SET 24576
    .leave:
    .done:
        WAIT_MLD "a360a_boss.mld"
        EVENT_UNLOCK
        RETURN

    M06001:
        EVAL (FLAG[24576] == 1)
        IF_FLAG !24577 {
            MSG "Guardian blocks your path!"
            BATTLE 1, 250, 0, 1
            FLAG_SET 350
            FLAG_SET 24577
            FORK (2) {
                PLAY_MO 30001, 2, DEF, 1
                RETURN
            }
            FREE_MLD "a360a_boss.mld"
            WARP "me103a.sct"
        }
        RETURN
    """
    out = sct.assemble_text(src)
    assert struct.unpack(">III", out[:12])[:2] == (0x07D20001, 0x000E0000)

    rep = sct.validate_script(out)
    assert rep["errors"] == [], rep

    base, ents = sct.entries(out)
    names_list = [name for _, name in ents]
    assert names_list[:3] == ["init", "M03001", "M06001"]
    assert all(off % 4 == 0 for off, _ in ents)
    # 4 inline MSG/CHOICE literals synthesized cosmetic message entries
    assert len(ents) == 7

    dis = {name: lines for name, _, _, lines in sct.script(out)}
    assert not any("desynchronised" in ln for ls in dis.values() for ln in ls), dis
    assert any('[23]LOAD_MLD "a360a_boss.mld"' in ln for ln in dis["init"])
    assert any('[69]LOAD_SOUND "m5030000"' in ln for ln in dis["init"])
    assert any("[144]MESSAGE" in ln and "hidden Star Shard!" in ln for ln in dis["M03001"])
    assert any("[155]CHOICE (2)" in ln and "[Take it]\\n[Leave it]" in ln for ln in dis["M03001"])
    assert any("[3]SWITCH (sys[9])" in ln for ln in dis["M03001"])
    assert any("[112]BATTLE (1) (250) (0) (1)" in ln for ln in dis["M06001"])
    assert any("[129]FORK (2)" in ln for ln in dis["M06001"])
    assert any('[43]WARP "me103a.sct"' in ln for ln in dis["M06001"])

    # Story scanner should recognize FLAG_SET 350 (< 1024) and WARP to 103a
    st = sct.story(out)
    assert st["M06001"] == ({350}, {"103a"}), st


def test_assemble_raw_rpn_and_op_n_fallback():
    src = """
    custom:
        EVAL (1)
        OP_186 0
        SETB (B[6] 8 =)
        IF (FLAG[1] 1 ==) else-> .end
        FLAGSET 1281
    .end:
        OP_12
    """
    out = sct.assemble_text(src)
    assert sct.validate_script(out)["errors"] == []
    dis = list(sct.script(out))[0][3]
    assert "[186] (0)" in dis[1]
    assert "[5]SETB (B[6] 8 =)" in dis[2]
    assert "[0]IF (FLAG[1] 1 ==) else->" in dis[3]
    assert "[12]RET" in dis[-1]


def test_inject_new_island_and_override_into_synthetic_world_sct():
    # Synthetic world script with init, loop, M04000, M04001, helper, M00040001
    init_w = [9, *_f(1), END, 12]
    loop_w = [11, 0, 12]  # CALL helper (patched)
    m4000_w = [9, *_f(1), END, 17, *_f(1087), END, 43, 0, 18, *_f(1087), END, 12]  # WARP patched
    m4001_w = [9, *_f(1), END, 144, 0, 0x7FFFFFFF, 43, 0, 12]  # MSG + WARP patched
    helper_w = [17, *_f(100), END, 12]
    msg_w = [9, *_f(1), END] + list(struct.unpack(">3I", b"Pirate\x7fIsle\x00"))

    raw = bytearray(
        _build_raw(
            [
                ("init", init_w),
                ("loop", loop_w),
                ("M04000", m4000_w),
                ("M04001", m4001_w),
                ("helper", helper_w),
                ("M00040001", msg_w),
            ],
            b"me002a.sct\x00me103a.sct\x00",
            w0=0x07D20006,
            w1=0x000E0000,
        )
    )
    base = 12 + 6 * 20
    offs = {}
    cur = 0
    for nm, ws in [
        ("init", init_w),
        ("loop", loop_w),
        ("M04000", m4000_w),
        ("M04001", m4001_w),
        ("helper", helper_w),
        ("M00040001", msg_w),
    ]:
        offs[nm] = cur
        cur += 4 * len(ws)
    pool_off = cur
    struct.pack_into(">i", raw, base + offs["loop"] + 4, offs["helper"] - (offs["loop"] + 4))
    struct.pack_into(">i", raw, base + offs["M04000"] + 36, pool_off - (offs["M04000"] + 36))
    struct.pack_into(
        ">i", raw, base + offs["M04001"] + 20, offs["M00040001"] - (offs["M04001"] + 20)
    )
    struct.pack_into(">i", raw, base + offs["M04001"] + 32, (pool_off + 11) - (offs["M04001"] + 32))

    # Also compress with AKLZ wrapper to test AKLZ transparent ingestion
    aklz_base = discfixture.wrap_aklz(bytes(raw))

    patch = """
    # New Sky Island landing + custom override of M04000
    M04099:
        EVAL (1)
        EVENT_LOCK
        IF_FLAG !24576 {
            MSG "Discovered Sky Sanctum!"
            FLAG_SET 24576
        }
        CALL helper
        WARP "me360a.sct"
        EVENT_UNLOCK
        RETURN

    M04000:
        EVAL (1)
        WARP "me200a.sct"
        RETURN
    """
    patched = sct.inject_bytes(aklz_base, patch)
    assert struct.unpack(">III", patched[:12])[:2] == (0x07D20006, 0x000E0000)

    rep = sct.validate_script(patched)
    assert rep["errors"] == [], rep

    dis = {name: lines for name, _, _, lines in sct.script(patched)}
    # All vanilla entries remain present and intact
    for k in ("init", "loop", "M04000", "M04001", "helper", "M00040001", "M04099"):
        assert k in dis, f"missing {k}"
        assert not any("desynchronised" in ln for ln in dis[k]), (k, dis[k])

    assert any('[43]WARP "me103a.sct"' in ln for ln in dis["M04001"])
    assert any('[43]WARP "me200a.sct"' in ln for ln in dis["M04000"])
    assert any('[43]WARP "me360a.sct"' in ln for ln in dis["M04099"])
    assert any("[144]MESSAGE" in ln and "Discovered Sky Sanctum!" in ln for ln in dis["M04099"])
    # Story scan traverses M04099 -> CALL helper -> FLAGSET 100 and WARP 360a
    assert sct.story(patched)["M04099"] == ({100}, {"360a"})


def test_cli_subcommands_and_legacy_compat(tmp_path, capsys):
    src = tmp_path / "dungeon.txt"
    src.write_text(
        'init:\n    EVAL (1)\n    LOAD_MLD "a400a.mld"\n    WARP "me400a.sct"\n    RETURN\n',
        encoding="utf-8",
    )
    out = tmp_path / "me400a.sct"
    out2 = tmp_path / "me400a_build.sct"
    assert sct.main(["assemble", str(src), "-o", str(out)]) == 0
    assert sct.main(["build", str(src), "-o", str(out2)]) == 0
    assert out.read_bytes() == out2.read_bytes()
    assert sct.main(["validate", str(out)]) == 0

    patch_txt = tmp_path / "patch.txt"
    patch_txt.write_text(
        'M04099:\n    EVAL (1)\n    WARP "me401a.sct"\n    RETURN\n', encoding="utf-8"
    )
    patched = tmp_path / "me400a_patched.sct"
    assert sct.main(["inject", str(out), str(patch_txt), "-o", str(patched)]) == 0
    assert sct.main(["check", str(patched)]) == 0

    # Legacy CLI works directly on uncompressed assembled/injected files
    assert sct.main([str(patched), "M04099"]) == 0
    text_out = capsys.readouterr().out
    assert "==== M04099" in text_out and '[43]WARP "me401a.sct"' in text_out

    assert sct.main(["disasm", str(patched), "init"]) == 0
    dis_out = capsys.readouterr().out
    assert '[23]LOAD_MLD "a400a.mld"' in dis_out

    # Invalid file returns non-zero cleanly
    bad_file = tmp_path / "bad.sct"
    bad_file.write_bytes(b"\x00\x01\x02")
    assert sct.main(["validate", str(bad_file)]) == 1


@pytest.mark.skipif(
    not (ROOT / "extracted" / "field").is_dir(), reason="extracted/field not on disk"
)
def test_real_disc_world_and_dungeon_scripts_decode_with_zero_desyncs():
    field_dir = ROOT / "extracted" / "field"
    world_files = sorted(p.name for p in field_dir.glob("me099*.sct"))
    assert len(world_files) == 16
    targets = world_files + [
        "me002a.sct",
        "me002e.sct",
        "me004a.sct",
        "me019d.sct",
        "me103a.sct",
        "me112a.sct",
        "me500a.sct",
        "me553a.sct",
    ]
    for fname in targets:
        d = aklz.maybe_decompress((field_dir / fname).read_bytes())
        rep = sct.validate_script(d)
        assert rep["errors"] == [], (fname, rep["errors"])
        for entry_name, _, _, lines in sct.script(d):
            assert not any("!! desynchronised" in line for line in lines), (
                fname,
                entry_name,
                lines,
            )


@pytest.mark.skipif(
    not (ROOT / "extracted" / "field" / "me099a.sct").is_file(),
    reason="extracted/field/me099a.sct not on disk",
)
def test_real_disc_inject_m04099_into_me099a_in_tempdir(tmp_path):
    src_path = ROOT / "extracted" / "field" / "me099a.sct"
    patch_file = tmp_path / "sky_island.txt"
    out_file = tmp_path / "me099a.sct"
    patch_file.write_text(
        """
M04099:
    EVAL (1)
    EVENT_LOCK
    IF_FLAG !24576 {
        MSG "Landed on Custom Sky Island!"
        FLAG_SET 24576
    }
    WARP "me360a.sct"
    EVENT_UNLOCK
    RETURN
""",
        encoding="utf-8",
    )
    assert sct.main(["inject", str(src_path), str(patch_file), "-o", str(out_file)]) == 0
    patched = out_file.read_bytes()

    # Base header timestamp metadata (0x07D20006, 0x000E0000) and all vanilla entries intact
    orig_decompressed = aklz.maybe_decompress(src_path.read_bytes())
    _, orig_ents = sct.entries(orig_decompressed)
    _, new_ents = sct.entries(patched)
    assert struct.unpack(">II", patched[:8]) == struct.unpack(">II", orig_decompressed[:8])
    orig_names = [n for _, n in orig_ents]
    new_names = [n for _, n in new_ents]
    assert all(n in new_names for n in orig_names)
    assert "M04099" in new_names

    rep = sct.validate_script(patched)
    assert rep["errors"] == [], rep["errors"]

    entries_lines = {name: lines for name, _, _, lines in sct.script(patched)}
    assert not any("!! desynchronised" in ln for ls in entries_lines.values() for ln in ls)
    assert any('[43]WARP "me360a.sct"' in ln for ln in entries_lines["M04099"])
    assert any("Landed on Custom Sky Island!" in ln for ln in entries_lines["M04099"])
