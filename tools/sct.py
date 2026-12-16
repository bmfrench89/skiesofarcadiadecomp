#!/usr/bin/env python3
"""Disassemble, validate, assemble, and patch field scripts (`/field/meNNNx.sct`).

    python tools/sct.py 103a                 # every entry of me103a.sct
    python tools/sct.py 103a M04100 me103aa19  # only these entries
    python tools/sct.py path/to/me103a.sct
    python tools/sct.py 103a --data D:/dumps/Skies.iso   # any extraction or image
    python tools/sct.py --story                # every script: flags set, maps warped to
    python tools/sct.py assemble mod.txt -o me360a.sct
    python tools/sct.py inject 099a island.txt -o me099a.sct --data extracted
    python tools/sct.py validate path/to/me099a.sct

A map's script decides what the map does -- which event plays, where the camera
and the party go, which exit warps where -- and it decides from story flags.
`a200a` drew black on 2026-09-22 because its loop does nothing once flag 2 is
set, which took a day to find by rendering and would have taken a minute by
reading. docs/research/story-flags.md has the format and the interpreter.

The file is AKLZ-compressed (or raw uncompressed) and big-endian: `u32, u32,
u32 count`, then `count` entries of `(u32 offset, char name[16])`, then code at
`12 + 20 * count`. Each instruction is an opcode word (0..265; the handler table
is at 0x802F7940, 12 bytes an entry) and operands. Operands are RPN expressions
ended by token 29 (`scptAnarize`, 0x801F6120): tokens below 23 are operators;
0x04000000 is followed by a float; 0x08.. is fixed-point, 0x1.. a byte variable
B[n], 0x2.. and 0x3.. flag n, 0x4.. a float variable, 0x5.. a system variable.

A message (op 144, 0x8020A734) is a self-relative offset, masked to four
bytes, to an entry of its own, then one expression; a choice (op 155,
0x8020A338) is an expression, then the same offset to its options, then an
expression. The entry is op 9, which skips words to the first END
(0x801F60C4), then the text, NUL-padded to four bytes. Every variable-length,
string-offset, choice, inline-fork, loop-count, and little-endian opcode layout
in `SCHEMAS` comes directly from the DOL handler table `0x802F7940` and
`fn_80211298`.

Reads the disc or loose files, prints or emits scripts: the loose file when
there is one, else the script read through the data directory's `disc.iso`.
Opcode names come from `NAMED`, completed from `config/functions.tsv` through
the DOL's handler table when `sys/main.dol` is there.
"""

import argparse
import csv
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from soa import aklz, disc, gamedata  # noqa: E402

OPCODE_TABLE = gamedata.load().by_name()["script.opcodes"].address  # T9, config/gamedata.txt
OPCODES = 266
END = 29  # ends an expression
NAMED = {
    0: "IF",
    3: "SWITCH",
    5: "SETB",
    6: "SETI",
    7: "SETF",
    9: "EVAL",
    10: "GOTO",
    11: "CALL",
    12: "RET",
    13: "ASYNC",
    15: "OP15",
    16: "WAIT?",
    17: "FLAGSET",
    18: "FLAGCLR",
    19: "FLAGTOG",
    20: "ITEMADD",
    21: "ITEMDEL",
    22: "YIELD",
    23: "LOAD_MLD",
    24: "PRINT",
    25: "SELECT",
    26: "ENTER",
    27: "LETSTALK",
    28: "DEFMO",
    29: "PLAYMO",
    30: "FACE",
    31: "PUTA",
    32: "PUTP",
    33: "MVCB2",
    34: "MVR",
    35: "MV",
    36: "ROLLA",
    37: "ROLLP",
    41: "ACTRET",
    43: "WARP",
    59: "FADEIN",
    60: "FADEOUT",
    69: "LOAD_SOUND",
    89: "MVF",
    90: "MVS",
    97: "CHANGEPARTS",
    110: "FREE_MLD",
    112: "BATTLE",
    113: "WAIT_MLD",
    117: "CWAIT",
    118: "FIN",
    121: "MVCA",
    129: "FORK",
    130: "MV2",
    138: "SAVEPOINT",
    139: "MVCALP",
    144: "MESSAGE",
    154: "TREASURE",
    155: "CHOICE",
    157: "JOIN",
    158: "LEAVE",
    159: "MVCA3",
    161: "MV3",
    177: "DISCOVERY",
    210: "SHIPBATTLE",
    214: "WARP40",
    231: "GUILD",
    235: "KMAP",
    238: "WORLDWARP",
    257: "SHIPRETURN",
}
OPERATORS = (
    ["<", "<=", ">", ">=", "==", "!=", "&", "|", "&&", "||", "=", "*", "/", "%", "+", "-"]
    + ["&", "|", "*", "/", "%", "+", "-"]  # 16-22: the handler table repeats seven
)
DEFAULT = 0x7F7FFFFF
FLT_MIN = 0x00800000
# Words scptAnarize takes alone, as DEFAULT (801F614C-801F6190): `0x00800000`
# (FLT_MIN), `0x7F7FFFFF` (DEFAULT), and `0x7FFFFFFF`/`0x7FFFFFFE` ("no value").
ALONE = (0x7FFFFFFF, 0x7FFFFFFE, FLT_MIN)
MESSAGE, CHOICE = 144, 155
STR_OPS = frozenset({23, 24, 43, 69, 110, 113, 210, 214, 248, 250, 257})
EXPR_STR_OPS = frozenset({25, 54, 215})
MSG_OPS = frozenset({144, 155, 265})


def _build_schemas() -> dict[int, tuple]:
    """Complete operand layout table for all 266 script opcodes (0..265).

    Derived from the DOL handler table at 0x802F7940, fn_80211298 (op 13 prefix),
    and scptAnarize (0x801F6120) call structure in each handler.
    """
    out: dict[int, tuple] = {}
    for op in (1, 2, 4, 8, 14, 182, 189, 200):
        out[op] = ("stub",)
    expr_groups = {
        0: (
            12,
            13,
            15,
            22,
            44,
            45,
            57,
            58,
            67,
            68,
            80,
            103,
            115,
            125,
            138,
            143,
            156,
            167,
            170,
            171,
            196,
            201,
            202,
            206,
            208,
            209,
            211,
            228,
            229,
            234,
            237,
            241,
            247,
            254,
            255,
            260,
            261,
        ),
        1: (
            5,
            6,
            7,
            16,
            17,
            18,
            19,
            20,
            21,
            26,
            27,
            41,
            48,
            49,
            56,
            59,
            60,
            64,
            65,
            76,
            92,
            93,
            94,
            101,
            102,
            105,
            137,
            140,
            141,
            145,
            146,
            149,
            150,
            154,
            157,
            158,
            162,
            168,
            172,
            173,
            174,
            180,
            181,
            183,
            185,
            186,
            187,
            188,
            191,
            192,
            193,
            199,
            203,
            205,
            216,
            217,
            218,
            219,
            222,
            227,
            231,
            235,
            239,
            256,
            259,
        ),
        2: (
            30,
            39,
            62,
            63,
            91,
            100,
            107,
            111,
            114,
            117,
            123,
            124,
            151,
            164,
            166,
            175,
            184,
            194,
            195,
            197,
            198,
            204,
            221,
            226,
            233,
            244,
            249,
            251,
            252,
        ),
        3: (40, 55, 61, 66, 97, 104, 190, 207, 238, 242, 253),
        4: (28, 29, 46, 47, 51, 70, 71, 78, 82, 112, 169, 179),
        5: (38, 77, 122, 136, 142, 212, 262),
        6: (50, 52, 128, 176, 236, 240),
        7: (74, 79, 83, 95, 96, 116, 120, 134, 160, 225, 230),
        8: (31, 32, 36, 37, 178, 264),
        9: (72, 81, 106, 109, 163, 220),
        10: (73, 84, 147, 243),
        12: (75,),
        13: (177,),
        14: (232,),
        17: (213,),  # pre_ana=1 + fixed 8-step loop * 2 = 17 (ship battles me5xx)
        19: (165,),
        20: (53,),
        25: (223, 224),
    }
    for n, ops in expr_groups.items():
        for op in ops:
            out[op] = ("exprs", n)
    special: dict[int, tuple] = {
        0: ("if",),
        3: ("switch",),
        9: ("eval",),
        10: ("goto",),
        11: ("call",),
        23: ("str",),
        24: ("str",),
        25: ("expr_str",),  # [count_expr, s32 str_rel_off] (0x8020A584)
        33: ("loop", 0, 7),
        34: ("loop", 1, 9),
        35: ("loop", 1, 9),
        42: ("loop", 1, 1),
        43: ("str",),
        54: ("expr_str",),
        69: ("str",),
        85: ("loop", 1, 1),
        86: ("loop", 1, 1),
        87: ("loop", 1, 1),
        88: ("loop", 1, 1),
        89: ("loop", 1, 9),
        90: ("loop", 1, 9),
        98: ("loop", 0, 1),
        99: ("loop", 0, 1),
        108: ("loop", 1, 9),
        110: ("str",),
        113: ("str",),
        118: ("loop", 1, 1),  # count == 0x10000 is sentinel -> 0 iterations
        119: ("loop", 1, 1),  # count == 0x10000 is sentinel -> 0 iterations
        121: ("loop", 0, 7),
        126: ("loop", 0, 1),
        127: ("loop", 0, 1),
        129: ("fork",),  # [expr, u32 byte_len, inline_bytecode...]
        130: ("loop", 1, 7),
        131: ("loop", 0, 4),
        132: ("loop", 0, 7),
        133: ("loop_count_expr", 9),  # [u32 N, expr, (9 exprs) * N]
        135: ("loop", 1, 1),
        139: ("loop", 0, 7),
        144: ("msg",),
        148: ("loop", 0, 9),
        152: ("loop", 0, 1),
        153: ("loop", 0, 3),
        155: ("choice",),
        159: ("loop", 0, 8),
        161: ("loop", 1, 9),
        210: ("str",),
        214: ("str",),
        215: ("expr_str",),
        245: ("loop", 0, 1),
        246: ("loop", 0, 1),
        248: ("str",),
        250: ("str",),
        257: ("str",),
        258: ("loop", 0, 1),
        263: ("loop", 0, 1),
        265: ("msg_expr",),  # [expr, s32 msg_off] (0x8020AAA8)
    }
    out.update(special)
    return out


SCHEMAS = _build_schemas()


def opcode_names(dol_path: Path | None = None) -> dict[int, str]:
    """NAMED, completed from the DOL's handler table where there is one."""
    names = dict(NAMED)
    dol_path = dol_path or ROOT / "extracted" / "sys" / "main.dol"
    tsv = ROOT / "config" / "functions.tsv"
    if not dol_path.exists() or not tsv.exists():
        return names
    from soa.dol import parse

    dol = parse(dol_path.read_bytes())
    funcs = {int(r["address"], 16): r["name"] for r in csv.DictReader(tsv.open(), delimiter="\t")}
    for i in range(OPCODES):
        handler = struct.unpack(">I", dol.read(OPCODE_TABLE + i * 12 + 8, 4))[0]
        names.setdefault(i, funcs.get(handler, f"0x{handler:08X}"))
    return names


def _w(d: bytes, o: int, le: bool = False) -> int:
    return struct.unpack("<I" if le else ">I", d[o : o + 4])[0]


def _rel(d: bytes, o: int, le: bool = False) -> int:
    """A branch offset: signed, since a loop jumps backwards."""
    return struct.unpack("<i" if le else ">i", d[o : o + 4])[0]


def operand(t: int) -> str:
    if t >= 0x50000000:
        return f"sys[{t & 0xFFFFFF}]"
    if t >= 0x40000000:
        return f"fvar[{t & 0xFFFFFF}]"
    if t >= 0x20000000:
        return f"FLAG[{t & 0xFFFFFF}]"
    if t >= 0x10000000:
        return f"B[{t & 0xFFFFFF}]"
    if t >= 0x08000000:
        return f"fix({t:x})"
    return f"?{t:x}"


def expression(d: bytes, o: int, le: bool = False, limit: int | None = None) -> tuple[str, int]:
    """One RPN expression from `o`, as text, and the offset after its END."""
    end = len(d) if limit is None else limit
    if o + 4 > end:
        raise ValueError(f"expression past end at 0x{o:x}")
    first = _w(d, o, le)
    if first in ALONE or first == DEFAULT:
        return ("MINF" if first == FLT_MIN else "DEF"), o + 4
    toks = []
    while True:
        if o + 4 > end:
            raise ValueError(f"unterminated expression at 0x{o:x}")
        t = _w(d, o, le)
        o += 4
        if t == END:
            return " ".join(toks), o
        if t < len(OPERATORS):
            toks.append(OPERATORS[t])
        elif t >= 0x08000000:
            toks.append(operand(t))
        elif t >= 0x04000000:
            if o + 4 > end:
                raise ValueError(f"truncated float literal in expression at 0x{o:x}")
            toks.append(f"{struct.unpack('<f' if le else '>f', d[o : o + 4])[0]:g}")
            o += 4
        else:
            toks.append(f"?{t:x}")


def entries(d: bytes) -> tuple[int, list[tuple[int, str]]]:
    """The code base and (offset, name) for every entry, in file order."""
    n = _w(d, 8)
    ents = [
        (_w(d, 12 + i * 20), d[16 + i * 20 : 32 + i * 20].split(b"\0")[0].decode("latin1"))
        for i in range(n)
    ]
    return 12 + n * 20, ents


def _past_end(d: bytes, o: int, le: bool = False, limit: int | None = None) -> int:
    """The offset after the first END word from `o`, word by word, as op 9
    skips (0x801F60C4)."""
    end = len(d) if limit is None else limit
    while o + 4 <= end:
        if _w(d, o, le) == END:
            return o + 4
        o += 4
    raise ValueError(f"EVAL missing END before 0x{end:x}")


def _text(d: bytes, o: int, limit: int | None = None) -> tuple[str, int] | None:
    """A message's text at `o`, shown short, and the offset past its padding;
    None where `o` holds an opcode or no NUL-ended text."""
    end = len(d) if limit is None else min(len(d), limit)
    if o >= end:
        return None
    nul = d.find(b"\0", o, min(end, o + 4096))
    if nul <= o or (o + 4 <= end and _w(d, o) < OPCODES):
        return None
    text = d[o:nul].decode("latin1").replace("\x7f", " ")
    text = "".join(c if " " <= c < "\x7f" else "." for c in text)
    return (text if len(text) <= 60 else text[:57] + "..."), (nul + 4) & ~3


def _read_cstr(d: bytes, sa: int) -> str:
    if sa < 0 or sa >= len(d):
        raise ValueError(f"string offset 0x{sa:x} out of bounds")
    nul = d.find(b"\0", sa)
    if nul < 0:
        raise ValueError(f"unterminated string at 0x{sa:x}")
    raw = d[sa:nul].decode("latin1").replace("\x7f", " ")
    return "".join(c if " " <= c < "\x7f" else "." for c in raw)


def _decode_op_word(raw: int) -> tuple[int, bool] | None:
    """Decode opcode word: normal big-endian (< 266) or byte-swapped LE block."""
    if raw < OPCODES:
        return raw, False
    if raw >= 0x10000 and (raw & 0x00FFFFFF) == 0 and (raw >> 24) < OPCODES:
        return raw >> 24, True
    return None


def _decode_span(
    d: bytes,
    base: int,
    start: int,
    end: int,
    names: dict[int, str],
    str_pool: set[int] | None = None,
) -> tuple[
    list[str],
    set[int],
    set[int],
    list[tuple[int, int]],
    list[tuple[int, int, int]],
    tuple[str, int],
]:
    """Decode instructions in `[start, end)`, collecting structural facts."""
    out: list[str] = []
    insn_offs: set[int] = set()
    str_refs: set[int] = set()
    targets: list[tuple[int, int]] = []
    msg_refs: list[tuple[int, int, int]] = []  # (insn_abs, msg_word_abs, tgt_abs)
    tail_pools = {sa for sa in (str_pool or ()) if start <= sa < end}
    min_str = min(tail_pools) if tail_pools else None
    o = start
    stop_reason = ("exact", 0)

    while o < end:
        at = o - base
        if min_str is not None and o >= min_str:
            stop_reason = ("str_pool", o)
            while o < end:
                if end - o < 4:
                    out.append(f"{o - base:05x}  ... {end - o} byte(s)")
                    o = end
                    break
                out.append(f"{o - base:05x}  ??? {_w(d, o):08x}")
                o += 4
            break
        if end - o < 4:
            stop_reason = ("trailing_bytes", o)
            out.append(f"{at:05x}  ... {end - o} byte(s)")
            break
        raw_op = _w(d, o)
        decoded = _decode_op_word(raw_op)
        if decoded is None:
            stop_reason = ("non_op", o)
            out.append(f"{at:05x}  ??? {raw_op:08x}")
            o += 4
            continue
        op, le = decoded
        insn_at = o
        insn_offs.add(insn_at)
        o += 4
        sc = SCHEMAS[op]
        kind = sc[0]
        if kind == "stub":
            raise ValueError(f"stub opcode {op} at {at:05x}")

        args: list[str] = []
        if kind == "str":
            sa = o + _rel(d, o, le)
            s = _read_cstr(d, sa)
            str_refs.add(sa)
            if sa >= start and sa < end and (min_str is None or sa < min_str):
                min_str = sa
            args.append(f'"{s}"')
            o += 4
        elif kind == "expr_str":
            e, o = expression(d, o, le, end)
            sa = o + _rel(d, o, le)
            s = _read_cstr(d, sa)
            str_refs.add(sa)
            if sa >= start and sa < end and (min_str is None or sa < min_str):
                min_str = sa
            args.append(f"({e})")
            args.append(f'"{s}"')
            o += 4
        elif kind == "msg":
            at_text = o + (_rel(d, o, le) & ~3)
            msg_refs.append((insn_at, o, at_text))
            o += 4
            e, o = expression(d, o, le, end)
            if at_text < base or at_text + 4 > len(d):
                raise ValueError(f"message target 0x{at_text:x} out of bounds at {at:05x}")
            shown = _text(d, _past_end(d, at_text)) if _w(d, at_text) == 9 else None
            args.append(f"@{at_text - base:05x}" + (f' "{shown[0]}"' if shown else "") + f" ({e})")
        elif kind == "choice":
            e1, o = expression(d, o, le, end)
            args.append(f"({e1})")
            at_text = o + (_rel(d, o, le) & ~3)
            msg_refs.append((insn_at, o, at_text))
            o += 4
            e2, o = expression(d, o, le, end)
            if at_text < base or at_text + 4 > len(d):
                raise ValueError(f"choice target 0x{at_text:x} out of bounds at {at:05x}")
            shown = _text(d, _past_end(d, at_text)) if _w(d, at_text) == 9 else None
            args.append(f"@{at_text - base:05x}" + (f' "{shown[0]}"' if shown else "") + f" ({e2})")
        elif kind == "msg_expr":
            e, o = expression(d, o, le, end)
            at_text = o + (_rel(d, o, le) & ~3)
            msg_refs.append((insn_at, o, at_text))
            o += 4
            if at_text < base or at_text + 4 > len(d):
                raise ValueError(f"message target 0x{at_text:x} out of bounds at {at:05x}")
            shown = _text(d, _past_end(d, at_text)) if _w(d, at_text) == 9 else None
            args.append(f"({e}) @{at_text - base:05x}" + (f' "{shown[0]}"' if shown else ""))
        elif kind == "eval":
            end_expr = _past_end(d, o, le, end)
            shown = _text(d, end_expr, end) if not le else None
            if shown:
                args.append(f'"{shown[0]}"')
                o = shown[1]
                out.append(f"{at:05x}  [{op}]{names.get(op, '')} {' '.join(args)}".rstrip())
                while o < end and (extra := _text(d, o, end)):
                    out.append(f'{o - base:05x}  ; text "{extra[0]}"')
                    o = extra[1]
                continue
            else:
                e, o = expression(d, o, le, end)
                args.append(f"({e})")
        elif kind in ("goto", "call"):
            tgt = o + _rel(d, o, le)
            targets.append((insn_at, tgt))
            args.append(f"-> {tgt - base:05x}")
            o += 4
        elif kind == "if":
            e, o = expression(d, o, le, end)
            tgt = o + _rel(d, o, le)
            targets.append((insn_at, tgt))
            args.append(f"({e}) else-> {tgt - base:05x}")
            o += 4
        elif kind == "switch":
            e, o = expression(d, o, le, end)
            if o + 4 > end:
                raise ValueError(f"switch missing count at {at:05x}")
            n = _w(d, o, le)
            o += 4
            if n > 256:
                raise ValueError(f"switch at {at:05x} claims {n} cases")
            if o + n * 8 > end:
                raise ValueError(f"switch at {at:05x} overflows entry")
            cases = []
            for _ in range(n):
                v, off = _w(d, o, le), _rel(d, o + 4, le)
                target = o + 4 + off
                targets.append((insn_at, target))
                cases.append(
                    f"default->{target - base:05x}"
                    if v == 0xFFFFFFFF
                    else f"{v}->{target - base:05x}"
                )
                o += 8
            args.append(f"({e}) " + " ".join(cases))
        elif kind == "exprs":
            for _ in range(sc[1]):
                e, o = expression(d, o, le, end)
                args.append(f"({e})")
        elif kind == "loop":
            _, pre, k = sc
            for _ in range(pre):
                e, o = expression(d, o, le, end)
                args.append(f"({e})")
            if o + 4 > end:
                raise ValueError(f"op {op} missing count at {at:05x}")
            cnt = _w(d, o, le)
            o += 4
            if op in (118, 119) and cnt == 0x10000:
                args.append("cnt=0x10000")
            else:
                if cnt > 4096:
                    raise ValueError(f"op {op} at {at:05x} claims {cnt} items")
                args.append(f"cnt={cnt}")
                for _ in range(cnt * k):
                    e, o = expression(d, o, le, end)
                    args.append(f"({e})")
        elif kind == "loop_count_expr":
            k = sc[1]
            if o + 4 > end:
                raise ValueError(f"op {op} missing count at {at:05x}")
            cnt = _w(d, o, le)
            o += 4
            if cnt > 4096:
                raise ValueError(f"op {op} at {at:05x} claims {cnt} items")
            args.append(f"cnt={cnt}")
            e, o = expression(d, o, le, end)
            args.append(f"({e})")
            for _ in range(cnt * k):
                e, o = expression(d, o, le, end)
                args.append(f"({e})")
        elif kind == "fork":
            e, o = expression(d, o, le, end)
            if o + 4 > end:
                raise ValueError(f"fork missing length at {at:05x}")
            blen = _w(d, o, le)
            block_end = o + ((blen >> 2) + 1) * 4
            if block_end > end:
                raise ValueError(f"fork at {at:05x} length {blen} overflows entry")
            sub_lines, sub_insns, sub_strs, sub_tgts, sub_msgs, sub_stop = _decode_span(
                d, base, o + 4, block_end, names, str_pool
            )
            if sub_stop[0] not in ("exact",):
                raise ValueError(f"fork inner block desync at {at:05x}")
            insn_offs.update(sub_insns)
            str_refs.update(sub_strs)
            targets.extend(sub_tgts)
            msg_refs.extend(sub_msgs)
            label = names.get(op, "")
            line = f"{at:05x}  [{op}]{label} ({e}) len={blen}".rstrip()
            if le:
                line += " (LE)"
            out.append(line)
            out.extend(f"  {line}" for line in sub_lines)
            o = block_end
            continue

        label = names.get(op, "")
        line = f"{at:05x}  [{op}]{label}"
        if args:
            line += " " + " ".join(args)
        if le:
            line += " (LE)"
        out.append(line)

    return out, insn_offs, str_refs, targets, msg_refs, stop_reason


def disassemble(
    d: bytes,
    base: int,
    start: int,
    end: int,
    names: dict[int, str],
    str_pool: set[int] | None = None,
) -> list[str]:
    """Lines for the code in [start, end), offsets relative to `base`."""
    lines, *_ = _decode_span(d, base, start, end, names, str_pool)
    return lines


def _collect_string_pool(d: bytes, names: dict[int, str]) -> set[int]:
    """Quickly gather string-pool offsets referenced anywhere in `d`."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    pool: set[int] = set()
    for off, _ in ents:
        end = min(b for b in bounds if b > off)
        try:
            _, _, str_refs, _, _, _ = _decode_span(d, base, base + off, base + end, names, pool)
            pool.update(str_refs)
        except ValueError, IndexError, struct.error:
            pass
    return pool


def script(d: bytes, want: list[str] | None = None, names: dict[int, str] | None = None):
    """(name, offset, end, lines) for each entry of a decompressed script."""
    names = names if names is not None else dict(NAMED)
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    str_pool: set[int] = _collect_string_pool(d, names) if want else set()
    for off, name in ents:
        end = min(b for b in bounds if b > off)
        if want and name not in want:
            continue
        try:
            lines, _, refs, _, _, _ = _decode_span(d, base, base + off, base + end, names, str_pool)
            str_pool.update(refs)
        except (ValueError, IndexError, struct.error) as e:
            lines = [f"!! desynchronised: {e}"]
        yield name, off, end, lines


def validate_script(d: bytes, *, allow_orphan_msg_strings: bool = True) -> dict:
    """Structurally validate a decompressed `.sct` binary.

    Checks header bounds, 4-byte aligned entry offsets, clean opcode decoding up
    to entry boundaries / referenced tail string pool, valid IF/SWITCH/GOTO/CALL
    instruction targets, valid op 144/155/265 LABEL targets, and valid NUL-ended
    string references. Returns a summary dict with `errors` and `warnings`.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if len(d) < 12:
        return {"errors": ["truncated .sct header (< 12 bytes)"], "warnings": [], "entries": 0}
    count = _w(d, 8)
    base = 12 + count * 20
    if base > len(d):
        return {
            "errors": [f"entry table overflows file ({base} > {len(d)})"],
            "warnings": [],
            "entries": count,
        }
    _, ents = entries(d)
    names = dict(NAMED)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    for off, name in ents:
        if off & 3:
            errors.append(f"entry {name!r} offset 0x{off:x} is not 4-byte aligned")
        if off >= len(d) - base and len(d) > base:
            errors.append(f"entry {name!r} offset 0x{off:x} past file end")

    str_pool = _collect_string_pool(d, names)
    insn_offs: set[int] = set()
    targets: list[tuple[str, int, int]] = []
    msg_refs: list[tuple[str, int, int]] = []
    str_refs: set[int] = set()
    last_off = max((off for off, _ in ents), default=-1)

    for off, name in ents:
        end = min(b for b in bounds if b > off)
        try:
            _, insns, strs, tgts, msgs, stop = _decode_span(
                d, base, base + off, base + end, names, str_pool
            )
            insn_offs.update(insns)
            str_refs.update(strs)
            targets.extend((name, s, t) for s, t in tgts)
            msg_refs.extend((name, s, t) for s, _, t in msgs)
            kind, at_abs = stop
            if kind == "non_op":
                # Check for leftover NUL-terminated message strings immediately after an op-9 message
                is_msg_entry = _w(d, base + off) == 9 and _text(
                    d, _past_end(d, base + off + 4, False, base + end), base + end
                )
                if allow_orphan_msg_strings and is_msg_entry and _text(d, at_abs, base + end):
                    warnings.append(f"{name}@{at_abs - base:05x}: trailing orphan message text")
                else:
                    errors.append(
                        f"{name}@{at_abs - base:05x}: unexpected non-opcode word 0x{_w(d, at_abs):08x}"
                    )
            elif kind == "trailing_bytes" and off != last_off:
                errors.append(f"{name}@{at_abs - base:05x}: mid-script entry not word-sized")
        except (ValueError, IndexError, struct.error) as e:
            errors.append(f"{name}@{off:05x}: {e}")

    for name, src, tgt in targets:
        if tgt not in insn_offs and tgt != len(d):
            errors.append(
                f"{name}@{src - base:05x}: branch target 0x{tgt - base:x} not an instruction"
            )
    for name, src, mtgt in msg_refs:
        if mtgt < base or mtgt + 4 > len(d) or _w(d, mtgt) != 9:
            errors.append(
                f"{name}@{src - base:05x}: message target 0x{mtgt - base:x} does not begin with EVAL (9)"
            )
    for sa in sorted(str_refs):
        if sa < base or sa >= len(d) or d.find(b"\0", sa) < 0:
            errors.append(f"invalid string reference at file+0x{sa:x}")

    return {
        "errors": errors,
        "warnings": warnings,
        "entries": count,
        "instructions": len(insn_offs),
        "strings": len(str_refs),
        "messages": len({t for _, _, t in msg_refs}),
    }


STORY_FLAGS = 1024  # 1024 up are the field's own: 1087 the event lock, 1856 up one map's
# Flags 1856-2047 are one map's temporaries, cleared on a load (story-flags.md): a requirement on
# one is that map's own business, not a step to take elsewhere (part G's walker aimed at 1858,
# which every town's loop sets).
MAP_TEMPORARIES = range(1856, 2048)
_WARP_NAME = re.compile(rb"me(\d{3}[a-z])\.sct\0", re.IGNORECASE)
# The world map at the letter B[6] gives when it loads: map 99 takes its
# letter from B[6] whatever a warp names (content-systems.md, map 99).
WORLD = "099@"


def _world(name: str, letter: str | None = None) -> str:
    """A warp's place: the world map at `letter` where the entry set B[6]
    before the warp, else at whatever B[6] holds then (WORLD)."""
    if name.startswith("099"):
        return "099" + letter if letter else WORLD
    return name


def _b6(d: bytes, o: int) -> str | None:
    """At `o`, SETB (B[6] k =), the words [5, B[6], 0x04000000, k as a float,
    =, END]: the world map's letter it gives; else None. a019d's 4005 sets it
    to 8 (099i) before its op 238, where a019a's 4001 leaves it as it is."""
    if (
        o + 24 <= len(d)
        and _w(d, o) == 5
        and _w(d, o + 4) == 0x10000006
        and _w(d, o + 8) == 0x04000000
        and _w(d, o + 16) == 10
        and _w(d, o + 20) == END
    ):
        v = struct.unpack(">f", d[o + 12 : o + 16])[0]
        if v == int(v) and 0 <= v < 26:
            return chr(ord("a") + int(v))
    return None


def story(d: bytes) -> dict[str, tuple[set[int], set[str]]]:
    """For each entry: the flags below STORY_FLAGS it sets and the maps it warps
    to, its own and those of every entry it CALLs, however deep.

    A raw scan, not the disassembly, so an opcode the disassembler cannot size
    (op 23's raw offset to a model's name, for one) hides nothing:
    FLAGSET n is the words [17, 0x04000000, n as a float, 29]; a WARP is [43,
    a self-relative offset to "meNNNx.sct"]; a CALL is [11, an offset] landing
    exactly on another entry's start. Op 238 (fn_802074B0) is the way back to
    the world map at a position: its fn_800C8E44 warps to "me099a.sct", and
    the world map, however named, loads at the letter B[6] gives: a warp to
    map 99 is to "099" and the letter of a SETB (B[6] k =) earlier in the same
    entry, else to WORLD, the letter B[6] holds then. What the scan cannot
    see is a flag set from an expression, and a walk off an island's edge
    onto the world map."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    starts: dict[int, str] = {}
    for off, name in ents:
        starts.setdefault(off, name)
    own: dict[str, tuple[set[int], set[str], set[str]]] = {}
    for off, name in ents:
        end = base + min(b for b in bounds if b > off)
        sets, warps, calls = own.setdefault(name, (set(), set(), set()))
        o = base + off
        letter = None
        while o + 8 <= end:
            w = _w(d, o)
            if w == 17 and o + 16 <= len(d) and _w(d, o + 4) == 0x04000000 and _w(d, o + 12) == END:
                v = struct.unpack(">f", d[o + 8 : o + 12])[0]
                if v == int(v) and 0 <= v < STORY_FLAGS:
                    sets.add(int(v))
            elif w == 5:
                letter = _b6(d, o) or letter
            elif w == 43:
                m = _WARP_NAME.match(d, o + 4 + _w(d, o + 4))
                if m:
                    warps.add(_world(m.group(1).decode("latin1").lower(), letter))
            elif w == 238 and _w(d, o + 4) >= 0x04000000:  # an operand follows, not data
                warps.add(_world("099a", letter))
            elif w == 11:
                target = starts.get(o + 4 + _rel(d, o + 4) - base)
                if target and target != name:
                    calls.add(target)
            o += 4
    out = {}
    for name in own:
        sets, warps, seen, todo = set(), set(), {name}, [name]
        while todo:
            s, w, c = own[todo.pop()]
            sets |= s
            warps |= w
            todo += [n for n in c - seen]
            seen |= c
        out[name] = (sets, warps)
    return out


def flags_set(d: bytes) -> set[int]:
    """Every flag a FLAGSET of a constant sets, anywhere in the script."""
    out = set()
    for o in range(0, len(d) - 15, 4):
        if _w(d, o) == 17 and _w(d, o + 4) == 0x04000000 and _w(d, o + 12) == END:
            v = struct.unpack(">f", d[o + 8 : o + 12])[0]
            if v == int(v) and 0 <= v < 27328:
                out.add(int(v))
    return out


def hooks(d: bytes) -> dict[int, tuple[set[int], set[str]]]:
    """The story flags set and the warps inside each `IF (FLAG[T] 1 ==)` block
    with T at STORY_FLAGS or above, the block's own and those of the entries it
    CALLs (`story`): what waits for a flag the field sets. On the world map
    these are where the ship's arrival takes the story on: me099f's loop warps
    to 243a, part C's first cutscene, once flag 1766 is set, which no script
    sets and a fldHakken object in a099f.mld carries (the ship sailing to it);
    me099i's calls me099ah03, which sets 352, part H's first, once 1781 is.
    The block is the words [0, flag T, 0x04000000, 1.0, ==, END, offset], and
    runs from after its offset to where the offset points."""
    base, ents = entries(d) if len(d) >= 12 else (0, [])
    starts: dict[int, str] = {}
    for off, name in ents:
        starts.setdefault(off, name)
    called: dict[str, tuple[set[int], set[str]]] | None = None
    out: dict[int, tuple[set[int], set[str]]] = {}
    for o in range(0, len(d) - 27, 4):
        w = struct.unpack(">7I", d[o : o + 28])
        if (
            w[0] != 0
            or not 0x20000000 <= w[1] < 0x40000000
            or w[2:6] != (0x04000000, 0x3F800000, 4, END)
        ):
            continue
        flag, end = w[1] & 0xFFFFFF, o + 24 + _rel(d, o + 24)
        if flag < STORY_FLAGS:
            continue
        sets, warps = set(), set()
        for q in range(o + 28, min(end, len(d) - 7), 4):
            if _w(d, q) == 43:
                m = _WARP_NAME.match(d, q + 4 + _w(d, q + 4))
                if m:
                    warps.add(_world(m.group(1).decode("latin1").lower()))
            elif _w(d, q) == 238 and _w(d, q + 4) >= 0x04000000:
                warps.add(WORLD)
            elif (
                _w(d, q) == 17
                and q + 16 <= len(d)
                and _w(d, q + 4) == 0x04000000
                and _w(d, q + 12) == END
            ):
                v = struct.unpack(">f", d[q + 8 : q + 12])[0]
                if v == int(v) and 0 <= v < STORY_FLAGS:
                    sets.add(int(v))
            elif _w(d, q) == 11:
                target = starts.get(q + 4 + _rel(d, q + 4) - base)
                if target:
                    called = called if called is not None else story(d)
                    sets |= called[target][0]
                    warps |= called[target][1]
        if sets or warps:
            got = out.setdefault(flag, (set(), set()))
            got[0].update(sets)
            got[1].update(warps)
    return out


def _warps_in(d: bytes, lo: int, hi: int) -> set[str]:
    """The places the words [lo, hi) warp to: WARP's name, map 99 and op 238
    as WORLD."""
    out = set()
    for q in range(lo, min(hi, len(d) - 7), 4):
        if _w(d, q) == 43:
            m = _WARP_NAME.match(d, q + 4 + _w(d, q + 4))
            if m:
                out.add(_world(m.group(1).decode("latin1").lower()))
        elif _w(d, q) == 238 and _w(d, q + 4) >= 0x04000000:
            out.add(WORLD)
    return out


def _flag_if(d: bytes, o: int) -> tuple[list[tuple[int, int]], int, int] | None:
    """At `o`, an IF whose condition is only `FLAG[n] v ==` terms, v 0 or 1,
    joined by `&&` (the words [0, flag, 0x04000000, v, ==, ... &&, ..., END,
    offset]): its terms (n, v) and its block [lo, hi); else None."""
    if _w(d, o) != 0:
        return None
    terms, q = [], o + 4
    while q + 16 <= len(d):
        t = _w(d, q)
        if t == END:
            break
        v = struct.unpack(">3I", d[q + 4 : q + 16])
        if (
            0x20000000 <= t < 0x40000000
            and v[0] == 0x04000000
            and v[1] in (0, 0x3F800000)
            and v[2] == 4
        ):
            terms.append((t & 0xFFFFFF, 1 if v[1] else 0))
            q += 16
        elif t == 8 and terms:
            q += 4
        else:
            return None
    if not terms or q + 8 > len(d) or _w(d, q) != END:
        return None
    return terms, q + 8, q + 4 + _rel(d, q + 4)


def requirements(d: bytes) -> dict[int, set[int]]:
    """For each story flag this script sets, the flags every place it sets it
    waits for, story or field: the `FLAG[g] 1 ==` terms of the IFs around the FLAGSET
    (`_flag_if`'s), and those around each CALL into the entry it is in, the
    callers' own taken too, however deep; an entry nothing calls waits for
    nothing. Only a flag every place waits on has them. a013b's 6113 calls
    the cutscene that sets 271 inside `IF (FLAG[272] 1 == FLAG[271] 0 ==
    &&)`, and its 6111 sets 272 only once 290 is set: part F's walker, which
    aims at the lowest flag still clear, spent 30,000 frames on each. a013a's
    loop plays the cutscene that sets 274 only once field flag 1610 is set,
    which a115a's 4000 sets."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    spans = [(base + off, base + min(b for b in bounds if b > off), name) for off, name in ents]
    starts = {base + off: name for off, name in reversed(ents)}
    blocks = []
    for o in range(base, len(d) - 8, 4):
        b = _flag_if(d, o)
        if b:
            need = {n for n, v in b[0] if v == 1 and n not in MAP_TEMPORARIES}
            if need:
                blocks.append((b[1], b[2], need))

    def around(p: int) -> set[int]:
        return set().union(*(need for lo, hi, need in blocks if lo <= p < hi))

    sites: list[tuple[int, str, set[int]]] = []
    callers: dict[str, list[tuple[str, set[int]]]] = {}
    for lo, hi, name in spans:
        for q in range(lo, min(hi, len(d) - 15), 4):
            w = struct.unpack(">4I", d[q : q + 16])
            if w[0] == 17 and w[1] == 0x04000000 and w[3] == END:
                v = struct.unpack(">f", d[q + 8 : q + 12])[0]
                if v == int(v) and 0 <= v < STORY_FLAGS:
                    sites.append((int(v), name, around(q)))
            elif w[0] == 11 and starts.get(q + 4 + _rel(d, q + 4)) not in (None, name):
                callers.setdefault(starts[q + 4 + _rel(d, q + 4)], []).append((name, around(q)))

    def entry_need(name: str, seen: frozenset[str]) -> set[int]:
        if name not in callers or name in seen:
            return set()
        each = [need | entry_need(c, seen | {name}) for c, need in callers[name]]
        return set.intersection(*each)

    out: dict[int, set[int]] = {}
    for flag in {f for f, _, _ in sites}:
        each = [need | entry_need(name, frozenset()) for f, name, need in sites if f == flag]
        need = set.intersection(*each) - {flag}
        if need:
            out[flag] = need
    return out


def gates(d: bytes) -> dict[str, tuple[set[int], set[str]]]:
    """The entries that open a block by setting a field flag it waits for, and
    the story flags and places that block sets and warps to.

    For each IF whose condition is only `FLAG[n] 1 ==` terms joined by `&&`
    (the words [0, flag, 0x04000000, 1.0, ==, ... &&, ..., END, offset]), each
    other entry of this script that sets one of its flags at STORY_FLAGS or
    above (FLAGSET, raw) sets and warps to what the block does: its own
    FLAGSETs and warps, and those of the entries it CALLs, however deep.
    me099h's landing 4008 warps to 112a once 1590, 1591 and 213 are set, and
    its glittering spots 4506 and 4516 set 1590 and 1591 (the Great Bird's
    Eyes); me112c's touch 6002 sets 1870 and starts a battle, after which
    the loop's block on 1870 calls the cutscene that sets 216. Part E's
    walker, knowing nothing of either, passed 215 and 216 over. A hook is the
    same with a flag no script sets."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    spans = [(off, min(b for b in bounds if b > off), name) for off, name in ents]
    setters: dict[int, set[str]] = {}
    for lo, hi, name in spans:
        for q in range(base + lo, min(base + hi, len(d) - 15), 4):
            w = struct.unpack(">4I", d[q : q + 16])
            if w[0] == 17 and w[1] == 0x04000000 and w[3] == END:
                f = struct.unpack(">f", d[q + 8 : q + 12])[0]
                if f == int(f) and STORY_FLAGS <= f < 0x1000000:
                    setters.setdefault(int(f), set()).add(name)
    starts = {off: name for off, name in reversed(ents)}
    told = story(d)
    out: dict[str, tuple[set[int], set[str]]] = {}
    for o in range(base, len(d) - 8, 4):
        b = _flag_if(d, o)
        field = [f for f, v in b[0] if v == 1 and f >= STORY_FLAGS and f in setters] if b else []
        if not field:
            continue
        lo, hi = b[1], min(b[2], len(d) - 15)
        warps, sets = _warps_in(d, lo, hi), set()
        for r in range(lo, hi, 4):
            w = struct.unpack(">4I", d[r : r + 16])
            if w[0] == 17 and w[1] == 0x04000000 and w[3] == END:
                v = struct.unpack(">f", d[r + 8 : r + 12])[0]
                if v == int(v) and 0 <= v < STORY_FLAGS:
                    sets.add(int(v))
            elif w[0] == 11 and starts.get(r + 4 + _rel(d, r + 4) - base) in told:
                s, ws = told[starts[r + 4 + _rel(d, r + 4) - base]]
                sets |= s
                warps |= ws
        here = next((name for lo, hi, name in spans if base + lo <= o < base + hi), None)
        for f in field if sets or warps else ():
            for name in setters[f] - {here}:
                got = out.setdefault(name, (set(), set()))
                got[0].update(sets)
                got[1].update(warps)
    return out


def _sets_of(d: bytes, flags: set[int]) -> dict[str, set[int]]:
    """The entries that set any of `flags` (FLAGSET, raw), each with those it
    sets, its own and through the entries it CALLs, however deep."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    starts = {base + off: name for off, name in reversed(ents)}
    own: dict[str, tuple[set[int], set[str]]] = {}
    for off, name in ents:
        sets, calls = own.setdefault(name, (set(), set()))
        hi = base + min(b for b in bounds if b > off)
        for q in range(base + off, min(hi, len(d) - 15), 4):
            w = struct.unpack(">4I", d[q : q + 16])
            if w[0] == 17 and w[1] == 0x04000000 and w[3] == END:
                v = struct.unpack(">f", d[q + 8 : q + 12])[0]
                if v == int(v) and int(v) in flags:
                    sets.add(int(v))
            elif w[0] == 11 and starts.get(q + 4 + _rel(d, q + 4)) not in (None, name):
                calls.add(starts[q + 4 + _rel(d, q + 4)])
    out = {}
    for name in own:
        sets, seen, todo = set(), {name}, [name]
        while todo:
            s, c = own[todo.pop()]
            sets |= s
            todo += [n for n in c - seen]
            seen |= c
        if sets:
            out[name] = sets
    return out


SYS15 = 0x5000000F  # sys[15], the map the party came from: map x 10 + its letter


def _sets_in(d: bytes, ranges, starts: dict[int, str], base: int, called) -> set[int]:
    """The story flags the words in `ranges` set: their FLAGSETs, and those of
    the entries they CALL (`called`, story's)."""
    out: set[int] = set()
    for lo, hi in ranges:
        for q in range(lo, min(hi, len(d) - 15), 4):
            w = _w(d, q)
            if w == 17 and _w(d, q + 4) == 0x04000000 and _w(d, q + 12) == END:
                v = struct.unpack(">f", d[q + 8 : q + 12])[0]
                if v == int(v) and 0 <= v < STORY_FLAGS:
                    out.add(int(v))
            elif w == 11:
                target = starts.get(q + 4 + _rel(d, q + 4) - base)
                if target:
                    out |= called[target][0]
    return out


def arrivals(d: bytes) -> tuple[dict[str, set[int]], set[int]]:
    """The story flags the map's loop sets only on an arrival from one place:
    its SWITCH (sys[15]) picks a case by the map the party came from, map times
    ten plus its letter (content-systems.md: 1233 is a123d), and a123b's loop
    plays the cutscene that sets 403 only on the arrival from a123d. Returns
    {the map came from: those flags} and the set of them, flags the loop sets
    in no other case and nowhere outside the switch. A case for a return from
    battle (10000), a load (20000) or none (the default) is no one arrival."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    starts: dict[int, str] = {}
    for off, entry in ents:
        starts.setdefault(off, entry)
    loop = next((off for off, entry in ents if entry == "loop"), None)
    if loop is None:
        return {}, set()
    lo, hi = base + loop, base + min(b for b in bounds if b > loop)
    called = story(d)
    per: dict[str, set[int]] = {}
    blocks = []
    o = lo
    while o + 16 <= hi:
        n = _w(d, o + 12)
        if _w(d, o) == 3 and _w(d, o + 4) == SYS15 and _w(d, o + 8) == END and 0 < n < 64:
            cases = [
                (_w(d, o + 16 + 8 * i), o + 20 + 8 * i + _rel(d, o + 20 + 8 * i)) for i in range(n)
            ]
            targets = sorted({t for _, t in cases})
            for v, t in cases:
                if v >= 10000 or not lo <= t < hi:
                    continue
                end = min([x for x in targets if x > t] or [hi])
                blocks.append((t, end))
                src = f"{v // 10:03d}{chr(ord('a') + v % 10)}"
                per.setdefault(src, set()).update(_sets_in(d, [(t, end)], starts, base, called))
            o += 16 + 8 * n
            continue
        o += 4
    outside, pos = [], lo
    for t, end in sorted(blocks):
        if t > pos:
            outside.append((pos, t))
        pos = max(pos, end)
    if pos < hi:
        outside.append((pos, hi))
    elsewhere = _sets_in(d, outside, starts, base, called)
    for src in per:
        elsewhere |= set().union(*(f for s, f in per.items() if s != src)) & per[src]
    only = set().union(*per.values()) - elsewhere if per else set()
    return {src: f & only for src, f in per.items() if f & only}, only


def game_started(d: bytes) -> set[str]:
    """The entries the game starts itself, by name: none of the script's
    CALLs lands on them, and they are not the loop, init, an M%05d volume's
    or a developer's test or debug entry. a127b's Fship (463) and Delocco
    (467) start as the Delphinus flies there."""
    base, ents = entries(d)
    starts = {off: name for off, name in ents}
    called = set()
    for o in range(base, len(d) - 7, 4):
        if _w(d, o) == 11:
            target = starts.get(o + 4 + _rel(d, o + 4) - base)
            if target:
                called.add(target)
    return {
        name
        for _, name in ents
        if name not in called
        and name not in ("loop", "init")
        and not re.fullmatch(r"M\d{5}", name)
        and not re.match(r"(test|debug)", name, re.IGNORECASE)
    }


def _hook_blocks(d: bytes, flags: set[int]) -> list[tuple[int, int]]:
    """The word ranges of the blocks `IF (FLAG[T] 1 ==)` with T in `flags`."""
    out = []
    for o in range(0, len(d) - 27, 4):
        w = struct.unpack(">7I", d[o : o + 28])
        if (
            w[0] == 0
            and 0x20000000 <= w[1] < 0x40000000
            and w[2:6] == (0x04000000, 0x3F800000, 4, END)
            and w[1] & 0xFFFFFF in flags
        ):
            out.append((o + 28, o + 24 + _rel(d, o + 24)))
    return out


def hook_conditions(d: bytes) -> dict[int, list[tuple[int, int]]]:
    """For each hook's flag, the flags its block then tests before anything
    else, `IF (FLAG[n] v == ...)`, as (n, v): me099l's loop warps to 205a once
    1782 is set only if 468 is set and 460 clear, and part J's walker set 1782
    with 468 still clear, for no warp."""
    out: dict[int, list[tuple[int, int]]] = {}
    for o in range(0, len(d) - 27, 4):
        w = struct.unpack(">7I", d[o : o + 28])
        if (
            w[0] != 0
            or not 0x20000000 <= w[1] < 0x40000000
            or w[2:6] != (0x04000000, 0x3F800000, 4, END)
        ):
            continue
        flag = w[1] & 0xFFFFFF
        inner = _flag_if(d, o + 28) if flag >= STORY_FLAGS else None
        if inner:
            out.setdefault(flag, []).extend(inner[0])
    return out


def bounces(d: bytes) -> set[str]:
    """The maps an arrival from which the loop sends straight back: a126c's
    loop, for the party come from a126b (1261), plays a scene and warps to
    a126b; only the way in from a126d leaves the party in a126c, where 454 is
    set. Each a case of the loop's SWITCH (sys[15]) whose words, or the
    entries they CALL, warp to the map the case is for."""
    base, ents = entries(d)
    bounds = sorted({off for off, _ in ents} | {len(d) - base})
    starts: dict[int, str] = {}
    for off, entry in ents:
        starts.setdefault(off, entry)
    loop = next((off for off, entry in ents if entry == "loop"), None)
    if loop is None:
        return set()
    lo, hi = base + loop, base + min(b for b in bounds if b > loop)
    called = story(d)
    out: set[str] = set()
    o = lo
    while o + 16 <= hi:
        n = _w(d, o + 12)
        if _w(d, o) == 3 and _w(d, o + 4) == SYS15 and _w(d, o + 8) == END and 0 < n < 64:
            cases = [
                (_w(d, o + 16 + 8 * i), o + 20 + 8 * i + _rel(d, o + 20 + 8 * i)) for i in range(n)
            ]
            targets = sorted({t for _, t in cases})
            for v, t in cases:
                if v >= 10000 or not lo <= t < hi:
                    continue
                end = min([x for x in targets if x > t] or [hi])
                src = f"{v // 10:03d}{chr(ord('a') + v % 10)}"
                warps = _warps_in(d, t, end)
                for q in range(t, min(end, len(d) - 7), 4):
                    if _w(d, q) == 11:
                        target = starts.get(q + 4 + _rel(d, q + 4) - base)
                        if target:
                            warps |= called[target][1]
                if src in warps:
                    out.add(src)
            o += 16 + 8 * n
            continue
        o += 4
    return out


def story_lines(
    name: str,
    d: bytes,
    unset: set[int] | None = None,
    needed: set[int] | frozenset[int] = frozenset(),
) -> list[str]:
    """`story` as text, one entry a line, for the entries that set or warp:
    `004a M03005 w250a`. The lab's walker reads these (reach.md U4). With
    `unset`, the flags no script sets, each hook on one of them is a line too,
    named for its flag: `099f hook1766 w243a`, `099i hook1781 s352`, with the
    flags its block then tests, set (r) or clear (x): `099l hook1782 w205a
    r468 x460`. An entry the game starts by name (`game_started`) ends in g:
    `127b Fship s463 g`. An entry that opens a block by
    setting the field flag it waits for (`gates`) sets and warps as it does.
    And for each flag every place here sets only once others are set, a line
    naming them (`requirements`): `013b req271 r272`. With `needed`, the
    field flags requirements name, an entry that sets one sets it on its line
    too: `115a M04000 s1610`. A flag the loop sets only on an arrival from
    one map (`arrivals`) is that map's, on a line naming where the arrival is
    to: `123d via123b s403`; the loop and the cutscenes here, which the walker
    cannot start, do not say they set it. An arrival the loop sends straight
    back (`bounces`) says so on that line: `126b via126c w126b`."""
    lines = []
    opens = gates(d)
    field = _sets_of(d, set(needed)) if needed else {}
    via, only = arrivals(d)
    game = game_started(d)
    hooked = hooks(d)
    held = {f for f in hooked if unset is not None and f in unset}
    for entry, (sets, warps) in story(d).items():
        more = opens.get(entry, (set(), set()))
        sets, warps = sets | more[0] | field.get(entry, set()), warps | more[1]
        if entry == "loop" and held:
            # A warp the loop makes only inside a hook's block is the hook's,
            # on the hook's line with what the block then tests: me099l's
            # loop warps to 205a past 1782 only once 468 is set, and its line
            # saying w205a made every map two warps from 205a for part J's
            # walker before 468.
            base, ents = entries(d)
            bounds = sorted({off for off, _ in ents} | {len(d) - base})
            off = next(o for o, e in ents if e == "loop")
            lo, hi = base + off, base + min(b for b in bounds if b > off)
            blocks = sorted(_hook_blocks(d, held))
            outside, pos = [], lo
            for b_lo, b_hi in blocks:
                if b_lo > pos and b_lo < hi:
                    outside.append((pos, b_lo))
                pos = max(pos, b_hi)
            if pos < hi:
                outside.append((pos, hi))
            own = set().union(*(_warps_in(d, a, b) for a, b in outside)) if outside else set()
            warps = warps - (set().union(*(hooked[f][1] for f in held)) - own)
        if not re.fullmatch(r"M\d{5}", entry):
            sets = sets - only
        if sets or warps:
            words = [f"s{f}" for f in sorted(sets)] + [f"w{m}" for m in sorted(warps)]
            words += ["g"] if entry in game else []
            lines.append(f"{name} {entry} {' '.join(words)}")
    conds = hook_conditions(d)
    for flag, (sets, warps) in sorted(hooks(d).items()) if unset is not None else ():
        if flag in unset:
            words = [f"s{f}" for f in sorted(sets)] + [f"w{m}" for m in sorted(warps)]
            words += [f"{'r' if v else 'x'}{n}" for n, v in conds.get(flag, [])]
            lines.append(f"{name} hook{flag} {' '.join(words)}")
    for flag, need in sorted(requirements(d).items()):
        lines.append(f"{name} req{flag} {' '.join(f'r{g}' for g in sorted(need))}")
    back = bounces(d)
    for src in sorted(set(via) | back):
        words = [f"s{f}" for f in sorted(via.get(src, ()))] + ([f"w{src}"] if src in back else [])
        lines.append(f"{src} via{name} {' '.join(words)}")
    return lines


def story_index(data: Path) -> list[str]:
    """story_lines for every field script under `data`, in map order, with the
    hooks on flags that no script sets."""
    with disc.open_data(data) as src:
        scripts = sorted(
            (q.lower()[8:12], aklz.decompress(src.read_path(q)))
            for q in src.paths()
            if re.fullmatch(r"field/me\d{3}[a-z]\.sct", q.lower())
        )
    anywhere = set().union(*(flags_set(d) for _, d in scripts))
    unset = set(range(STORY_FLAGS, 27328)) - anywhere
    needed = {
        g for _, d in scripts for need in requirements(d).values() for g in need if g >= STORY_FLAGS
    }
    return [line for name, d in scripts for line in story_lines(name, d, unset, needed)]


def load(script: str, data: Path) -> bytes:
    """The raw (possibly AKLZ-compressed) script: a path as given, else a map name
    looked up under the data directory or in its image."""
    path = Path(script)
    if path.suffix.lower() == ".sct" or len(path.parts) > 1 or path.exists():
        return disc.read_data_path(path)
    return disc.read_data_file(data, f"field/me{script.lower()}.sct")


# ---------------------------------------------------------------------------
# Script DSL Assembler & Label Patcher / Injector (T4)
# ---------------------------------------------------------------------------

_ALIAS_OPS: dict[str, int] = {
    "RETURN": 12,
    "FLAG_SET": 17,
    "FLAG_CLR": 18,
    "FLAG_TOG": 19,
    "ITEM_ADD": 20,
    "ITEM_DEL": 21,
    "WAIT": 16,
    "LABEL": 9,
    "MSG": 144,
    "TEXT": 144,
    "PRINT_MES": 144,
    "SELECT_CHOSE": 155,
    "LOADMLD": 23,
    "FREEMLD": 110,
    "WAITMLD": 113,
    "LOADSOUND": 69,
    "SHIP_BATTLE": 210,
    "SHIP_RETURN": 257,
    "WORLD_WARP": 238,
    "LETS_TALK": 27,
    "DEF_MO": 28,
    "PLAY_MO": 29,
    "CHANGE_PARTS": 97,
    "SAVE_POINT": 138,
    "WAIT?": 16,
    # Common DOL / debug symbol aliases
    "SCPTPRINT": 24,
    "SCPTSELECT1": 25,
    "SCPTENTER": 26,
    "SCPTLETSTALK": 27,
    "SCPTDEFMO": 28,
    "SCPTPLAYMO": 29,
    "SCPTFACE": 30,
    "SCPTPUTA": 31,
    "SCPTPUTP": 32,
    "SCPTMVCB2": 33,
    "SCPTMVR": 34,
    "SCPTMV": 35,
    "SCPTROLLA": 36,
    "SCPTROLLP": 37,
    "SCPTNECA": 39,
    "SCPTRET": 41,
    "SCPTCL": 42,
    "SCPTMVJ": 53,
    "SCPTHOPEN": 61,
    "SCPTHCLOSE": 62,
    "SCPTHCHANGE": 63,
    "SCPTHREAD": 64,
    "SCPTHSET": 65,
    "SCPTKILL": 67,
    "SCPTPLAYCOLMO": 78,
    "SCPTUKISUGUR": 85,
    "SCPTMVF": 89,
    "SCPTMVS": 90,
    "SCPTCHANGEPARTS": 97,
    "SCPTPARENTON": 106,
    "SCPTPARENTOFF": 107,
    "SCPTMVSF": 108,
    "SCPTFIN": 118,
    "SCPTCLF": 119,
    "SCPTPLAYMO3": 120,
    "SCPTMVCA": 121,
    "SCPTPLAYMO2": 128,
    "SCPTMV2": 130,
    "SCPTMVCALP": 139,
    "SCPTMVCA3": 159,
    "SCPTHSETTASK": 180,
    "SCPTMAPDEFMO": 190,
    "SCPTKEYWAIT": 195,
    "SCPTPARENTOND": 220,
    "SCPTPARENTOFFD": 221,
    "SCPTNORMALFACE": 249,
}
_NAME_TO_OP: dict[str, int] = {name.upper(): op for op, name in NAMED.items()}
_NAME_TO_OP.update(_ALIAS_OPS)

_EXPR_TOK_RE = re.compile(
    r"""
    \s*(?:
        (FLAG\[(?:0x[0-9a-fA-F]+|\d+)\]) |
        (B\[(?:0x[0-9a-fA-F]+|\d+)\]) |
        (fvar\[(?:0x[0-9a-fA-F]+|\d+)\]) |
        (sys\[(?:0x[0-9a-fA-F]+|\d+)\]) |
        (fix\([0-9a-fA-F]+\)) |
        (\?[0-9a-fA-F]+) |
        (<=|>=|==|!=|&&|\|\||[<>|&=*/%+\-!()]) |
        (0x[0-9a-fA-F]+) |
        ([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)
    )
    """,
    re.VERBOSE | re.IGNORECASE,
)

_PREC = {
    "=": (0, True),
    "||": (1, False),
    "&&": (2, False),
    "|": (3, False),
    "&": (4, False),
    "==": (5, False),
    "!=": (5, False),
    "<": (6, False),
    "<=": (6, False),
    ">": (6, False),
    ">=": (6, False),
    "+": (7, False),
    "-": (7, False),
    "*": (8, False),
    "/": (8, False),
    "%": (8, False),
}
_OP_CODE = {op: idx for idx, op in enumerate(OPERATORS[:16])}


def _f32_bits(val: float) -> int:
    return struct.unpack(">I", struct.pack(">f", float(val)))[0]


def _encode_str_bytes(s: str) -> bytes:
    """Decode DSL escape sequences inside quotes into game-ready raw bytes.

    Preserves Skies text control sequences (`\\n`, `\\c`, `\\e`, `\\h(...)`, `\\s(...)`, etc.)
    as literal backslashes while translating `\\\\`, `\\"`, and `\\xHH`.
    """
    out = bytearray()
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt == "\\":
                out.append(0x5C)
                i += 2
                continue
            if nxt == '"':
                out.append(0x22)
                i += 2
                continue
            if (
                nxt == "x"
                and i + 3 < len(s)
                and all(c in "0123456789abcdefABCDEF" for c in s[i + 2 : i + 4])
            ):
                out.append(int(s[i + 2 : i + 4], 16))
                i += 4
                continue
        try:
            out.extend(ch.encode("latin1"))
        except UnicodeEncodeError:
            out.extend(ch.encode("cp932"))
        i += 1
    return bytes(out)


def _pad_msg_bytes(raw: bytes) -> bytes:
    """NUL-terminate and pad message payload to 4 bytes (at least 1 NUL)."""
    total = (len(raw) + 4) & ~3
    return raw + b"\0" * (total - len(raw))


def _tokenize_expr(text: str, lineno: int) -> list[str]:
    pos = 0
    toks: list[str] = []
    n = len(text)
    while pos < n:
        if text[pos].isspace():
            pos += 1
            continue
        m = _EXPR_TOK_RE.match(text, pos)
        if not m:
            raise ValueError(f"line {lineno}: invalid token in expression at {text[pos:]!r}")
        tok = m.group(0).strip()
        pos = m.end()
        # Combine unary '-' before a numeric literal when at start or after operator/'('
        if (
            tok == "-"
            and pos < n
            and (toks == [] or toks[-1] in _OP_CODE or toks[-1] in ("(", "!"))
            and re.match(r"\s*(?:0x[0-9a-fA-F]+|\d)", text[pos:])
        ):
            m2 = _EXPR_TOK_RE.match(text, pos)
            if m2 and not any(m2.group(k) for k in range(1, 8)):
                tok = "-" + m2.group(0).strip()
                pos = m2.end()
        toks.append(tok)
    return toks


def _atom_words(tok: str, lineno: int) -> list[int]:
    low = tok.lower()
    if low in ("def", "default"):
        return [DEFAULT]
    if low in ("minf", "flt_min"):
        return [FLT_MIN]
    if low.startswith("flag["):
        val = int(tok[5:-1], 0)
        return [0x20000000 | (val & 0xFFFFFF)]
    if low.startswith("b["):
        val = int(tok[2:-1], 0)
        return [0x10000000 | (val & 0xFFFFFF)]
    if low.startswith("fvar["):
        val = int(tok[5:-1], 0)
        return [0x40000000 | (val & 0xFFFFFF)]
    if low.startswith("sys["):
        val = int(tok[4:-1], 0)
        return [0x50000000 | (val & 0xFFFFFF)]
    if low.startswith("fix("):
        val = int(tok[4:-1], 16)
        return [val if val >= 0x08000000 else (0x08000000 | val)]
    if tok.startswith("?"):
        return [int(tok[1:], 16)]
    if re.fullmatch(r"-?0x[0-9a-fA-F]+", tok):
        return [0x04000000, _f32_bits(int(tok, 16))]
    try:
        return [0x04000000, _f32_bits(float(tok))]
    except ValueError as e:
        raise ValueError(f"line {lineno}: invalid expression atom {tok!r}") from e


def compile_expr(expr_text: str, lineno: int = 1, *, default_max: bool = False) -> list[int]:
    """Compile an RPN or infix expression string into big-endian script words."""
    s = expr_text.strip()
    if s.startswith("(") and s.endswith(")"):
        # Strip one outer matching pair if it encloses the whole expression
        depth = 0
        enclosed = True
        for i, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(s) - 1:
                    enclosed = False
                    break
        if enclosed:
            s = s[1:-1].strip()
    if not s:
        return [END]
    low = s.lower()
    if low in ("def", "default"):
        return [0x7FFFFFFF if default_max else DEFAULT]
    if low in ("minf", "flt_min"):
        return [FLT_MIN]

    toks = _tokenize_expr(s, lineno)
    if not toks:
        return [END]

    # Single atom (non-operator) -> [atom_words..., END]
    if len(toks) == 1:
        if toks[0] in _OP_CODE or toks[0] in ("(", ")", "!"):
            raise ValueError(f"line {lineno}: incomplete expression {expr_text!r}")
        return _atom_words(toks[0], lineno) + [END]

    is_rpn = "(" not in toks and ")" not in toks and "!" not in toks and toks[-1] in _OP_CODE
    if is_rpn:
        words: list[int] = []
        depth = 0
        for tok in toks:
            if tok in _OP_CODE:
                if depth < 2:
                    raise ValueError(f"line {lineno}: RPN stack underflow in {expr_text!r}")
                words.append(_OP_CODE[tok])
                depth -= 1
            else:
                words.extend(_atom_words(tok, lineno))
                depth += 1
        if depth != 1:
            raise ValueError(f"line {lineno}: unbalanced RPN expression {expr_text!r}")
        words.append(END)
        return words

    # Infix parser -> RPN (also handles unary '!')
    def parse_infix(items: list[str]) -> list[str]:
        out_rpn: list[str] = []
        op_stk: list[str] = []
        expect_operand = True
        for tok in items:
            if tok == "(":
                if not expect_operand:
                    raise ValueError(f"line {lineno}: unexpected '(' in {expr_text!r}")
                op_stk.append("(")
            elif tok == ")":
                if expect_operand:
                    raise ValueError(f"line {lineno}: unexpected ')' in {expr_text!r}")
                while op_stk and op_stk[-1] != "(":
                    op_stk_top = op_stk.pop()
                    if op_stk_top == "!":
                        out_rpn.extend(["0", "=="])
                    else:
                        out_rpn.append(op_stk_top)
                if not op_stk:
                    raise ValueError(f"line {lineno}: unmatched ')' in {expr_text!r}")
                op_stk.pop()
                while op_stk and op_stk[-1] == "!":
                    op_stk.pop()
                    out_rpn.extend(["0", "=="])
                expect_operand = False
            elif tok == "!":
                if not expect_operand:
                    raise ValueError(f"line {lineno}: unexpected '!' in {expr_text!r}")
                op_stk.append("!")
            elif tok in _PREC:
                if expect_operand:
                    raise ValueError(f"line {lineno}: unexpected operator {tok!r} in {expr_text!r}")
                p, right_assoc = _PREC[tok]
                while op_stk and op_stk[-1] != "(":
                    top = op_stk[-1]
                    if top == "!":
                        op_stk.pop()
                        out_rpn.extend(["0", "=="])
                        continue
                    tp, _ = _PREC[top]
                    if tp > p or (tp == p and not right_assoc):
                        out_rpn.append(op_stk.pop())
                    else:
                        break
                op_stk.append(tok)
                expect_operand = True
            else:
                if not expect_operand:
                    raise ValueError(
                        f"line {lineno}: missing operator before {tok!r} in {expr_text!r}"
                    )
                out_rpn.append(tok)
                while op_stk and op_stk[-1] == "!":
                    op_stk.pop()
                    out_rpn.extend(["0", "=="])
                expect_operand = False
        if expect_operand:
            raise ValueError(f"line {lineno}: trailing operator in {expr_text!r}")
        while op_stk:
            top = op_stk.pop()
            if top == "(":
                raise ValueError(f"line {lineno}: unclosed '(' in {expr_text!r}")
            if top == "!":
                out_rpn.extend(["0", "=="])
            else:
                out_rpn.append(top)
        return out_rpn

    rpn = parse_infix(toks)
    words = []
    for tok in rpn:
        if tok in _OP_CODE:
            words.append(_OP_CODE[tok])
        else:
            words.extend(_atom_words(tok, lineno))
    words.append(END)
    return words


def _strip_comment(line: str) -> str:
    """Strip # or // comments outside quoted strings."""
    in_quote = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and in_quote and i + 1 < len(line):
            i += 2
            continue
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and (
            ch == "#" or (ch == "/" and i + 1 < len(line) and line[i + 1] == "/")
        ):
            return line[:i]
        i += 1
    return line


def _split_top_args(rest: str, lineno: int) -> list[str]:
    """Split instruction operand text into argument chunks cleanly.

    Handles `(e1) (e2)`, comma-separated `1, 250, 0, 1`, or quoted strings `"..."`.
    """
    s = rest.strip()
    if not s:
        return []
    # Check if there are top-level commas; if so, split by top-level commas
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    in_q = False
    has_comma = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and in_q and i + 1 < len(s):
            buf.append(ch)
            buf.append(s[i + 1])
            i += 2
            continue
        if ch == '"':
            in_q = not in_q
            buf.append(ch)
        elif not in_q:
            if ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError(f"line {lineno}: unmatched ')'")
                buf.append(ch)
            elif ch == "," and depth == 0:
                has_comma = True
                items.append("".join(buf).strip())
                buf.clear()
                i += 1
                continue
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    if in_q:
        raise ValueError(f"line {lineno}: unterminated string literal")
    if depth != 0:
        raise ValueError(f"line {lineno}: unclosed '('")
    tail = "".join(buf).strip()
    if has_comma:
        if tail:
            items.append(tail)
        return items

    # Otherwise split on whitespace outside quotes and parentheses
    out: list[str] = []
    cur: list[str] = []
    depth = 0
    in_q = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and in_q and i + 1 < len(s):
            cur.append(ch)
            cur.append(s[i + 1])
            i += 2
            continue
        if ch == '"':
            if not in_q and depth == 0 and cur:
                out.append("".join(cur))
                cur.clear()
            in_q = not in_q
            cur.append(ch)
        elif not in_q:
            if ch == "(":
                if depth == 0 and cur:
                    out.append("".join(cur))
                    cur.clear()
                depth += 1
                cur.append(ch)
            elif ch == ")":
                depth -= 1
                cur.append(ch)
                if depth == 0:
                    out.append("".join(cur))
                    cur.clear()
            elif ch.isspace() and depth == 0:
                if cur:
                    out.append("".join(cur))
                    cur.clear()
            else:
                cur.append(ch)
        else:
            cur.append(ch)
        i += 1
    if cur:
        out.append("".join(cur))
    return out


def _resolve_op(token: str, lineno: int) -> int:
    t = token.strip()
    m = re.fullmatch(r"\[(\d+)\](?:[A-Za-z0-9_?]*)?", t)
    if m:
        op = int(m.group(1))
    elif re.fullmatch(r"OP_?(\d+)", t, re.IGNORECASE):
        op = int(re.sub(r"(?i)^OP_?", "", t))
    else:
        up = t.upper()
        if up not in _NAME_TO_OP:
            raise ValueError(f"line {lineno}: unknown opcode {token!r}")
        op = _NAME_TO_OP[up]
    if not (0 <= op < OPCODES):
        raise ValueError(f"line {lineno}: opcode {op} out of range 0..{OPCODES - 1}")
    return op


def _unquote(tok: str, lineno: int) -> str:
    if not (len(tok) >= 2 and tok.startswith('"') and tok.endswith('"')):
        raise ValueError(f"line {lineno}: expected quoted string, got {tok!r}")
    return tok[1:-1]


@dataclass
class _EntryAST:
    name: str
    lineno: int
    items: list = field(default_factory=list)
    is_msg: bool = False


@dataclass
class _Fixup:
    kind: str  # 'branch', 'msg', 'str', 'fork_branch'
    word_rel: int  # offset of 4-byte fixup slot relative to start of enclosing buffer
    target: str
    lineno: int
    in_entry: str
    fork_base: int = 0


def _assemble_items(
    entry_name: str,
    lines_with_no: list[tuple[int, str]],
    used_msg_names: set[str],
    extra_msg_entries: list[_EntryAST],
    in_fork: bool = False,
) -> tuple[bytes, dict[str, int], list[_Fixup]]:
    """Compile a sequence of instruction/label lines within one entry or FORK block."""
    buf = bytearray()
    locals_map: dict[str, int] = {}
    fixups: list[_Fixup] = []
    auto_seq = [0]
    block_stack: list[tuple[str, str, int, bytearray | None]] = []

    def next_auto(prefix: str) -> str:
        auto_seq[0] += 1
        return f".__{prefix}_{auto_seq[0]}"

    def next_msg_name() -> str:
        idx = 90000
        while f"M{idx:05d}" in used_msg_names:
            idx += 1
        name = f"M{idx:05d}"
        used_msg_names.add(name)
        return name

    def emit_w(*words: int) -> None:
        for w in words:
            buf.extend(struct.pack(">I", w & 0xFFFFFFFF))

    def emit_fixup(kind: str, target: str, lineno: int) -> None:
        fixups.append(
            _Fixup(
                kind=("fork_branch" if in_fork and kind == "branch" else kind),
                word_rel=len(buf),
                target=target,
                lineno=lineno,
                in_entry=entry_name,
            )
        )
        emit_w(0)

    def make_msg_target(tok: str, lineno: int) -> str:
        if tok.startswith('"'):
            mname = next_msg_name()
            raw_bytes = _pad_msg_bytes(_encode_str_bytes(_unquote(tok, lineno)))
            msg_ast = _EntryAST(name=mname, lineno=lineno, is_msg=True)
            msg_ast.items.append(
                ("raw_bytes", struct.pack(">4I", 9, 0x04000000, 0x3F800000, END) + raw_bytes)
            )
            extra_msg_entries.append(msg_ast)
            return mname
        return tok[1:] if tok.startswith("@") else tok

    def handle_if_flag(rest: str, lineno: int) -> tuple[list[int], str, bool]:
        # Forms:
        #   IF_FLAG 5000 { ... }
        #   IF_FLAG !5000 else-> .skip
        #   IF_FLAG 5000 == 0 else-> .skip
        s = rest.strip()
        is_block = s.endswith("{")
        if is_block:
            s = s[:-1].strip()
        else_m = re.search(r"\belse\s*->\s*([.@A-Za-z0-9_]+)\s*$", s)
        target = ""
        if else_m:
            target = else_m.group(1)
            s = s[: else_m.start()].strip()
        elif not is_block:
            raise ValueError(f"line {lineno}: IF_FLAG requires 'else-> label' or '{{'")
        neg = s.startswith("!")
        if neg:
            s = s[1:].strip()
        m = re.fullmatch(r"(?:FLAG\[)?(\d+|0x[0-9a-fA-F]+)\]?(?:\s*==\s*([01]))?", s, re.IGNORECASE)
        if not m:
            raise ValueError(f"line {lineno}: invalid IF_FLAG condition {rest!r}")
        flag_id = int(m.group(1), 0)
        want = 0 if neg else 1
        if m.group(2) is not None:
            want = int(m.group(2))
            if neg:
                want = 1 - want
        cond_words = [0x20000000 | (flag_id & 0xFFFFFF), 0x04000000, _f32_bits(float(want)), 4, END]
        return cond_words, target, is_block

    idx = 0
    n_lines = len(lines_with_no)
    while idx < n_lines:
        lineno, raw_line = lines_with_no[idx]
        idx += 1
        line = _strip_comment(raw_line).strip()
        if not line:
            continue

        # Handle closing brace / } else { / } else ...
        if line.startswith("}"):
            if not block_stack:
                raise ValueError(f"line {lineno}: unexpected '}}'")
            bkind, end_lbl, else_off_pos, inner_info = block_stack.pop()
            rem = line[1:].strip()
            if bkind == "if" and rem.lower().startswith("else"):
                after_else = rem[4:].strip()
                if not after_else.startswith("{"):
                    raise ValueError(f"line {lineno}: expected '{{' after else")
                else_lbl = end_lbl
                real_end_lbl = next_auto("if_end")
                emit_w(10)
                emit_fixup("branch", real_end_lbl, lineno)
                locals_map[else_lbl] = len(buf)
                block_stack.append(("if_else", real_end_lbl, -1, None))
                continue
            if rem:
                raise ValueError(f"line {lineno}: unexpected tokens after '}}': {rem!r}")
            locals_map[end_lbl] = len(buf)
            continue

        # Local label inside entry: `.foo:`
        if line.startswith(".") and line.endswith(":") and not any(ch.isspace() for ch in line):
            lbl = line[:-1]
            if lbl in locals_map:
                raise ValueError(f"line {lineno}: duplicate local label {lbl!r}")
            locals_map[lbl] = len(buf)
            continue

        # Directive .raw <words...>
        if line.lower().startswith(".raw"):
            args = _split_top_args(line[4:], lineno)
            for a in args:
                emit_w(int(a, 0))
            continue

        # Syntactic sugar: EVENT_LOCK / EVENT_UNLOCK
        up = line.upper()
        if up == "EVENT_LOCK":
            emit_w(17, 0x04000000, _f32_bits(1087.0), END)
            continue
        if up == "EVENT_UNLOCK":
            emit_w(18, 0x04000000, _f32_bits(1087.0), END)
            continue

        # First token is opcode / sugar keyword
        parts = line.split(None, 1)
        head = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        head_up = head.upper()

        if head_up == "IF_FLAG":
            cond_words, target, is_block = handle_if_flag(rest, lineno)
            emit_w(0, *cond_words)
            if is_block:
                else_lbl = next_auto("if_else")
                emit_fixup("branch", else_lbl, lineno)
                block_stack.append(("if", else_lbl, -1, None))
            else:
                emit_fixup("branch", target, lineno)
            continue

        op = _resolve_op(head, lineno)
        sc = SCHEMAS[op]
        kind = sc[0]

        if kind == "stub":
            raise ValueError(
                f"line {lineno}: opcode {op} ({head}) is a DOL stub and has no engine handler"
            )

        if kind == "if":
            is_block = rest.endswith("{")
            s = rest[:-1].strip() if is_block else rest
            if not is_block:
                m = re.search(r"\belse\s*->\s*([.@A-Za-z0-9_]+)\s*$", s)
                if not m:
                    raise ValueError(f"line {lineno}: IF requires 'else-> label' or '{{'")
                target = m.group(1)
                cond_s = s[: m.start()].strip()
                emit_w(0, *compile_expr(cond_s, lineno))
                emit_fixup("branch", target, lineno)
            else:
                emit_w(0, *compile_expr(s, lineno))
                else_lbl = next_auto("if_else")
                emit_fixup("branch", else_lbl, lineno)
                block_stack.append(("if", else_lbl, -1, None))
            continue

        if kind == "fork":
            if not rest.endswith("{"):
                raise ValueError(f"line {lineno}: FORK expects 'FORK (expr) {{ ... }}'")
            cond_s = rest[:-1].strip()
            cond_words = compile_expr(cond_s, lineno)
            # Gather matching nested { ... } lines for the inline FORK block
            fork_lines: list[tuple[int, str]] = []
            depth = 1
            while idx < n_lines:
                sub_no, sub_raw = lines_with_no[idx]
                idx += 1
                sub_clean = _strip_comment(sub_raw).strip()
                # Count braces outside quotes
                in_q = False
                for i, ch in enumerate(sub_clean):
                    if ch == "\\" and in_q and i + 1 < len(sub_clean):
                        continue
                    if ch == '"':
                        in_q = not in_q
                    elif not in_q:
                        if ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                if depth == 0:
                    if sub_clean != "}":
                        raise ValueError(
                            f"line {sub_no}: closing '}}' of FORK must be on its own line"
                        )
                    break
                fork_lines.append((sub_no, sub_raw))
            if depth != 0:
                raise ValueError(f"line {lineno}: unclosed FORK block")
            sub_bytes, sub_locals, sub_fixups = _assemble_items(
                entry_name, fork_lines, used_msg_names, extra_msg_entries, in_fork=True
            )
            # Patch intra-fork branches immediately
            sub_buf = bytearray(sub_bytes)
            for fx in sub_fixups:
                if fx.kind == "fork_branch":
                    if fx.target not in sub_locals:
                        raise ValueError(
                            f"line {fx.lineno}: FORK branch target {fx.target!r} must be local to FORK block"
                        )
                    struct.pack_into(
                        ">i", sub_buf, fx.word_rel, sub_locals[fx.target] - fx.word_rel
                    )
            emit_w(129, *cond_words, len(sub_buf))
            sub_start = len(buf)
            buf.extend(sub_buf)
            for fx in sub_fixups:
                if fx.kind != "fork_branch":
                    fixups.append(
                        _Fixup(
                            kind=fx.kind,
                            word_rel=sub_start + fx.word_rel,
                            target=fx.target,
                            lineno=fx.lineno,
                            in_entry=entry_name,
                        )
                    )
            continue

        if kind == "eval":
            args = _split_top_args(rest, lineno)
            if len(args) == 1 and args[0].startswith('"'):
                raw = _pad_msg_bytes(_encode_str_bytes(_unquote(args[0], lineno)))
                emit_w(9, 0x04000000, 0x3F800000, END)
                buf.extend(raw)
            else:
                emit_w(9, *compile_expr(rest if rest else "()", lineno))
            continue

        if kind in ("goto", "call"):
            tok = rest.removeprefix("->").strip()
            tok = tok[1:] if tok.startswith("@") else tok
            if not tok:
                raise ValueError(f"line {lineno}: {head} missing target label")
            emit_w(op)
            emit_fixup("branch", tok, lineno)
            continue

        if kind == "switch":
            # SWITCH (expr) 990->.case0 default->.def
            if rest.startswith("("):
                # Find matching ')'
                depth = 0
                end_p = -1
                for i, ch in enumerate(rest):
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            end_p = i
                            break
                if end_p < 0:
                    raise ValueError(f"line {lineno}: unclosed SWITCH expression")
                cond_s = rest[1:end_p]
                cases_s = rest[end_p + 1 :].strip()
            else:
                args = _split_top_args(rest, lineno)
                cond_s = args[0] if args else ""
                cases_s = " ".join(args[1:])
            case_toks = _split_top_args(cases_s, lineno)
            if case_toks and re.fullmatch(r"cnt=\d+", case_toks[0], re.IGNORECASE):
                case_toks = case_toks[1:]
            emit_w(3, *compile_expr(cond_s, lineno), len(case_toks))
            for ct in case_toks:
                m = re.fullmatch(
                    r"(default|0x[0-9a-fA-F]+|-?\d+)\s*->\s*([.@A-Za-z0-9_]+)", ct, re.IGNORECASE
                )
                if not m:
                    raise ValueError(f"line {lineno}: invalid SWITCH case {ct!r}")
                val = 0xFFFFFFFF if m.group(1).lower() == "default" else int(m.group(1), 0)
                emit_w(val)
                emit_fixup("branch", m.group(2), lineno)
            continue

        if kind == "str":
            args = _split_top_args(rest, lineno)
            if len(args) != 1 or not args[0].startswith('"'):
                raise ValueError(f"line {lineno}: {head} expects one quoted string")
            emit_w(op)
            emit_fixup("str", _unquote(args[0], lineno), lineno)
            continue

        if kind == "expr_str":
            args = _split_top_args(rest, lineno)
            if len(args) != 2 or not args[1].startswith('"'):
                raise ValueError(f"line {lineno}: {head} expects (expr) and quoted string")
            emit_w(op, *compile_expr(args[0], lineno))
            emit_fixup("str", _unquote(args[1], lineno), lineno)
            continue

        if kind == "msg":
            args = _split_top_args(rest, lineno)
            if not (1 <= len(args) <= 2):
                raise ValueError(f'line {lineno}: {head} expects target/"text" [(fadeout)]')
            msg_tgt = make_msg_target(args[0], lineno)
            fade_words = (
                compile_expr(args[1], lineno, default_max=True) if len(args) == 2 else [0x7FFFFFFF]
            )
            emit_w(op)
            emit_fixup("msg", msg_tgt, lineno)
            emit_w(*fade_words)
            continue

        if kind == "choice":
            args = _split_top_args(rest, lineno)
            if not (2 <= len(args) <= 3):
                raise ValueError(
                    f'line {lineno}: CHOICE expects (count), target/"text" [, (fadeout)]'
                )
            cnt_words = compile_expr(args[0], lineno)
            msg_tgt = make_msg_target(args[1], lineno)
            fade_words = (
                compile_expr(args[2], lineno, default_max=True) if len(args) == 3 else [0x7FFFFFFF]
            )
            emit_w(op, *cnt_words)
            emit_fixup("msg", msg_tgt, lineno)
            emit_w(*fade_words)
            continue

        if kind == "msg_expr":
            args = _split_top_args(rest, lineno)
            if len(args) != 2:
                raise ValueError(f'line {lineno}: op {op} expects (expr) target/"text"')
            expr_words = compile_expr(args[0], lineno)
            msg_tgt = make_msg_target(args[1], lineno)
            emit_w(op, *expr_words)
            emit_fixup("msg", msg_tgt, lineno)
            continue

        if kind == "exprs":
            n_exp = sc[1]
            args = _split_top_args(rest, lineno)
            if len(args) != n_exp:
                raise ValueError(
                    f"line {lineno}: [{op}]{head} expects {n_exp} operand(s), got {len(args)}: {args!r}"
                )
            emit_w(op)
            for a in args:
                emit_w(*compile_expr(a, lineno))
            continue

        if kind == "loop":
            _, pre, k = sc
            args = _split_top_args(rest, lineno)
            if len(args) <= pre:
                raise ValueError(f"line {lineno}: [{op}]{head} missing count/operands")
            pre_args = args[:pre]
            rem = args[pre:]
            cnt_m = re.fullmatch(r"(?:cnt|count)=(0x[0-9a-fA-F]+|\d+)", rem[0], re.IGNORECASE)
            if cnt_m:
                cnt = int(cnt_m.group(1), 0)
                item_args = rem[1:]
                expected = 0 if (op in (118, 119) and cnt == 0x10000) else cnt * k
                if len(item_args) != expected:
                    raise ValueError(
                        f"line {lineno}: [{op}]{head} cnt={cnt} expects {expected} expr(s), got {len(item_args)}"
                    )
            else:
                if len(rem) % k != 0:
                    raise ValueError(
                        f"line {lineno}: [{op}]{head} item exprs must be multiple of {k}"
                    )
                cnt = len(rem) // k
                item_args = rem
            emit_w(op)
            for a in pre_args:
                emit_w(*compile_expr(a, lineno))
            emit_w(cnt)
            for a in item_args:
                emit_w(*compile_expr(a, lineno))
            continue

        if kind == "loop_count_expr":
            k = sc[1]
            args = _split_top_args(rest, lineno)
            if len(args) < 2:
                raise ValueError(f"line {lineno}: [{op}]{head} requires count and pre-expression")
            cnt_m = re.fullmatch(r"(?:cnt|count)=(0x[0-9a-fA-F]+|\d+)", args[0], re.IGNORECASE)
            cnt = int(cnt_m.group(1), 0) if cnt_m else int(args[0], 0)
            pre_arg = args[1]
            item_args = args[2:]
            if len(item_args) != cnt * k:
                raise ValueError(
                    f"line {lineno}: [{op}]{head} cnt={cnt} expects {cnt * k} expr(s), got {len(item_args)}"
                )
            emit_w(op, cnt, *compile_expr(pre_arg, lineno))
            for a in item_args:
                emit_w(*compile_expr(a, lineno))
            continue

        raise ValueError(f"line {lineno}: unhandled schema {sc!r}")

    if block_stack:
        raise ValueError(f"entry {entry_name!r}: unclosed '{{' block")
    return bytes(buf), locals_map, fixups


def _parse_and_compile_entries(
    text: str,
    *,
    reserved_names: set[str] | None = None,
) -> tuple[
    tuple[int, int] | None, list[tuple[str, bytes, dict[str, int], list[_Fixup], bool]], list[str]
]:
    """Parse DSL text into compiled entry payloads + fixups + deduplicated strings."""
    header: tuple[int, int] | None = None
    entries_ast: list[_EntryAST] = []
    cur: _EntryAST | None = None
    used_names = set(reserved_names or ())

    raw_lines = text.splitlines()
    for idx, raw in enumerate(raw_lines, start=1):
        clean = _strip_comment(raw).strip()
        if not clean:
            continue
        if (
            cur is None
            or clean.startswith(".header")
            or clean.startswith(".entry")
            or re.match(r"^\.(?:message|msg)\s+", clean, re.IGNORECASE)
        ):
            m_hdr = re.fullmatch(
                r"\.header\s+(0x[0-9a-fA-F]+|\d+)\s+(0x[0-9a-fA-F]+|\d+)", clean, re.IGNORECASE
            )
            if m_hdr:
                header = (int(m_hdr.group(1), 0), int(m_hdr.group(2), 0))
                continue
            m_msg = re.fullmatch(
                r"\.(?:message|msg)\s+([A-Za-z0-9_]+)\s+(.+)", clean, re.IGNORECASE
            )
            if m_msg:
                ename, msg_tok = m_msg.group(1), m_msg.group(2).strip()
                used_names.add(ename)
                ast = _EntryAST(name=ename, lineno=idx, is_msg=True)
                ast.items.append((idx, f"EVAL {msg_tok}"))
                entries_ast.append(ast)
                cur = None
                continue
            m_ent = re.fullmatch(r"\.entry\s+([A-Za-z0-9_]+)", clean, re.IGNORECASE)
            if m_ent:
                ename = m_ent.group(1)
                used_names.add(ename)
                cur = _EntryAST(name=ename, lineno=idx)
                entries_ast.append(cur)
                continue

        # Top-level `EntryName:` (not starting with '.')
        if not clean.startswith(".") and re.fullmatch(r"[A-Za-z0-9_]+:", clean):
            ename = clean[:-1]
            if len(ename.encode("latin1")) > 15:
                raise ValueError(f"line {idx}: entry name {ename!r} exceeds 15 bytes")
            used_names.add(ename)
            cur = _EntryAST(name=ename, lineno=idx)
            entries_ast.append(cur)
            continue

        if cur is None:
            raise ValueError(f"line {idx}: instruction outside any entry: {clean!r}")
        cur.items.append((idx, raw))

    extra_msgs: list[_EntryAST] = []
    compiled: list[tuple[str, bytes, dict[str, int], list[_Fixup], bool]] = []
    str_list: list[str] = []
    str_seen: set[str] = set()

    def register_strings(fixups: list[_Fixup]) -> None:
        for fx in fixups:
            if fx.kind == "str" and fx.target not in str_seen:
                str_seen.add(fx.target)
                str_list.append(fx.target)

    for ast in entries_ast:
        if ast.items and isinstance(ast.items[0], tuple) and ast.items[0][0] == "raw_bytes":
            # Built by .msg? No, only extra_msgs use raw_bytes
            continue
        code_bytes, locals_map, fixups = _assemble_items(
            ast.name, ast.items, used_names, extra_msgs
        )
        register_strings(fixups)
        is_msg = ast.is_msg or (
            len(code_bytes) >= 4 and _w(code_bytes, 0) == 9 and len(code_bytes) > 16
        )
        compiled.append((ast.name, code_bytes, locals_map, fixups, is_msg))

    for mast in extra_msgs:
        raw_bytes = mast.items[0][1]
        compiled.append((mast.name, raw_bytes, {}, [], True))

    return header, compiled, str_list


def assemble_text(text: str, *, validate: bool = True) -> bytes:
    """Compile human-readable `.sct` assembly text into a big-endian `.sct` binary."""
    header, compiled, str_list = _parse_and_compile_entries(text)
    if not compiled:
        raise ValueError("no entries defined in script text")

    w0, w1 = header if header is not None else (0, 0)
    code_buf = bytearray()
    entry_offs: dict[str, int] = {}
    ents: list[tuple[int, str]] = []
    all_fixups: list[tuple[int, dict[str, int], list[_Fixup]]] = []

    for name, payload, locals_map, fixups, _ in compiled:
        off = len(code_buf)
        assert off % 4 == 0
        if name in entry_offs:
            raise ValueError(f"duplicate entry {name!r}")
        entry_offs[name] = off
        ents.append((off, name))
        code_buf.extend(payload)
        pad = (-len(code_buf)) & 3
        if pad:
            code_buf.extend(b"\0" * pad)
        all_fixups.append((off, locals_map, fixups))

    str_offs: dict[str, int] = {}
    for s in str_list:
        str_offs[s] = len(code_buf)
        code_buf.extend(_encode_str_bytes(s) + b"\0")

    for ent_off, locals_map, fixups in all_fixups:
        for fx in fixups:
            word_off = ent_off + fx.word_rel
            if fx.kind == "branch":
                if fx.target.startswith("."):
                    if fx.target not in locals_map:
                        raise ValueError(
                            f"line {fx.lineno}: undefined local label {fx.target!r} in {fx.in_entry}"
                        )
                    tgt_off = ent_off + locals_map[fx.target]
                else:
                    if fx.target not in entry_offs:
                        raise ValueError(f"line {fx.lineno}: undefined entry {fx.target!r}")
                    tgt_off = entry_offs[fx.target]
                struct.pack_into(">i", code_buf, word_off, tgt_off - word_off)
            elif fx.kind == "msg":
                if fx.target not in entry_offs:
                    raise ValueError(f"line {fx.lineno}: undefined message entry {fx.target!r}")
                tgt_off = entry_offs[fx.target]
                struct.pack_into(">i", code_buf, word_off, tgt_off - word_off)
            elif fx.kind == "str":
                tgt_off = str_offs[fx.target]
                struct.pack_into(">i", code_buf, word_off, tgt_off - word_off)

    hdr = struct.pack(">III", w0, w1, len(ents))
    table = b"".join(
        struct.pack(">I", off) + name.encode("latin1").ljust(16, b"\0")[:16] for off, name in ents
    )
    out = hdr + table + bytes(code_buf)
    if validate:
        rep = validate_script(out)
        if rep["errors"]:
            raise ValueError("assembled script failed validation: " + "; ".join(rep["errors"]))
    return out


def assemble_file(src: Path, out_path: Path) -> bytes:
    data = assemble_text(src.read_text(encoding="utf-8"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return data


def inject_bytes(base_sct: bytes, patch_text: str, *, validate: bool = True) -> bytes:
    """Inject or override `M%05d` / named entries from `patch_text` into `base_sct`.

    Preserves all existing vanilla code and offsets without shipping game bytes
    in mod files. Overridden entries update the index directory (and patch old
    non-message code slots with `GOTO -> new_off` or update caller message refs),
    while new entries append cleanly on 4-byte alignment at the end of the file.
    """
    d = aklz.maybe_decompress(base_sct)
    if len(d) < 12:
        raise ValueError("invalid base .sct header")
    w0, w1, base_n = struct.unpack(">III", d[:12])
    base_base, base_ents = entries(d)
    orig_code = bytearray(d[base_base:])
    orig_entries = {name: off for off, name in base_ents}

    # Pre-scan base script so overrides can safely redirect code/messages
    names = dict(NAMED)
    str_pool = _collect_string_pool(d, names)
    bounds = sorted({off for off, _ in base_ents} | {len(d) - base_base})
    incoming_branches: set[int] = set()
    msg_op_word_sites: dict[int, list[int]] = {}
    base_is_msg: dict[int, bool] = {}

    for off, _ in base_ents:
        end = min(b for b in bounds if b > off)
        try:
            _, _, _, tgts, msgs, _ = _decode_span(
                d, base_base, base_base + off, base_base + end, names, str_pool
            )
            for _, t in tgts:
                incoming_branches.add(t - base_base)
            for _, w_abs, m_abs in msgs:
                msg_op_word_sites.setdefault(m_abs - base_base, []).append(w_abs - base_base)
        except ValueError, IndexError, struct.error:
            pass
        if base_base + off + 16 <= len(d) and _w(d, base_base + off) == 9:
            try:
                pe = _past_end(d, base_base + off + 4, False, base_base + end)
                base_is_msg[off] = _text(d, pe, base_base + end) is not None
            except ValueError:
                base_is_msg[off] = False

    header_override, compiled, str_list = _parse_and_compile_entries(
        patch_text, reserved_names=set(orig_entries)
    )
    if header_override is not None:
        w0, w1 = header_override

    pad = (-len(orig_code)) & 3
    if pad:
        orig_code.extend(b"\0" * pad)

    patch_start = len(orig_code)
    patch_buf = bytearray()
    patch_entry_offs: dict[str, int] = {}
    patch_is_msg: dict[str, bool] = {}
    fixup_records: list[tuple[int, dict[str, int], list[_Fixup]]] = []

    for name, payload, locals_map, fixups, is_msg in compiled:
        if name in patch_entry_offs:
            raise ValueError(f"duplicate entry {name!r} in patch")
        off = patch_start + len(patch_buf)
        assert off % 4 == 0
        patch_entry_offs[name] = off
        patch_is_msg[name] = is_msg
        patch_buf.extend(payload)
        p = (-len(patch_buf)) & 3
        if p:
            patch_buf.extend(b"\0" * p)
        fixup_records.append((off, locals_map, fixups))

    str_offs: dict[str, int] = {}
    for s in str_list:
        str_offs[s] = patch_start + len(patch_buf)
        patch_buf.extend(_encode_str_bytes(s) + b"\0")

    combined_entries = dict(orig_entries)
    combined_entries.update(patch_entry_offs)

    for ent_off, locals_map, fixups in fixup_records:
        local_rel_base = ent_off - patch_start
        for fx in fixups:
            patch_word = local_rel_base + fx.word_rel
            abs_word = ent_off + fx.word_rel
            if fx.kind == "branch":
                if fx.target.startswith("."):
                    if fx.target not in locals_map:
                        raise ValueError(f"line {fx.lineno}: undefined local {fx.target!r}")
                    tgt_off = ent_off + locals_map[fx.target]
                else:
                    if fx.target not in combined_entries:
                        raise ValueError(f"line {fx.lineno}: undefined target {fx.target!r}")
                    tgt_off = combined_entries[fx.target]
                struct.pack_into(">i", patch_buf, patch_word, tgt_off - abs_word)
            elif fx.kind == "msg":
                if fx.target not in combined_entries:
                    raise ValueError(f"line {fx.lineno}: undefined message {fx.target!r}")
                tgt_off = combined_entries[fx.target]
                struct.pack_into(">i", patch_buf, patch_word, tgt_off - abs_word)
            elif fx.kind == "str":
                tgt_off = str_offs[fx.target]
                struct.pack_into(">i", patch_buf, patch_word, tgt_off - abs_word)

    # Update directory entries and patch old code slots for overridden entries
    final_ents: list[tuple[int, str, int]] = []
    seen_patched: set[str] = set()
    for seq, (old_off, name) in enumerate(base_ents):
        if name in patch_entry_offs:
            new_off = patch_entry_offs[name]
            seen_patched.add(name)
            old_end = min(b for b in bounds if b > old_off)
            if base_is_msg.get(old_off) and patch_is_msg.get(name):
                for site in msg_op_word_sites.get(old_off, ()):
                    struct.pack_into(">i", orig_code, site, (new_off - site) & ~3)
            elif not base_is_msg.get(old_off):
                mid_jump = any(old_off < j < old_end for j in incoming_branches)
                if not mid_jump and old_end - old_off >= 8:
                    struct.pack_into(">Ii", orig_code, old_off, 10, new_off - (old_off + 4))
                    for fill in range(old_off + 8, old_end, 4):
                        struct.pack_into(">I", orig_code, fill, 12)
            final_ents.append((new_off, name, seq))
        else:
            final_ents.append((old_off, name, seq))

    seq_base = len(base_ents)
    for name in patch_entry_offs:
        if name not in seen_patched:
            final_ents.append((patch_entry_offs[name], name, seq_base))
            seq_base += 1

    final_ents.sort(key=lambda item: (item[0], item[2]))
    hdr = struct.pack(">III", w0, w1, len(final_ents))
    table = b"".join(
        struct.pack(">I", off) + name.encode("latin1").ljust(16, b"\0")[:16]
        for off, name, _ in final_ents
    )
    out = hdr + table + bytes(orig_code) + bytes(patch_buf)
    if validate:
        rep = validate_script(out)
        if rep["errors"]:
            raise ValueError("injected script failed validation: " + "; ".join(rep["errors"]))
    return out


def inject_file(base_path_or_map: str, patch_path: Path, out_path: Path, data: Path) -> bytes:
    raw = load(base_path_or_map, data)
    out = inject_bytes(raw, patch_path.read_text(encoding="utf-8"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)
    return out


def _main_subcommand(argv: list[str]) -> int:
    sub = argparse.ArgumentParser(prog="sct.py")
    subs = sub.add_subparsers(dest="cmd", required=True)

    for cname in ("assemble", "build"):
        sp = subs.add_parser(cname, help="assemble .sct script text into binary")
        sp.add_argument("source", type=Path, help="input .txt script source")
        sp.add_argument("-o", "--output", type=Path, required=True, help="output .sct binary path")
        sp.add_argument("--no-validate", action="store_true", help="skip post-build validation")

    for cname in ("inject", "patch"):
        sp = subs.add_parser(cname, help="inject/override entries in an existing .sct")
        sp.add_argument("base", help="base .sct path or map id (e.g. 099a)")
        sp.add_argument(
            "patch", type=Path, help="patch .txt source defining added/overridden labels"
        )
        sp.add_argument("-o", "--output", type=Path, required=True, help="output .sct binary path")
        sp.add_argument(
            "--data", type=Path, default=ROOT / "extracted", help="extraction or disc image"
        )
        sp.add_argument("--no-validate", action="store_true", help="skip post-patch validation")

    for cname in ("validate", "check"):
        sp = subs.add_parser(cname, help="validate .sct binary structure without desyncs")
        sp.add_argument("script", help="map id or .sct path")
        sp.add_argument(
            "--data", type=Path, default=ROOT / "extracted", help="extraction or disc image"
        )

    sp_dis = subs.add_parser("disasm", help="disassemble a .sct script")
    sp_dis.add_argument("script", help="map id or .sct path")
    sp_dis.add_argument("entry", nargs="*", help="only these entries")
    sp_dis.add_argument(
        "--data", type=Path, default=ROOT / "extracted", help="extraction or disc image"
    )

    args = sub.parse_args(argv)
    try:
        if args.cmd in ("assemble", "build"):
            out = assemble_text(
                args.source.read_text(encoding="utf-8"), validate=not args.no_validate
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(out)
            _, ents = entries(out)
            print(f"assembled {len(ents)} entries ({len(out)} bytes) -> {args.output}")
            return 0
        if args.cmd in ("inject", "patch"):
            raw = load(args.base, args.data)
            out = inject_bytes(
                raw, args.patch.read_text(encoding="utf-8"), validate=not args.no_validate
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(out)
            _, ents = entries(out)
            print(
                f"injected {args.base} -> {len(ents)} entries ({len(out)} bytes) -> {args.output}"
            )
            return 0
        if args.cmd in ("validate", "check"):
            d = aklz.maybe_decompress(load(args.script, args.data))
            rep = validate_script(d)
            for w in rep["warnings"]:
                print(f"warning: {w}", file=sys.stderr)
            if rep["errors"]:
                for e in rep["errors"]:
                    print(f"error: {e}", file=sys.stderr)
                return 1
            print(
                f"ok: {rep['entries']} entries, {rep['instructions']} insns, "
                f"{rep['strings']} strings, {rep['messages']} messages"
            )
            return 0
        if args.cmd == "disasm":
            d = aklz.maybe_decompress(load(args.script, args.data))
            beside = args.data if args.data.is_dir() else args.data.parent
            names = opcode_names(beside / "sys" / "main.dol")
            for name, off, end, lines in script(d, args.entry, names):
                print(f"==== {name} @{off:05x}..{end:05x}")
                for line in lines:
                    print(line)
            return 0
    except (FileNotFoundError, ValueError, aklz.AklzError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if argv_list and argv_list[0] in (
        "assemble",
        "build",
        "inject",
        "patch",
        "validate",
        "check",
        "disasm",
    ):
        return _main_subcommand(argv_list)

    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog="subcommands: assemble, build, inject, patch, validate, check, disasm",
    )
    p.add_argument("script", nargs="?", help="a map like 103a, or a path to a .sct")
    p.add_argument("entry", nargs="*", help="only these entries")
    p.add_argument(
        "--data",
        type=Path,
        default=ROOT / "extracted",
        help="the extraction (or disc image) a map name is looked up in",
    )
    p.add_argument(
        "--story",
        action="store_true",
        help="print each entry's flags set and maps warped to (story_lines), of "
        "this script or, with none named, of every field script",
    )
    a = p.parse_args(argv_list)
    if a.story and not a.script:
        for line in story_index(a.data):
            print(line)
        return 0
    if not a.script:
        p.error("name a script, or give --story for every one")
    try:
        raw = load(a.script, a.data)
    except (FileNotFoundError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    d = aklz.maybe_decompress(raw)
    if a.story:
        name = Path(a.script).stem.lower().removeprefix("me")
        for line in story_lines(name, d):
            print(line)
        return 0
    beside = a.data if a.data.is_dir() else a.data.parent
    names = opcode_names(beside / "sys" / "main.dol")
    for name, off, end, lines in script(d, a.entry, names):
        print(f"==== {name} @{off:05x}..{end:05x}")
        for line in lines:
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
