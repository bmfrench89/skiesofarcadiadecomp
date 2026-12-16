#!/usr/bin/env python3
"""Boss, enemy, and encounter container compiler & patcher (T5).

Reads, validates, builds, and patches the game's live battle containers:

  - ``/battle/epevent.evp``: 200 x {i32 id, u32 offset} directory,
    256 x 37-byte event battles, and 524-byte enemy/boss records.
  - ``/field/aNNNx_ep.enp``: 84 x {i32 id, u32 offset} directory,
    10-byte random formations, and 524- or 620-byte enemy records (<= 8,192 B).
  - ``/field/aNNNx.ect``: 8 x 132-byte encounter zones (stage, rate,
    32 x {u16 formation_id, u16 weight}).

Inputs on disc may be AKLZ-compressed; outputs are emitted uncompressed in
big-endian format, accepted directly by ``fn_801C65BC`` (akFio raw path).

CLI examples:
    python tools/evp.py inspect extracted/battle/epevent.evp
    python tools/evp.py dump extracted/field/a101b_ep.enp --out a101b.json
    python tools/evp.py build mod_enp.json --out a101b_ep.enp --ect-out a101b.ect
    python tools/evp.py patch boss_delta.json --base extracted --out epevent.evp
"""

from __future__ import annotations

import argparse
import configparser
import csv
import io
import json
import re
import struct
import sys
import tomllib
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from soa import aklz  # noqa: E402
from soa import disc as disc_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Binary format constants (GEAE8P DOL / docs/research/enemy-data.md)
# ---------------------------------------------------------------------------

ENEMY_RECORD_SIZE = 524
ENEMY_RECORD_PADDED_SIZE = 620
ENEMY_TAIL_PAD_BYTES = ENEMY_RECORD_PADDED_SIZE - ENEMY_RECORD_SIZE  # 96 B (16 empty tasks)

EVP_DIR_SLOTS = 200
EVP_DIR_BYTES = EVP_DIR_SLOTS * 8  # 1600
EVP_EVENT_SLOTS = 256
EVP_EVENT_SIZE = 37
EVP_ENEMY_BASE_OFFSET = EVP_DIR_BYTES + EVP_EVENT_SLOTS * EVP_EVENT_SIZE  # 11072 = 0x2B40
EVP_EVENT_FILLER_BYTE = 0xCD
EVP_VOICE_BANK_LIMIT = 248  # 0x802B0830 table has 248 entries (0..247)

ENP_DIR_SLOTS = 84
ENP_DIR_BYTES = ENP_DIR_SLOTS * 8  # 672
ENP_FORMATION_SIZE = 10
ENP_MAX_BYTES = 8192  # static buffer lbl_803036E8 in fn_800C23CC

ECT_ZONE_COUNT = 8
ECT_ENTRIES_PER_ZONE = 32
ECT_ZONE_SIZE = 4 + ECT_ENTRIES_PER_ZONE * 4  # 132
ECT_TOTAL_BYTES = ECT_ZONE_COUNT * ECT_ZONE_SIZE  # 1056

CONTAINER_MAGIC = b"\x00\x00\xff\xff"
EMPTY_SLOT_U8 = 255
EMPTY_PARTY_I8 = -1
MAX_ENEMY_ID = 254
BOSS_ID_START = 128
MAX_FORMATION_ENEMIES = 8
MAX_EVENT_ENEMIES = 7
MAX_PARTY_SLOTS = 4
MAX_DISTINCT_ENEMIES = 4

DROP_SLOT_COUNT = 4
DROP_MAX_PROB = 104  # 0..100 %, 101..104 special, -1 empty, >= 105 crashes

AI_TASK_COUNT = 64
AI_MAX_COND = 69  # 0x802DFB10: 70 conditions (0..69)
AI_MAX_TARGET = 24  # 0x802DFC28: 25 targets (0..24), -1/255 = self
AI_ALWAYS_COND = 30
AI_MAX_SMOVE = 308  # 0x802AD440 entries 36..344 -> S-move 0..308
AI_MAGIC_MIN, AI_MAGIC_MAX = 500, 535
AI_SPECIAL_ACTIONS = (550, 551, 552)  # Attack, Guard, Run

STD_HEADER_SIZE = 16
STD_ROW_SIZE = 24
STD_SMOVE_STATE = 29

DOL_BOSS_RANGE_ADDR = 0x802ACBE0
DOL_SKILL_TABLE_ADDR = 0x802AD440
DOL_SKILL_COUNT = 345
DOL_SKILL_SIZE = 36
SKILL_EFFECT_SUMMON = 43

ELEMENT_NAMES = ("green", "red", "purple", "blue", "yellow", "silver")

# 22 {lo, hi} boss model ranges at 0x802ACBE0 (fn_80008274) -> MG{lo-128:03d}.
BOSS_MODEL_RANGES: tuple[tuple[int, int], ...] = (
    (158, 162),
    (163, 167),
    (168, 172),
    (173, 177),
    (178, 182),
    (183, 187),
    (188, 192),
    (193, 197),
    (198, 202),
    (203, 207),
    (208, 212),
    (213, 217),
    (218, 222),
    (223, 227),
    (228, 232),
    (233, 237),
    (238, 242),
    (243, 246),
    (247, 248),
    (249, 250),
    (251, 252),
    (253, 254),
)

# 21 enemy S-moves with effect 43 (Call Allies / summon) in 0x802AD440 -> summoned enemy id.
SUMMON_SKILLS: dict[int, int] = {
    28: 27,
    29: 31,
    49: 54,
    50: 85,
    62: 12,
    67: 60,
    68: 84,
    69: 107,
    73: 97,
    74: 75,
    78: 93,
    82: 92,
    87: 44,
    88: 21,
    89: 22,
    200: 13,
    201: 96,
    282: 248,
    292: 251,
    298: 254,
    308: 250,
}

STAT_FIELDS = (
    "level",
    "will",
    "vigor",
    "agile",
    "quick",
    "attack",
    "defense",
    "mag_def",
    "hit",
    "dodge",
)

ENEMY_SCALAR_FIELDS = (
    "name",
    "record_size",
    "width",
    "depth",
    "element",
    "flags",
    "counter_pct",
    "exp",
    "gold",
    "max_hp",
    "unk_40",
    "danger",
    "effect",
    "state",
    "state_miss",
    *STAT_FIELDS,
)


class EvpError(ValueError):
    """Raised when container data, spec fields, or validation rules fail."""


class EvpConflictError(EvpError):
    """Raised when multiple deltas modify the same enemy or event ID."""


class EvpWarning(UserWarning):
    """Warning emitted for non-fatal compatibility notes (e.g. event >= 248)."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DropSlot:
    """One of the 4 drop slots at record +114 (tried in order)."""

    prob: int = -1
    amount: int = -1
    item: int = -1

    @property
    def is_empty(self) -> bool:
        return self.prob == -1 and self.amount == -1 and self.item == -1

    def to_dict(self) -> dict[str, int]:
        return {"prob": self.prob, "amount": self.amount, "item": self.item}

    @classmethod
    def from_obj(cls, obj: Any) -> DropSlot:
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, Mapping):
            return cls(
                prob=int(obj.get("prob", -1)),
                amount=int(obj.get("amount", -1)),
                item=int(obj.get("item", -1)),
            )
        if isinstance(obj, (list, tuple)) and len(obj) == 3:
            return cls(int(obj[0]), int(obj[1]), int(obj[2]))
        raise EvpError(f"invalid drop slot: {obj!r}")


@dataclass(frozen=True)
class AiTask:
    """One 6-byte AI task step at record +138."""

    type: int
    id: int
    param: int

    @property
    def is_empty(self) -> bool:
        return self.type == -1

    def format_line(self) -> str:
        """Human-readable representation of one AI step."""
        if self.type == 0:
            return f"branch cond={self.id} -> task={self.param}"
        if self.type == 1:
            return f"action id={self.id} target={self.param}"
        return f"empty ({self.type}, {self.id}, {self.param})"

    def to_dict(self) -> dict[str, Any]:
        if self.type == 0:
            return {"type": "branch", "condition": self.id, "target_task": self.param}
        if self.type == 1:
            return {"type": "action", "action": self.id, "target": self.param}
        return {"type": self.type, "id": self.id, "param": self.param}

    @classmethod
    def from_obj(cls, obj: Any) -> AiTask:
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, str):
            return cls._parse_line(obj)
        if isinstance(obj, Mapping):
            raw_type = obj.get("type")
            if raw_type in ("branch", 0):
                cond = obj.get("condition", obj.get("id"))
                target_task = obj.get("target_task", obj.get("param"))
                if cond is None or target_task is None:
                    raise EvpError(f"branch task missing condition/target_task: {obj!r}")
                return cls(0, int(cond), int(target_task))
            if raw_type in ("action", 1):
                action = obj.get("action", obj.get("id"))
                target = obj.get("target", obj.get("param", -1))
                if action is None:
                    raise EvpError(f"action task missing action/id: {obj!r}")
                t_val = int(target)
                if t_val == 255:
                    t_val = -1
                return cls(1, int(action), t_val)
            if raw_type in ("empty", -1):
                return cls(-1, int(obj.get("id", -1)), int(obj.get("param", -1)))
            raise EvpError(f"invalid AI task type {raw_type!r}: {obj!r}")
        if isinstance(obj, (list, tuple)) and len(obj) == 3:
            tp, aid, prm = int(obj[0]), int(obj[1]), int(obj[2])
            if tp == 1 and prm == 255:
                prm = -1
            return cls(tp, aid, prm)
        raise EvpError(f"invalid AI task: {obj!r}")

    @classmethod
    def _parse_line(cls, text: str) -> AiTask:
        toks = text.strip().replace("->", " ").replace("=", " ").replace("@", " ").split()
        if not toks:
            raise EvpError("empty AI task line")
        head = toks[0].lower()
        if head in ("branch", "if"):
            # Accepts "branch cond=1 -> task=3" or "branch 1 3"
            nums = [int(t) for t in toks[1:] if t.lstrip("-").isdigit()]
            if len(nums) != 2:
                raise EvpError(f"cannot parse branch AI line: {text!r}")
            return cls(0, nums[0], nums[1])
        if head in ("action", "act"):
            # Accepts "action id=550 target=12" or "action 550 -1"
            nums = [int(t) for t in toks[1:] if t.lstrip("-").isdigit()]
            if len(nums) == 1:
                return cls(1, nums[0], -1)
            if len(nums) == 2:
                prm = -1 if nums[1] == 255 else nums[1]
                return cls(1, nums[0], prm)
            raise EvpError(f"cannot parse action AI line: {text!r}")
        if head == "empty":
            return cls(-1, -1, -1)
        raise EvpError(f"unknown AI line syntax: {text!r}")


@dataclass
class EnemyRecord:
    """524-byte (or 620-byte padded) enemy/boss record."""

    id: int
    name: str = ""
    name_hex: str | None = None
    width: int = 1
    depth: int = 1
    element: int = 0
    flags: int = 0x0FC7
    counter_pct: int = 0
    exp: int = 0
    gold: int = 0
    max_hp: int = 100
    unk_40: float = 18.0
    elements: list[int] = field(default_factory=lambda: [10] * 6)
    states: list[int] = field(default_factory=lambda: [100] * 15)
    danger: int = 0
    effect: int = -1
    state: int = 0
    state_miss: int = 0
    level: int = 1
    will: int = 0
    vigor: int = 0
    agile: int = 0
    quick: int = 10
    attack: int = 10
    defense: int = 10
    mag_def: int = 10
    hit: int = 100
    dodge: int = 0
    drops: list[DropSlot] = field(default_factory=list)
    ai: list[AiTask] = field(default_factory=list)
    record_size: int = ENEMY_RECORD_SIZE

    @property
    def is_boss(self) -> bool:
        return self.id >= BOSS_ID_START

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
        }
        if self.name_hex is not None:
            out["name_hex"] = self.name_hex
        out.update(
            {
                "record_size": self.record_size,
                "width": self.width,
                "depth": self.depth,
                "element": self.element,
                "flags": self.flags,
                "counter_pct": self.counter_pct,
                "exp": self.exp,
                "gold": self.gold,
                "max_hp": self.max_hp,
                "unk_40": self.unk_40,
                "elements": list(self.elements),
                "states": list(self.states),
                "danger": self.danger,
                "effect": self.effect,
                "state": self.state,
                "state_miss": self.state_miss,
                "level": self.level,
                "will": self.will,
                "vigor": self.vigor,
                "agile": self.agile,
                "quick": self.quick,
                "attack": self.attack,
                "defense": self.defense,
                "mag_def": self.mag_def,
                "hit": self.hit,
                "dodge": self.dodge,
                "drops": [d.to_dict() for d in self.drops],
                "ai": [t.to_dict() for t in self.ai],
            }
        )
        return out


@dataclass(frozen=True)
class Placement:
    """Party or enemy grid placement {id, x, z} in a 37-byte event record."""

    id: int
    x: int
    z: int

    def to_dict(self) -> dict[str, int]:
        return {"id": self.id, "x": self.x, "z": self.z}

    @classmethod
    def from_obj(cls, obj: Any) -> Placement:
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, Mapping):
            pid = obj.get("id", obj.get("char", obj.get("enemy")))
            if pid is None:
                raise EvpError(f"placement missing id: {obj!r}")
            return cls(int(pid), int(obj.get("x", 0)), int(obj.get("z", 0)))
        if isinstance(obj, (list, tuple)) and len(obj) == 3:
            return cls(int(obj[0]), int(obj[1]), int(obj[2]))
        raise EvpError(f"invalid placement: {obj!r}")


@dataclass
class EventBattle:
    """37-byte event battle record in ``epevent.evp``."""

    id: int
    magic_exp: int = 0
    party: list[Placement] = field(default_factory=list)
    enemies: list[Placement] = field(default_factory=list)
    initiative: int = 100
    defeat_rule: int = 0
    escape_rule: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "magic_exp": self.magic_exp,
            "party": [p.to_dict() for p in self.party],
            "enemies": [e.to_dict() for e in self.enemies],
            "initiative": self.initiative,
            "defeat_rule": self.defeat_rule,
            "escape_rule": self.escape_rule,
        }


@dataclass
class EnpFormation:
    """10-byte random battle formation in an ``.enp`` container."""

    id: int
    initiative: int = 14
    magic_exp: int = 1
    enemies: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "initiative": self.initiative,
            "magic_exp": self.magic_exp,
            "enemies": list(self.enemies),
        }


@dataclass(frozen=True)
class EctEntry:
    """4-byte {u16 formation, u16 weight} entry inside an ``.ect`` zone."""

    formation: int
    weight: int

    def to_dict(self) -> dict[str, int]:
        return {"formation": self.formation, "weight": self.weight}

    @classmethod
    def from_obj(cls, obj: Any) -> EctEntry:
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, Mapping):
            return cls(int(obj["formation"]), int(obj["weight"]))
        if isinstance(obj, (list, tuple)) and len(obj) == 2:
            return cls(int(obj[0]), int(obj[1]))
        raise EvpError(f"invalid .ect entry: {obj!r}")


@dataclass
class EctZone:
    """132-byte encounter zone in an ``.ect`` table (zone 1..8)."""

    zone: int
    stage: int = 0
    rate: int = 0
    entries: list[EctEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "zone": self.zone,
            "stage": self.stage,
            "rate": self.rate,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass
class EvpContainer:
    """Decoded ``epevent.evp`` container."""

    enemies: dict[int, EnemyRecord] = field(default_factory=dict)
    events: dict[int, EventBattle] = field(default_factory=dict)
    kind: str = "evp"


@dataclass
class EnpContainer:
    """Decoded ``aNNNx_ep.enp`` container."""

    enemies: dict[int, EnemyRecord] = field(default_factory=dict)
    formations: list[EnpFormation] = field(default_factory=list)
    record_size: int = ENEMY_RECORD_SIZE
    kind: str = "enp"


@dataclass
class EctContainer:
    """Decoded ``aNNNx.ect`` 8-zone encounter table."""

    zones: list[EctZone] = field(default_factory=list)
    kind: str = "ect"


# ---------------------------------------------------------------------------
# Model / STD / DOL helpers
# ---------------------------------------------------------------------------


def read_boss_ranges_from_dol(dol_bytes: bytes) -> tuple[tuple[int, int], ...]:
    """Read the 22 {u16 lo, u16 hi} boss model ranges from ``0x802ACBE0``."""
    from soa import dol as dol_mod

    dol = dol_mod.parse(dol_bytes)
    ranges = []
    for i in range(32):
        lo, hi = struct.unpack_from(">HH", dol.read(DOL_BOSS_RANGE_ADDR + i * 4, 4))
        ranges.append((lo, hi))
        if hi >= MAX_ENEMY_ID or lo == 0:
            break
    return tuple(ranges)


def read_summon_skills_from_dol(dol_bytes: bytes) -> dict[int, int]:
    """Read effect-43 summon S-moves and their enemy IDs from ``0x802AD440``."""
    from soa import dol as dol_mod

    dol = dol_mod.parse(dol_bytes)
    summons: dict[int, int] = {}
    for idx in range(36, DOL_SKILL_COUNT):
        rec = dol.read(DOL_SKILL_TABLE_ADDR + idx * DOL_SKILL_SIZE, DOL_SKILL_SIZE)
        if rec[22] == SKILL_EFFECT_SUMMON:
            summons[idx - 36] = struct.unpack_from(">H", rec, 24)[0]
    return summons


def std_filename_for_id(
    enemy_id: int, ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES
) -> str:
    """Return the 3-digit ``.std`` filename matching ``fn_8002F80C`` / ``fn_80008274``."""
    if not 0 <= enemy_id <= MAX_ENEMY_ID:
        raise EvpError(f"enemy id {enemy_id} out of range 0..{MAX_ENEMY_ID}")
    if enemy_id < BOSS_ID_START:
        return f"mb{enemy_id:03d}.std"
    if enemy_id <= 157:
        return f"mg{enemy_id - BOSS_ID_START:03d}.std"
    for lo, hi in ranges:
        if lo <= enemy_id <= hi:
            return f"mg{lo - BOSS_ID_START:03d}.std"
    return f"mg{enemy_id - BOSS_ID_START:03d}.std"


def parse_std_smoves(data: bytes) -> set[int]:
    """Extract supported S-move IDs (state == 29, s16 param @ +12) from a 3-digit ``.STD``."""
    raw = aklz.maybe_decompress(data)
    if len(raw) < STD_HEADER_SIZE:
        raise EvpError(f"STD file too short ({len(raw)} bytes)")
    body_len = len(raw) - STD_HEADER_SIZE
    if body_len % STD_ROW_SIZE != 0:
        raise EvpError(f"STD body length {body_len} is not a multiple of {STD_ROW_SIZE}")
    n_rows = body_len // STD_ROW_SIZE
    smoves: set[int] = set()
    for i in range(n_rows):
        off = STD_HEADER_SIZE + i * STD_ROW_SIZE
        state = struct.unpack_from(">h", raw, off)[0]
        param = struct.unpack_from(">h", raw, off + 12)[0]
        if state == STD_SMOVE_STATE and param >= 0:
            smoves.add(param)
    return smoves


def _find_case_insensitive_file(directory: Path, filename: str) -> Path | None:
    direct = directory / filename
    if direct.is_file():
        return direct
    want = filename.lower()
    if directory.is_dir():
        for entry in directory.iterdir():
            if entry.is_file() and entry.name.lower() == want:
                return entry
    return None


def load_std_smoves_for_id(
    enemy_id: int,
    *,
    bchara_dir: Path | None = None,
    disc: Any = None,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
) -> set[int] | None:
    """Load supported S-moves for ``enemy_id`` from ``bchara_dir`` or ``disc``, or None."""
    filename = std_filename_for_id(enemy_id, ranges)
    if bchara_dir is not None:
        path = _find_case_insensitive_file(bchara_dir, filename)
        if path is None:
            raise EvpError(f"missing model STD file {filename} for enemy id {enemy_id}")
        return parse_std_smoves(path.read_bytes())
    if disc is not None:
        try:
            data = disc.read_path(f"bchara/{filename}")
        except FileNotFoundError as exc:
            raise EvpError(
                f"missing model STD file bchara/{filename} for enemy id {enemy_id}"
            ) from exc
        return parse_std_smoves(data)
    return None


# ---------------------------------------------------------------------------
# Binary parsing & packing
# ---------------------------------------------------------------------------


def _decode_enemy_name(raw_21: bytes) -> tuple[str, str | None]:
    if b"\x00" in raw_21:
        nul = raw_21.index(b"\x00")
        head = raw_21[:nul]
        tail_ok = all(b == 0xFF for b in raw_21[nul + 1 :])
        if tail_ok:
            try:
                text = head.decode("cp932")
                if text.encode("cp932") == head:
                    return text, None
            except UnicodeDecodeError:
                pass
    return raw_21.split(b"\x00", 1)[0].decode("cp932", errors="replace"), raw_21.hex()


def _encode_enemy_name(name: str, name_hex: str | None = None) -> bytes:
    if name_hex is not None:
        raw = bytes.fromhex(name_hex)
        if len(raw) != 21:
            raise EvpError(f"name_hex must decode to 21 bytes, got {len(raw)}")
        return raw
    try:
        encoded = name.encode("cp932")
    except UnicodeEncodeError as exc:
        raise EvpError(f"enemy name {name!r} is not Shift-JIS encodable: {exc}") from exc
    if len(encoded) > 20:
        raise EvpError(f"enemy name {name!r} exceeds 20 Shift-JIS bytes ({len(encoded)})")
    return (encoded + b"\x00").ljust(21, b"\xff")


def parse_enemy_record(data: bytes, enemy_id: int, record_size: int | None = None) -> EnemyRecord:
    """Parse one 524-byte or 620-byte enemy record."""
    if (
        len(data) not in (ENEMY_RECORD_SIZE, ENEMY_RECORD_PADDED_SIZE)
        and record_size is None
        and len(data) < ENEMY_RECORD_SIZE
    ):
        raise EvpError(f"enemy {enemy_id}: record too small ({len(data)} bytes)")
    rec_sz = record_size if record_size is not None else len(data)
    if rec_sz not in (ENEMY_RECORD_SIZE, ENEMY_RECORD_PADDED_SIZE):
        raise EvpError(f"enemy {enemy_id}: unsupported record size {rec_sz}")

    name, name_hex = _decode_enemy_name(data[0:21])
    width, depth, element = struct.unpack_from(">bbb", data, 21)
    flags, counter_pct, exp, gold = struct.unpack_from(">hhHH", data, 26)
    max_hp, unk_40 = struct.unpack_from(">if", data, 36)
    elements = list(struct.unpack_from(">6h", data, 44))
    states = list(struct.unpack_from(">15h", data, 56))
    danger = struct.unpack_from(">h", data, 86)[0]
    effect, state, state_miss = struct.unpack_from(">bbb", data, 88)
    stat_vals = struct.unpack_from(">10h", data, 92)

    raw_drops = [DropSlot(*struct.unpack_from(">hhh", data, 114 + k * 6)) for k in range(4)]
    drops = list(raw_drops)
    while drops and drops[-1].is_empty:
        drops.pop()

    raw_ai = [AiTask(*struct.unpack_from(">hhh", data, 138 + t * 6)) for t in range(AI_TASK_COUNT)]
    ai = list(raw_ai)
    while ai and ai[-1].is_empty:
        ai.pop()

    return EnemyRecord(
        id=enemy_id,
        name=name,
        name_hex=name_hex,
        width=width,
        depth=depth,
        element=element,
        flags=flags,
        counter_pct=counter_pct,
        exp=exp,
        gold=gold,
        max_hp=max_hp,
        unk_40=unk_40,
        elements=elements,
        states=states,
        danger=danger,
        effect=effect,
        state=state,
        state_miss=state_miss,
        level=stat_vals[0],
        will=stat_vals[1],
        vigor=stat_vals[2],
        agile=stat_vals[3],
        quick=stat_vals[4],
        attack=stat_vals[5],
        defense=stat_vals[6],
        mag_def=stat_vals[7],
        hit=stat_vals[8],
        dodge=stat_vals[9],
        drops=drops,
        ai=ai,
        record_size=rec_sz,
    )


def _check_int(name: str, val: int, lo: int, hi: int) -> int:
    if not lo <= val <= hi:
        raise EvpError(f"{name}={val} out of range {lo}..{hi}")
    return val


def pack_enemy_record(rec: EnemyRecord) -> bytes:
    """Serialize an EnemyRecord to 524 or 620 big-endian bytes."""
    if rec.record_size not in (ENEMY_RECORD_SIZE, ENEMY_RECORD_PADDED_SIZE):
        raise EvpError(f"enemy {rec.id}: invalid record_size {rec.record_size}")
    if len(rec.elements) != 6:
        raise EvpError(f"enemy {rec.id}: expected 6 element resistances, got {len(rec.elements)}")
    if len(rec.states) != 15:
        raise EvpError(f"enemy {rec.id}: expected 15 status resistances, got {len(rec.states)}")
    if len(rec.drops) > DROP_SLOT_COUNT:
        raise EvpError(f"enemy {rec.id}: at most {DROP_SLOT_COUNT} drop slots allowed")
    if len(rec.ai) > AI_TASK_COUNT:
        raise EvpError(f"enemy {rec.id}: at most {AI_TASK_COUNT} AI tasks allowed")

    buf = bytearray(b"\xff" * rec.record_size)
    buf[0:21] = _encode_enemy_name(rec.name, rec.name_hex)
    struct.pack_into(
        ">bbb",
        buf,
        21,
        _check_int("width", rec.width, -128, 127),
        _check_int("depth", rec.depth, -128, 127),
        _check_int("element", rec.element, -128, 127),
    )
    # +24..25 remain 0xFFFF padding
    struct.pack_into(
        ">hhHH",
        buf,
        26,
        _check_int("flags", rec.flags, -32768, 32767),
        _check_int("counter_pct", rec.counter_pct, -32768, 32767),
        _check_int("exp", rec.exp, 0, 65535),
        _check_int("gold", rec.gold, 0, 65535),
    )
    # +34..35 remain 0xFFFF padding
    struct.pack_into(
        ">if",
        buf,
        36,
        _check_int("max_hp", rec.max_hp, -0x80000000, 0x7FFFFFFF),
        float(rec.unk_40),
    )
    struct.pack_into(
        ">6h", buf, 44, *(_check_int("element_res", x, -32768, 32767) for x in rec.elements)
    )
    struct.pack_into(
        ">15h", buf, 56, *(_check_int("state_res", x, -32768, 32767) for x in rec.states)
    )
    struct.pack_into(">h", buf, 86, _check_int("danger", rec.danger, -32768, 32767))
    struct.pack_into(
        ">bbb",
        buf,
        88,
        _check_int("effect", rec.effect, -128, 127),
        _check_int("state", rec.state, -128, 127),
        _check_int("state_miss", rec.state_miss, -128, 127),
    )
    # +91 remains 0xFF padding
    stats = [getattr(rec, f) for f in STAT_FIELDS]
    struct.pack_into(">10h", buf, 92, *(_check_int("stat", x, -32768, 32767) for x in stats))
    # +112..113 remain 0xFFFF padding

    for k in range(DROP_SLOT_COUNT):
        d = rec.drops[k] if k < len(rec.drops) else DropSlot(-1, -1, -1)
        struct.pack_into(
            ">hhh",
            buf,
            114 + k * 6,
            _check_int("drop.prob", d.prob, -32768, 32767),
            _check_int("drop.amount", d.amount, -32768, 32767),
            _check_int("drop.item", d.item, -32768, 32767),
        )

    for t in range(AI_TASK_COUNT):
        task = rec.ai[t] if t < len(rec.ai) else AiTask(-1, -1, -1)
        struct.pack_into(
            ">hhh",
            buf,
            138 + t * 6,
            _check_int("ai.type", task.type, -32768, 32767),
            _check_int("ai.id", task.id, -32768, 32767),
            _check_int("ai.param", task.param, -32768, 32767),
        )

    struct.pack_into(">h", buf, 522, -1)
    return bytes(buf)


def parse_event_battle(data: bytes, event_id: int) -> EventBattle | None:
    """Parse one 37-byte event record, returning None if it is 0xCD filler."""
    if len(data) != EVP_EVENT_SIZE:
        raise EvpError(f"event {event_id}: expected {EVP_EVENT_SIZE} bytes, got {len(data)}")
    if data == bytes([EVP_EVENT_FILLER_BYTE]) * EVP_EVENT_SIZE:
        return None
    magic_exp = data[0]
    party = [
        Placement(*struct.unpack_from(">bbb", data, 1 + i * 3)) for i in range(MAX_PARTY_SLOTS)
    ]
    while party and party[-1].id == EMPTY_PARTY_I8:
        party.pop()
    enemies = [
        Placement(*struct.unpack_from(">Bbb", data, 13 + i * 3)) for i in range(MAX_EVENT_ENEMIES)
    ]
    while enemies and enemies[-1].id == EMPTY_SLOT_U8:
        enemies.pop()
    initiative, defeat_rule, escape_rule = struct.unpack_from(">Bbb", data, 34)
    return EventBattle(
        id=event_id,
        magic_exp=magic_exp,
        party=party,
        enemies=enemies,
        initiative=initiative,
        defeat_rule=defeat_rule,
        escape_rule=escape_rule,
    )


def pack_event_battle(ev: EventBattle) -> bytes:
    """Serialize one EventBattle to 37 big-endian bytes."""
    if len(ev.party) > MAX_PARTY_SLOTS:
        raise EvpError(f"event {ev.id}: at most {MAX_PARTY_SLOTS} party slots allowed")
    if len(ev.enemies) > MAX_EVENT_ENEMIES:
        raise EvpError(
            f"event {ev.id} has {len(ev.enemies)} enemies, maximum is {MAX_EVENT_ENEMIES} "
            "(an 8th overlaps initiative/defeat/escape)"
        )
    buf = bytearray(EVP_EVENT_SIZE)
    buf[0] = _check_int("magic_exp", ev.magic_exp, 0, 255)
    for i in range(MAX_PARTY_SLOTS):
        p = ev.party[i] if i < len(ev.party) else Placement(EMPTY_PARTY_I8, -1, -1)
        struct.pack_into(
            ">bbb",
            buf,
            1 + i * 3,
            _check_int("party.id", p.id, -128, 127),
            _check_int("party.x", p.x, -128, 127),
            _check_int("party.z", p.z, -128, 127),
        )
    for i in range(MAX_EVENT_ENEMIES):
        e = ev.enemies[i] if i < len(ev.enemies) else Placement(EMPTY_SLOT_U8, -1, -1)
        struct.pack_into(
            ">Bbb",
            buf,
            13 + i * 3,
            _check_int("enemy.id", e.id, 0, 255),
            _check_int("enemy.x", e.x, -128, 127),
            _check_int("enemy.z", e.z, -128, 127),
        )
    struct.pack_into(
        ">Bbb",
        buf,
        34,
        _check_int("initiative", ev.initiative, 0, 255),
        _check_int("defeat_rule", ev.defeat_rule, -128, 127),
        _check_int("escape_rule", ev.escape_rule, -128, 127),
    )
    return bytes(buf)


def parse_evp(data: bytes) -> EvpContainer:
    """Decode an ``epevent.evp`` binary (transparently AKLZ-decompressing if needed)."""
    raw = aklz.maybe_decompress(data)
    if len(raw) < EVP_ENEMY_BASE_OFFSET:
        raise EvpError(f"evp too short ({len(raw)} < {EVP_ENEMY_BASE_OFFSET})")

    used_dir: list[tuple[int, int]] = []
    for slot in range(EVP_DIR_SLOTS):
        eid, off = struct.unpack_from(">iI", raw, slot * 8)
        if eid != -1:
            used_dir.append((eid, off))

    sorted_offs = sorted(off for _, off in used_dir)
    size_by_off: dict[int, int] = {}
    for i, off in enumerate(sorted_offs):
        nxt = sorted_offs[i + 1] if i + 1 < len(sorted_offs) else len(raw)
        size_by_off[off] = nxt - off

    enemies: dict[int, EnemyRecord] = {}
    for eid, off in used_dir:
        sz = size_by_off[off]
        if off + sz > len(raw):
            raise EvpError(f"evp enemy {eid} offset {off:#x}+{sz} past EOF")
        enemies[eid] = parse_enemy_record(raw[off : off + sz], eid, record_size=sz)

    events: dict[int, EventBattle] = {}
    for ev_id in range(EVP_EVENT_SLOTS):
        start = EVP_DIR_BYTES + ev_id * EVP_EVENT_SIZE
        parsed = parse_event_battle(raw[start : start + EVP_EVENT_SIZE], ev_id)
        if parsed is not None:
            events[ev_id] = parsed

    return EvpContainer(enemies=enemies, events=events)


def pack_evp(evp: EvpContainer) -> bytes:
    """Serialize a validated EvpContainer to uncompressed big-endian ``.evp`` bytes."""
    dir_buf = bytearray(b"\xff" * EVP_DIR_BYTES)
    events_buf = bytearray(bytes([EVP_EVENT_FILLER_BYTE]) * (EVP_EVENT_SLOTS * EVP_EVENT_SIZE))
    enemies_buf = bytearray()

    cursor = EVP_ENEMY_BASE_OFFSET
    for slot, (eid, rec) in enumerate(evp.enemies.items()):
        packed_rec = pack_enemy_record(rec)
        struct.pack_into(">iI", dir_buf, slot * 8, eid, cursor)
        enemies_buf += packed_rec
        cursor += len(packed_rec)

    for ev_id, ev in evp.events.items():
        off = ev_id * EVP_EVENT_SIZE
        events_buf[off : off + EVP_EVENT_SIZE] = pack_event_battle(ev)

    return bytes(dir_buf + events_buf + enemies_buf)


def parse_enp(data: bytes) -> EnpContainer:
    """Decode a single ``aNNNx_ep.enp`` binary (transparently AKLZ-decompressing)."""
    raw = aklz.maybe_decompress(data)
    if raw[:4] == CONTAINER_MAGIC:
        raise EvpError("multi-segment container (use parse_enp_archive for a099a_ep.enp)")
    if len(raw) < ENP_DIR_BYTES:
        raise EvpError(f"enp too short ({len(raw)} < {ENP_DIR_BYTES})")

    used_dir: list[tuple[int, int]] = []
    for slot in range(ENP_DIR_SLOTS):
        eid, off = struct.unpack_from(">iI", raw, slot * 8)
        if eid != -1:
            used_dir.append((eid, off))

    sorted_offs = sorted(off for _, off in used_dir)
    first_enemy_off = sorted_offs[0] if sorted_offs else len(raw)

    form_bytes = first_enemy_off - ENP_DIR_BYTES
    if form_bytes < 0 or form_bytes % ENP_FORMATION_SIZE != 0:
        raise EvpError(f"enp formation section size {form_bytes} is not a multiple of 10")
    n_forms = form_bytes // ENP_FORMATION_SIZE

    formations: list[EnpFormation] = []
    for fid in range(n_forms):
        off = ENP_DIR_BYTES + fid * ENP_FORMATION_SIZE
        init = raw[off]
        mag = raw[off + 1]
        slots = [b for b in raw[off + 2 : off + 10] if b != EMPTY_SLOT_U8]
        formations.append(EnpFormation(id=fid, initiative=init, magic_exp=mag, enemies=slots))

    size_by_off: dict[int, int] = {}
    for i, off in enumerate(sorted_offs):
        nxt = sorted_offs[i + 1] if i + 1 < len(sorted_offs) else len(raw)
        size_by_off[off] = nxt - off

    enemies: dict[int, EnemyRecord] = {}
    rec_size = ENEMY_RECORD_SIZE
    for eid, off in used_dir:
        sz = size_by_off[off]
        rec_size = sz
        enemies[eid] = parse_enemy_record(raw[off : off + sz], eid, record_size=sz)

    return EnpContainer(enemies=enemies, formations=formations, record_size=rec_size)


def pack_enp(enp: EnpContainer) -> bytes:
    """Serialize a validated EnpContainer to uncompressed big-endian ``.enp`` bytes."""
    dir_buf = bytearray(b"\xff" * ENP_DIR_BYTES)
    form_buf = bytearray()
    for fm in enp.formations:
        if len(fm.enemies) > MAX_FORMATION_ENEMIES:
            raise EvpError(
                f"formation {fm.id}: at most {MAX_FORMATION_ENEMIES} enemies allowed, "
                f"got {len(fm.enemies)}"
            )
        row = bytearray([EMPTY_SLOT_U8] * ENP_FORMATION_SIZE)
        row[0] = _check_int("formation.initiative", fm.initiative, 0, 255)
        row[1] = _check_int("formation.magic_exp", fm.magic_exp, 0, 255)
        for idx, eid in enumerate(fm.enemies):
            row[2 + idx] = _check_int("formation.enemy", eid, 0, MAX_ENEMY_ID)
        form_buf += row

    enemies_buf = bytearray()
    cursor = ENP_DIR_BYTES + len(form_buf)
    for slot, (eid, rec) in enumerate(enp.enemies.items()):
        packed_rec = pack_enemy_record(rec)
        struct.pack_into(">iI", dir_buf, slot * 8, eid, cursor)
        enemies_buf += packed_rec
        cursor += len(packed_rec)

    return bytes(dir_buf + form_buf + enemies_buf)


def parse_ect(data: bytes) -> EctContainer:
    """Decode an 8-zone ``.ect`` encounter table (transparently AKLZ-decompressing)."""
    raw = aklz.maybe_decompress(data)
    if raw[:4] == CONTAINER_MAGIC:
        raise EvpError("multi-segment container (use parse_ect_archive for a099a.ect)")
    if len(raw) != ECT_TOTAL_BYTES:
        raise EvpError(f"ect must be {ECT_TOTAL_BYTES} bytes, got {len(raw)}")

    zones: list[EctZone] = []
    for z in range(ECT_ZONE_COUNT):
        base = z * ECT_ZONE_SIZE
        stage, rate = struct.unpack_from(">HH", raw, base)
        entries: list[EctEntry] = []
        for k in range(ECT_ENTRIES_PER_ZONE):
            fid, w = struct.unpack_from(">HH", raw, base + 4 + k * 4)
            if w > 0:
                entries.append(EctEntry(formation=fid, weight=w))
        zones.append(EctZone(zone=z + 1, stage=stage, rate=rate, entries=entries))
    return EctContainer(zones=zones)


def pack_ect(ect: EctContainer) -> bytes:
    """Serialize an EctContainer to 1,056 uncompressed big-endian bytes."""
    if len(ect.zones) != ECT_ZONE_COUNT:
        raise EvpError(f"ect must have {ECT_ZONE_COUNT} zones, got {len(ect.zones)}")
    buf = bytearray(ECT_TOTAL_BYTES)
    for z_idx, zone in enumerate(ect.zones):
        base = z_idx * ECT_ZONE_SIZE
        struct.pack_into(
            ">HH",
            buf,
            base,
            _check_int("ect.stage", zone.stage, 0, 65535),
            _check_int("ect.rate", zone.rate, 0, 65535),
        )
        # Retail .ect files populate inactive slots with (slot_index, 0) unless
        # explicitly filled; preserve explicit formation IDs when <= 32 entries.
        slot_pairs = [(k, 0) for k in range(ECT_ENTRIES_PER_ZONE)]
        if len(zone.entries) > ECT_ENTRIES_PER_ZONE:
            raise EvpError(f"zone {zone.zone}: at most {ECT_ENTRIES_PER_ZONE} entries")
        # If entries already occupy matching slot indices (e.g. from parse_ect), keep
        # them there when non-colliding, otherwise pack sequentially from slot 0.
        can_place_by_fid = all(
            0 <= e.formation < ECT_ENTRIES_PER_ZONE for e in zone.entries
        ) and len({e.formation for e in zone.entries}) == len(zone.entries)
        if can_place_by_fid:
            for e in zone.entries:
                slot_pairs[e.formation] = (e.formation, e.weight)
        else:
            for k, e in enumerate(zone.entries):
                slot_pairs[k] = (e.formation, e.weight)
        for k, (fid, w) in enumerate(slot_pairs):
            struct.pack_into(
                ">HH",
                buf,
                base + 4 + k * 4,
                _check_int("ect.formation", fid, 0, 65535),
                _check_int("ect.weight", w, 0, 65535),
            )
    return bytes(buf)


def _unpack_archive_entries(raw: bytes) -> list[tuple[str, bytes]]:
    if raw[:4] != CONTAINER_MAGIC:
        raise EvpError("not a multi-segment container (missing 00 00 FF FF magic)")
    count, _ = struct.unpack_from(">HH", raw, 4)
    out: list[tuple[str, bytes]] = []
    for i in range(count):
        base = 8 + i * 32
        name = raw[base : base + 20].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        off, size, _ = struct.unpack_from(">IIi", raw, base + 20)
        out.append((name, raw[off : off + size]))
    return out


def parse_enp_archive(data: bytes) -> dict[str, EnpContainer]:
    """Decode a multi-segment ``.enp`` container such as ``a099a_ep.enp``."""
    raw = aklz.maybe_decompress(data)
    return {name: parse_enp(chunk) for name, chunk in _unpack_archive_entries(raw)}


def parse_ect_archive(data: bytes) -> dict[str, EctContainer]:
    """Decode a multi-segment ``.ect`` container such as ``a099a.ect``."""
    raw = aklz.maybe_decompress(data)
    return {name: parse_ect(chunk) for name, chunk in _unpack_archive_entries(raw)}


# ---------------------------------------------------------------------------
# Validation rules (PLAN-GAMEPLAY-MODS.md T5)
# ---------------------------------------------------------------------------


def _is_valid_action(action_id: int) -> bool:
    return (
        (0 <= action_id <= AI_MAX_SMOVE)
        or (AI_MAGIC_MIN <= action_id <= AI_MAGIC_MAX)
        or action_id in AI_SPECIAL_ACTIONS
    )


def validate_ai(tasks: Sequence[AiTask], enemy_id: int | None = None) -> None:
    """Validate AI tasks and prove every reachable path ends in an action."""
    prefix = f"enemy {enemy_id}: " if enemy_id is not None else ""
    if len(tasks) > AI_TASK_COUNT:
        raise EvpError(f"{prefix}AI has {len(tasks)} tasks, max {AI_TASK_COUNT}")

    padded = list(tasks) + [AiTask(-1, -1, -1)] * (AI_TASK_COUNT - len(tasks))

    for idx, task in enumerate(tasks):
        if task.type == 0:
            if not 0 <= task.id <= AI_MAX_COND:
                raise EvpError(
                    f"{prefix}AI task {idx + 1} has invalid condition {task.id} (0..{AI_MAX_COND})"
                )
            if not 1 <= task.param <= AI_TASK_COUNT:
                raise EvpError(
                    f"{prefix}AI task {idx + 1} branch target {task.param} outside 1..{AI_TASK_COUNT}"
                )
        elif task.type == 1:
            if not _is_valid_action(task.id):
                raise EvpError(
                    f"{prefix}AI task {idx + 1} has invalid action id {task.id} "
                    f"(0..{AI_MAX_SMOVE}, {AI_MAGIC_MIN}..{AI_MAGIC_MAX}, or {AI_SPECIAL_ACTIONS})"
                )
            if task.param != -1 and not 0 <= task.param <= AI_MAX_TARGET:
                raise EvpError(
                    f"{prefix}AI task {idx + 1} has invalid target {task.param} "
                    f"(-1/255 or 0..{AI_MAX_TARGET})"
                )
        elif task.type == -1:
            continue
        else:
            raise EvpError(f"{prefix}AI task {idx + 1} has invalid type {task.type}")

    memo_safe: set[int] = set()

    def dfs(idx: int, path: frozenset[int]) -> None:
        if idx < 0 or idx >= AI_TASK_COUNT:
            raise EvpError(f"{prefix}AI path runs off end of 64-task table to task {idx + 1}")
        if idx in memo_safe:
            return
        if idx in path:
            raise EvpError(f"{prefix}AI path enters branch cycle at task {idx + 1} with no action")
        task = padded[idx]
        if task.type == -1:
            raise EvpError(
                f"{prefix}AI path reaches empty sentinel at task {idx + 1} without an action"
            )
        if task.type == 1:
            memo_safe.add(idx)
            return
        next_path = path | {idx}
        # Branch true target (1-based param -> 0-based index)
        dfs(task.param - 1, next_path)
        # Condition 30 ("Always") unconditionally jumps, so its fallthrough is unreachable.
        if task.id != AI_ALWAYS_COND:
            dfs(idx + 1, next_path)
        memo_safe.add(idx)

    dfs(0, frozenset())


def validate_enemy(
    rec: EnemyRecord,
    *,
    container_ids: set[int],
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    supported_smoves: set[int] | None = None,
    std_name: str | None = None,
) -> None:
    """Validate one EnemyRecord: ID, drops, AI reachability, summons, and STD S-moves."""
    if not 0 <= rec.id <= MAX_ENEMY_ID:
        raise EvpError(f"enemy id {rec.id} out of range 0..{MAX_ENEMY_ID}")
    for k, d in enumerate(rec.drops):
        if d.prob != -1 and not 0 <= d.prob <= DROP_MAX_PROB:
            raise EvpError(
                f"enemy {rec.id} drop slot {k}: prob {d.prob} invalid "
                f"(must be -1 or 0..{DROP_MAX_PROB}; >= 105 crashes)"
            )
    validate_ai(rec.ai, enemy_id=rec.id)
    for idx, task in enumerate(rec.ai):
        if task.type != 1:
            continue
        if task.id in summon_skills:
            summoned = summon_skills[task.id]
            if summoned not in container_ids:
                raise EvpError(
                    f"enemy {rec.id} task {idx + 1}: summon S-move {task.id} calls enemy "
                    f"{summoned}, which is missing from this container"
                )
        if supported_smoves is not None and 0 <= task.id < 500 and task.id not in supported_smoves:
            label = std_name or std_filename_for_id(rec.id)
            raise EvpError(
                f"enemy {rec.id} task {idx + 1}: uses S-move {task.id}, which "
                f"{label} lacks (has {sorted(supported_smoves)})"
            )


def _resolve_smoves_cache(
    enemy_ids: Sequence[int],
    *,
    std_smoves: Mapping[int, set[int]] | None,
    bchara_dir: Path | None,
    disc: Any,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
) -> dict[int, set[int]]:
    if std_smoves is not None:
        return {eid: set(std_smoves[eid]) for eid in enemy_ids if eid in std_smoves}
    if bchara_dir is None and disc is None:
        return {}
    out: dict[int, set[int]] = {}
    by_file: dict[str, set[int]] = {}
    for eid in enemy_ids:
        fname = std_filename_for_id(eid, ranges)
        if fname not in by_file:
            loaded = load_std_smoves_for_id(eid, bchara_dir=bchara_dir, disc=disc, ranges=ranges)
            if loaded is not None:
                by_file[fname] = loaded
        if fname in by_file:
            out[eid] = by_file[fname]
    return out


def _emit_warning(msg: str, collector: list[str] | None = None) -> None:
    warnings.warn(msg, EvpWarning, stacklevel=3)
    if collector is not None:
        collector.append(msg)


def validate_evp(
    evp: EvpContainer,
    *,
    allow_many_kinds: bool = False,
    std_smoves: Mapping[int, set[int]] | None = None,
    bchara_dir: Path | None = None,
    disc: Any = None,
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
) -> list[str]:
    """Validate an EvpContainer against all T5 invariants; return warnings."""
    if len(evp.enemies) > EVP_DIR_SLOTS:
        raise EvpError(f"evp has {len(evp.enemies)} enemy directory entries, max {EVP_DIR_SLOTS}")
    container_ids = set(evp.enemies)
    smoves_by_id = _resolve_smoves_cache(
        list(evp.enemies), std_smoves=std_smoves, bchara_dir=bchara_dir, disc=disc, ranges=ranges
    )
    for eid, rec in evp.enemies.items():
        if eid != rec.id:
            raise EvpError(f"evp enemy key {eid} mismatches record.id {rec.id}")
        validate_enemy(
            rec,
            container_ids=container_ids,
            summon_skills=summon_skills,
            supported_smoves=smoves_by_id.get(eid),
            std_name=std_filename_for_id(eid, ranges),
        )

    warn_list: list[str] = []
    for ev_id, ev in sorted(evp.events.items()):
        if not 0 <= ev_id < EVP_EVENT_SLOTS:
            raise EvpError(f"event id {ev_id} out of range 0..{EVP_EVENT_SLOTS - 1}")
        if ev.id != ev_id:
            raise EvpError(f"event key {ev_id} mismatches event.id {ev.id}")
        if len(ev.enemies) > MAX_EVENT_ENEMIES:
            raise EvpError(
                f"event {ev_id} has {len(ev.enemies)} enemies, maximum is {MAX_EVENT_ENEMIES}"
            )
        active_enemies = [e.id for e in ev.enemies if e.id != EMPTY_SLOT_U8]
        for eid in active_enemies:
            if eid not in container_ids:
                raise EvpError(f"event {ev_id}: enemy id {eid} is missing from evp directory")
        distinct = set(active_enemies)
        if not allow_many_kinds and len(distinct) > MAX_DISTINCT_ENEMIES:
            raise EvpError(
                f"event {ev_id}: {len(distinct)} distinct enemy ids {sorted(distinct)} "
                f"exceeds 4-kind limit (pass --x4 / allow_many_kinds=True to override)"
            )
        if ev_id >= EVP_VOICE_BANK_LIMIT:
            _emit_warning(
                f"event {ev_id} (>= {EVP_VOICE_BANK_LIMIT}) uses the default STV voice bank",
                warn_list,
            )
    return warn_list


def validate_enp(
    enp: EnpContainer,
    *,
    allow_many_kinds: bool = False,
    allow_oversize: bool = False,
    std_smoves: Mapping[int, set[int]] | None = None,
    bchara_dir: Path | None = None,
    disc: Any = None,
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
) -> list[str]:
    """Validate an EnpContainer against all T5 invariants; return warnings."""
    if len(enp.enemies) > ENP_DIR_SLOTS:
        raise EvpError(f"enp has {len(enp.enemies)} enemy directory entries, max {ENP_DIR_SLOTS}")
    container_ids = set(enp.enemies)
    smoves_by_id = _resolve_smoves_cache(
        list(enp.enemies), std_smoves=std_smoves, bchara_dir=bchara_dir, disc=disc, ranges=ranges
    )
    for eid, rec in enp.enemies.items():
        if eid != rec.id:
            raise EvpError(f"enp enemy key {eid} mismatches record.id {rec.id}")
        validate_enemy(
            rec,
            container_ids=container_ids,
            summon_skills=summon_skills,
            supported_smoves=smoves_by_id.get(eid),
            std_name=std_filename_for_id(eid, ranges),
        )

    for fm in enp.formations:
        if len(fm.enemies) > MAX_FORMATION_ENEMIES:
            raise EvpError(
                f"formation {fm.id}: {len(fm.enemies)} enemies exceeds max {MAX_FORMATION_ENEMIES}"
            )
        active = [eid for eid in fm.enemies if eid != EMPTY_SLOT_U8]
        for eid in active:
            if eid not in container_ids:
                raise EvpError(f"formation {fm.id}: enemy id {eid} is missing from enp directory")
        distinct = set(active)
        if not allow_many_kinds and len(distinct) > MAX_DISTINCT_ENEMIES:
            raise EvpError(
                f"formation {fm.id}: {len(distinct)} distinct enemy ids {sorted(distinct)} "
                f"exceeds 4-kind limit (pass --x4 / allow_many_kinds=True to override)"
            )

    raw_size = (
        ENP_DIR_BYTES
        + len(enp.formations) * ENP_FORMATION_SIZE
        + sum(r.record_size for r in enp.enemies.values())
    )
    if not allow_oversize and raw_size > ENP_MAX_BYTES:
        raise EvpError(
            f"enp size {raw_size} bytes exceeds {ENP_MAX_BYTES}-byte static buffer limit"
        )
    return []


def validate_ect(ect: EctContainer, *, num_formations: int | None = None) -> list[str]:
    """Validate an 8-zone EctContainer (weights sum to 100 on active zones)."""
    if len(ect.zones) != ECT_ZONE_COUNT:
        raise EvpError(f"ect must have {ECT_ZONE_COUNT} zones, got {len(ect.zones)}")
    for zone in ect.zones:
        if len(zone.entries) > ECT_ENTRIES_PER_ZONE:
            raise EvpError(
                f"ect zone {zone.zone}: {len(zone.entries)} entries exceeds max {ECT_ENTRIES_PER_ZONE}"
            )
        for entry in zone.entries:
            if entry.weight < 0:
                raise EvpError(f"ect zone {zone.zone}: negative weight {entry.weight}")
            if (
                entry.weight > 0
                and num_formations is not None
                and entry.formation >= num_formations
            ):
                raise EvpError(
                    f"ect zone {zone.zone}: formation {entry.formation} >= {num_formations}"
                )
        total_w = sum(e.weight for e in zone.entries)
        if zone.rate > 0 and total_w != 100:
            raise EvpError(
                f"ect zone {zone.zone} (rate={zone.rate}): weights sum to {total_w}, must equal 100"
            )
        if zone.rate == 0 and total_w not in (0, 100):
            raise EvpError(
                f"ect zone {zone.zone} (rate=0): non-empty weights sum to {total_w}, must be 0 or 100"
            )
    return []


# ---------------------------------------------------------------------------
# Text spec conversions (JSON / TOML / INI / TSV)
# ---------------------------------------------------------------------------


def _enemy_from_mapping(raw: Mapping[str, Any], enemy_id: int) -> EnemyRecord:
    stats = raw.get("stats", {})
    if not isinstance(stats, Mapping):
        raise EvpError(f"enemy {enemy_id}: 'stats' must be a mapping")

    def get_stat(key: str, default: int) -> int:
        if key in raw:
            return int(raw[key])
        if key in stats:
            return int(stats[key])
        return default

    raw_elems = raw.get("elements")
    if raw_elems is None:
        elements = [10] * 6
    elif isinstance(raw_elems, Mapping):
        elements = [
            int(raw_elems.get(name, raw_elems.get(str(i), 10)))
            for i, name in enumerate(ELEMENT_NAMES)
        ]
    else:
        elements = [int(x) for x in raw_elems]

    raw_states = raw.get("states")
    states = [100] * 15 if raw_states is None else [int(x) for x in raw_states]

    raw_drops = raw.get("drops", [])
    if isinstance(raw_drops, Mapping):
        drops = [DropSlot.from_obj(raw_drops[str(k)]) for k in sorted(int(x) for x in raw_drops)]
    else:
        drops = [DropSlot.from_obj(d) for d in raw_drops]

    if "ai" not in raw:
        raise EvpError(f"enemy {enemy_id}: missing 'ai' task list")
    ai = [AiTask.from_obj(t) for t in raw["ai"]]

    return EnemyRecord(
        id=enemy_id,
        name=str(raw.get("name", "")),
        name_hex=raw.get("name_hex"),
        width=int(raw.get("width", 1)),
        depth=int(raw.get("depth", 1)),
        element=int(raw.get("element", 0)),
        flags=int(raw.get("flags", 0x0FC7)),
        counter_pct=int(raw.get("counter_pct", 0)),
        exp=int(raw.get("exp", 0)),
        gold=int(raw.get("gold", 0)),
        max_hp=int(raw["max_hp"]) if "max_hp" in raw else int(raw.get("hp", 100)),
        unk_40=float(raw.get("unk_40", 18.0)),
        elements=elements,
        states=states,
        danger=int(raw.get("danger", 0)),
        effect=int(raw.get("effect", -1)),
        state=int(raw.get("state", 0)),
        state_miss=int(raw.get("state_miss", 0)),
        level=get_stat("level", 1),
        will=get_stat("will", 0),
        vigor=get_stat("vigor", 0),
        agile=get_stat("agile", 0),
        quick=get_stat("quick", 10),
        attack=get_stat("attack", 10),
        defense=get_stat("defense", 10),
        mag_def=get_stat("mag_def", 10),
        hit=get_stat("hit", 100),
        dodge=get_stat("dodge", 0),
        drops=drops,
        ai=ai,
        record_size=int(raw.get("record_size", ENEMY_RECORD_SIZE)),
    )


def _iter_id_items(
    collection: Mapping[Any, Any] | Sequence[Mapping[str, Any]], *, id_key: str = "id"
) -> list[tuple[int, Mapping[str, Any]]]:
    out: list[tuple[int, Mapping[str, Any]]] = []
    if isinstance(collection, Mapping):
        for k, val in collection.items():
            if not isinstance(val, Mapping):
                raise EvpError(f"entry {k!r} must be a mapping")
            eid = int(k)
            if id_key in val and int(val[id_key]) != eid:
                raise EvpError(f"entry key {eid} disagrees with {id_key}={val[id_key]}")
            out.append((eid, val))
        return out
    for idx, val in enumerate(collection):
        if not isinstance(val, Mapping):
            raise EvpError(f"entry #{idx} must be a mapping")
        if id_key not in val:
            raise EvpError(f"entry #{idx} missing {id_key!r}")
        out.append((int(val[id_key]), val))
    return out


def _event_from_mapping(raw: Mapping[str, Any], event_id: int) -> EventBattle:
    party = [Placement.from_obj(p) for p in raw.get("party", [])]
    enemies = [Placement.from_obj(e) for e in raw.get("enemies", [])]
    return EventBattle(
        id=event_id,
        magic_exp=int(raw.get("magic_exp", 0)),
        party=party,
        enemies=enemies,
        initiative=int(raw.get("initiative", 100)),
        defeat_rule=int(raw.get("defeat_rule", 0)),
        escape_rule=int(raw.get("escape_rule", 0)),
    )


def evp_from_dict(data: Mapping[str, Any]) -> EvpContainer:
    """Build an EvpContainer from a parsed JSON/TOML/INI spec mapping."""
    enemies: dict[int, EnemyRecord] = {}
    for eid, entry in _iter_id_items(data.get("enemies", [])):
        if eid in enemies:
            raise EvpError(f"duplicate enemy id {eid} in spec")
        enemies[eid] = _enemy_from_mapping(entry, eid)

    events: dict[int, EventBattle] = {}
    for ev_id, entry in _iter_id_items(data.get("events", [])):
        if ev_id in events:
            raise EvpError(f"duplicate event id {ev_id} in spec")
        events[ev_id] = _event_from_mapping(entry, ev_id)

    return EvpContainer(enemies=enemies, events=events)


def enp_from_dict(data: Mapping[str, Any]) -> EnpContainer:
    """Build an EnpContainer from a parsed JSON/TOML/INI spec mapping."""
    default_rec_sz = int(data.get("record_size", ENEMY_RECORD_SIZE))
    enemies: dict[int, EnemyRecord] = {}
    for eid, entry in _iter_id_items(data.get("enemies", [])):
        if eid in enemies:
            raise EvpError(f"duplicate enemy id {eid} in spec")
        rec = _enemy_from_mapping(entry, eid)
        if "record_size" not in entry:
            rec.record_size = default_rec_sz
        enemies[eid] = rec

    raw_forms = data.get("formations", [])
    formations: list[EnpFormation] = []
    if isinstance(raw_forms, Mapping):
        for k in sorted(int(x) for x in raw_forms):
            val = raw_forms[str(k)] if str(k) in raw_forms else raw_forms[k]
            formations.append(
                EnpFormation(
                    id=k,
                    initiative=int(val.get("initiative", 14)),
                    magic_exp=int(val.get("magic_exp", 1)),
                    enemies=[int(e) for e in val.get("enemies", [])],
                )
            )
    else:
        for idx, val in enumerate(raw_forms):
            fid = int(val.get("id", idx))
            if fid != idx:
                raise EvpError(f"formation #{idx} has id {fid}, expected sequential {idx}")
            formations.append(
                EnpFormation(
                    id=fid,
                    initiative=int(val.get("initiative", 14)),
                    magic_exp=int(val.get("magic_exp", 1)),
                    enemies=[int(e) for e in val.get("enemies", [])],
                )
            )

    return EnpContainer(enemies=enemies, formations=formations, record_size=default_rec_sz)


def ect_from_dict(data: Mapping[str, Any]) -> EctContainer:
    """Build an EctContainer (8 zones) from a parsed spec mapping."""
    raw_zones = data.get("zones", [])
    zones_by_idx: dict[int, EctZone] = {}

    if isinstance(raw_zones, Mapping):
        items = [(int(k), v) for k, v in raw_zones.items()]
        is_1_based = all(1 <= k <= ECT_ZONE_COUNT for k, _ in items)
        for k, v in items:
            z_idx = k - 1 if is_1_based else k
            if not 0 <= z_idx < ECT_ZONE_COUNT:
                raise EvpError(f"ect zone key {k} out of range 1..{ECT_ZONE_COUNT}")
            zones_by_idx[z_idx] = EctZone(
                zone=z_idx + 1,
                stage=int(v.get("stage", 0)),
                rate=int(v.get("rate", 0)),
                entries=[EctEntry.from_obj(e) for e in v.get("entries", [])],
            )
    else:
        for idx, v in enumerate(raw_zones):
            if "zone" in v:
                z_num = int(v["zone"])
                if not 1 <= z_num <= ECT_ZONE_COUNT:
                    raise EvpError(f"ect zone {z_num} out of range 1..{ECT_ZONE_COUNT}")
                z_idx = z_num - 1
            else:
                z_idx = idx
                if not 0 <= z_idx < ECT_ZONE_COUNT:
                    raise EvpError(f"ect has more than {ECT_ZONE_COUNT} zones")
            if z_idx in zones_by_idx:
                raise EvpError(f"duplicate ect zone {z_idx + 1}")
            zones_by_idx[z_idx] = EctZone(
                zone=z_idx + 1,
                stage=int(v.get("stage", 0)),
                rate=int(v.get("rate", 0)),
                entries=[EctEntry.from_obj(e) for e in v.get("entries", [])],
            )

    zones = [zones_by_idx.get(i, EctZone(zone=i + 1)) for i in range(ECT_ZONE_COUNT)]
    return EctContainer(zones=zones)


def evp_to_dict(evp: EvpContainer) -> dict[str, Any]:
    return {
        "kind": "evp",
        "enemies": [rec.to_dict() for rec in evp.enemies.values()],
        "events": [evp.events[k].to_dict() for k in sorted(evp.events)],
    }


def enp_to_dict(enp: EnpContainer, ect: EctContainer | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": "enp",
        "record_size": enp.record_size,
        "enemies": [rec.to_dict() for rec in enp.enemies.values()],
        "formations": [fm.to_dict() for fm in enp.formations],
    }
    if ect is not None:
        out["ect"] = ect_to_dict(ect)
    return out


def ect_to_dict(ect: EctContainer) -> dict[str, Any]:
    return {
        "kind": "ect",
        "zones": [z.to_dict() for z in ect.zones],
    }


_BARE_TOML_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(k: str) -> str:
    return k if _BARE_TOML_KEY.match(k) else json.dumps(k, ensure_ascii=False)


def _toml_val(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_val(x) for x in val) + "]"
    if isinstance(val, Mapping):
        inner = ", ".join(f"{_toml_key(str(k))} = {_toml_val(v)}" for k, v in val.items())
        return "{ " + inner + " }"
    raise EvpError(f"cannot serialize {val!r} to TOML")


def _emit_toml_table(lines: list[str], prefix: list[str], data: Mapping[str, Any]) -> None:
    scalars = {k: v for k, v in data.items() if not isinstance(v, (list, Mapping))}
    lists = {k: v for k, v in data.items() if isinstance(v, list)}
    submaps = {k: v for k, v in data.items() if isinstance(v, Mapping)}

    for k, v in scalars.items():
        lines.append(f"{_toml_key(str(k))} = {_toml_val(v)}")
    for k, v in lists.items():
        if not v or not all(isinstance(x, Mapping) for x in v):
            lines.append(f"{_toml_key(str(k))} = {_toml_val(v)}")
    for k, v in lists.items():
        if v and all(isinstance(x, Mapping) for x in v):
            header = ".".join(_toml_key(p) for p in (*prefix, str(k)))
            for item in v:
                lines.append(f"\n[[{header}]]")
                _emit_toml_table(lines, [*prefix, str(k)], item)
    for k, v in submaps.items():
        header = ".".join(_toml_key(p) for p in (*prefix, str(k)))
        lines.append(f"\n[{header}]")
        _emit_toml_table(lines, [*prefix, str(k)], v)


def _dump_toml(data: Mapping[str, Any]) -> str:
    lines: list[str] = []
    _emit_toml_table(lines, [], data)
    return "\n".join(lines).lstrip("\n") + "\n"


def _dump_ini(data: Mapping[str, Any]) -> str:
    lines: list[str] = ["[meta]"]
    for k in ("kind", "record_size"):
        if k in data:
            lines.append(f"{k} = {json.dumps(data[k]) if isinstance(data[k], str) else data[k]}")
    for eid, raw in _iter_id_items(data.get("enemies", [])):
        rec = _enemy_from_mapping(raw, eid).to_dict()
        lines.append(f"\n[enemy.{eid}]")
        for k, v in rec.items():
            if k != "id":
                lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    for ev_id, raw in _iter_id_items(data.get("events", [])):
        lines.append(f"\n[event.{ev_id}]")
        for k, v in raw.items():
            if k != "id":
                lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    for fm_id, raw in _iter_id_items(data.get("formations", [])):
        lines.append(f"\n[formation.{fm_id}]")
        for k, v in raw.items():
            if k != "id":
                lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    if "ect" in data and isinstance(data["ect"], Mapping):
        for z in data["ect"].get("zones", []):
            lines.append(f"\n[ect.zone.{z['zone']}]")
            for k, v in z.items():
                if k != "zone":
                    lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    elif "zones" in data:
        for z in data["zones"]:
            lines.append(f"\n[ect.zone.{z['zone']}]")
            for k, v in z.items():
                if k != "zone":
                    lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def _dump_tsv(data: Mapping[str, Any]) -> str:
    buf = io.StringIO()
    cols = [
        "id",
        "name",
        "record_size",
        "width",
        "depth",
        "element",
        "flags",
        "counter_pct",
        "exp",
        "gold",
        "max_hp",
        "unk_40",
        "elements",
        "states",
        "danger",
        "effect",
        "state",
        "state_miss",
        *STAT_FIELDS,
        "drops",
        "ai",
    ]
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    writer.writerow(cols)
    for eid, raw in _iter_id_items(data.get("enemies", [])):
        rec = _enemy_from_mapping(raw, eid)
        drops_str = ";".join(f"{d.prob}:{d.amount}:{d.item}" for d in rec.drops)
        ai_str = ";".join(t.format_line() for t in rec.ai)
        writer.writerow(
            [
                rec.id,
                rec.name,
                rec.record_size,
                rec.width,
                rec.depth,
                rec.element,
                f"0x{rec.flags:04X}",
                rec.counter_pct,
                rec.exp,
                rec.gold,
                rec.max_hp,
                rec.unk_40,
                ",".join(str(x) for x in rec.elements),
                ",".join(str(x) for x in rec.states),
                rec.danger,
                rec.effect,
                rec.state,
                rec.state_miss,
                *(getattr(rec, f) for f in STAT_FIELDS),
                drops_str,
                ai_str,
            ]
        )
    return buf.getvalue()


def _parse_tsv_spec(text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    if not reader.fieldnames or "id" not in reader.fieldnames:
        raise EvpError("TSV spec must have a header row with an 'id' column")
    enemies: list[dict[str, Any]] = []
    for row in reader:
        if not row.get("id"):
            continue
        entry: dict[str, Any] = {"id": int(row["id"], 0)}
        for str_col in ("name", "name_hex"):
            if str_col in row and row[str_col] != "":
                entry[str_col] = row[str_col]
        if "name" not in entry:
            entry["name"] = ""
        int_cols = (
            "record_size",
            "width",
            "depth",
            "element",
            "flags",
            "counter_pct",
            "exp",
            "gold",
            "max_hp",
            "danger",
            "effect",
            "state",
            "state_miss",
            *STAT_FIELDS,
        )
        for col in int_cols:
            if col in row and row[col] != "":
                entry[col] = int(row[col], 0)
        if "unk_40" in row and row["unk_40"] != "":
            entry["unk_40"] = float(row["unk_40"])
        if "elements" in row and row["elements"] != "":
            entry["elements"] = [int(x, 0) for x in row["elements"].split(",")]
        if "states" in row and row["states"] != "":
            entry["states"] = [int(x, 0) for x in row["states"].split(",")]
        if "drops" in row:
            raw_d = row["drops"].strip()
            entry["drops"] = (
                [
                    {"prob": int(p, 0), "amount": int(a, 0), "item": int(it, 0)}
                    for item in raw_d.split(";")
                    if item.strip()
                    for p, a, it in [item.split(":")]
                ]
                if raw_d
                else []
            )
        if "ai" in row:
            raw_ai = row["ai"].strip()
            entry["ai"] = (
                [AiTask.from_obj(step).to_dict() for step in raw_ai.split(";") if step.strip()]
                if raw_ai
                else []
            )
        enemies.append(entry)
    return {"enemies": enemies}


def _parse_ini_spec(text: str) -> dict[str, Any]:
    cp = configparser.ConfigParser()
    cp.read_string(text)
    out: dict[str, Any] = {}
    enemies: dict[str, dict[str, Any]] = {}
    events: dict[str, dict[str, Any]] = {}
    formations: dict[str, dict[str, Any]] = {}
    ect_zones: dict[str, dict[str, Any]] = {}
    for sec in cp.sections():
        sec_l = sec.lower()
        items: dict[str, Any] = {}
        for k, v in cp[sec].items():
            try:
                items[k] = json.loads(v)
            except json.JSONDecodeError:
                try:
                    items[k] = int(v, 0)
                except ValueError:
                    items[k] = v
        if sec_l == "meta":
            out.update(items)
        elif sec_l.startswith("enemy."):
            enemies[sec.split(".", 1)[1]] = items
        elif sec_l.startswith("event."):
            events[sec.split(".", 1)[1]] = items
        elif sec_l.startswith("formation."):
            formations[sec.split(".", 1)[1]] = items
        elif sec_l.startswith("ect.zone."):
            ect_zones[sec.split(".", 2)[2]] = items
    if enemies:
        out["enemies"] = enemies
    if events:
        out["events"] = events
    if formations:
        out["formations"] = formations
    if ect_zones:
        if out.get("kind") == "ect":
            out["zones"] = ect_zones
        else:
            out["ect"] = {"zones": ect_zones}
    return out


def load_spec(path: Path) -> dict[str, Any]:
    """Load a JSON, TOML, INI, or TSV text spec from ``path``."""
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".toml":
        return tomllib.loads(text)
    if suffix == ".ini":
        return _parse_ini_spec(text)
    if suffix == ".tsv":
        return _parse_tsv_spec(text)
    if suffix == ".json":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise EvpError(f"{path}: top-level spec must be an object")
        return data
    # Auto-detect JSON vs TOML
    stripped = text.lstrip()
    if stripped.startswith("{"):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise EvpError(f"{path}: top-level spec must be an object")
        return data
    return tomllib.loads(text)


def dump_spec(data: Mapping[str, Any], fmt: str = "json") -> str:
    """Render a decoded spec mapping into git-safe UTF-8 JSON, TOML, INI, or TSV."""
    fmt_l = fmt.lower()
    if fmt_l == "json":
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if fmt_l == "toml":
        return _dump_toml(data)
    if fmt_l == "ini":
        return _dump_ini(data)
    if fmt_l == "tsv":
        return _dump_tsv(data)
    raise EvpError(f"unsupported text format {fmt!r} (expected json, toml, ini, or tsv)")


# ---------------------------------------------------------------------------
# High-level build & patch API
# ---------------------------------------------------------------------------


def build_evp(
    spec: EvpContainer | Mapping[str, Any],
    *,
    allow_many_kinds: bool = False,
    std_smoves: Mapping[int, set[int]] | None = None,
    bchara_dir: Path | None = None,
    disc: Any = None,
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
    warnings_out: list[str] | None = None,
) -> bytes:
    """Validate and compile a spec or EvpContainer into uncompressed ``.evp`` bytes."""
    evp = spec if isinstance(spec, EvpContainer) else evp_from_dict(spec)
    warns = validate_evp(
        evp,
        allow_many_kinds=allow_many_kinds,
        std_smoves=std_smoves,
        bchara_dir=bchara_dir,
        disc=disc,
        summon_skills=summon_skills,
        ranges=ranges,
    )
    if warnings_out is not None:
        warnings_out.extend(warns)
    return pack_evp(evp)


def build_enp(
    spec: EnpContainer | Mapping[str, Any],
    *,
    allow_many_kinds: bool = False,
    allow_oversize: bool = False,
    std_smoves: Mapping[int, set[int]] | None = None,
    bchara_dir: Path | None = None,
    disc: Any = None,
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
    warnings_out: list[str] | None = None,
) -> bytes:
    """Validate and compile a spec or EnpContainer into uncompressed ``.enp`` bytes."""
    enp = spec if isinstance(spec, EnpContainer) else enp_from_dict(spec)
    warns = validate_enp(
        enp,
        allow_many_kinds=allow_many_kinds,
        allow_oversize=allow_oversize,
        std_smoves=std_smoves,
        bchara_dir=bchara_dir,
        disc=disc,
        summon_skills=summon_skills,
        ranges=ranges,
    )
    if warnings_out is not None:
        warnings_out.extend(warns)
    return pack_enp(enp)


def build_ect(
    spec: EctContainer | Mapping[str, Any],
    *,
    num_formations: int | None = None,
    warnings_out: list[str] | None = None,
) -> bytes:
    """Validate and compile a spec or EctContainer into 1,056 uncompressed ``.ect`` bytes."""
    if isinstance(spec, EctContainer):
        ect = spec
    elif "ect" in spec and isinstance(spec["ect"], Mapping):
        ect = ect_from_dict(spec["ect"])
    else:
        ect = ect_from_dict(spec)
    warns = validate_ect(ect, num_formations=num_formations)
    if warnings_out is not None:
        warnings_out.extend(warns)
    return pack_ect(ect)


def _apply_enemy_delta(base: EnemyRecord | None, delta: Mapping[str, Any], eid: int) -> EnemyRecord:
    if base is None:
        return _enemy_from_mapping(delta, eid)

    merged = base.to_dict()
    stats = delta.get("stats")
    if isinstance(stats, Mapping):
        for k, v in stats.items():
            merged[k] = v

    for key in ENEMY_SCALAR_FIELDS:
        if key in delta and key != "id":
            merged[key] = delta[key]
    if "hp" in delta and "max_hp" not in delta:
        merged["max_hp"] = delta["hp"]
    if "name_hex" in delta:
        merged["name_hex"] = delta["name_hex"]
    elif "name" in delta:
        merged.pop("name_hex", None)

    if "elements" in delta:
        raw_elems = delta["elements"]
        if isinstance(raw_elems, Mapping):
            elems = list(merged["elements"])
            for i, name in enumerate(ELEMENT_NAMES):
                if name in raw_elems:
                    elems[i] = int(raw_elems[name])
                elif str(i) in raw_elems:
                    elems[i] = int(raw_elems[str(i)])
            merged["elements"] = elems
        else:
            merged["elements"] = raw_elems

    if "states" in delta:
        merged["states"] = delta["states"]
    if "drops" in delta:
        raw_drops = delta["drops"]
        if isinstance(raw_drops, Mapping):
            drops = list(merged["drops"])
            while len(drops) < DROP_SLOT_COUNT:
                drops.append({"prob": -1, "amount": -1, "item": -1})
            for k, v in raw_drops.items():
                slot = int(k)
                if not 0 <= slot < DROP_SLOT_COUNT:
                    raise EvpError(f"enemy {eid}: drop slot {slot} out of range 0..3")
                drops[slot] = DropSlot.from_obj(v).to_dict()
            while drops and drops[-1]["prob"] == -1:
                drops.pop()
            merged["drops"] = drops
        else:
            merged["drops"] = raw_drops
    if "ai" in delta:
        merged["ai"] = delta["ai"]

    return _enemy_from_mapping(merged, eid)


def _apply_event_delta(
    base: EventBattle | None, delta: Mapping[str, Any], ev_id: int
) -> EventBattle:
    if base is None:
        return _event_from_mapping(delta, ev_id)
    merged = base.to_dict()
    for key in ("magic_exp", "party", "enemies", "initiative", "defeat_rule", "escape_rule"):
        if key in delta:
            merged[key] = delta[key]
    return _event_from_mapping(merged, ev_id)


def merge_evp_deltas(
    base: EvpContainer, deltas: Sequence[tuple[str, Mapping[str, Any]]]
) -> EvpContainer:
    """Apply named text delta specs onto ``base``, failing on conflicting ID edits."""
    enemies = dict(base.enemies)
    events = dict(base.events)
    enemy_owners: dict[int, str] = {}
    event_owners: dict[int, str] = {}

    for label, spec in deltas:
        seen_enemies_in_delta: set[int] = set()
        for eid, entry in _iter_id_items(spec.get("enemies", [])):
            if eid in seen_enemies_in_delta:
                raise EvpError(f"delta {label!r} defines enemy id {eid} more than once")
            seen_enemies_in_delta.add(eid)
            if eid in enemy_owners:
                raise EvpConflictError(
                    f"conflicting enemy id {eid}: edited by both {enemy_owners[eid]!r} and {label!r}"
                )
            enemy_owners[eid] = label
            enemies[eid] = _apply_enemy_delta(enemies.get(eid), entry, eid)

        seen_events_in_delta: set[int] = set()
        for ev_id, entry in _iter_id_items(spec.get("events", [])):
            if ev_id in seen_events_in_delta:
                raise EvpError(f"delta {label!r} defines event id {ev_id} more than once")
            seen_events_in_delta.add(ev_id)
            if ev_id in event_owners:
                raise EvpConflictError(
                    f"conflicting event id {ev_id}: edited by both {event_owners[ev_id]!r} and {label!r}"
                )
            event_owners[ev_id] = label
            events[ev_id] = _apply_event_delta(events.get(ev_id), entry, ev_id)

    return EvpContainer(enemies=enemies, events=events)


def patch_evp(
    base: bytes | EvpContainer,
    deltas: Sequence[Mapping[str, Any] | Path | tuple[str, Mapping[str, Any]]],
    *,
    allow_many_kinds: bool = False,
    std_smoves: Mapping[int, set[int]] | None = None,
    bchara_dir: Path | None = None,
    disc: Any = None,
    summon_skills: Mapping[int, int] = SUMMON_SKILLS,
    ranges: Sequence[tuple[int, int]] = BOSS_MODEL_RANGES,
    warnings_out: list[str] | None = None,
) -> bytes:
    """Merge delta specs onto ``base`` ``epevent.evp`` and emit validated uncompressed bytes."""
    base_evp = base if isinstance(base, EvpContainer) else parse_evp(base)
    named_deltas: list[tuple[str, Mapping[str, Any]]] = []
    for idx, d in enumerate(deltas):
        if isinstance(d, Path):
            named_deltas.append((str(d), load_spec(d)))
        elif isinstance(d, tuple) and len(d) == 2:
            named_deltas.append((str(d[0]), d[1]))
        elif isinstance(d, Mapping):
            named_deltas.append((f"delta#{idx + 1}", d))
        else:
            raise EvpError(f"unsupported delta input: {d!r}")

    merged = merge_evp_deltas(base_evp, named_deltas)
    return build_evp(
        merged,
        allow_many_kinds=allow_many_kinds,
        std_smoves=std_smoves,
        bchara_dir=bchara_dir,
        disc=disc,
        summon_skills=summon_skills,
        ranges=ranges,
        warnings_out=warnings_out,
    )


def load_base_evp(source: Path | None = None) -> bytes:
    """Read ``epevent.evp`` from a file, extracted directory, or ISO/store."""
    target = source or (ROOT / "extracted")
    if target.is_file() and target.suffix.lower() not in (".iso", ".gcm", ".soadisc"):
        return aklz.maybe_decompress(target.read_bytes())
    with disc_mod.open_data(target) as d:
        return aklz.maybe_decompress(d.read_path("battle/epevent.evp"))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _read_disc_or_file(target: str, data_dir: Path | None) -> tuple[bytes, str]:
    p = Path(target)
    if p.is_file():
        return p.read_bytes(), p.name.lower()
    root = data_dir or (ROOT / "extracted")
    norm = target.replace("\\", "/").strip("/")
    candidates = [norm]
    if "/" not in norm:
        if norm.endswith(".evp"):
            candidates.append(f"battle/{norm}")
        elif norm.endswith((".enp", ".ect")):
            candidates.append(f"field/{norm}")
        else:
            candidates.append(f"field/{norm}_ep.enp")
    with disc_mod.open_data(root) as d:
        for cand in candidates:
            try:
                return d.read_path(cand), Path(cand).name.lower()
            except FileNotFoundError:
                continue
    raise EvpError(f"could not locate {target!r} on disk or under {root}")


def _decode_input_to_dict(
    target: str, ect_target: str | None, data_dir: Path | None
) -> dict[str, Any]:
    raw, name = _read_disc_or_file(target, data_dir)
    dec = aklz.maybe_decompress(raw)
    if dec[:4] == CONTAINER_MAGIC:
        if name.endswith(".ect"):
            arch = parse_ect_archive(dec)
            return {
                "kind": "ect_archive",
                "entries": {k: ect_to_dict(v) for k, v in arch.items()},
            }
        arch = parse_enp_archive(dec)
        return {
            "kind": "enp_archive",
            "entries": {k: enp_to_dict(v) for k, v in arch.items()},
        }
    if name.endswith(".ect"):
        return ect_to_dict(parse_ect(dec))
    if name.endswith(".enp"):
        enp = parse_enp(dec)
        ect = None
        if ect_target is not None:
            ect_raw, _ = _read_disc_or_file(ect_target, data_dir)
            ect = parse_ect(ect_raw)
        return enp_to_dict(enp, ect=ect)
    return evp_to_dict(parse_evp(dec))


def _summary_text(data: Mapping[str, Any]) -> str:
    kind = data.get("kind", "unknown")
    if kind == "evp":
        enemies = data.get("enemies", [])
        events = data.get("events", [])
        bosses = sum(1 for e in enemies if e["id"] >= BOSS_ID_START)
        return (
            f"evp: {len(enemies)} enemy records ({bosses} bosses, {len(enemies) - bosses} common), "
            f"{len(events)} event battles"
        )
    if kind == "enp":
        enemies = data.get("enemies", [])
        forms = data.get("formations", [])
        ect = data.get("ect")
        ect_note = f", ect={len(ect['zones'])} zones" if ect else ""
        return (
            f"enp: {len(enemies)} enemy records (record_size={data.get('record_size')}), "
            f"{len(forms)} formations{ect_note}"
        )
    if kind == "ect":
        active = sum(1 for z in data.get("zones", []) if z.get("rate", 0) > 0)
        return f"ect: {len(data.get('zones', []))} zones ({active} with rate > 0)"
    return f"{kind}: {len(data.get('entries', {}))} segments"


def _cmd_inspect_or_dump(args: argparse.Namespace) -> int:
    data = _decode_input_to_dict(args.input, getattr(args, "ect", None), args.data)
    if args.format == "summary":
        text = _summary_text(data) + "\n"
    else:
        text = dump_spec(data, fmt=args.format)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)
    return 0


def _resolve_std_source(args: argparse.Namespace) -> tuple[Path | None, Any]:
    if getattr(args, "no_std_check", False):
        return None, None
    if getattr(args, "bchara", None) is not None:
        return args.bchara, None
    if getattr(args, "data", None) is not None:
        return None, disc_mod.open_data(args.data)
    base = getattr(args, "base", None)
    if base is not None:
        if base.is_dir() and (base / "bchara").is_dir():
            return base / "bchara", None
        if base.is_file() and base.suffix.lower() in (".iso", ".gcm", ".soadisc"):
            return None, disc_mod.open_data(base)
    return None, None


def _cmd_build(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec)
    kind = args.kind or spec.get("kind")
    if kind is None:
        ext = args.out.suffix.lower()
        if ext == ".evp":
            kind = "evp"
        elif ext == ".enp":
            kind = "enp"
        elif ext == ".ect":
            kind = "ect"
        elif "events" in spec:
            kind = "evp"
        elif "formations" in spec:
            kind = "enp"
        elif "zones" in spec:
            kind = "ect"
        else:
            raise EvpError("cannot infer container kind; pass --kind evp|enp|ect")

    warn_list: list[str] = []
    bchara_dir, disc_obj = _resolve_std_source(args)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always", EvpWarning)
            if kind == "evp":
                payload = build_evp(
                    spec,
                    allow_many_kinds=args.x4,
                    bchara_dir=bchara_dir,
                    disc=disc_obj,
                    warnings_out=warn_list,
                )
            elif kind == "enp":
                enp = enp_from_dict(spec)
                payload = build_enp(
                    enp,
                    allow_many_kinds=args.x4,
                    allow_oversize=args.allow_oversize,
                    bchara_dir=bchara_dir,
                    disc=disc_obj,
                    warnings_out=warn_list,
                )
                if args.ect_out is not None:
                    ect_payload = build_ect(
                        spec, num_formations=len(enp.formations), warnings_out=warn_list
                    )
                    args.ect_out.parent.mkdir(parents=True, exist_ok=True)
                    args.ect_out.write_bytes(ect_payload)
            elif kind == "ect":
                payload = build_ect(spec, warnings_out=warn_list)
            else:
                raise EvpError(f"unsupported build kind {kind!r}")
    finally:
        if disc_obj is not None:
            disc_obj.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(payload)
    for w in warn_list:
        print(f"WARN: {w}", file=sys.stderr)
    print(f"wrote {args.out} ({len(payload)} bytes, {kind})")
    return 0


def _cmd_patch(args: argparse.Namespace) -> int:
    base_bytes = load_base_evp(args.base)
    warn_list: list[str] = []
    bchara_dir, disc_obj = _resolve_std_source(args)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always", EvpWarning)
            out_bytes = patch_evp(
                base_bytes,
                args.deltas,
                allow_many_kinds=args.x4,
                bchara_dir=bchara_dir,
                disc=disc_obj,
                warnings_out=warn_list,
            )
    finally:
        if disc_obj is not None:
            disc_obj.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(out_bytes)
    for w in warn_list:
        print(f"WARN: {w}", file=sys.stderr)
    print(f"patched {args.out} ({len(out_bytes)} bytes, {len(args.deltas)} delta(s))")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)

    for cmd_name, default_fmt in (("inspect", "json"), ("dump", "json")):
        p = sub.add_parser(cmd_name, help=f"{cmd_name} an .evp, .enp, or .ect container")
        p.add_argument("input", help="path to container file, disc path, or map name (e.g. a101b)")
        p.add_argument("--ect", help="optional matching .ect file to bundle with .enp")
        p.add_argument("--data", type=Path, help="extracted/ directory or disc image")
        p.add_argument(
            "--format",
            choices=("json", "toml", "ini", "tsv", "summary"),
            default=default_fmt,
        )
        p.add_argument("--out", type=Path, help="output text path (default: stdout)")

    pb = sub.add_parser("build", help="compile a text spec to uncompressed .evp, .enp, or .ect")
    pb.add_argument("spec", type=Path, help="input JSON, TOML, or INI spec file")
    pb.add_argument("--out", type=Path, required=True, help="output binary path")
    pb.add_argument("--ect-out", type=Path, help="optional output .ect path alongside .enp")
    pb.add_argument("--kind", choices=("evp", "enp", "ect"))
    pb.add_argument("--bchara", type=Path, help="directory of .STD files for S-move validation")
    pb.add_argument("--data", type=Path, help="extracted/ or disc image for .STD validation")
    pb.add_argument("--x4", action="store_true", help="allow > 4 distinct enemy IDs per battle")
    pb.add_argument("--allow-oversize", action="store_true", help="allow .enp > 8,192 bytes")

    pp = sub.add_parser("patch", help="merge one or more delta specs onto a base epevent.evp")
    pp.add_argument("deltas", nargs="+", type=Path, help="delta spec file(s)")
    pp.add_argument("--base", type=Path, help="base epevent.evp, extracted/, or disc.iso")
    pp.add_argument("--out", type=Path, required=True, help="output patched .evp path")
    pp.add_argument("--bchara", type=Path, help="directory of .STD files for S-move validation")
    pp.add_argument("--data", type=Path, help="extracted/ or disc image for .STD validation")
    pp.add_argument("--no-std-check", action="store_true", help="skip automatic .STD validation")
    pp.add_argument("--x4", action="store_true", help="allow > 4 distinct enemy IDs per battle")

    args = ap.parse_args(argv)
    try:
        if args.command in ("inspect", "dump"):
            return _cmd_inspect_or_dump(args)
        if args.command == "build":
            return _cmd_build(args)
        if args.command == "patch":
            return _cmd_patch(args)
    except EvpError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
