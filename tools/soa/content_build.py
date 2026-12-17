"""Build-time content pipeline and multi-mod pack stager (I7).

Compiles declarative git-safe ``content.json`` manifests in mod folders into
uncompressed disc-ready binaries (``.sct``, ``.mld``, ``.enp``, ``.ect``, ``.evp``)
and generates ``files.txt`` + staged ``SOA_MODS`` directories outside the git
tree.

Supported ``content.json`` operations:
  - ``sct_assemble``: ``{"src": ..., "dst": ...}``
  - ``sct_inject``: ``{"base": ..., "patch": ..., "dst": ...}`` (supports
    ``phases``, ``exclude_phases``, glob wildcards, or ``bases``)
  - ``mld_patch``: ``{"base": ..., "deltas": [...], "dst": ...}``
  - ``mld_build``: ``{"src": ..., "dst": ...}`` (or inline ``mesh``/``objects``)
  - ``enp_build``: ``{"src": ..., "dst": ..., "ect_dst": ...}``
  - ``evp_patch``: ``{"deltas": [...], "dst": ...}``
"""

from __future__ import annotations

import fnmatch
import json
import shutil
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import evp
import mld
import sct

from . import disc as disc_mod


class ContentBuildError(ValueError):
    """Raised when a content.json manifest, source spec, or disc input is invalid."""


class ContentConflictError(ContentBuildError):
    """Raised when two mods conflict on the same destination file or ID/label."""


@dataclass(frozen=True)
class ModInfo:
    """Minimal parsed mod metadata used for staging and conflict checks."""

    folder: Path
    mod_id: str
    has_code: bool
    has_patches: bool
    static_files_lines: tuple[str, ...]
    static_dst_paths: dict[str, int]  # lower_dst -> line_no


@dataclass(frozen=True)
class SctAssembleTask:
    mod_idx: int
    mod_id: str
    src: Path
    dst: str
    validate: bool = True


@dataclass(frozen=True)
class SctInjectTask:
    mod_idx: int
    mod_id: str
    base: str
    patch: Path
    dst: str
    validate: bool = True


@dataclass(frozen=True)
class MldPatchTask:
    mod_idx: int
    mod_id: str
    mod_dir: Path
    base: str
    deltas: tuple[Path, ...]
    dst: str


@dataclass(frozen=True)
class MldBuildTask:
    mod_idx: int
    mod_id: str
    src: Path | None
    spec: Mapping[str, Any] | None
    base_dir: Path
    dst: str


@dataclass(frozen=True)
class EnpBuildTask:
    mod_idx: int
    mod_id: str
    src: Path
    dst: str
    ect_dst: str | None = None
    allow_many_kinds: bool = False
    allow_oversize: bool = False


@dataclass(frozen=True)
class EvpPatchTask:
    mod_idx: int
    mod_id: str
    base: str
    deltas: tuple[Path, ...]
    dst: str
    allow_many_kinds: bool = False


ContentTask = (
    SctAssembleTask | SctInjectTask | MldPatchTask | MldBuildTask | EnpBuildTask | EvpPatchTask
)


@dataclass(frozen=True)
class BuiltArtifact:
    owner_mod_idx: int
    dst: str
    verb: str  # "replace" or "add"
    data: bytes
    sources: tuple[str, ...]


@dataclass
class StageModSummary:
    mod_id: str
    staged_dir: Path
    files_txt_lines: list[str] = field(default_factory=list)
    built_libraries: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class StageResult:
    out_root: Path
    mods: list[StageModSummary] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_disc_path(raw: str) -> str:
    """Normalize and validate a GameCube FST relative path (forward slashes)."""
    p = str(raw).replace("\\", "/").strip("/")
    if not p or len(p) > 255:
        raise ContentBuildError(f"invalid disc path {raw!r}")
    for ch in p:
        if ord(ch) < 0x21 or ord(ch) > 0x7E:
            raise ContentBuildError(f"disc path {raw!r} contains non-printable ASCII")
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ContentBuildError(f"disc path {raw!r} contains invalid '.'/'..' component")
    return p


def resolve_mod_source(mod_dir: Path, rel_path: str) -> Path:
    """Resolve a relative source path strictly inside ``mod_dir``."""
    raw = Path(rel_path)
    if raw.is_absolute():
        raise ContentBuildError(f"{mod_dir.name}: source path {rel_path!r} must be relative")
    root = mod_dir.resolve()
    cand = (root / raw).resolve()
    try:
        cand.relative_to(root)
    except ValueError as exc:
        raise ContentBuildError(
            f"{mod_dir.name}: source path {rel_path!r} escapes mod directory"
        ) from exc
    if not cand.is_file():
        raise ContentBuildError(f"{mod_dir.name}: missing source file {rel_path!r} ({cand})")
    return cand


def parse_mod_ini_id(mod_dir: Path) -> str:
    """Read ``id`` (or fall back to folder name) from ``mod.ini``."""
    ini_path = mod_dir / "mod.ini"
    if not ini_path.is_file():
        raise ContentBuildError(f"{mod_dir}: missing mod.ini")
    mod_id = ""
    for line in ini_path.read_text(encoding="utf-8").splitlines():
        clean = line.split("#", 1)[0].strip()
        if not clean or "=" not in clean:
            continue
        k, v = clean.split("=", 1)
        if k.strip() == "id":
            mod_id = v.strip()
    return mod_id or mod_dir.name


def _parse_static_files_txt(mod_dir: Path) -> tuple[tuple[str, ...], dict[str, int]]:
    ft = mod_dir / "files.txt"
    if not ft.is_file():
        return (), {}
    lines = ft.read_text(encoding="utf-8").splitlines()
    dsts: dict[str, int] = {}
    for lineno, raw in enumerate(lines, start=1):
        clean = raw.split("#", 1)[0].strip()
        if not clean:
            continue
        toks = clean.split()
        if len(toks) != 3 or toks[0] not in ("replace", "add", "alias"):
            raise ContentBuildError(f"{ft}:{lineno}: invalid files.txt line {raw!r}")
        dst_norm = normalize_disc_path(toks[1])
        dst_low = dst_norm.lower()
        if dst_low in dsts:
            raise ContentConflictError(f"{ft}:{lineno}: duplicate entry for {dst_norm}")
        dsts[dst_low] = lineno
    return tuple(lines), dsts


def _expand_phases(spec: Any, exclude: Sequence[str] = ()) -> list[str]:
    excl = {str(x) for x in exclude}
    if isinstance(spec, str):
        if ".." in spec and len(spec) == 4 and spec[1:3] == "..":
            lo, hi = ord(spec[0]), ord(spec[3])
            if lo > hi:
                raise ContentBuildError(f"invalid phases range {spec!r}")
            return [chr(c) for c in range(lo, hi + 1) if chr(c) not in excl]
        return [p for p in spec.split(",") if p and p not in excl]
    if isinstance(spec, Sequence):
        return [str(p) for p in spec if str(p) not in excl]
    raise ContentBuildError(f"invalid phases value {spec!r}")


def _read_data_bytes(
    data_root: Path, data_obj: Any, fst_map: Mapping[str, str], path: str
) -> bytes:
    norm = normalize_disc_path(path)
    if data_root.is_dir():
        loose = data_root / norm
        if loose.is_file():
            return loose.read_bytes()
    actual = fst_map.get(norm.lower(), norm)
    try:
        return data_obj.read_path(actual)
    except FileNotFoundError as exc:
        raise ContentBuildError(f"disc path {norm!r} not found in {data_root}") from exc


def _resolve_glob_bases(
    pattern: str,
    fst_paths: Sequence[str],
    exclude: Sequence[str] = (),
) -> list[str]:
    pat_norm = normalize_disc_path(pattern).lower()
    excl_pats = [e.replace("\\", "/").strip("/").lower() for e in exclude]
    matched: list[str] = []
    for p in fst_paths:
        p_low = p.lower()
        if fnmatch.fnmatchcase(p_low, pat_norm):
            name_low = p_low.rsplit("/", 1)[-1]
            if any(
                fnmatch.fnmatchcase(p_low, ep) or fnmatch.fnmatchcase(name_low, ep)
                for ep in excl_pats
            ):
                continue
            matched.append(p)
    if not matched:
        raise ContentBuildError(f"glob pattern {pattern!r} matched no files in disc data")
    return sorted(matched, key=str.lower)


def _resolve_base_dst_pairs(
    entry: Mapping[str, Any],
    *,
    manifest_path: Path,
    idx: int,
    fst_paths: Sequence[str],
    fst_map: Mapping[str, str],
) -> list[tuple[str, str]]:
    """Expand ``bases``, ``phases``, glob, or single ``base``/``dst`` pairs."""
    exclude = entry.get("exclude", ())
    if "bases" in entry:
        bases = [normalize_disc_path(str(b)) for b in entry["bases"]]
        dsts = (
            [normalize_disc_path(str(d)) for d in entry["dsts"]] if "dsts" in entry else list(bases)
        )
        if len(bases) != len(dsts):
            raise ContentBuildError(f"{manifest_path}: operation[{idx}] bases/dsts length mismatch")
    elif "phases" in entry:
        base_tpl = str(entry["base"])
        dst_tpl = str(entry.get("dst", base_tpl))
        phases = _expand_phases(entry["phases"], entry.get("exclude_phases", ()))
        bases = [normalize_disc_path(base_tpl.format(phase=ph)) for ph in phases]
        dsts = [normalize_disc_path(dst_tpl.format(phase=ph)) for ph in phases]
    else:
        base_raw = str(entry["base"])
        if any(ch in base_raw for ch in ("*", "?")):
            bases = _resolve_glob_bases(base_raw, fst_paths, exclude)
            if "dst" in entry and entry["dst"] != base_raw:
                raise ContentBuildError(
                    f"{manifest_path}: operation[{idx}] cannot map glob base to single dst"
                )
            dsts = list(bases)
        else:
            b_norm = normalize_disc_path(base_raw)
            d_norm = normalize_disc_path(str(entry.get("dst", b_norm)))
            bases, dsts = [b_norm], [d_norm]

    pairs: list[tuple[str, str]] = []
    for b_path, d_path in zip(bases, dsts, strict=True):
        if b_path.lower() not in fst_map:
            raise ContentBuildError(
                f"{manifest_path}: operation[{idx}] base {b_path!r} not in disc data"
            )
        pairs.append((fst_map[b_path.lower()], d_path))
    return pairs


def _expand_manifest_tasks(
    mod_idx: int,
    mod_info: ModInfo,
    fst_paths: Sequence[str],
    fst_map: Mapping[str, str],
) -> list[ContentTask]:
    manifest_path = mod_info.folder / "content.json"
    if not manifest_path.is_file():
        return []
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContentBuildError(f"{manifest_path}: invalid JSON: {exc}") from exc
    if not isinstance(doc, Mapping):
        raise ContentBuildError(f"{manifest_path}: top-level JSON must be an object")
    if "version" in doc and int(doc["version"]) != 1:
        raise ContentBuildError(
            f"{manifest_path}: unsupported content.json version {doc['version']}"
        )

    raw_ops = doc.get("operations", [])
    if not isinstance(raw_ops, list):
        raise ContentBuildError(f"{manifest_path}: 'operations' must be a list")

    tasks: list[ContentTask] = []
    for idx, entry in enumerate(raw_ops):
        if not isinstance(entry, Mapping):
            raise ContentBuildError(f"{manifest_path}: operation[{idx}] must be an object")
        op = entry.get("op") or entry.get("type")
        if op == "sct_assemble":
            src = resolve_mod_source(mod_info.folder, str(entry["src"]))
            dst = normalize_disc_path(str(entry["dst"]))
            tasks.append(
                SctAssembleTask(
                    mod_idx=mod_idx,
                    mod_id=mod_info.mod_id,
                    src=src,
                    dst=dst,
                    validate=bool(entry.get("validate", True)),
                )
            )
        elif op == "sct_inject":
            patch = resolve_mod_source(mod_info.folder, str(entry["patch"]))
            validate = bool(entry.get("validate", True))
            for b_path, d_path in _resolve_base_dst_pairs(
                entry,
                manifest_path=manifest_path,
                idx=idx,
                fst_paths=fst_paths,
                fst_map=fst_map,
            ):
                tasks.append(
                    SctInjectTask(
                        mod_idx=mod_idx,
                        mod_id=mod_info.mod_id,
                        base=b_path,
                        patch=patch,
                        dst=d_path,
                        validate=validate,
                    )
                )
        elif op == "mld_patch":
            raw_deltas = entry.get("deltas")
            if raw_deltas is None and "delta" in entry:
                raw_deltas = [entry["delta"]]
            if not isinstance(raw_deltas, list) or not raw_deltas:
                raise ContentBuildError(
                    f"{manifest_path}: operation[{idx}] mld_patch requires non-empty 'deltas'"
                )
            deltas = tuple(resolve_mod_source(mod_info.folder, str(d)) for d in raw_deltas)
            for b_path, d_path in _resolve_base_dst_pairs(
                entry,
                manifest_path=manifest_path,
                idx=idx,
                fst_paths=fst_paths,
                fst_map=fst_map,
            ):
                tasks.append(
                    MldPatchTask(
                        mod_idx=mod_idx,
                        mod_id=mod_info.mod_id,
                        mod_dir=mod_info.folder,
                        base=b_path,
                        deltas=deltas,
                        dst=d_path,
                    )
                )
        elif op == "mld_build":
            dst = normalize_disc_path(str(entry["dst"]))
            src_path: Path | None = None
            inline_spec: Mapping[str, Any] | None = None
            if "src" in entry:
                src_path = resolve_mod_source(mod_info.folder, str(entry["src"]))
            elif "spec" in entry and isinstance(entry["spec"], Mapping):
                inline_spec = entry["spec"]
            elif any(k in entry for k in ("mesh", "objects", "ground", "textures")):
                inline_spec = {k: v for k, v in entry.items() if k not in ("op", "type", "dst")}
            else:
                raise ContentBuildError(
                    f"{manifest_path}: operation[{idx}] mld_build requires 'src' or inline 'mesh'/'objects'"
                )
            tasks.append(
                MldBuildTask(
                    mod_idx=mod_idx,
                    mod_id=mod_info.mod_id,
                    src=src_path,
                    spec=inline_spec,
                    base_dir=mod_info.folder,
                    dst=dst,
                )
            )
        elif op == "enp_build":
            src = resolve_mod_source(mod_info.folder, str(entry["src"]))
            dst = normalize_disc_path(str(entry["dst"]))
            ect_dst = normalize_disc_path(str(entry["ect_dst"])) if entry.get("ect_dst") else None
            tasks.append(
                EnpBuildTask(
                    mod_idx=mod_idx,
                    mod_id=mod_info.mod_id,
                    src=src,
                    dst=dst,
                    ect_dst=ect_dst,
                    allow_many_kinds=bool(entry.get("allow_many_kinds", entry.get("x4", False))),
                    allow_oversize=bool(entry.get("allow_oversize", False)),
                )
            )
        elif op == "evp_patch":
            base = normalize_disc_path(str(entry.get("base", "battle/epevent.evp")))
            dst = normalize_disc_path(str(entry.get("dst", "battle/epevent.evp")))
            raw_deltas = entry.get("deltas")
            if raw_deltas is None and "delta" in entry:
                raw_deltas = [entry["delta"]]
            if not isinstance(raw_deltas, list) or not raw_deltas:
                raise ContentBuildError(
                    f"{manifest_path}: operation[{idx}] evp_patch requires non-empty 'deltas'"
                )
            deltas = tuple(resolve_mod_source(mod_info.folder, str(d)) for d in raw_deltas)
            tasks.append(
                EvpPatchTask(
                    mod_idx=mod_idx,
                    mod_id=mod_info.mod_id,
                    base=base,
                    deltas=deltas,
                    dst=dst,
                    allow_many_kinds=bool(entry.get("allow_many_kinds", entry.get("x4", False))),
                )
            )
        else:
            raise ContentBuildError(f"{manifest_path}: unsupported operation {op!r}")

    return tasks


def _has_bchara_stds(data_root: Path, fst_paths: Sequence[str]) -> bool:
    if data_root.is_dir() and (data_root / "bchara").is_dir():
        return any((data_root / "bchara").glob("*.[sS][tT][dD]"))
    return any(p.lower().startswith("bchara/") and p.lower().endswith(".std") for p in fst_paths)


def _sct_patch_entry_names(patch_text: str) -> list[str]:
    _, compiled, _ = sct._parse_and_compile_entries(patch_text)
    return [name for name, _, _, _, _ in compiled]


def _pick_owner_mod(
    contributing_indices: list[int],
    mod_infos: Sequence[ModInfo],
    current_assigned_counts: Sequence[int],
) -> int:
    """Choose which contributing mod hosts a merged artifact so no mod is left empty."""

    def score(idx: int) -> tuple[int, int, int]:
        info = mod_infos[idx]
        other_content = (
            (1 if info.has_code else 0)
            + (1 if info.has_patches else 0)
            + len(info.static_dst_paths)
            + current_assigned_counts[idx]
        )
        # Prefer mods that have zero other content first, tie-breaking to last contributor.
        return (0 if other_content == 0 else 1, other_content, -idx)

    return min(contributing_indices, key=score)


def _compile_single_or_merged_group(
    dst: str,
    group_tasks: list[ContentTask],
    *,
    data_root: Path,
    data_obj: Any,
    fst_map: Mapping[str, str],
    std_disc: Any,
    mod_infos: Sequence[ModInfo],
    assigned_counts: list[int],
    warnings_out: list[str],
) -> list[BuiltArtifact]:
    verb = "replace" if dst.lower() in fst_map else "add"
    first = group_tasks[0]

    # Single-mod enp_build may emit both .enp and .ect.
    if isinstance(first, EnpBuildTask):
        if len(group_tasks) > 1:
            mods = ", ".join(t.mod_id for t in group_tasks)
            raise ContentConflictError(f"multiple mods target {dst} with enp_build ({mods})")
        spec = evp.load_spec(first.src)
        enp_obj = evp.enp_from_dict(spec)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", evp.EvpWarning)
            enp_bytes = evp.build_enp(
                enp_obj,
                allow_many_kinds=first.allow_many_kinds,
                allow_oversize=first.allow_oversize,
                disc=std_disc,
                warnings_out=warnings_out,
            )
            artifacts = [
                BuiltArtifact(
                    owner_mod_idx=first.mod_idx,
                    dst=dst,
                    verb=verb,
                    data=enp_bytes,
                    sources=(first.mod_id,),
                )
            ]
            if first.ect_dst is not None:
                ect_verb = "replace" if first.ect_dst.lower() in fst_map else "add"
                ect_bytes = evp.build_ect(
                    spec, num_formations=len(enp_obj.formations), warnings_out=warnings_out
                )
                artifacts.append(
                    BuiltArtifact(
                        owner_mod_idx=first.mod_idx,
                        dst=first.ect_dst,
                        verb=ect_verb,
                        data=ect_bytes,
                        sources=(first.mod_id,),
                    )
                )
        assigned_counts[first.mod_idx] += len(artifacts)
        return artifacts

    if isinstance(first, SctAssembleTask):
        if len(group_tasks) > 1:
            mods = ", ".join(t.mod_id for t in group_tasks)
            raise ContentConflictError(f"multiple mods target {dst} with sct_assemble ({mods})")
        try:
            data = sct.assemble_text(first.src.read_text(encoding="utf-8"), validate=first.validate)
        except ValueError as exc:
            raise ContentBuildError(
                f"sct_assemble failed on {dst} ({first.src.name}): {exc}"
            ) from exc
        assigned_counts[first.mod_idx] += 1
        return [
            BuiltArtifact(
                owner_mod_idx=first.mod_idx,
                dst=dst,
                verb=verb,
                data=data,
                sources=(first.mod_id,),
            )
        ]

    if isinstance(first, MldBuildTask):
        if len(group_tasks) > 1:
            mods = ", ".join(t.mod_id for t in group_tasks)
            raise ContentConflictError(f"multiple mods target {dst} with mld_build ({mods})")
        try:
            if first.src is not None:
                spec = json.loads(first.src.read_text(encoding="utf-8"))
            else:
                spec = dict(first.spec or {})
            data = mld.build_mld_bytes(spec, base_dir=first.base_dir)
        except json.JSONDecodeError as exc:
            src_name = first.src.name if first.src is not None else "inline"
            raise ContentBuildError(f"mld_build invalid JSON on {dst} ({src_name}): {exc}") from exc
        except mld.MldConflictError as exc:
            raise ContentConflictError(f"mld_build conflict on {dst}: {exc}") from exc
        except mld.MldError as exc:
            raise ContentBuildError(f"mld_build failed on {dst}: {exc}") from exc
        assigned_counts[first.mod_idx] += 1
        return [
            BuiltArtifact(
                owner_mod_idx=first.mod_idx,
                dst=dst,
                verb=verb,
                data=data,
                sources=(first.mod_id,),
            )
        ]

    # Mergeable patch types: require uniform task type and identical base.
    task_types = {type(t) for t in group_tasks}
    if len(task_types) != 1:
        mods = ", ".join(f"{t.mod_id}({type(t).__name__})" for t in group_tasks)
        raise ContentConflictError(f"incompatible operations target {dst}: {mods}")

    bases_lower = {t.base.lower() for t in group_tasks}  # type: ignore[attr-defined]
    if len(bases_lower) != 1:
        mods = ", ".join(f"{t.mod_id}({t.base})" for t in group_tasks)  # type: ignore[attr-defined]
        raise ContentConflictError(f"conflicting base files for {dst}: {mods}")

    base_path = first.base  # type: ignore[attr-defined]
    base_bytes = _read_data_bytes(data_root, data_obj, fst_map, base_path)
    contrib_indices = list(dict.fromkeys(t.mod_idx for t in group_tasks))
    owner_idx = _pick_owner_mod(contrib_indices, mod_infos, assigned_counts)
    sources = tuple(mod_infos[i].mod_id for i in contrib_indices)

    if isinstance(first, SctInjectTask):
        label_owners: dict[str, str] = {}
        cur = base_bytes
        for t in group_tasks:
            assert isinstance(t, SctInjectTask)
            patch_text = t.patch.read_text(encoding="utf-8")
            for label in _sct_patch_entry_names(patch_text):
                if label in label_owners and label_owners[label] != t.mod_id:
                    raise ContentConflictError(
                        f"conflicting sct_inject label {label!r} on {dst}: "
                        f"edited by both {label_owners[label]!r} and {t.mod_id!r}"
                    )
                if label in label_owners and label_owners[label] == t.mod_id:
                    raise ContentConflictError(
                        f"{t.mod_id!r} defines sct_inject label {label!r} twice on {dst}"
                    )
                label_owners[label] = t.mod_id
            cur = sct.inject_bytes(cur, patch_text, validate=t.validate)
        assigned_counts[owner_idx] += 1
        return [
            BuiltArtifact(
                owner_mod_idx=owner_idx,
                dst=dst,
                verb=verb,
                data=cur,
                sources=sources,
            )
        ]

    if isinstance(first, MldPatchTask):
        all_deltas: list[dict[str, Any]] = []
        delta_base_dirs: list[Path] = []
        for t in group_tasks:
            assert isinstance(t, MldPatchTask)
            for dp in t.deltas:
                try:
                    loaded = json.loads(dp.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    raise ContentBuildError(f"{dp}: invalid MLD delta JSON: {exc}") from exc
                all_deltas.append(loaded)
                delta_base_dirs.append(t.mod_dir)
        try:
            out_bytes = mld.patch_bytes(base_bytes, all_deltas, delta_base_dirs=delta_base_dirs)
        except mld.MldConflictError as exc:
            raise ContentConflictError(f"mld_patch conflict on {dst}: {exc}") from exc
        except mld.MldError as exc:
            raise ContentBuildError(f"mld_patch failed on {dst}: {exc}") from exc
        assigned_counts[owner_idx] += 1
        return [
            BuiltArtifact(
                owner_mod_idx=owner_idx,
                dst=dst,
                verb=verb,
                data=out_bytes,
                sources=sources,
            )
        ]

    if isinstance(first, EvpPatchTask):
        named_deltas: list[tuple[str, Mapping[str, Any]]] = []
        allow_many = False
        for t in group_tasks:
            assert isinstance(t, EvpPatchTask)
            allow_many = allow_many or t.allow_many_kinds
            for dp in t.deltas:
                named_deltas.append((f"{t.mod_id}:{dp.name}", evp.load_spec(dp)))
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", evp.EvpWarning)
                out_bytes = evp.patch_evp(
                    base_bytes,
                    named_deltas,
                    allow_many_kinds=allow_many,
                    disc=std_disc,
                    warnings_out=warnings_out,
                )
        except evp.EvpConflictError as exc:
            raise ContentConflictError(f"evp_patch conflict on {dst}: {exc}") from exc
        except evp.EvpError as exc:
            raise ContentBuildError(f"evp_patch failed on {dst}: {exc}") from exc
        assigned_counts[owner_idx] += 1
        return [
            BuiltArtifact(
                owner_mod_idx=owner_idx,
                dst=dst,
                verb=verb,
                data=out_bytes,
                sources=sources,
            )
        ]

    raise ContentBuildError(f"unhandled task type for {dst}")


def stage_mods(
    mod_dirs: Sequence[Path],
    *,
    data_path: Path,
    out_root: Path,
    targets: Sequence[str] = ("host",),
    single_mod_out: bool = False,
    build_native_fn: Callable[[Path, Path, Sequence[str]], list[Path]] | None = None,
    no_std_check: bool = False,
) -> StageResult:
    """Compile ``content.json`` and native code for ``mod_dirs`` into ``out_root``.

    When ``single_mod_out`` is True (used by ``mod.py build --data --out`` with
    one mod), artifacts are staged directly inside ``out_root`` instead of
    ``out_root/<mod_folder>``.
    """
    if not mod_dirs:
        raise ContentBuildError("at least one mod directory is required")
    if single_mod_out and len(mod_dirs) != 1:
        raise ContentBuildError("single_mod_out requires exactly one mod directory")

    mod_infos: list[ModInfo] = []
    seen_ids: dict[str, Path] = {}
    for raw_dir in mod_dirs:
        d = Path(raw_dir)
        if not d.is_dir():
            raise ContentBuildError(f"{d}: mod directory does not exist")
        mod_id = parse_mod_ini_id(d)
        if mod_id in seen_ids:
            raise ContentConflictError(f"duplicate mod id {mod_id!r} in {seen_ids[mod_id]} and {d}")
        seen_ids[mod_id] = d
        static_lines, static_dsts = _parse_static_files_txt(d)
        mod_infos.append(
            ModInfo(
                folder=d,
                mod_id=mod_id,
                has_code=(d / "mod.c").is_file(),
                has_patches=(d / "patches.txt").is_file(),
                static_files_lines=static_lines,
                static_dst_paths=static_dsts,
            )
        )

    # Check collisions across static files.txt entries first.
    static_owners: dict[str, tuple[str, int]] = {}
    for info in mod_infos:
        for dst_low, lineno in info.static_dst_paths.items():
            if dst_low in static_owners:
                other_id, other_line = static_owners[dst_low]
                raise ContentConflictError(
                    f"static files.txt collision on {dst_low}: "
                    f"{other_id}/files.txt:{other_line} and {info.mod_id}/files.txt:{lineno}"
                )
            static_owners[dst_low] = (info.mod_id, lineno)

    with disc_mod.open_data(data_path) as data_obj:
        fst_paths = data_obj.paths()
        fst_map = {p.lower(): p for p in fst_paths}
        std_disc = (
            None if (no_std_check or not _has_bchara_stds(data_path, fst_paths)) else data_obj
        )

        all_tasks: list[ContentTask] = []
        for idx, info in enumerate(mod_infos):
            all_tasks.extend(_expand_manifest_tasks(idx, info, fst_paths, fst_map))

        # Check collisions between static files.txt and content.json destinations.
        for t in all_tasks:
            dsts_to_check = [t.dst]
            if isinstance(t, EnpBuildTask) and t.ect_dst is not None:
                dsts_to_check.append(t.ect_dst)
            for dst_check in dsts_to_check:
                low = dst_check.lower()
                if low in static_owners:
                    s_id, s_line = static_owners[low]
                    raise ContentConflictError(
                        f"content.json in {t.mod_id!r} collides with {s_id}/files.txt:{s_line} on {dst_check}"
                    )

        grouped: dict[str, list[ContentTask]] = {}
        ect_claims: dict[str, str] = {}
        for t in all_tasks:
            grouped.setdefault(t.dst.lower(), []).append(t)
            if isinstance(t, EnpBuildTask) and t.ect_dst is not None:
                e_low = t.ect_dst.lower()
                if e_low in ect_claims:
                    raise ContentConflictError(
                        f"multiple mods target {t.ect_dst}: {ect_claims[e_low]} and {t.mod_id}"
                    )
                ect_claims[e_low] = t.mod_id
        for e_low, owner in ect_claims.items():
            if e_low in grouped:
                raise ContentConflictError(
                    f"content.json collision on {e_low} between {owner} (ect_dst) and another operation"
                )

        assigned_counts = [0] * len(mod_infos)
        warnings_all: list[str] = []
        # Deterministic processing: non-mergeable single tasks first, then merged groups
        # so _pick_owner_mod has accurate counts of non-merged files per mod.
        ordered_groups = sorted(
            grouped.items(),
            key=lambda item: (0 if len(item[1]) == 1 else 1, item[0]),
        )
        artifacts_by_mod: dict[int, list[BuiltArtifact]] = {i: [] for i in range(len(mod_infos))}
        for _, group in ordered_groups:
            dst_canon = group[0].dst
            built = _compile_single_or_merged_group(
                dst_canon,
                group,
                data_root=data_path,
                data_obj=data_obj,
                fst_map=fst_map,
                std_disc=std_disc,
                mod_infos=mod_infos,
                assigned_counts=assigned_counts,
                warnings_out=warnings_all,
            )
            for art in built:
                artifacts_by_mod[art.owner_mod_idx].append(art)

    result = StageResult(out_root=out_root, warnings=warnings_all)
    for idx, info in enumerate(mod_infos):
        staged_dir = out_root if single_mod_out else (out_root / info.folder.name)
        if staged_dir.resolve() == info.folder.resolve():
            raise ContentBuildError(
                f"refusing to stage mod in-place over source folder {info.folder}; pass a separate --out"
            )
        staged_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(info.folder / "mod.ini", staged_dir / "mod.ini")
        if info.has_patches:
            shutil.copyfile(info.folder / "patches.txt", staged_dir / "patches.txt")

        files_lines: list[str] = []
        if info.static_files_lines:
            for raw_ln in info.static_files_lines:
                clean = raw_ln.split("#", 1)[0].strip()
                if clean:
                    toks = clean.split()
                    if toks[0] in ("replace", "add"):
                        src_file = resolve_mod_source(info.folder, toks[2])
                        dst_copy = staged_dir / toks[2]
                        dst_copy.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src_file, dst_copy)
                files_lines.append(raw_ln)

        for art in sorted(artifacts_by_mod[idx], key=lambda a: a.dst.lower()):
            rel_gen = f"gen/{art.dst}"
            out_file = staged_dir / rel_gen
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(art.data)
            files_lines.append(f"{art.verb} {art.dst} {rel_gen}")

        if files_lines:
            (staged_dir / "files.txt").write_text(
                "\n".join(files_lines) + "\n", encoding="utf-8", newline="\n"
            )

        built_libs: list[Path] = []
        if info.has_code and targets:
            if build_native_fn is None:
                raise ContentBuildError("internal error: build_native_fn not provided")
            built_libs = build_native_fn(info.folder / "mod.c", staged_dir, targets)

        result.mods.append(
            StageModSummary(
                mod_id=info.mod_id,
                staged_dir=staged_dir,
                files_txt_lines=[
                    ln for ln in files_lines if ln.strip() and not ln.lstrip().startswith("#")
                ],
                built_libraries=built_libs,
            )
        )

    return result
