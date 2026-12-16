"""Android split-seam sync and `push-mods` checks (X4 / L12g)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import android  # noqa: E402
import recompile  # noqa: E402
from soa import seam  # noqa: E402
from soa.hle import load_hle  # noqa: E402


def _runtime_recomp_calls() -> set[int]:
    """Every `recomp_fn_XXXXXXXX` called by runtime/battle.c or runtime/savext.c."""
    out: set[int] = set()
    for name in ("battle.c", "savext.c"):
        text = (ROOT / "runtime" / name).read_text(encoding="utf-8")
        for m in re.finditer(r"\brecomp_fn_([0-9A-Fa-f]{8})\b", text):
            out.add(int(m.group(1), 16))
    return out


def test_seam_covers_every_runtime_recomp_wrapper_including_x4(tmp_path):
    """Every recomp_fn_* called by battle.c / savext.c (including X4's
    0x800C23CC) and every hook in config/hooks.txt must be in seam.txt so
    libsoa_runtime.so and libsoa_game.so agree across the seam."""
    the_seam = seam.read_seam(ROOT / "config" / "seam.txt")
    needed = _runtime_recomp_calls()
    assert 0x800C23CC in needed
    assert needed <= set(the_seam.twins)

    hooks = {
        f"hook_{int(line.split()[0], 16):08X}"
        for line in (ROOT / "config" / "hooks.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert hooks <= set(the_seam.runtime)

    android.seam_files(tmp_path)
    seam_c = (tmp_path / "runtime_seam.c").read_text(encoding="utf-8")
    runtime_map = (tmp_path / "runtime.map").read_text(encoding="utf-8")
    bound = set(load_hle(ROOT / "config" / "hle.txt")) - recompile.decomp_bound()
    for addr in sorted(needed):
        assert addr in bound
        assert f"void recomp_fn_{addr:08X}(CpuState* s)" in seam_c
        assert f"fn_{addr:08X};" in runtime_map
    for hook in sorted(hooks):
        assert f'"{hook}"' in seam_c
        assert f"{hook};" in runtime_map


def test_push_mods_builds_into_temp_skips_host_artifacts_and_pushes_readonly_so(
    monkeypatch, tmp_path, capsys
):
    mod_dir = tmp_path / "sample-mod"
    (mod_dir / "assets").mkdir(parents=True)
    (mod_dir / "android" / "arm64-v8a").mkdir(parents=True)
    (mod_dir / "mod.ini").write_text("manifest = 2\nid = sample-mod\n", encoding="utf-8")
    (mod_dir / "mod.c").write_text("int soa_mod_init(void) { return 0; }\n", encoding="utf-8")
    (mod_dir / "files.txt").write_text("replace a assets/x.bin\n", encoding="utf-8")
    (mod_dir / "assets" / "x.bin").write_bytes(b"abc")
    # Host and stale ABI build artifacts in mod_dir must not be pushed.
    (mod_dir / "mod.dll").write_bytes(b"MZ")
    (mod_dir / "mod.obj").write_bytes(b"obj")
    (mod_dir / "android" / "arm64-v8a" / "mod.so").write_bytes(b"old")

    data_mod = tmp_path / "data-mod"
    data_mod.mkdir()
    (data_mod / "mod.ini").write_text("manifest = 2\nid = data-mod\n", encoding="utf-8")
    (data_mod / "patches.txt").write_text("once 0x80346d28 = 0\n", encoding="utf-8")

    run_as_calls: list[str] = []
    puts: list[tuple[str, str, str, str, bytes]] = []
    build_cmds: list[list[str]] = []

    monkeypatch.setattr(android, "device_abi", lambda s: "arm64-v8a")
    monkeypatch.setattr(
        android,
        "run_as",
        lambda s, script, check=True: (
            run_as_calls.append(script),
            subprocess.CompletedProcess([], 0, "", ""),
        )[1],
    )
    monkeypatch.setattr(
        android,
        "put",
        lambda s, local, remote, mode="0644", base="files": puts.append(
            (base, remote, mode, local.name, local.read_bytes())
        ),
    )

    def fake_run(cmd, **kwargs):
        build_cmds.append(list(cmd))
        out_idx = cmd.index("--out") + 1
        out_dir = Path(cmd[out_idx])
        so = out_dir / "android" / "arm64-v8a" / "mod.so"
        so.parent.mkdir(parents=True, exist_ok=True)
        so.write_bytes(b"\x7fELF-arm64")
        return subprocess.CompletedProcess(cmd, 0, "built\n", "")

    monkeypatch.setattr(android.subprocess, "run", fake_run)

    rc = android.main(["push-mods", "--serial", "9fbfa2d1", "--clean", str(mod_dir), str(data_mod)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "pushed sample-mod (4 file(s) + android/arm64-v8a/mod.so)" in out
    assert "pushed data-mod (2 file(s))" in out

    # Built strictly into a temp directory, not mod_dir
    assert len(build_cmds) == 1
    assert build_cmds[0][1].endswith("mod.py")
    assert "--target" in build_cmds[0] and "android-arm64" in build_cmds[0]
    out_path = Path(build_cmds[0][build_cmds[0].index("--out") + 1])
    assert out_path != mod_dir

    assert run_as_calls == [
        "rm -rf files/mods",
        "rm -rf files/mods/sample-mod",
        "rm -rf files/mods/data-mod",
    ]
    assert [(b, r, m) for b, r, m, _, _ in puts] == [
        ("files", "mods/sample-mod/assets/x.bin", "0644"),
        ("files", "mods/sample-mod/files.txt", "0644"),
        ("files", "mods/sample-mod/mod.c", "0644"),
        ("files", "mods/sample-mod/mod.ini", "0644"),
        ("files", "mods/sample-mod/android/arm64-v8a/mod.so", "0444"),
        ("files", "mods/data-mod/mod.ini", "0644"),
        ("files", "mods/data-mod/patches.txt", "0644"),
    ]
    assert puts[4][4] == b"\x7fELF-arm64"


def test_push_mods_rejects_bad_abi_missing_ini_and_build_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(android, "device_abi", lambda s: "armeabi-v7a")
    with pytest.raises(android.AndroidError, match="armeabi-v7a"):
        android.cmd_push_mods(
            type("A", (), {"serial": "9fbfa2d1", "clean": False, "mods": [str(tmp_path)]})()
        )

    monkeypatch.setattr(android, "device_abi", lambda s: "arm64-v8a")
    not_a_mod = tmp_path / "empty"
    not_a_mod.mkdir()
    with pytest.raises(android.AndroidError, match="missing mod.ini"):
        android.cmd_push_mods(
            type("A", (), {"serial": "9fbfa2d1", "clean": False, "mods": [str(not_a_mod)]})()
        )

    bad_mod = tmp_path / "bad-mod"
    bad_mod.mkdir()
    (bad_mod / "mod.ini").write_text("manifest = 2\n", encoding="utf-8")
    (bad_mod / "mod.c").write_text("broken;\n", encoding="utf-8")
    monkeypatch.setattr(
        android.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "compile error"),
    )
    with pytest.raises(android.AndroidError, match="build for android-arm64 failed"):
        android.cmd_push_mods(
            type("A", (), {"serial": "9fbfa2d1", "clean": False, "mods": [str(bad_mod)]})()
        )


def test_push_mods_stages_content_json_and_pushes_generated_files(monkeypatch, tmp_path, capsys):
    mod_dir = tmp_path / "sky-sanctum"
    mod_dir.mkdir()
    (mod_dir / "mod.ini").write_text("manifest = 2\nid = sky-sanctum\n", encoding="utf-8")
    (mod_dir / "mod.c").write_text("int soa_mod_init(void) { return 0; }\n", encoding="utf-8")
    (mod_dir / "content.json").write_text('{"version": 1, "operations": []}\n', encoding="utf-8")
    (mod_dir / "raw_source.txt").write_text("not pushed directly", encoding="utf-8")

    data_dir = tmp_path / "disc_data"
    data_dir.mkdir()

    run_as_calls: list[str] = []
    puts: list[tuple[str, str, str, bytes]] = []
    stage_cmds: list[list[str]] = []

    monkeypatch.setattr(android, "device_abi", lambda s: "arm64-v8a")
    monkeypatch.setattr(
        android,
        "run_as",
        lambda s, script, check=True: (
            run_as_calls.append(script),
            subprocess.CompletedProcess([], 0, "", ""),
        )[1],
    )
    monkeypatch.setattr(
        android,
        "put",
        lambda s, local, remote, mode="0644", base="files": puts.append(
            (base, remote, mode, local.read_bytes())
        ),
    )

    def fake_stage(cmd, **kwargs):
        stage_cmds.append(list(cmd))
        out_dir = Path(cmd[cmd.index("--out") + 1])
        staged = out_dir / "sky-sanctum"
        (staged / "gen" / "field").mkdir(parents=True)
        (staged / "gen" / "battle").mkdir(parents=True)
        (staged / "android" / "arm64-v8a").mkdir(parents=True)
        (staged / "mod.ini").write_text("manifest = 2\nid = sky-sanctum\n", encoding="utf-8")
        (staged / "files.txt").write_text(
            "add field/me360a.sct gen/field/me360a.sct\n"
            "replace battle/epevent.evp gen/battle/epevent.evp\n",
            encoding="utf-8",
        )
        (staged / "gen" / "field" / "me360a.sct").write_bytes(b"SCT")
        (staged / "gen" / "battle" / "epevent.evp").write_bytes(b"EVP")
        (staged / "android" / "arm64-v8a" / "mod.so").write_bytes(b"\x7fELF-sanctum")
        return subprocess.CompletedProcess(cmd, 0, "staged\n", "")

    monkeypatch.setattr(android.subprocess, "run", fake_stage)

    rc = android.main(["push-mods", "--serial", "9fbfa2d1", "--data", str(data_dir), str(mod_dir)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "pushed sky-sanctum (4 file(s) + android/arm64-v8a/mod.so)" in out

    assert len(stage_cmds) == 1
    cmd = stage_cmds[0]
    assert cmd[1].endswith("mod.py") and cmd[2] == "stage"
    assert cmd[cmd.index("--data") + 1] == str(data_dir)
    assert cmd[cmd.index("--target") + 1] == "android-arm64"

    assert run_as_calls == ["rm -rf files/mods/sky-sanctum"]
    assert [(b, r, m) for b, r, m, _ in puts] == [
        ("files", "mods/sky-sanctum/files.txt", "0644"),
        ("files", "mods/sky-sanctum/gen/battle/epevent.evp", "0644"),
        ("files", "mods/sky-sanctum/gen/field/me360a.sct", "0644"),
        ("files", "mods/sky-sanctum/mod.ini", "0644"),
        ("files", "mods/sky-sanctum/android/arm64-v8a/mod.so", "0444"),
    ]
    assert puts[4][3] == b"\x7fELF-sanctum"

    # Missing --data and no extracted/ falls back cleanly with an error.
    monkeypatch.setattr(android, "ROOT", tmp_path / "empty_root")
    with pytest.raises(android.AndroidError, match="has content.json"):
        android.cmd_push_mods(
            type("A", (), {"serial": "9fbfa2d1", "clean": False, "mods": [str(mod_dir)]})()
        )
