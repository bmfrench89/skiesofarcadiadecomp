"""Android cross-compilation and static checks for native mods (L12g).

Tests `tools/soa/android_mods.py` and `tools/mod.py` (`build --target` and
`check --target`) across unit tests (no compiler required) and integration
tests using llvm-mingw + `vendor/android-sysroot` (run under CI's
`android-route` leg with no skips, and locally whenever fetched).
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import mod as kit  # noqa: E402
from soa import android_mods, elfcheck, modkit, toolchain  # noqa: E402

route = pytest.mark.skipif(
    toolchain.compiler_path(toolchain.ANDROID_ARM64) is None,
    reason=(
        "no llvm-mingw or no Android sysroot (python tools/fetch_mingw.py, then "
        "python tools/fetch_android_sysroot.py)"
    ),
)
HOST_PROFILE = toolchain.profile(os.environ.get("SOA_CC"))
has_host_cc = pytest.mark.skipif(
    toolchain.compiler_path(HOST_PROFILE) is None,
    reason=f"no {HOST_PROFILE.name} compiler",
)


def run(capsys, *argv: str) -> tuple[int, str]:
    rc = kit.main(list(argv))
    return rc, capsys.readouterr().out


def write_fake_dol(path: Path) -> str:
    path.write_bytes(modkit.fake_dol())
    return modkit.FAKE_SHA


def make_synthetic_elf(
    path: Path,
    *,
    machine: int = elfcheck.EM_AARCH64,
    elf_class: int = 2,
    elf_data: int = 1,
    elf_type: int = 3,
    load_align: int = 16384,
    needed: tuple[str, ...] = ("libc.so",),
    exports: tuple[str, ...] = ("soa_mod_init",),
    imports: tuple[tuple[str, bool], ...] = (("snprintf", False),),
    textrel: bool = False,
    unend_shstr: bool = False,
) -> Path:
    """Build a minimal ELF64 LE shared object accepted by elfcheck.read()."""
    shstr = bytearray(b"\0.shstrtab\0.dynstr\0.dynsym\0.dynamic\0")
    shstr_names = {
        "null": 0,
        ".shstrtab": shstr.index(b".shstrtab"),
        ".dynstr": shstr.index(b".dynstr"),
        ".dynsym": shstr.index(b".dynsym"),
        ".dynamic": shstr.index(b".dynamic"),
    }
    if unend_shstr:
        shstr[-1] = ord("x")

    dynstr = bytearray(b"\0")

    def add_str(s: str) -> int:
        off = len(dynstr)
        dynstr.extend(s.encode("utf-8") + b"\0")
        return off

    dynamic = bytearray()
    for dep in needed:
        dynamic.extend(struct.pack("<qQ", elfcheck.DT_NEEDED, add_str(dep)))
    if textrel:
        dynamic.extend(struct.pack("<qQ", elfcheck.DT_FLAGS, elfcheck.DF_TEXTREL))
    dynamic.extend(struct.pack("<qQ", 0, 0))

    dynsym = bytearray(24)  # STN_UNDEF
    for name in exports:
        st_info = (1 << 4) | 2  # STB_GLOBAL | STT_FUNC
        dynsym.extend(struct.pack("<IBBHQQ", add_str(name), st_info, 0, 1, 0, 0))
    for name, weak in imports:
        bind = elfcheck.STB_WEAK if weak else 1
        dynsym.extend(struct.pack("<IBBHQQ", add_str(name), (bind << 4) | 2, 0, 0, 0, 0))

    phoff = 64
    ph_size = 56
    sec_off = phoff + ph_size
    sections_data = [
        (shstr_names[".shstrtab"], 3, bytes(shstr), 0),
        (shstr_names[".dynstr"], 3, bytes(dynstr), 0),
        (shstr_names[".dynsym"], elfcheck.SHT_DYNSYM, bytes(dynsym), 2),
        (shstr_names[".dynamic"], elfcheck.SHT_DYNAMIC, bytes(dynamic), 2),
    ]
    sec_offsets: list[tuple[int, int, int, int, int]] = [(0, 0, 0, 0, 0)]
    cursor = sec_off
    payload = bytearray()
    for sname, stype, blob, link in sections_data:
        sec_offsets.append((sname, stype, cursor, len(blob), link))
        payload.extend(blob)
        cursor += len(blob)

    shoff = cursor
    shnum = len(sec_offsets)
    ehdr = bytearray(64)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = elf_class
    ehdr[5] = elf_data
    ehdr[6] = 1
    struct.pack_into("<HHI", ehdr, 16, elf_type, machine, 1)
    struct.pack_into("<QQ", ehdr, 32, phoff, shoff)
    struct.pack_into("<HHHHH", ehdr, 54, 56, 1, 64, shnum, 1)

    phdr = bytearray(56)
    struct.pack_into("<I", phdr, 0, elfcheck.PT_LOAD)
    struct.pack_into("<Q", phdr, 48, load_align)

    shdrs = bytearray()
    for sname, stype, off, size, link in sec_offsets:
        shdr = bytearray(64)
        struct.pack_into("<II", shdr, 0, sname, stype)
        struct.pack_into("<QQ", shdr, 24, off, size)
        struct.pack_into("<I", shdr, 40, link)
        shdrs.extend(shdr)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(ehdr) + bytes(phdr) + bytes(payload) + bytes(shdrs))
    return path


def make_pe_dll(path: Path, machine: int = 0x8664) -> Path:
    buf = bytearray(0x200)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", buf, 0x84, machine)
    struct.pack_into("<H", buf, 0x80 + 22, 0x2000)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(buf))
    return path


# ---- unit tests (no compiler needed) ---------------------------------------


def test_parse_targets_expands_aliases_and_deduplicates():
    assert android_mods.parse_targets(None) == ["host"]
    assert android_mods.parse_targets(["host"]) == ["host"]
    assert android_mods.parse_targets(["android-arm64"]) == ["android-arm64"]
    assert android_mods.parse_targets(["android-x86_64"]) == ["android-x86_64"]
    assert android_mods.parse_targets(["android"]) == ["android-arm64", "android-x86_64"]
    assert android_mods.parse_targets(["all"]) == ["host", "android-arm64", "android-x86_64"]
    assert android_mods.parse_targets(["android-x86_64,host", "android-arm64,host"]) == [
        "android-x86_64",
        "host",
        "android-arm64",
    ]
    for bad in ([""], ["android-arm64,"], ["mips64"]):
        with pytest.raises(ValueError):
            android_mods.parse_targets(bad)


def test_output_layout_keeps_host_and_android_abis_separate(tmp_path, capsys):
    arm64 = android_mods.lib_path(tmp_path, android_mods.TARGETS["android-arm64"])
    x86_64 = android_mods.lib_path(tmp_path, android_mods.TARGETS["android-x86_64"])
    assert arm64 == tmp_path / "android" / "arm64-v8a" / "mod.so"
    assert x86_64 == tmp_path / "android" / "x86_64" / "mod.so"
    assert len({arm64, x86_64, tmp_path / "mod.dll", tmp_path / "mod.so"}) == 4

    run(capsys, "new", str(tmp_path / "m"), "--dll")
    rc, out = run(
        capsys,
        "build",
        str(tmp_path / "m"),
        "--target",
        "android-arm64,android-x86_64",
        "--out",
        str(tmp_path / "single.so"),
    )
    assert rc == 1 and "single target" in out


def test_preflight_reports_missing_sysroot_or_wrong_clang(tmp_path, monkeypatch, capsys):
    run(capsys, "new", str(tmp_path / "m"), "--dll")
    monkeypatch.setattr(toolchain, "compiler_path", lambda _p: None)
    monkeypatch.setattr(toolchain, "android_places", lambda: ["place-a", "place-b"])
    rc, out = run(capsys, "build", str(tmp_path / "m"), "--target", "android-arm64")
    assert rc == 1
    assert "no compiler or no Android sysroot" in out
    assert "place-a" in out and "place-b" in out
    assert not (tmp_path / "m" / "android").exists()

    monkeypatch.setattr(toolchain, "compiler_path", lambda _p: "/fake/clang")
    monkeypatch.setattr(toolchain, "mingw_identity_problem", lambda _exe: "wrong clang version 99")
    rc, out = run(capsys, "build", str(tmp_path / "m"), "--target", "android-x86_64")
    assert rc == 1 and "wrong clang version 99" in out and "fetch_mingw.py" in out


def test_preflight_catches_damaged_default_sysroot(tmp_path, monkeypatch):
    import fetch_android_sysroot

    default_sysroot = android_mods.ROOT / "vendor" / "android-sysroot"
    monkeypatch.setattr(toolchain, "compiler_path", lambda _p: "/fake/clang")
    monkeypatch.setattr(toolchain, "mingw_identity_problem", lambda _exe: None)
    monkeypatch.setattr(toolchain, "android_sysroot", lambda: default_sysroot)
    monkeypatch.setattr(fetch_android_sysroot, "verify", lambda _v: ["missing stdint.h"])
    why = android_mods.preflight_problem(android_mods.TARGETS["android-arm64"])
    assert why and "missing stdint.h" in why and "fetch_android_sysroot.py" in why


def test_android_library_problems_catches_every_broken_elf(tmp_path):
    """Mutating one property of a valid ELF mod must trigger its specific refusal."""
    arm64 = android_mods.TARGETS["android-arm64"]
    x64 = android_mods.TARGETS["android-x86_64"]

    ok = make_synthetic_elf(tmp_path / "ok.so")
    assert android_mods.android_library_problems(ok, arm64) == []
    assert (
        android_mods.android_library_problems(
            make_synthetic_elf(
                tmp_path / "weak.so", imports=(("snprintf", False), ("_weak_hook", True))
            ),
            arm64,
        )
        == []
    )

    # 1. Wrong machine (x86_64 checked against arm64, and Windows PE DLL)
    probs = android_mods.android_library_problems(ok, x64)
    assert probs and "64-bit ARM" in probs[0] and "android-x86_64" in probs[0]
    pe_probs = android_mods.android_library_problems(make_pe_dll(tmp_path / "win.so"), arm64)
    assert pe_probs and "Windows PE" in pe_probs[0]

    # 2. Not 64-bit, not ET_DYN, damaged section names
    assert (
        "64-bit"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "c32.so", elf_class=1), arm64
        )[0]
    )
    assert (
        "shared object"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "exec.so", elf_type=2), arm64
        )[0]
    )
    assert (
        "damaged"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "badstr.so", unend_shstr=True), arm64
        )[0]
    )

    # 3. 4 KB pages and DT_TEXTREL
    assert (
        "4096-byte pages"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "p4k.so", load_align=4096), arm64
        )[0]
    )
    assert (
        "text relocations"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "txt.so", textrel=True), arm64
        )[0]
    )

    # 4. Linux glibc DT_NEEDED and unexpected library
    assert (
        "libc.so.6"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "glibc.so", needed=("libc.so.6",)), arm64
        )[0]
    )
    assert (
        "libfoo.so"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "foo.so", needed=("libc.so", "libfoo.so")), arm64
        )[0]
    )

    # 5. Missing soa_mod_init export and unsupported non-weak import
    assert (
        "soa_mod_init"
        in android_mods.android_library_problems(
            make_synthetic_elf(tmp_path / "noinit.so", exports=("helper",)), arm64
        )[0]
    )
    assert (
        "GetEnvironmentVariableA"
        in android_mods.android_library_problems(
            make_synthetic_elf(
                tmp_path / "winimp.so", imports=(("GetEnvironmentVariableA", False),)
            ),
            arm64,
        )[0]
    )


def test_cmd_check_android_catches_missing_binary_and_bad_manifest(tmp_path, capsys):
    dol = tmp_path / "fake.dol"
    write_fake_dol(dol)

    mod_dir = tmp_path / "my-mod"
    rc, _ = run(capsys, "new", str(mod_dir), "--dll")
    assert rc == 0

    # Not built yet -> refused
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 1 and "no Android mod library" in out

    # Put valid synthetic ARM64 ELF -> fails on DOL sha mismatch first, then passes once matched
    arm_so = android_mods.lib_path(mod_dir, android_mods.TARGETS["android-arm64"])
    make_synthetic_elf(arm_so)
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 1 and "made for the DOL with SHA-1" in out

    ini = mod_dir / "mod.ini"
    ini.write_text(modkit.swap_sha(ini.read_text("utf-8"), modkit.FAKE_SHA), encoding="utf-8")
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 0 and "loads for android-arm64 (arm64-v8a)" in out

    # Break mod.ini with bad api and unknown key -> refused
    ini_text = ini.read_text("utf-8")
    ini.write_text(ini_text.replace("api = 1", "api = 99"), encoding="utf-8")
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 1 and "speaks api 1" in out

    ini.write_text(ini_text + "bogus_key = 1\n", encoding="utf-8")
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 1 and "not a mod.ini key" in out


def test_bionic_stub_symbols_match_pinned_map_files():
    """Every stub symbol must live in bionic's LIBC version block at API <= 33."""
    assert android_mods.mod_api_version() == 1
    assert not (android_mods.LIBC_OBJECTS & android_mods.LIBC_FUNCTIONS)
    assert set(android_mods.LIBC_OBJECTS) == {"stdin", "stdout", "stderr"}

    libc_map = ROOT / "vendor" / "android-sysroot-src" / "libc" / "libc.map.txt"
    libm_map = ROOT / "vendor" / "android-sysroot-src" / "libm" / "libm.map.txt"
    if not (libc_map.is_file() and libm_map.is_file()):
        pytest.skip("no vendor/android-sysroot-src map files fetched here")

    def parse_libc_block(path: Path) -> dict[str, str]:
        syms: dict[str, str] = {}
        ver = None
        for raw in path.read_text("utf-8").splitlines():
            code, _, comment = raw.partition("#")
            s = raw.strip()
            if s.endswith("{"):
                ver = s[:-1].strip()
            elif s == "};":
                ver = None
            elif ver == "LIBC" and code.strip().endswith(";"):
                syms[code.strip()[:-1].strip()] = comment.strip()
        return syms

    libc_syms = parse_libc_block(libc_map)
    libm_syms = parse_libc_block(libm_map)
    for obj in android_mods.LIBC_OBJECTS:
        assert obj in libc_syms and "var" in libc_syms[obj], obj
    for fn in android_mods.CRT_IMPORTS | android_mods.LIBC_FUNCTIONS:
        assert fn in libc_syms, fn
        assert "var" not in libc_syms[fn], fn
    for fn in android_mods.LIBM_FUNCTIONS:
        assert fn in libm_syms, fn


def test_compat_headers_use_lp64_format_specifiers(tmp_path):
    inc = android_mods.ensure_include_dir(tmp_path)
    inttypes = (inc / "inttypes.h").read_text("utf-8")
    assert '#define __SOA_PRI64 "l"' in inttypes
    stdio = (inc / "stdio.h").read_text("utf-8")
    assert "extern FILE* stdin;" in stdio
    assert "extern FILE* stderr;" in stdio
    errno_h = (inc / "errno.h").read_text("utf-8")
    assert "extern int* __errno(void)" in errno_h


# ---- integration tests (real llvm-mingw + vendor/android-sysroot) ----------


@route
def test_new_dll_builds_both_android_abis_and_checks_cleanly(tmp_path, capsys):
    dol = tmp_path / "fake.dol"
    sha = write_fake_dol(dol)

    mod_dir = tmp_path / "hello-android"
    rc, _ = run(capsys, "new", str(mod_dir), "--dll")
    assert rc == 0
    ini = mod_dir / "mod.ini"
    ini.write_text(modkit.swap_sha(ini.read_text("utf-8"), sha), encoding="utf-8")

    rc, out = run(capsys, "build", str(mod_dir), "--target", "android-arm64,android-x86_64")
    assert rc == 0, out

    # Host libraries were not created or overwritten
    assert not (mod_dir / "mod.dll").exists()
    assert not (mod_dir / "mod.so").exists()

    arm_so = mod_dir / "android" / "arm64-v8a" / "mod.so"
    x64_so = mod_dir / "android" / "x86_64" / "mod.so"
    assert arm_so.is_file() and x64_so.is_file()

    for path, want_machine in ((arm_so, elfcheck.EM_AARCH64), (x64_so, elfcheck.EM_X86_64)):
        elf = elfcheck.read(path)
        assert elf.wide and elf.type == 3
        assert elf.machine == want_machine
        assert elf.soname == "mod.so"
        assert elf.load_aligns and all(a >= 16384 for a in elf.load_aligns)
        assert not elf.textrel
        assert "libc.so" in elf.needed
        assert set(elf.needed) <= set(elfcheck.C_LIBRARIES)
        assert elf.exports == ["soa_mod_init"]

    rc, out = run(
        capsys,
        "check",
        str(mod_dir),
        "--target",
        "android-arm64,android-x86_64",
        "--dol",
        str(dol),
    )
    assert rc == 0, out
    assert "loads for android-arm64 (arm64-v8a)" in out
    assert "loads for android-x86_64 (x86_64)" in out

    # Putting an x86_64 library at arm64-v8a/mod.so must be caught by `check`
    saved = arm_so.read_bytes()
    arm_so.write_bytes(x64_so.read_bytes())
    rc, out = run(capsys, "check", str(mod_dir), "--target", "android-arm64", "--dol", str(dol))
    assert rc == 1 and "x86-64" in out and "android-arm64" in out
    arm_so.write_bytes(saved)


@route
def test_android_mod_build_is_byte_deterministic(tmp_path):
    mod_a = tmp_path / "dir_one"
    mod_b = tmp_path / "dir_two"
    for d in (mod_a, mod_b):
        d.mkdir()
        (d / "mod.c").write_text(
            '#include "soa_mod.h"\n'
            "#include <stdio.h>\n"
            "SOA_MOD_EXPORT int soa_mod_init(const SoaModApi* api, uint32_t v) {\n"
            '    char buf[64]; snprintf(buf, sizeof buf, "%u:%s", v, __FILE__); api->log(buf); return 0;\n'
            "}\n",
            encoding="utf-8",
        )
    target = android_mods.TARGETS["android-arm64"]
    lib_a = android_mods.build_library(mod_a, mod_a / "mod.c", target)
    lib_b = android_mods.build_library(mod_b, mod_b / "mod.c", target)
    assert (
        hashlib.sha256(lib_a.read_bytes()).hexdigest()
        == hashlib.sha256(lib_b.read_bytes()).hexdigest()
    )


@route
@has_host_cc
def test_target_all_builds_host_and_both_android_abis_together(tmp_path, capsys):
    mod_dir = tmp_path / "multi"
    run(capsys, "new", str(mod_dir), "--dll")
    rc, out = run(capsys, "build", str(mod_dir), "--target", "all")
    assert rc == 0, out
    host_lib = mod_dir / modkit.lib_name(HOST_PROFILE)
    arm_so = mod_dir / "android" / "arm64-v8a" / "mod.so"
    x64_so = mod_dir / "android" / "x86_64" / "mod.so"
    assert host_lib.is_file() and arm_so.is_file() and x64_so.is_file()
    assert modkit.library_machine(host_lib.read_bytes()) == modkit.host_machine()
    assert elfcheck.read(arm_so).machine == elfcheck.EM_AARCH64
    assert elfcheck.read(x64_so).machine == elfcheck.EM_X86_64


@route
def test_all_shipped_and_example_native_mods_compile_for_android(tmp_path, capsys):
    """Every native mod in mods/ and examples/mods/ compiles cleanly to both Android ABIs."""
    sources = sorted(
        list((ROOT / "mods").glob("*/mod.c")) + list((ROOT / "examples" / "mods").glob("*/mod.c"))
    )
    names = {p.parent.name for p in sources}
    assert {
        "autotext",
        "battle-boosts",
        "battle-info",
        "coop",
        "difficulty",
        "encounter-rate",
        "battle-hp",
        "battle-tally",
        "damage-double",
        "lab",
        "map-log",
    } <= names

    real_sha = kit.dol_sha1()
    for src in sources:
        mod_dir = src.parent
        out_dir = tmp_path / mod_dir.relative_to(ROOT)
        rc, out = run(
            capsys,
            "build",
            str(mod_dir),
            "--target",
            "android-arm64,android-x86_64",
            "--out",
            str(out_dir),
        )
        assert rc == 0, f"{mod_dir} build failed:\n{out}"
        assert android_mods.ini_problems(mod_dir / "mod.ini", real_sha) == []
        for target_name, want_machine in (
            ("android-arm64", elfcheck.EM_AARCH64),
            ("android-x86_64", elfcheck.EM_X86_64),
        ):
            target = android_mods.TARGETS[target_name]
            so = android_mods.lib_path(out_dir, target)
            assert so.is_file(), so
            assert android_mods.android_library_problems(so, target) == []
            elf = elfcheck.read(so)
            assert elf.machine == want_machine
            assert "soa_mod_init" in elf.exports


@route
def test_spaces_commas_env_isolation_and_bad_code_refusals(tmp_path, monkeypatch, capsys):
    # 1. Poisoned CPATH/LIBRARY_PATH must not affect Android builds, and spaces+commas work
    poison = tmp_path / "poison_inc"
    poison.mkdir()
    (poison / "stdio.h").write_text("#error poisoned stdio\n", encoding="utf-8")
    (poison / "stdint.h").write_text("#error poisoned stdint\n", encoding="utf-8")
    monkeypatch.setenv("CPATH", str(poison))
    monkeypatch.setenv("C_INCLUDE_PATH", str(poison))
    monkeypatch.setenv("LIBRARY_PATH", str(poison))

    tricky = tmp_path / "folder, with space" / "my mod"
    tricky.mkdir(parents=True)
    (tricky / "mod.ini").write_text(
        f"manifest = 2\nid = tricky-mod\nversion = 1.0\nname = Tricky\napi = 1\ndol_sha1 = {kit.dol_sha1()}\n",
        encoding="utf-8",
    )
    (tricky / "mod.c").write_text(
        '#include "soa_mod.h"\n'
        "#include <math.h>\n"
        "#include <stdio.h>\n"
        "#include <stdlib.h>\n"
        "#include <ctype.h>\n"
        "#include <errno.h>\n"
        "#include <inttypes.h>\n"
        "SOA_MOD_EXPORT int soa_mod_init(const SoaModApi* api, uint32_t v) {\n"
        "    char b[64]; float x = sinf((float)api->frame() + (float)v); errno = 0;\n"
        '    snprintf(b, sizeof b, "%c %" PRIu64 " %.1f", toupper(\'a\'), (uint64_t)api->frame(), x);\n'
        "    if (stderr) api->log(b);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    rc, out = run(capsys, "build", str(tricky), "--target", "android-arm64")
    assert rc == 0, out
    arm_so = android_mods.lib_path(tricky, android_mods.TARGETS["android-arm64"])
    elf = elfcheck.read(arm_so)
    assert "libc.so" in elf.needed and "libm.so" in elf.needed
    assert (
        android_mods.android_library_problems(arm_so, android_mods.TARGETS["android-arm64"]) == []
    )

    # 2. Missing SOA_MOD_EXPORT hides soa_mod_init -> build fails post-link check
    no_export = tmp_path / "no-export"
    no_export.mkdir()
    (no_export / "mod.c").write_text(
        '#include "soa_mod.h"\nint soa_mod_init(const SoaModApi* a, uint32_t v) { (void)a; (void)v; return 0; }\n',
        encoding="utf-8",
    )
    rc, out = run(capsys, "build", str(no_export), "--target", "android-arm64")
    assert rc == 1 and "exports no soa_mod_init" in out

    # 3. Calling an undefined symbol not in bionic -> --no-undefined link error
    bad_sym = tmp_path / "bad-sym"
    bad_sym.mkdir()
    (bad_sym / "mod.c").write_text(
        '#include "soa_mod.h"\n'
        "extern int not_in_bionic_api(void);\n"
        "SOA_MOD_EXPORT int soa_mod_init(const SoaModApi* a, uint32_t v) {\n"
        "    (void)a; (void)v; return not_in_bionic_api();\n"
        "}\n",
        encoding="utf-8",
    )
    rc, out = run(capsys, "build", str(bad_sym), "--target", "android-x86_64")
    assert rc == 1 and ("not_in_bionic_api" in out or "undefined" in out.lower())

    # 4. Real 4 KB-page-aligned ELF compiled by clang fails android_library_problems
    target_arm = android_mods.TARGETS["android-arm64"]
    p4k_dir = tmp_path / "p4k-real"
    p4k_dir.mkdir()
    (p4k_dir / "mod.c").write_text(
        '#include "soa_mod.h"\n'
        "SOA_MOD_EXPORT int soa_mod_init(const SoaModApi* a, uint32_t v) { (void)a; (void)v; return 0; }\n",
        encoding="utf-8",
    )
    bad_so = p4k_dir / "mod-4k.so"
    stub_dir = android_mods.ensure_stubs(target_arm)
    proc = toolchain.cc(
        [
            *target_arm.profile.cflags,
            "-shared",
            "/I",
            str(android_mods.RUNTIME),
            str(p4k_dir / "mod.c"),
            f"/Fe{bad_so}",
            "-Wl,-z,max-page-size=4096",
            f"-L{stub_dir}",
            *target_arm.profile.linker,
        ],
        p4k_dir,
        target_arm.profile,
    )
    assert proc.returncode == 0, proc.stderr
    probs = android_mods.android_library_problems(bad_so, target_arm)
    assert probs and "4096-byte pages" in probs[0]


def test_repo_mods_directories_have_no_android_build_artifacts():
    """Keep mods/ and examples/mods/ free of untracked Android .so artifacts."""
    for base in (ROOT / "mods", ROOT / "examples" / "mods"):
        assert not list(base.rglob("*.so")), f"found unexpected .so inside {base}"
