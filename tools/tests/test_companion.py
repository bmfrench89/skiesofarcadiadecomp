"""Unit tests for runtime/companion.c: SoaCompanionSnapshot layout, big-endian
MEM1 decoding (field, battle actors, 6 element multipliers, spirit, flags,
ship battle), seqlock, and event_locked safe-point command queue (L12i-1).
"""

from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from soa import toolchain  # noqa: E402

RUNTIME = ROOT / "runtime"
PROFILE = toolchain.profile(os.environ.get("SOA_CC"))
has_cc = pytest.mark.skipif(
    toolchain.compiler_path(PROFILE) is None,
    reason=f"no {PROFILE.name} compiler",
)

DRIVER_C = r"""
#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cpu.h"
#include "companion.h"
#include "soa_mod.h"
#include "soa_gamedata.h"

uint32_t g_watch_addr;
uint32_t g_watch_len;
void watch_hit(CpuState* s, uint32_t ea, uint32_t len, uint32_t val, int write) {
    (void)s; (void)ea; (void)len; (void)val; (void)write;
}
uint8_t mmio_read8(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint32_t mmio_read32(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
void mmio_write8(CpuState* s, uint32_t ea, uint8_t v) { (void)s; (void)ea; (void)v; }
void gx_pipe_write(CpuState* s, uint32_t ea, uint32_t val, int len) { (void)s; (void)ea; (void)val; (void)len; }

static unsigned g_frame = 777;
static void (*g_safe_fn)(CpuState*);
static int g_turbo_toggles = 0;
static int g_turbo_now = 1;
static int g_menu_toggles = 0;
static int g_menu_open = 0;
static int g_savenow_reqs = 0;

unsigned gx_frame_count(void) { return g_frame; }
int tick_on_safe_point(void (*fn)(CpuState*)) { g_safe_fn = fn; return 1; }
int tick_turbo_toggle(void) { g_turbo_toggles++; return 1; }
int tick_turbo_now(void) { return g_turbo_now; }
int window_menu_toggle(void) { g_menu_toggles++; return 1; }
void savenow_request(void) { g_savenow_reqs++; }
int menu_is_open(void) { return g_menu_open; }
int mod_menu_count(void) { return 6; }
int mod_claims_count(void) { return 3; }

static void w8(uint8_t* m, uint32_t ea, uint8_t v) { m[ea & MEM_MASK] = v; }
static void w16(uint8_t* m, uint32_t ea, uint16_t v) {
    uint8_t* p = m + (ea & MEM_MASK);
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)v;
}
static void w32(uint8_t* m, uint32_t ea, uint32_t v) {
    uint8_t* p = m + (ea & MEM_MASK);
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}
static void set_flag(uint8_t* m, uint32_t flag) {
    uint32_t ea = SOA_STORY_FLAGS + 4u * (flag >> 5);
    uint32_t cur = ((uint32_t)m[ea & MEM_MASK] << 24) | ((uint32_t)m[(ea & MEM_MASK) + 1] << 16)
                 | ((uint32_t)m[(ea & MEM_MASK) + 2] << 8) | m[(ea & MEM_MASK) + 3];
    w32(m, ea, cur | (1u << (flag & 31u)));
}

int main(int argc, char** argv) {
    uint8_t* mem = (uint8_t*)calloc(1, MEM1_SIZE);
    CpuState cpu;
    SoaCompanionSnapshot snap;
    FILE* f;
    int i;
    if (!mem || argc < 3) return 2;
    memset(&cpu, 0, sizeof cpu);
    cpu.mem = mem;

    companion_init();
    if (!g_safe_fn) return 3;

    /* 1. Populate big-endian MEM1 for character/boss battle (scene 7) */
    w32(mem, SOA_SCENE, 7u);
    w32(mem, SOA_FIELD_STATE, 8u);
    w32(mem, SOA_MAP_NUMBER, 116u);
    w8(mem, SOA_MAP_LETTER, 'b');
    w32(mem, SOA_SKY_MODE, 0u);
    w32(mem, SOA_SCRIPT_ENTRY_BUSY, 0u);
    w8(mem, SOA_ENCOUNTER_MULTIPLIER, 25u);
    w32(mem, SOA_PARTY_GOLD, 123456u);
    w32(mem, 0x8030BB3Cu, 88u);
    w8(mem, 0x8030BB22u, 5u); /* cupil_form */
    w8(mem, 0x8030BB23u, 2u); /* abirik_chams */
    w8(mem, 0x8030BB24u, 7u); /* chams */
    w8(mem, SOA_STORY_VARS + 51u, 42u); /* discoveries */
    for (i = 0; i < 5; i++) w8(mem, SOA_STORY_VARS + 2u + (uint32_t)i, (uint8_t)(10 + i));

    w8(mem, SOA_PARTY_ACTIVE + 0, 0u);
    w8(mem, SOA_PARTY_ACTIVE + 1, 1u);
    w8(mem, SOA_PARTY_ACTIVE + 2, 2u);
    w8(mem, SOA_PARTY_ACTIVE + 3, 5u);
    w32(mem, SOA_PARTY_MEMBERS, 0x0000003Fu);
    w8(mem, SOA_PARTY_CHARACTER + 11u, 27u);  /* Vyse lv */
    w8(mem, SOA_PARTY_CHARACTER + 13u, 11u);  /* mp */
    w8(mem, SOA_PARTY_CHARACTER + 14u, 16u);  /* mp_max */
    w16(mem, SOA_PARTY_CHARACTER + 24u, 1450u); /* hp */
    w16(mem, SOA_PARTY_CHARACTER + 26u, 1600u); /* hp_max */

    /* Flags: chests 2048, 2049, 2166; world visited 1312, 1479 */
    set_flag(mem, 2048u);
    set_flag(mem, 2049u);
    set_flag(mem, 2166u);
    set_flag(mem, 1312u);
    set_flag(mem, 1479u);

    /* Battle context & actors */
    w32(mem, SOA_BATTLE_PHASE, 1u);
    w8(mem, SOA_BATTLE_ROUND, 3u);
    w8(mem, SOA_BATTLE_ORDER_CURSOR, 2u);
    w8(mem, SOA_BATTLE_ACTING, 4u);
    w32(mem, SOA_BATTLE_CONTEXT, 0x80500000u);
    w16(mem, 0x80500006u, 20u); /* sp_max */
    w16(mem, 0x80500008u, 14u); /* sp_cur */
    w16(mem, 0x8050000Au, 6u);  /* sp_rem */
    w8(mem, SOA_BATTLE_TURN_ORDER + 0, 0u);
    w8(mem, SOA_BATTLE_TURN_ORDER + 1, 4u);
    w8(mem, SOA_BATTLE_TURN_ORDER + 2, 1u);
    w8(mem, SOA_BATTLE_TURN_ORDER + 3, 0xFFu);

    w16(mem, SOA_BATTLE_ACTOR_IDS + 0, 0u);
    w32(mem, SOA_BATTLE_ACTORS + 0, 0x80510000u);
    w32(mem, 0x80510000u + 20u, 1450u);
    w32(mem, 0x80510000u + 24u, 1600u);
    w32(mem, 0x80510000u + 28u, 0u);
    w8(mem, 0x80510000u + 254u, 11u);
    w8(mem, 0x80510000u + 256u, 3u); /* Blue stone */

    w16(mem, SOA_BATTLE_ACTOR_IDS + 8u, 215u);
    w32(mem, SOA_BATTLE_ACTORS + 16u, 0x80520000u);
    w32(mem, 0x80520000u + 20u, 8500u);
    w32(mem, 0x80520000u + 24u, 10000u);
    w32(mem, 0x80520000u + 28u, 0x0010u);
    w16(mem, 0x80520000u + 40u, 15u); /* GRN 1.5x */
    w16(mem, 0x80520000u + 42u, 5u);  /* RED 0.5x */
    w16(mem, 0x80520000u + 44u, 10u); /* PRP 1.0x */
    w16(mem, 0x80520000u + 46u, 20u); /* BLU 2.0x */
    w16(mem, 0x80520000u + 48u, 0u);  /* YEL IMM */
    w16(mem, 0x80520000u + 50u, 10u); /* SLV 1.0x */

    companion_update(mem);
    if (!companion_read_snapshot(&snap)) return 4;
    f = fopen(argv[1], "wb");
    if (!f) return 5;
    fwrite(&snap, 1, sizeof snap, f);
    fclose(f);

    /* 2. Ship battle snapshot */
    w32(mem, SOA_SCENE, 6u);
    w32(mem, SOA_MAP_NUMBER, 550u);
    w32(mem, SOA_SHIP_BATTLE_STATE, 0x80600000u);
    w32(mem, 0x80600000u + 32u, 0x80600100u);
    w32(mem, 0x80600000u + 36u, 0x80600200u);
    w32(mem, 0x80600100u + 20u, 10000u);
    w32(mem, 0x80600100u + 24u, 9500u);
    w32(mem, 0x80600200u + 20u, 20000u);
    w32(mem, 0x80600200u + 24u, 18000u);
    w16(mem, 0x803063F0u + 6u, 24u);
    w16(mem, 0x803063F0u + 8u, 12u);
    w16(mem, 0x803063F0u + 12u, 6u);
    companion_update(mem);
    if (!companion_read_snapshot(&snap)) return 6;
    f = fopen(argv[2], "wb");
    if (!f) return 7;
    fwrite(&snap, 1, sizeof snap, f);
    fclose(f);

    /* 3. Ring buffer capacity & event_locked gate */
    w32(mem, SOA_SCENE, 7u);
    set_flag(mem, 1087u); /* event_locked = 1 */
    companion_enqueue_cmd(SOA_COMP_CMD_TURBO_TOGGLE, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_MENU_TOGGLE, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_SAVENOW, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_SET_ENCOUNTER, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_SWAP_STONE, (0 << 8) | 5);
    g_safe_fn(&cpu);
    if (g_turbo_toggles != 1 || g_menu_toggles != 1) return 8;
    if (g_savenow_reqs != 0) return 9;
    if (mem[SOA_ENCOUNTER_MULTIPLIER & MEM_MASK] != 25u) return 10;
    if (mem[(0x80510000u + 256u) & MEM_MASK] != 3u) return 11;

    /* Clear flag 1087 -> unlocked */
    w32(mem, SOA_STORY_FLAGS + 4u * (1087u >> 5), 0u);
    companion_enqueue_cmd(SOA_COMP_CMD_SAVENOW, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_SET_ENCOUNTER, 0);
    companion_enqueue_cmd(SOA_COMP_CMD_SWAP_STONE, (0 << 8) | 5);
    g_safe_fn(&cpu);
    if (g_savenow_reqs != 1) return 12;
    if (mem[SOA_ENCOUNTER_MULTIPLIER & MEM_MASK] != 0u) return 13;
    if (mem[(0x80510000u + 256u) & MEM_MASK] != 5u) return 14;

    /* Ring overflow rejection (cap = 32) */
    for (i = 0; i < 32; i++) {
        if (!companion_enqueue_cmd(SOA_COMP_CMD_TURBO_TOGGLE, 0)) return 15;
    }
    if (companion_enqueue_cmd(SOA_COMP_CMD_TURBO_TOGGLE, 0)) return 16;
    if (companion_pending_count() != 32u) return 17;
    g_safe_fn(&cpu);
    if (companion_pending_count() != 0u || g_turbo_toggles != 33) return 18;

    free(mem);
    return 0;
}
"""


@has_cc
def test_companion_snapshot_layout_decoding_and_command_gate(tmp_path):
    drv = tmp_path / "companion_test.c"
    drv.write_text(DRIVER_C, encoding="utf-8")
    exe = tmp_path / ("companion_test" + PROFILE.exeext)
    proc = toolchain.cc(
        [*PROFILE.cflags, f"/I{RUNTIME}", f"/Fe{exe}", str(drv), str(RUNTIME / "companion.c")],
        tmp_path,
        PROFILE,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")

    battle_bin = tmp_path / "battle.bin"
    ship_bin = tmp_path / "ship.bin"
    run = subprocess.run(
        [str(exe), str(battle_bin), str(ship_bin)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert run.returncode == 0, f"driver exited {run.returncode}: {run.stdout} {run.stderr}"

    data = battle_bin.read_bytes()
    assert len(data) == 640

    magic, abi, seq, size, frame, mods = struct.unpack_from("<6I", data, 0)
    assert magic == 0x534F4143
    assert abi == 1
    assert seq % 2 == 0 and seq >= 2
    assert size == 640
    assert frame == 777
    assert mods == 6

    scene, fstate, map_num, sky_mode = struct.unpack_from("<4I", data, 24)
    assert (scene, fstate, map_num, sky_mode) == (7, 8, 116, 0)
    map_letter, locked, turbo, menu, enc_mult, f1087, busy = struct.unpack_from(
        "<BBBBbBB", data, 40
    )
    assert (chr(map_letter), locked, turbo, menu, enc_mult, f1087, busy) == ("b", 0, 1, 0, 25, 0, 0)

    active = struct.unpack_from("<4B", data, 47)
    chams, abirik, cupil, disc = struct.unpack_from("<4B", data, 51)
    assert active == (0, 1, 2, 5)
    assert (chams, abirik, cupil, disc) == (7, 2, 5, 42)

    gold, rating, chests_opened, chests_total, claims = struct.unpack_from("<iI3H", data, 56)
    assert (gold, rating, chests_opened, chests_total, claims) == (123456, 88, 3, 119, 3)
    assert struct.unpack_from("<5B", data, 70) == (10, 11, 12, 13, 14)

    # Party[0] (Vyse)
    hp, hp_max, mp, mp_max, lv, stone, present = struct.unpack_from("<hh5B", data, 76)
    assert (hp, hp_max, mp, mp_max, lv, stone, present) == (1450, 1600, 11, 16, 27, 3, 1)

    # World visited bits: flags 1312 (bit 0) and 1479 (bit 167 -> byte 20 bit 7)
    world_bits = data[148:172]
    assert world_bits[0] & 1
    assert world_bits[167 >> 3] & (1 << (167 & 7))

    # Battle header & actors
    b_phase, b_round, cursor, acting, b_valid, sp_cur, sp_rem, sp_max = struct.unpack_from(
        "<I4B3h", data, 204
    )
    assert (b_phase, b_round, cursor, acting, b_valid, sp_cur, sp_rem, sp_max) == (
        1,
        3,
        2,
        4,
        1,
        14,
        6,
        20,
    )
    assert struct.unpack_from("<4b", data, 218) == (0, 4, 1, -1)

    # Actor[4] (Enemy slot 4 at offset 232 + 4 * 32 = 360)
    epres, ealive, estone, emp, eid, empmx, _, ehp, ehpmx, est = struct.unpack_from(
        "<4BhBBiiI", data, 232 + 4 * 32
    )
    elems = struct.unpack_from("<6h", data, 232 + 4 * 32 + 20)
    assert (epres, ealive, eid, ehp, ehpmx, est) == (1, 1, 215, 8500, 10000, 0x10)
    assert elems == (15, 5, 10, 20, 0, 10)

    # Ship battle snapshot
    sdata = ship_bin.read_bytes()
    shp, shpmx, e_shp, e_shpmx, ssp, sspmx, sregen, svalid = struct.unpack_from(
        "<4i3hB", sdata, 616
    )
    assert (shp, shpmx, e_shp, e_shpmx, ssp, sspmx, sregen, svalid) == (
        9500,
        10000,
        18000,
        20000,
        12,
        24,
        6,
        1,
    )
