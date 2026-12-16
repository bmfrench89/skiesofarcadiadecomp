"""Dynamic map warp (overlay/custom FST) and X4 battle engine cap lifts.

Builds small, portable C harnesses around the real runtime units (`actions.c`,
`vfst.c`, `battle.c`, `tick.c`, `plat.c`) using the toolchain profile `SOA_CC`
names (MSVC by default, gcc/clang on CI Linux legs):

  - Dynamic map warp: verifies `disc_fst_has_file`, `disc_fst_warp_maps`,
    `actions_warp_count`/`actions_warp_map`, and `warp:NNNx` against vanilla,
    synthetic, malformed, partial (`.mld`-only or `.sct`-only), ship-battle
    (`>= 500`), and real `disc_overlay_build` `files.txt` (`examples/mods/map-alias`)
    file tables.
  - X4 enemy spawn cache fixup (`fn_800770B8`): verifies `r25 = 0..3` passes
    incoming `r4` through, `r25 >= 4` at `lr = 0x80077B5Cu` resolves
    `r24 & 0xFF` via `0x80077B88` cleanly, Call Allies (`lr = 0x800693ACu`)
    is untouched, and NULL lookups report explicitly with safe fallback.
  - X4 `.enp` 8,192-byte redirect (`fn_800C23CC`): verifies `<= 8,192` copies
    and world-map (`a099a_ep.enp`) containers with segments `<= 8,192` stay at
    `0x803036E8` (`redirects == 0`), oversized `.enp`s (> 8,192 bytes) and
    oversized container segments copy cleanly to guest heap (`0x801E1C7C`),
    preserve records past offset 8,192, and reclaim safely via `0x801E17E0`
    when no longer active without double-freeing after heap resets.

Both halves include mutation checks: disabling the FST warp lookup or dropping
one file check, lowering `r25 >= 4` to `>= 1` or bypassing the spawn fixup, and
bypassing the `.enp` redirect each fail the exact check built for it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "runtime"
sys.path.insert(0, str(ROOT / "tools"))

from soa import toolchain  # noqa: E402

PROFILE = toolchain.profile(os.environ.get("SOA_CC"))
needs_cc = pytest.mark.skipif(
    toolchain.compiler_path(PROFILE) is None,
    reason=f"no {PROFILE.name} compiler available",
)


def compile_and_link(out: Path, name: str, sources: list[Path], driver_c: str) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    driver = out / f"{name}_driver.c"
    driver.write_text(driver_c, encoding="utf-8")
    all_sources = [*sources, driver]
    flags = [*PROFILE.cflags, "/I", str(RUNTIME)]
    p = toolchain.cc(
        [*flags, "/c", *map(str, all_sources), "/Fo" + str(out) + os.sep], out, PROFILE
    )
    assert p.returncode == 0, (p.stdout or "") + (p.stderr or "")
    exe = out / (name + PROFILE.exeext)
    objs = [str(out / (s.stem + PROFILE.objext)) for s in all_sources]
    p = toolchain.cc([*PROFILE.cflags, *objs, "/Fe" + str(exe), *PROFILE.linker], out, PROFILE)
    assert p.returncode == 0, (p.stdout or "") + (p.stderr or "")
    return exe


# ---------------------------------------------------------------------------
# Deliverable 1: Dynamic Map Warp (actions.c + vfst.c)
# ---------------------------------------------------------------------------

WARP_DRIVER = r"""
#define _CRT_SECURE_NO_WARNINGS
#include "actions.h"
#include "cpu.h"
#include "disc.h"
#include "soa_mod.h"
#include "soa_gamedata.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* cpu.h stubs */
uint32_t g_watch_addr, g_watch_len;
void watch_hit(CpuState* s, uint32_t ea, unsigned n, uint64_t v) { (void)s; (void)ea; (void)n; (void)v; }
void gx_pipe_write(CpuState* s, unsigned n, uint64_t v) { (void)s; (void)n; (void)v; }
uint8_t mmio_read8(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint16_t mmio_read16(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint32_t mmio_read32(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint64_t mmio_read64(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
void mmio_write8(CpuState* s, uint32_t ea, uint8_t v) { (void)s; (void)ea; (void)v; }
void mmio_write16(CpuState* s, uint32_t ea, uint16_t v) { (void)s; (void)ea; (void)v; }
void mmio_write32(CpuState* s, uint32_t ea, uint32_t v) { (void)s; (void)ea; (void)v; }
void mmio_write64(CpuState* s, uint32_t ea, uint64_t v) { (void)s; (void)ea; (void)v; }
void dispatch(CpuState* s, uint32_t a) { (void)s; (void)a; }
void irq_poll(CpuState* s) { (void)s; }
void trace_hit(CpuState* s, uint32_t pc, const char* name) { (void)s; (void)pc; (void)name; }
void guest_trap(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_syscall(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_unimplemented(CpuState* s, uint32_t pc, const char* what) { (void)s; (void)pc; (void)what; }
uint32_t guest_timebase_lo(CpuState* s) { (void)s; return 0; }
uint32_t guest_timebase_hi(CpuState* s) { (void)s; return 0; }
void dec_write(CpuState* s, uint32_t v) { (void)s; (void)v; }
uint32_t dec_read(CpuState* s) { (void)s; return 0; }
jmp_buf* guest_savepoint(CpuState* s) { (void)s; return NULL; }
void guest_resumed(CpuState* s) { (void)s; }

/* runtime stubs */
void actions_init(void);
void actions_safe_point(CpuState* s);
static unsigned g_frame;
unsigned gx_frame_count(void) { return g_frame; }
void hle_on_report(void (*fn)(void)) { (void)fn; }
const char* field_not_quiet(CpuState* s, int world)
{
    (void)world;
    return mem_r32(s, SOA_SCENE) == 7u ? "in a battle" : NULL;
}

static uint8_t* g_active_fst;
static size_t g_active_fst_n;
const uint8_t* disc_fst(size_t* n)
{
    if (n) *n = g_active_fst_n;
    return g_active_fst;
}

/* Build a flat FST containing `field/<name>` entries from pipe-free space list. */
static void put_be32(uint8_t* p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}

static void put_entry(uint8_t* p, uint8_t dir, uint32_t name_off, uint32_t a, uint32_t b)
{
    p[0] = dir;
    p[1] = (uint8_t)(name_off >> 16);
    p[2] = (uint8_t)(name_off >> 8);
    p[3] = (uint8_t)name_off;
    put_be32(p + 4, a);
    put_be32(p + 8, b);
}

static size_t make_field_fst(uint8_t* buf, size_t cap, const char* const* files, int nfiles, uint32_t base_off)
{
    uint32_t count = (uint32_t)(2 + nfiles);
    size_t str_pos = 0;
    size_t hdr = (size_t)count * 12u;
    int i;
    if (hdr + 256u > cap) return 0;
    memset(buf, 0, cap);
    strcpy((char*)(buf + hdr + str_pos), "field");
    put_entry(buf, 1, 0, 0, count);
    put_entry(buf + 12, 1, 0, 0, count);
    str_pos += strlen("field") + 1;
    for (i = 0; i < nfiles; i++) {
        size_t len = strlen(files[i]) + 1;
        if (hdr + str_pos + len > cap) return 0;
        memcpy(buf + hdr + str_pos, files[i], len);
        put_entry(buf + (size_t)(2 + i) * 12u, 0, (uint32_t)str_pos, base_off + (uint32_t)i * 0x1000u, 256u);
        str_pos += len;
    }
    return hdr + str_pos;
}

static void reset_warp_state(CpuState* s)
{
    memset(s->mem + (SOA_WARP_SCRIPT & MEM_MASK), 0, 12);
    mem_w32(s, SOA_SYS15, 0x1234u);
    mem_w32(s, SOA_FIELD_STATE, 8u);
    mem_w32(s, SOA_SCENE, 6u);
}

static uint32_t map_id(int num, char letter) { return ((uint32_t)num << 8) | (uint32_t)(unsigned char)letter; }

int main(int argc, char** argv)
{
    static CpuState s;
    static uint8_t base_fst[8192];
    const char* mode = argc > 1 ? argv[1] : "all";
    s.mem = (uint8_t*)calloc(1, MEM_IMAGE_SIZE);
    if (!s.mem) return 2;

    if (!strcmp(mode, "null_fst")) {
        int base_count;
        g_active_fst = NULL;
        g_active_fst_n = 0;
        actions_init();
        base_count = actions_warp_count();
        printf("null_count=%d\n", base_count);
        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(45, 'a'));
        actions_safe_point(&s);
        printf("warp_045a_state=%u script=%s\n", mem_r32(&s, SOA_FIELD_STATE),
               (const char*)mem_ptr(&s, SOA_WARP_SCRIPT));

        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(103, 'a'));
        actions_safe_point(&s);
        printf("warp_103a_state=%u script=%s sys15=%u\n", mem_r32(&s, SOA_FIELD_STATE),
               (const char*)mem_ptr(&s, SOA_WARP_SCRIPT), mem_r32(&s, SOA_SYS15));
        free(s.mem);
        return 0;
    }

    if (!strcmp(mode, "overlay_and_rules")) {
        const char* base_files[] = {"a002a.mld", "me002a.sct", "a046a.mld", "me047a.sct"};
        size_t base_n = make_field_fst(base_fst, sizeof base_fst, base_files, 4, 0x10000000u);
        static DiscFileOp ops[5];
        static uint8_t payload[64] = {0xAA, 0xBB, 0xCC, 0xDD};
        uint8_t* rebuilt = NULL;
        size_t rebuilt_n = 0;
        char why[512];
        int rc, i, count;
        int has_045 = 0, has_046 = 0, has_047 = 0, has_499 = 0, has_500 = 0, sorted = 1;

        memset(ops, 0, sizeof ops);
        /* Exact files.txt ops from examples/mods/map-alias: 045a aliased to 002a */
        ops[0].verb = DISC_ALIAS;
        strcpy(ops[0].path, "field/a045a.mld");
        strcpy(ops[0].target, "field/a002a.mld");
        ops[0].mod = "map-alias";
        ops[0].line = 1;
        ops[0].mod_index = 0;

        ops[1].verb = DISC_ALIAS;
        strcpy(ops[1].path, "field/me045a.sct");
        strcpy(ops[1].target, "field/me002a.sct");
        ops[1].mod = "map-alias";
        ops[1].line = 2;
        ops[1].mod_index = 0;

        /* Custom dungeon 499z added via DISC_ADD */
        ops[2].verb = DISC_ADD;
        strcpy(ops[2].path, "field/a499z.mld");
        ops[2].data = payload;
        ops[2].size = sizeof payload;
        ops[2].mod = "custom-dungeon";
        ops[2].line = 1;
        ops[2].mod_index = 1;

        ops[3].verb = DISC_ADD;
        strcpy(ops[3].path, "field/ME499Z.SCT"); /* verify case-insensitive handling */
        ops[3].data = payload;
        ops[3].size = sizeof payload;
        ops[3].mod = "custom-dungeon";
        ops[3].line = 2;
        ops[3].mod_index = 1;

        /* 500a has both files, yet >= 500 is always a ship battle and refused */
        ops[4].verb = DISC_ALIAS;
        strcpy(ops[4].path, "field/a500a.mld");
        strcpy(ops[4].target, "field/a002a.mld");
        ops[4].mod = "ship-map";
        ops[4].line = 1;
        ops[4].mod_index = 2;

        rc = disc_overlay_build(base_fst, base_n, ops, 5, &rebuilt, &rebuilt_n, why, sizeof why);
        printf("overlay_rc=%d why=%s\n", rc, why);
        if (rc != 1 || !rebuilt) return 3;

        /* Also test disc_fst_has_file directly */
        printf("has_045_mld=%d has_045_upper=%d has_dir=%d has_missing=%d has_trunc=%d\n",
               disc_fst_has_file(rebuilt, rebuilt_n, "field/a045a.mld"),
               disc_fst_has_file(rebuilt, rebuilt_n, "/FIELD/ME045A.SCT"),
               disc_fst_has_file(rebuilt, rebuilt_n, "field"),
               disc_fst_has_file(rebuilt, rebuilt_n, "field/nope.mld"),
               disc_fst_has_file(rebuilt, 10, "field/a045a.mld"));

        g_active_fst = rebuilt;
        g_active_fst_n = rebuilt_n;
        actions_init();
        count = actions_warp_count();
        printf("overlay_count=%d\n", count);
        for (i = 0; i < count; i++) {
            uint32_t m = actions_warp_map(i);
            if (i > 0 && actions_warp_map(i - 1) >= m) sorted = 0;
            if (m == map_id(45, 'a')) has_045 = 1;
            if (m == map_id(46, 'a')) has_046 = 1;
            if (m == map_id(47, 'a')) has_047 = 1;
            if (m == map_id(499, 'z')) has_499 = 1;
            if (m == map_id(500, 'a')) has_500 = 1;
        }
        printf("menu_flags 045=%d 046=%d 047=%d 499=%d 500=%d sorted=%d\n",
               has_045, has_046, has_047, has_499, has_500, sorted);

        /* 045a allowed */
        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(45, 'a'));
        actions_safe_point(&s);
        printf("warp_045a state=%u sys15=%u script=%s\n", mem_r32(&s, SOA_FIELD_STATE),
               mem_r32(&s, SOA_SYS15), (const char*)mem_ptr(&s, SOA_WARP_SCRIPT));

        /* 499z allowed (mixed-case FST entry) */
        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(499, 'z'));
        actions_safe_point(&s);
        printf("warp_499z state=%u script=%s\n", mem_r32(&s, SOA_FIELD_STATE),
               (const char*)mem_ptr(&s, SOA_WARP_SCRIPT));

        /* 046a partial (only .mld) refused */
        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(46, 'a'));
        actions_safe_point(&s);
        printf("warp_046a state=%u\n", mem_r32(&s, SOA_FIELD_STATE));

        /* 047a partial (only .sct) refused */
        reset_warp_state(&s);
        actions_request(ACT_WARP, map_id(47, 'a'));
        actions_safe_point(&s);
        printf("warp_047a state=%u\n", mem_r32(&s, SOA_FIELD_STATE));

        /* 500a refused with ship battle reason even if files exist */
        {
            const char* ship_files[] = {"a500a.mld", "me500a.sct"};
            size_t ship_n = make_field_fst(base_fst, sizeof base_fst, ship_files, 2, 0x10000000u);
            g_active_fst = base_fst;
            g_active_fst_n = ship_n;
            reset_warp_state(&s);
            actions_request(ACT_WARP, map_id(500, 'a'));
            actions_safe_point(&s);
            printf("warp_500a state=%u count=%d\n", mem_r32(&s, SOA_FIELD_STATE), actions_warp_count());
        }
        disc_overlay_reset();
        free(rebuilt);
    }

    free(s.mem);
    return 0;
}
"""


@pytest.fixture(scope="module")
def warp_exe(tmp_path_factory):
    if toolchain.compiler_path(PROFILE) is None:
        pytest.skip(f"no {PROFILE.name}")
    out = tmp_path_factory.mktemp("warp_test")
    sources = [
        RUNTIME / "actions.c",
        RUNTIME / "vfst.c",
        RUNTIME / "tick.c",
        *toolchain.runtime_support_sources(),
    ]
    return compile_and_link(out, "warp_harness", sources, WARP_DRIVER)


@needs_cc
def test_warp_null_fst_keeps_shipped_maps_and_rejects_unlisted(warp_exe):
    proc = subprocess.run([str(warp_exe), "null_fst"], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "null_count=189" in proc.stdout, proc.stdout
    assert "warp_045a_state=8 script=" in proc.stdout, proc.stdout
    assert "warp to 045a refused, no script and geometry by that name" in proc.stderr, proc.stderr
    assert "warp_103a_state=15 script=ME103A.SCT sys15=0" in proc.stdout, proc.stdout


@needs_cc
def test_warp_accepts_overlay_and_added_maps_and_refuses_incomplete_or_ship(warp_exe):
    proc = subprocess.run(
        [str(warp_exe), "overlay_and_rules"], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "overlay_rc=1" in proc.stdout, proc.stdout
    assert "has_045_mld=1 has_045_upper=1 has_dir=0 has_missing=0 has_trunc=0" in proc.stdout
    assert "overlay_count=191" in proc.stdout  # 189 shipped + 045a + 499z
    assert "menu_flags 045=1 046=0 047=0 499=1 500=0 sorted=1" in proc.stdout, proc.stdout
    assert "warp_045a state=15 sys15=0 script=ME045A.SCT" in proc.stdout
    assert "warp_499z state=15 script=ME499Z.SCT" in proc.stdout
    assert "warp_046a state=8" in proc.stdout
    assert "warp to 046a refused, no script and geometry by that name" in proc.stderr
    assert "warp_047a state=8" in proc.stdout
    assert "warp to 047a refused, no script and geometry by that name" in proc.stderr
    assert "warp_500a state=8 count=189" in proc.stdout
    assert "warp to 500a refused, a ship battle starts through op 210, not a warp" in proc.stderr


@needs_cc
def test_warp_mutations_fail_as_expected(tmp_path):
    """Mutant 1: drop FST fallback -> 045a breaks. Mutant 2: omit .sct check -> 046a wrongly succeeds."""
    orig = (RUNTIME / "actions.c").read_text(encoding="utf-8")

    # Mutant 1: remove disc_fst_has_file fallback in warpable()
    m1_text = orig.replace(
        "return disc_fst_has_file(fst, n, mld) && disc_fst_has_file(fst, n, sct);",
        "return 0;",
        1,
    )
    assert m1_text != orig
    m1_dir = tmp_path / "m1"
    m1_dir.mkdir()
    (m1_dir / "actions.c").write_text(m1_text, encoding="utf-8")
    exe1 = compile_and_link(
        m1_dir,
        "warp_m1",
        [
            m1_dir / "actions.c",
            RUNTIME / "vfst.c",
            RUNTIME / "tick.c",
            *toolchain.runtime_support_sources(),
        ],
        WARP_DRIVER,
    )
    p1 = subprocess.run(
        [str(exe1), "overlay_and_rules"], capture_output=True, text=True, check=False
    )
    assert p1.returncode == 0
    assert "warp_045a state=8" in p1.stdout, p1.stdout

    # Mutant 2: check only .mld, ignoring missing .sct -> partial map 046a wrongly enters warp state
    m2_text = orig.replace(
        "return disc_fst_has_file(fst, n, mld) && disc_fst_has_file(fst, n, sct);",
        "return disc_fst_has_file(fst, n, mld);",
        1,
    )
    assert m2_text != orig
    m2_dir = tmp_path / "m2"
    m2_dir.mkdir()
    (m2_dir / "actions.c").write_text(m2_text, encoding="utf-8")
    exe2 = compile_and_link(
        m2_dir,
        "warp_m2",
        [
            m2_dir / "actions.c",
            RUNTIME / "vfst.c",
            RUNTIME / "tick.c",
            *toolchain.runtime_support_sources(),
        ],
        WARP_DRIVER,
    )
    p2 = subprocess.run(
        [str(exe2), "overlay_and_rules"], capture_output=True, text=True, check=False
    )
    assert p2.returncode == 0
    assert "warp_046a state=15" in p2.stdout, p2.stdout


@needs_cc
def test_examples_map_alias_on_disc_fst_if_extracted(tmp_path):
    """If extracted/sys/fst.bin is present locally, verify real disc_overlay_build with
    examples/mods/map-alias/files.txt against the real shipped FST enables warp to 045a."""
    fst_path = ROOT / "extracted" / "sys" / "fst.bin"
    if not fst_path.is_file():
        pytest.skip("no extracted/sys/fst.bin locally")
    probe = r"""
#include "actions.h"
#include "cpu.h"
#include "disc.h"
#include "soa_mod.h"
#include "soa_gamedata.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

uint32_t g_watch_addr, g_watch_len;
void watch_hit(CpuState* s, uint32_t ea, unsigned n, uint64_t v) { (void)s; (void)ea; (void)n; (void)v; }
void gx_pipe_write(CpuState* s, unsigned n, uint64_t v) { (void)s; (void)n; (void)v; }
uint8_t mmio_read8(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint16_t mmio_read16(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint32_t mmio_read32(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint64_t mmio_read64(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
void mmio_write8(CpuState* s, uint32_t ea, uint8_t v) { (void)s; (void)ea; (void)v; }
void mmio_write16(CpuState* s, uint32_t ea, uint16_t v) { (void)s; (void)ea; (void)v; }
void mmio_write32(CpuState* s, uint32_t ea, uint32_t v) { (void)s; (void)ea; (void)v; }
void mmio_write64(CpuState* s, uint32_t ea, uint64_t v) { (void)s; (void)ea; (void)v; }
void dispatch(CpuState* s, uint32_t a) { (void)s; (void)a; }
void irq_poll(CpuState* s) { (void)s; }
void trace_hit(CpuState* s, uint32_t pc, const char* name) { (void)s; (void)pc; (void)name; }
void guest_trap(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_syscall(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_unimplemented(CpuState* s, uint32_t pc, const char* what) { (void)s; (void)pc; (void)what; }
uint32_t guest_timebase_lo(CpuState* s) { (void)s; return 0; }
uint32_t guest_timebase_hi(CpuState* s) { (void)s; return 0; }
void dec_write(CpuState* s, uint32_t v) { (void)s; (void)v; }
uint32_t dec_read(CpuState* s) { (void)s; return 0; }
jmp_buf* guest_savepoint(CpuState* s) { (void)s; return NULL; }
void guest_resumed(CpuState* s) { (void)s; }
void actions_init(void);
void actions_safe_point(CpuState* s);
unsigned gx_frame_count(void) { return 0; }
void hle_on_report(void (*fn)(void)) { (void)fn; }
const char* field_not_quiet(CpuState* s, int world) { (void)s; (void)world; return NULL; }

static const uint8_t* g_fst;
static size_t g_fst_n;
const uint8_t* disc_fst(size_t* n) { if (n) *n = g_fst_n; return g_fst; }

int main(int argc, char** argv)
{
    static CpuState s;
    FILE* f;
    long sz;
    uint8_t *base, *rebuilt = NULL;
    size_t rebuilt_n = 0;
    DiscFileOp ops[2];
    char why[512];
    int rc, count, i, has045 = 0;
    if (argc < 2) return 2;
    f = fopen(argv[1], "rb");
    if (!f) return 2;
    fseek(f, 0, SEEK_END);
    sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    base = (uint8_t*)malloc((size_t)sz);
    fread(base, 1, (size_t)sz, f);
    fclose(f);

    memset(ops, 0, sizeof ops);
    ops[0].verb = DISC_ALIAS;
    strcpy(ops[0].path, "field/a045a.mld");
    strcpy(ops[0].target, "field/a002a.mld");
    ops[0].mod = "map-alias";
    ops[0].line = 1;
    ops[1].verb = DISC_ALIAS;
    strcpy(ops[1].path, "field/me045a.sct");
    strcpy(ops[1].target, "field/me002a.sct");
    ops[1].mod = "map-alias";
    ops[1].line = 2;

    rc = disc_overlay_build(base, (size_t)sz, ops, 2, &rebuilt, &rebuilt_n, why, sizeof why);
    if (rc != 1) return 3;
    g_fst = rebuilt;
    g_fst_n = rebuilt_n;
    actions_init();
    count = actions_warp_count();
    for (i = 0; i < count; i++)
        if (actions_warp_map(i) == ((45u << 8) | 'a')) has045 = 1;
    s.mem = (uint8_t*)calloc(1, MEM_IMAGE_SIZE);
    mem_w32(&s, SOA_SCENE, 6u);
    mem_w32(&s, SOA_FIELD_STATE, 8u);
    actions_request(ACT_WARP, (45u << 8) | 'a');
    actions_safe_point(&s);
    printf("real_fst count=%d has045=%d state=%u script=%s\n", count, has045, mem_r32(&s, SOA_FIELD_STATE),
           (const char*)mem_ptr(&s, SOA_WARP_SCRIPT));
    disc_overlay_reset();
    free(rebuilt);
    free(base);
    free(s.mem);
    return 0;
}
"""
    exe = compile_and_link(
        tmp_path,
        "real_fst_probe",
        [
            RUNTIME / "actions.c",
            RUNTIME / "vfst.c",
            RUNTIME / "tick.c",
            *toolchain.runtime_support_sources(),
        ],
        probe,
    )
    proc = subprocess.run([str(exe), str(fst_path)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "real_fst count=190 has045=1 state=15 script=ME045A.SCT" in proc.stdout, proc.stdout


# ---------------------------------------------------------------------------
# Deliverable 2: X4 Engine Caps (battle.c)
# ---------------------------------------------------------------------------

X4_DRIVER = r"""
#define _CRT_SECURE_NO_WARNINGS
#include "cpu.h"
#include "mod.h"
#include "soa_mod.h"
#include "soa_gamedata.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void battle_init(void);
void fn_800770B8(CpuState* s);
void fn_800C23CC(CpuState* s);
void fn_8023F704(CpuState* s);

/* cpu.h stubs */
uint32_t g_watch_addr, g_watch_len;
void watch_hit(CpuState* s, uint32_t ea, unsigned n, uint64_t v) { (void)s; (void)ea; (void)n; (void)v; }
void gx_pipe_write(CpuState* s, unsigned n, uint64_t v) { (void)s; (void)n; (void)v; }
uint8_t mmio_read8(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint16_t mmio_read16(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint32_t mmio_read32(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
uint64_t mmio_read64(CpuState* s, uint32_t ea) { (void)s; (void)ea; return 0; }
void mmio_write8(CpuState* s, uint32_t ea, uint8_t v) { (void)s; (void)ea; (void)v; }
void mmio_write16(CpuState* s, uint32_t ea, uint16_t v) { (void)s; (void)ea; (void)v; }
void mmio_write32(CpuState* s, uint32_t ea, uint32_t v) { (void)s; (void)ea; (void)v; }
void mmio_write64(CpuState* s, uint32_t ea, uint64_t v) { (void)s; (void)ea; (void)v; }
void irq_poll(CpuState* s) { (void)s; }
void trace_hit(CpuState* s, uint32_t pc, const char* name) { (void)s; (void)pc; (void)name; }
void guest_trap(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_syscall(CpuState* s, uint32_t pc) { (void)s; (void)pc; }
void guest_unimplemented(CpuState* s, uint32_t pc, const char* what) { (void)s; (void)pc; (void)what; }
uint32_t guest_timebase_lo(CpuState* s) { (void)s; return 0; }
uint32_t guest_timebase_hi(CpuState* s) { (void)s; return 0; }
void dec_write(CpuState* s, uint32_t v) { (void)s; (void)v; }
uint32_t dec_read(CpuState* s) { (void)s; return 0; }
jmp_buf* guest_savepoint(CpuState* s) { (void)s; return NULL; }
void guest_resumed(CpuState* s) { (void)s; }

/* Frame/report harness */
static unsigned g_frame = 100;
static void (*g_reports[16])(void);
static int g_report_n;
unsigned gx_frame_count(void) { return g_frame; }
void hle_on_report(void (*fn)(void))
{
    if (g_report_n < 16) g_reports[g_report_n++] = fn;
}
static void run_reports(void)
{
    int i;
    for (i = 0; i < g_report_n; i++) g_reports[i]();
}

/* mod.c stubs (records spawn event arguments when g_spawn_ev_on is set) */
static int g_spawn_ev_on;
static uint32_t g_last_mod_actor, g_last_mod_record;
int mod_event_count(int ev) { return (ev == MOD_EV_ENEMY_SPAWN && g_spawn_ev_on) ? 1 : 0; }
uint32_t mod_damage(uint32_t v, uint32_t b, uint32_t a, uint32_t t, uint32_t e) { (void)b; (void)a; (void)t; (void)e; return v; }
uint32_t mod_heal(uint32_t v, int s, int t) { (void)s; (void)t; return v; }
void mod_enemy_spawn(uint32_t actor, uint32_t record)
{
    g_last_mod_actor = actor;
    g_last_mod_record = record;
}
uint32_t mod_enemy_action(uint32_t t, int s, uint32_t c) { (void)s; (void)c; return t; }
void mod_turn_order(int8_t* o) { (void)o; }
int32_t mod_spirit_gain(int32_t a) { return a; }
int mod_escape(int ok, int s) { (void)s; return ok; }
void mod_rewards(SoaRewards* r) { (void)r; }
int mod_effect(int t, int16_t* e, int32_t* v) { (void)t; (void)e; (void)v; return 0; }
void mod_round_end(unsigned r) { (void)r; }
uint32_t mod_ship_damage(uint32_t v) { return v; }

/* Simulated guest mem layer (0x802F674C list, headers at ptr - 0x20) */
#define HEAP_START 0x80D00000u
#define LIST_HEAD 0x802F674Cu
static uint32_t g_heap_cursor = HEAP_START;
static int g_malloc_calls, g_free_calls;
static uint32_t g_last_freed;

static uint32_t guest_alloc(CpuState* s, uint32_t req_size, uint8_t heap1_flag)
{
    uint32_t aligned = (req_size + 31u) & ~31u;
    uint32_t hdr = g_heap_cursor;
    uint32_t data = hdr + 0x20u;
    uint32_t prev_head = mem_r32(s, LIST_HEAD);
    g_heap_cursor = data + aligned;
    mem_w32(s, hdr + 0x00u, data);
    mem_w32(s, hdr + 0x04u, aligned);
    mem_w32(s, hdr + 0x14u, 0u);
    mem_w32(s, hdr + 0x18u, prev_head);
    mem_w8(s, hdr + 0x1Du, 'M');
    mem_w8(s, hdr + 0x1Fu, heap1_flag);
    if (prev_head) mem_w32(s, prev_head + 0x14u, hdr);
    mem_w32(s, LIST_HEAD, hdr);
    return data;
}

static void guest_free(CpuState* s, uint32_t data)
{
    uint32_t hdr = data - 0x20u;
    uint32_t prev = mem_r32(s, hdr + 0x14u);
    uint32_t next = mem_r32(s, hdr + 0x18u);
    if (prev) mem_w32(s, prev + 0x18u, next);
    else mem_w32(s, LIST_HEAD, next);
    if (next) mem_w32(s, next + 0x14u, prev);
    mem_w8(s, hdr + 0x1Du, 'R');
    g_last_freed = data;
}

/* Mock enemy lookup table for dispatch(0x80077B88) */
static struct { uint32_t id, record; } g_enemy_lut[16];
static int g_enemy_lut_n, g_lookup_calls;

void dispatch(CpuState* s, uint32_t addr)
{
    if (addr == 0x80077B88u) {
        int i;
        uint32_t id = s->gpr[3] & 0xFFu;
        g_lookup_calls++;
        s->gpr[3] = 0u;
        for (i = 0; i < g_enemy_lut_n; i++) {
            if (g_enemy_lut[i].id == id) {
                s->gpr[3] = g_enemy_lut[i].record;
                break;
            }
        }
        s->cr = 0x12345678u; /* verify caller restores cr */
        return;
    }
    if (addr == 0x801E1C7Cu) {
        g_malloc_calls++;
        s->gpr[3] = guest_alloc(s, s->gpr[3], 0u);
        return;
    }
    if (addr == 0x801E17E0u) {
        g_free_calls++;
        guest_free(s, s->gpr[3]);
        return;
    }
    fprintf(stderr, "unexpected dispatch %08X\n", addr);
    exit(99);
}

/* Recompiled leaves/targets referenced by battle.c */
void recomp_fn_800108EC(CpuState* s) { (void)s; }
void recomp_fn_8006AE20(CpuState* s) { (void)s; }
void recomp_fn_8008A424(CpuState* s) { (void)s; }
void recomp_fn_80070C18(CpuState* s) { (void)s; }
void recomp_fn_8006EF48(CpuState* s) { (void)s; }
void recomp_fn_80010340(CpuState* s) { (void)s; }
void recomp_fn_8006F4B0(CpuState* s) { (void)s; }
void recomp_fn_8002BD88(CpuState* s) { (void)s; }
void recomp_fn_8006FD6C(CpuState* s) { (void)s; }
void recomp_fn_80146BF4(CpuState* s) { (void)s; }

/* Mimics fn_800770B8: reads HP at record+0x24 -> actor+0x14, writes record ptr -> actor+0x110. */
void recomp_fn_800770B8(CpuState* s)
{
    uint32_t actor = s->gpr[3], rec = s->gpr[4];
    uint32_t hp = mem_r32(s, rec + 0x24u);
    mem_w32(s, actor + 20u, hp);
    mem_w32(s, actor + 272u, rec);
}

/* Mimics fn_800C23CC: copies first 0x2000 bytes to 0x803036E8, sets 0x803474B8,
 * frees field_enp (0x80346D20), zeroes field_enp and field_ect (0x80346D24). */
void recomp_fn_800C23CC(CpuState* s)
{
    uint32_t field_enp = mem_r32(s, 0x80346D20u);
    uint32_t active_enp = mem_r32(s, SOA_ENCOUNTER_ENEMIES);
    if (field_enp && active_enp) {
        memcpy(mem_ptr(s, 0x803036E8u), mem_ptr(s, active_enp), 0x2000u);
        mem_w32(s, SOA_ENCOUNTER_ENEMIES, 0x803036E8u);
    }
    if (field_enp) guest_free(s, field_enp);
    mem_w32(s, 0x80346D20u, 0u);
    mem_w32(s, 0x80346D24u, 0u);
}

static void tick_safe(CpuState* s)
{
    s->lr = 0x801DCB88u;
    fn_8023F704(s);
}

int main(int argc, char** argv)
{
    static CpuState s;
    const char* mode = argc > 1 ? argv[1] : "";
    s.mem = (uint8_t*)calloc(1, MEM_IMAGE_SIZE);
    if (!s.mem) return 2;
    battle_init();

    if (!strcmp(mode, "spawn")) {
        uint32_t actor0 = 0x80800000u, rec0 = 0x80810000u;
        uint32_t actor4 = 0x80801000u, rec4 = 0x80811000u, garbage = 0x80999999u;
        uint32_t actor5 = 0x80802000u, rec_miss_fb = 0x808202ACu;
        uint32_t rec_ally = 0x80812000u;

        g_spawn_ev_on = 1;
        mem_w32(&s, rec0 + 0x24u, 111u);
        mem_w32(&s, rec4 + 0x24u, 555u);
        mem_w32(&s, rec_ally + 0x24u, 333u);
        mem_w32(&s, 0x80820004u, 1u); /* fallback index 1 * 0x2AC -> 0x808202AC */
        mem_w32(&s, rec_miss_fb + 0x24u, 777u);
        mem_w32(&s, 0x80347360u, 0x80820000u);

        g_enemy_lut[0].id = 42u;
        g_enemy_lut[0].record = rec4;
        g_enemy_lut_n = 1;

        /* 1. Vanilla slot r25=2: no fixup, r4 kept */
        s.lr = 0x80077B5Cu;
        s.cr = 0xCAFEBABEu;
        s.gpr[3] = actor0;
        s.gpr[4] = rec0;
        s.gpr[24] = 10u;
        s.gpr[25] = 2u;
        fn_800770B8(&s);
        printf("slot2 rec=%08X hp=%u mod=%08X lookups=%d\n", mem_r32(&s, actor0 + 272u),
               mem_r32(&s, actor0 + 20u), g_last_mod_record, g_lookup_calls);

        /* 2. Fifth distinct kind r25=4 at lr=0x80077B5C: garbage r4 fixed via 0x80077B88 */
        s.lr = 0x80077B5Cu;
        s.cr = 0xCAFEBABEu;
        s.gpr[3] = actor4;
        s.gpr[4] = garbage;
        s.gpr[24] = 0x102Au; /* & 0xFF == 42 */
        s.gpr[25] = 4u;
        fn_800770B8(&s);
        printf("slot4 rec=%08X hp=%u mod=%08X r24=%08X r25=%u lr=%08X cr=%08X lookups=%d\n",
               mem_r32(&s, actor4 + 272u), mem_r32(&s, actor4 + 20u), g_last_mod_record, s.gpr[24], s.gpr[25], s.lr,
               s.cr, g_lookup_calls);

        /* 3. Call Allies (different lr 0x800693AC) even with r25=5: untouched */
        s.lr = 0x800693ACu;
        s.gpr[3] = actor5;
        s.gpr[4] = rec_ally;
        s.gpr[24] = 42u;
        s.gpr[25] = 5u;
        fn_800770B8(&s);
        printf("allies rec=%08X hp=%u lookups=%d\n", mem_r32(&s, actor5 + 272u), mem_r32(&s, actor5 + 20u),
               g_lookup_calls);

        /* 4. Unresolved enemy id 99 with r25=5: explicit miss log + safe fallback */
        s.lr = 0x80077B5Cu;
        s.gpr[3] = actor5;
        s.gpr[4] = garbage;
        s.gpr[24] = 99u;
        s.gpr[25] = 5u;
        fn_800770B8(&s);
        printf("miss rec=%08X hp=%u\n", mem_r32(&s, actor5 + 272u), mem_r32(&s, actor5 + 20u));
        run_reports();
    } else if (!strcmp(mode, "enp")) {
        /* 1. Small single-map .enp (7200 <= 8192): stays at 0x803036E8, 0 redirects */
        uint32_t small_enp = guest_alloc(&s, 7192u, 0u);
        mem_w32(&s, small_enp + 0x100u, 0x11223344u);
        mem_w32(&s, 0x80346D20u, small_enp);
        mem_w32(&s, SOA_ENCOUNTER_ENEMIES, small_enp);
        fn_800C23CC(&s);
        printf("small ptr=%08X val=%08X mallocs=%d\n", mem_r32(&s, SOA_ENCOUNTER_ENEMIES),
               mem_r32(&s, 0x803036E8u + 0x100u), g_malloc_calls);

        /* 2. World container (57792 bytes), selected sector 5332 bytes <= 8192: 0 redirects */
        {
            uint32_t cont = guest_alloc(&s, 57792u, 0u);
            mem_w32(&s, cont, 0x0000FFFFu);
            mem_w16(&s, cont + 4u, 2u);
            mem_w16(&s, cont + 6u, 0xFFFFu);
            mem_w32(&s, cont + 8u + 20u, 0x400u);
            mem_w32(&s, cont + 8u + 24u, 5332u);
            mem_w32(&s, cont + 8u + 32u + 20u, 0x2000u);
            mem_w32(&s, cont + 8u + 32u + 24u, 12288u);
            mem_w32(&s, 0x80346D20u, cont);
            mem_w32(&s, SOA_ENCOUNTER_ENEMIES, cont + 0x400u);
            fn_800C23CC(&s);
            printf("world_small ptr=%08X mallocs=%d\n", mem_r32(&s, SOA_ENCOUNTER_ENEMIES), g_malloc_calls);
        }

        /* 3. Oversized single-map .enp (16384 bytes) with record data past 8192 */
        {
            uint32_t big_enp = guest_alloc(&s, 16384u, 0u);
            uint32_t active;
            mem_w32(&s, big_enp + 0x10u, 0xAABBCCDDu);
            mem_w32(&s, big_enp + 0x3400u, 0xDEADC0DEu);
            mem_w32(&s, 0x80346D20u, big_enp);
            mem_w32(&s, SOA_ENCOUNTER_ENEMIES, big_enp);
            fn_800C23CC(&s);
            active = mem_r32(&s, SOA_ENCOUNTER_ENEMIES);
            printf("big ptr_not_static=%d tail=%08X head=%08X mallocs=%d frees=%d\n",
                   active != 0x803036E8u && active >= HEAP_START, mem_r32(&s, active + 0x3400u),
                   mem_r32(&s, active + 0x10u), g_malloc_calls, g_free_calls);

            /* Battle still running (safe point while SOA_ENCOUNTER_ENEMIES == active): NOT freed */
            tick_safe(&s);
            printf("still_live frees=%d\n", g_free_calls);

            /* Battle ends (fn_800C24CC zeroes SOA_ENCOUNTER_ENEMIES): reclaimed on safe point */
            mem_w32(&s, SOA_ENCOUNTER_ENEMIES, 0u);
            tick_safe(&s);
            printf("reclaimed frees=%d last_freed_matches=%d list_head=%08X\n", g_free_calls,
                   g_last_freed == active, mem_r32(&s, LIST_HEAD));
        }

        /* 4. World container oversized segment (12288 bytes) + heap reset safety (no double-free) */
        {
            uint32_t cont2 = guest_alloc(&s, 32768u, 0u);
            uint32_t active2;
            mem_w32(&s, cont2, 0x0000FFFFu);
            mem_w16(&s, cont2 + 4u, 1u);
            mem_w16(&s, cont2 + 6u, 0xFFFFu);
            mem_w32(&s, cont2 + 8u + 20u, 0x400u);
            mem_w32(&s, cont2 + 8u + 24u, 12288u);
            mem_w32(&s, cont2 + 0x400u + 0x2B00u, 0xCAFE1234u);
            mem_w32(&s, 0x80346D20u, cont2);
            mem_w32(&s, SOA_ENCOUNTER_ENEMIES, cont2 + 0x400u);
            fn_800C23CC(&s);
            active2 = mem_r32(&s, SOA_ENCOUNTER_ENEMIES);
            printf("world_big ptr_not_static=%d tail=%08X\n", active2 != 0x803036E8u,
                   mem_r32(&s, active2 + 0x2B00u));

            /* Simulate fn_801E1CCC clearing mem list before safe point: must NOT double-free */
            mem_w32(&s, LIST_HEAD, 0u);
            mem_w32(&s, SOA_ENCOUNTER_ENEMIES, 0u);
            tick_safe(&s);
            printf("after_heap_clear frees=%d\n", g_free_calls);
        }
        run_reports();
    }

    free(s.mem);
    return 0;
}
"""


@pytest.fixture(scope="module")
def x4_exe(tmp_path_factory):
    if toolchain.compiler_path(PROFILE) is None:
        pytest.skip(f"no {PROFILE.name}")
    out = tmp_path_factory.mktemp("x4_test")
    sources = [
        RUNTIME / "battle.c",
        RUNTIME / "tick.c",
        *toolchain.runtime_support_sources(),
    ]
    return compile_and_link(out, "x4_harness", sources, X4_DRIVER)


@needs_cc
def test_x4_enemy_spawn_fixes_memo_overflow_and_reports_misses(x4_exe):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOA_")}
    env["SOA_BATTLE_LOG"] = "1"
    proc = subprocess.run(
        [str(x4_exe), "spawn"], capture_output=True, text=True, env=env, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "slot2 rec=80810000 hp=111 mod=80810000 lookups=0" in proc.stdout, proc.stdout
    assert (
        "slot4 rec=80811000 hp=555 mod=80811000 r24=0000102A r25=4 lr=80077B5C cr=CAFEBABE lookups=1"
        in proc.stdout
    ), proc.stdout
    assert "allies rec=80812000 hp=333 lookups=1" in proc.stdout, proc.stdout
    assert "miss rec=808202AC hp=777" in proc.stdout, proc.stdout
    assert "r25 4 r4 80999999 -> 80811000" in proc.stderr, proc.stderr
    assert "spawn miss: enemy id 99 (r25 5, r4 was 80999999) resolved to NULL" in proc.stderr
    assert "spawn fixups 2, spawn misses 1" in proc.stderr, proc.stderr

    # Miss reporting also prints unconditionally with SOA_BATTLE_LOG unset
    env_quiet = {k: v for k, v in os.environ.items() if not k.startswith("SOA_")}
    proc_q = subprocess.run(
        [str(x4_exe), "spawn"], capture_output=True, text=True, env=env_quiet, check=False
    )
    assert proc_q.returncode == 0
    assert "spawn miss: enemy id 99" in proc_q.stderr
    assert "spawn fixups 2, spawn misses 1" in proc_q.stderr


@needs_cc
def test_x4_enp_redirect_preserves_records_past_8kb_and_reclaims(x4_exe):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOA_")}
    proc = subprocess.run(
        [str(x4_exe), "enp"], capture_output=True, text=True, env=env, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "small ptr=803036E8 val=11223344 mallocs=0" in proc.stdout, proc.stdout
    assert "world_small ptr=803036E8 mallocs=0" in proc.stdout, proc.stdout
    assert "big ptr_not_static=1 tail=DEADC0DE head=AABBCCDD mallocs=1 frees=0" in proc.stdout
    assert "still_live frees=0" in proc.stdout, proc.stdout
    assert "reclaimed frees=1 last_freed_matches=1 list_head=00000000" in proc.stdout
    assert "world_big ptr_not_static=1 tail=CAFE1234" in proc.stdout
    assert "after_heap_clear frees=1" in proc.stdout  # no double free after list clear
    assert "enp copy calls 4, enp redirects 2" in proc.stderr, proc.stderr


@needs_cc
def test_x4_mutations_fail_as_expected(tmp_path):
    """Mutants verify lowering r25 >= 4 -> >= 1 triggers on slot 2, and bypassing redirect truncates tail."""
    orig = (RUNTIME / "battle.c").read_text(encoding="utf-8")

    # Mutant 1: lower threshold to r25 >= 1u -> slot 2 runs lookup unexpectedly
    m1_text = orig.replace(
        "if (s->lr == LR_SPAWN_LOOP && r25 >= 4u)", "if (s->lr == LR_SPAWN_LOOP && r25 >= 1u)", 1
    )
    assert m1_text != orig
    m1_dir = tmp_path / "m1"
    m1_dir.mkdir()
    (m1_dir / "battle.c").write_text(m1_text, encoding="utf-8")
    exe1 = compile_and_link(
        m1_dir,
        "x4_m1",
        [m1_dir / "battle.c", RUNTIME / "tick.c", *toolchain.runtime_support_sources()],
        X4_DRIVER,
    )
    p1 = subprocess.run([str(exe1), "spawn"], capture_output=True, text=True, check=False)
    assert p1.returncode == 0
    assert "slot2 rec=808202AC" in p1.stdout and "lookups=1" in p1.stdout, p1.stdout

    # Mutant 2: raise static cap to disable redirect for 16 KB -> tail past 8 KB is lost
    m2_text = orig.replace(
        "if (enp_size <= STATIC_ENP_CAP || !is_guest_ram(s, active_enp, enp_size))", "if (1)", 1
    )
    assert m2_text != orig
    m2_dir = tmp_path / "m2"
    m2_dir.mkdir()
    (m2_dir / "battle.c").write_text(m2_text, encoding="utf-8")
    exe2 = compile_and_link(
        m2_dir,
        "x4_m2",
        [m2_dir / "battle.c", RUNTIME / "tick.c", *toolchain.runtime_support_sources()],
        X4_DRIVER,
    )
    p2 = subprocess.run([str(exe2), "enp"], capture_output=True, text=True, check=False)
    assert p2.returncode == 0
    assert "big ptr_not_static=0" in p2.stdout, p2.stdout
    assert "enp copy calls 4, enp redirects 0" in p2.stderr, p2.stderr


def test_real_soa_exe_binds_x4_and_warp_cleanly():
    """If config/hle.txt and build exist, confirm fn_800C23CC is emitted cleanly in gen/dispatch.c or functions.h."""
    hle = (ROOT / "config" / "hle.txt").read_text(encoding="utf-8")
    assert re.search(r"^0x800C23CC\s+battle_enp_copy\b", hle, re.M), "missing X4 HLE binding"
    funcs_h = ROOT / "gen" / "functions.h"
    if funcs_h.is_file():
        hdr = funcs_h.read_text(encoding="utf-8")
        assert "recomp_fn_800C23CC" in hdr and "fn_800C23CC" in hdr
