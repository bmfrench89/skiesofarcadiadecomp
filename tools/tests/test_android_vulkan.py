"""SDL3 & Android Vulkan backend integration (specs/android.md 3.13, L12f).

Holds the Android build, CMake definitions, SPIR-V shader build wiring,
portable SDL3/Android Vulkan loader + swapchain invariants in runtime/gxv.c,
window_sdl.c's Vulkan presenter and software fallback, and compile checks for
both arm64-v8a and x86_64 NDK profiles.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "citest"))

import compile_runtime  # noqa: E402

import android  # noqa: E402
import fetch_sdl  # noqa: E402
from soa import shaders, toolchain  # noqa: E402

RUNTIME = ROOT / "runtime"
CMAKE = ROOT / "android" / "app" / "src" / "main" / "cpp" / "CMakeLists.txt"


def test_cmake_builds_gxv_with_generated_spirv_and_vulkan_headers():
    text = CMAKE.read_text(encoding="utf-8")
    assert re.search(r"target_compile_definitions\([^\)]*SOA_GXV=1", text)
    assert "${SOA_GENERATED}/gxv" in text
    assert "vulkan-headers/include" in text
    # Dynamic loading via libvulkan.so / SDL_Vulkan_LoadLibrary keeps CPU fallback alive
    # even on devices without a Vulkan ICD.
    link = re.search(r"target_link_libraries\(([^)]*)\)", text)
    assert link and "vulkan" not in link.group(1).lower()


def test_shader_files_tracks_staleness_and_builds_all_variants(tmp_path, monkeypatch):
    assert not android.shaders_uptodate(tmp_path)
    shaders.stub(tmp_path)
    assert android.shaders_uptodate(tmp_path)

    # A stale header newer than only some sources invalidates up-to-date check.
    first_hdr = tmp_path / f"{shaders.SHADERS[0][1]}.h"
    newest_src = max(p.stat().st_mtime for p in shaders.sources())
    os.utime(first_hdr, (newest_src - 10, newest_src - 10))
    assert not android.shaders_uptodate(tmp_path)

    monkeypatch.setattr(android.shaders, "available", lambda: False)
    with pytest.raises(android.AndroidError, match="fetch_gpu.py"):
        android.shader_files(tmp_path / "missing", verify=False)


def test_shader_files_builds_real_spirv_when_glslang_is_present(tmp_path):
    if not shaders.available():
        pytest.skip("no vendor/glslang or vendor/vulkan-headers (python tools/fetch_gpu.py)")
    out = tmp_path / "gxv"
    assert android.shader_files(out, verify=True) is True
    assert android.shaders_uptodate(out)
    assert android.shader_files(out, verify=True) is False
    for _, var, _ in shaders.SHADERS:
        hdr = out / f"{var}.h"
        assert hdr.is_file()
        assert "0x07230203" in hdr.read_text(encoding="utf-8")


def test_gxv_uses_sdl_vulkan_and_mobile_swapchain_handling():
    text = (RUNTIME / "gxv.c").read_text(encoding="utf-8")
    assert "#include <SDL3/SDL_vulkan.h>" in text
    for api in (
        "SDL_Vulkan_LoadLibrary",
        "SDL_Vulkan_GetVkGetInstanceProcAddr",
        "SDL_Vulkan_GetInstanceExtensions",
        "SDL_Vulkan_CreateSurface",
        "SDL_Vulkan_UnloadLibrary",
    ):
        assert api in text
    # Android/SurfaceFlinger often supports only INHERIT composite alpha and a
    # pre-rotated currentTransform; swap_make must select both dynamically.
    assert "pick_composite_alpha(caps.supportedCompositeAlpha)" in text
    assert "VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR" in text
    assert "VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR" in text
    assert "VK_ERROR_SURFACE_LOST_KHR" in text
    assert "gxv_present_suspend" in text
    assert "!g_pres_opened" in text
    # Adreno driver quirk: dynamic state disabled on Qualcomm (0x5143) unless overridden,
    # and intentional rotated-panel preTransform mismatch does not thrash VK_SUBOPTIMAL_KHR.
    assert "0x5143u" in text
    assert "g_swap_suboptimal_transform" in text


def test_window_sdl_presents_vulkan_handles_suspend_and_falls_back_to_sdl():
    text = (RUNTIME / "window_sdl.c").read_text(encoding="utf-8")
    assert '#include "gxv.h"' in text
    assert "SDL_WINDOW_VULKAN" in text
    assert "gxv_present_open" in text
    assert "gxv_present(" in text
    assert "gxv_present_resize(" in text
    assert "gxv_present_suspend(" in text
    assert "SDL_EVENT_WILL_ENTER_BACKGROUND" in text
    assert "if (!gxv_running())" in text
    assert "SDL_CreateRenderer(g_win, NULL)" in text


def test_android_c_defaults_first_run_player_ini_to_vulkan_without_affecting_checks():
    text = (RUNTIME / "android.c").read_text(encoding="utf-8")
    m = re.search(r"if \(!g\.check && !exists\(ini\)\) \{(.*?)\n    \}", text, re.S)
    assert m, "player-only first-run soa.ini creation block missing"
    assert '"render = 1\\ngpu = vulkan\\n"' in m.group(1)


@pytest.mark.parametrize(
    "profile",
    [toolchain.ANDROID_ARM64_NDK, toolchain.ANDROID_X86_64_NDK],
    ids=["arm64-v8a", "x86_64"],
)
def test_ndk_compiles_gxv_and_window_sdl_together_and_catches_broken_headers(tmp_path, profile):
    if toolchain.compiler_path(profile) is None:
        pytest.skip(f"no {profile.name} compiler")
    sdl_inc = fetch_sdl.headers(ROOT / "vendor")
    if (
        not (sdl_inc / "SDL3" / "SDL.h").exists()
        or not (shaders.HEADERS / "vulkan" / "vulkan_core.h").exists()
    ):
        pytest.skip("missing vendor SDL3 or Vulkan headers")

    ok, out = compile_runtime.compile_backend_sdl(tmp_path / profile.name, profile)
    assert ok is True, out

    # Mutation: empty vulkan_core.h must fail rather than passing vacuously.
    empty_vk = tmp_path / "empty-vk"
    (empty_vk / "vulkan").mkdir(parents=True)
    (empty_vk / "vulkan" / "vulkan_core.h").write_text("", encoding="utf-8")
    ok_bad, _ = compile_runtime.compile_backend_sdl(
        tmp_path / f"{profile.name}-bad", profile, headers=empty_vk
    )
    assert ok_bad is False
    assert compile_runtime.compile_backend_sdl(
        tmp_path / f"{profile.name}-none", profile, headers=tmp_path / "missing"
    ) == (None, "")
