#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import Counter
import math
import os
import re
import shutil
import sys
from string import ascii_uppercase
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Container, Horizontal, Vertical
    from textual.widgets import DataTable, Footer, Header, Input, Static
    from rich.text import Text

    TEXTUAL_AVAILABLE = True
except ImportError:
    TEXTUAL_AVAILABLE = False


PROJECT_MARKERS = ("CURRENT", "IDENTITY")
VALID_SORTS = {"index", "name", "kind", "modified", "patterns", "songs"}
VALID_FILTERS = {"all", "user", "factory"}
PROJECT_KEY_RE = re.compile(rb"/project/data/([a-z_]+)/([0-9]{1,5})")
AUDIO_EXTENSIONS = (".wav", ".aif", ".aiff", ".flac", ".caf", ".m4a")
MAPPING_EXTENSIONS = (".eldrum", ".elmulti")
ASSET_EXTENSIONS = AUDIO_EXTENSIONS + MAPPING_EXTENSIONS
ASSET_PATH_RE = re.compile(
    r"(?:/mnt/sdcard/)?(?:User|Elektron)/[A-Za-z0-9 _./()+,\-']+?(?:\.wav|\.aif|\.aiff|\.flac|\.caf|\.m4a|\.eldrum|\.elmulti)",
    re.IGNORECASE,
)
ASSET_BASENAME_RE = re.compile(
    r"[A-Za-z0-9 _()+,\-#]+?(?:\.wav|\.aif|\.aiff|\.flac|\.caf|\.m4a|\.eldrum|\.elmulti)",
    re.IGNORECASE,
)
MAPPING_SAMPLE_RE = re.compile(r"""sample\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
LOADED_MAPPING_PATH_RE = re.compile(
    r"(?:/mnt/sdcard/)?(?:User|Elektron)/[A-Za-z0-9 _./()+,\-']+?(?:\.eldrum|\.elmulti|\.elm)",
    re.IGNORECASE,
)
PATHISH_RE = re.compile(r"[A-Za-z0-9 _.+#\-]+(?:/[A-Za-z0-9 _.+#\-]+){1,8}")
AUDIO_FILE_FRAG_RE = re.compile(r"[A-Za-z0-9 _.+#\-]{1,80}\.(?:wav|aif|aiff|flac|caf|m4a)", re.IGNORECASE)
NOTE_AUDIO_SUFFIX_RE = re.compile(r"([A-G](?:#|b)?[0-9](?: V[0-9]+)?\.(?:wav|aif|aiff|flac|caf|m4a))", re.IGNORECASE)
DRUM_AUDIO_SUFFIX_RE = re.compile(r"([0-9]_[A-Za-z0-9 _.#\-]{2,}\.(?:wav|aif|aiff|flac|caf|m4a))", re.IGNORECASE)
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._+#\-]{2,}")
LOADED_FROM_RE = re.compile(r"loaded_from", re.IGNORECASE)
FILE_TOKEN_RE = re.compile(r"([A-Za-z0-9# _\-]+\.(?:wav|aif|aiff|flac|caf|m4a))", re.IGNORECASE)
NOTE_TOKEN_RE = re.compile(r"\b\d{2,3}-[a-h](?:#|b)?\d?\b", re.IGNORECASE)
DRUM_TOKEN_RE = re.compile(r"\b\d+_[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*\b")
PROJECT_SAMPLE_RAM_BYTES = 4 * 1024 * 1024 * 1024
MEBIBYTE = 1024 * 1024
MAPPING_STOPWORDS = {
    "algorithm",
    "crossfade",
    "drumset",
    "forward",
    "keep",
    "loaded",
    "loaded from",
    "loadedfrom",
    "loop",
    "loopmode",
    "mapped",
    "mode",
    "multi",
    "name",
    "none",
    "off",
    "on release",
    "pitch",
    "selection",
    "slot",
    "some",
    "start",
    "tag",
    "trim",
    "velocity",
}
SINGLE_SAMPLE_RUN_STOPWORDS = {
    "default_chance",
    "event",
    "event_modifiers",
    "group2",
    "length",
    "liveR".casefold(),
    "loop",
    "multi",
    "note",
    "parameter",
    "parameter6",
    "repeat_enabled",
    "sample",
    "schedul",
    "sequence",
    "single",
    "some",
    "tag",
    "uclidean_density",
    "value",
    "veloc",
}


@dataclass
class ProjectRecord:
    index: int
    name: str
    kind: str
    path: Path
    size_bytes: int
    file_count: int
    sst_count: int
    log_count: int
    manifest_count: int
    modified_ts: float
    pattern_count: int
    sample_count: int | None
    song_count: int
    sample_pool_bytes: int | None
    wavetable_count: int | None = None
    wavetable_bytes: int | None = None

    @property
    def sample_ram_free_bytes(self) -> int:
        if self.sample_pool_bytes is None:
            return PROJECT_SAMPLE_RAM_BYTES
        return max(0, PROJECT_SAMPLE_RAM_BYTES - self.sample_pool_bytes)

    @property
    def sample_ram_used_percent(self) -> int:
        if self.sample_pool_bytes is None:
            return 0
        if self.sample_pool_bytes <= 0:
            return 0
        percent = round((self.sample_pool_bytes / PROJECT_SAMPLE_RAM_BYTES) * 100)
        return max(1, min(100, percent))

    @property
    def sample_ram_free_percent(self) -> int:
        if self.sample_pool_bytes is None:
            return 100
        used_percent = self.sample_ram_used_percent
        return max(0, min(100, 100 - used_percent))

    @property
    def sample_ram_display(self) -> str:
        if self.sample_pool_bytes is None:
            return "…"
        used_mb = self.sample_pool_bytes // MEBIBYTE
        return f"{used_mb} MB"

    @property
    def modified_display(self) -> str:
        return datetime.fromtimestamp(self.modified_ts).strftime("%Y-%m-%d %H:%M")

    @property
    def display_name(self) -> str:
        return f"{self.name} {'🔒' if self.kind == 'factory' else ''}".rstrip()


@dataclass
class ScanReport:
    root: Path
    total_bytes: int
    used_bytes: int
    free_bytes: int
    projects: list[ProjectRecord]


@dataclass
class SDCandidate:
    path: Path
    label: str
    status: str
    user_projects: int
    factory_projects: int
    total_bytes: int
    free_bytes: int


@dataclass
class AssetCatalog:
    asset_index: dict[str, list[Path]]
    audio_index: dict[str, list[Path]]
    audio_dirs: list[Path]
    audio_dir_segments: list[tuple[list[str], Path]]
    dir_audio_files: dict[Path, list[Path]]
    mapping_lookup: dict[str, list[Path]]
    single_sample_files: list[Path]
    single_sample_roots: tuple[Path, ...]


def human_bytes(value: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    number = float(value)
    for unit in units:
        if number < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(number)} {unit}"
            return f"{number:.1f} {unit}"
        number /= 1024
    return f"{value} B"


def human_mb(value: int) -> str:
    return f"{value // MEBIBYTE} MB"


def percent_text(part: int, total: int) -> str:
    if total <= 0:
        return "0%"
    return f"{round((part / total) * 100)}%"


def make_disk_usage_bar(used_bytes: int, total_bytes: int, width: int = 32) -> Text:
    if total_bytes <= 0:
        return Text("?" * width, style="yellow")

    used_ratio = max(0.0, min(1.0, used_bytes / total_bytes))
    used_width = max(0, min(width, round(width * used_ratio)))
    free_width = max(0, width - used_width)

    bar = Text()
    if used_width:
        bar.append("█" * used_width, style="bold red")
    if free_width:
        bar.append("█" * free_width, style="bold green")
    return bar


def project_root_candidates(root: Path) -> list[tuple[str, Path]]:
    candidates: list[tuple[str, Path]] = []

    user_projects = root / "User" / "Projects"
    if user_projects.is_dir():
        for child in sorted(p for p in user_projects.iterdir() if p.is_dir()):
            candidates.append(("user", child))

    factory_projects = root / "Elektron" / "Tonverk Factory Library" / "5-Projects"
    if factory_projects.is_dir():
        for child in sorted(p for p in factory_projects.iterdir() if p.is_dir()):
            candidates.append(("factory", child))

    return candidates


def looks_like_project_dir(path: Path) -> bool:
    return path.is_dir() and all((path / marker).exists() for marker in PROJECT_MARKERS)


def directory_stats(path: Path) -> tuple[int, int, int, int, int, float]:
    size_bytes = 0
    file_count = 0
    sst_count = 0
    log_count = 0
    manifest_count = 0
    modified_ts = path.stat().st_mtime

    for entry in path.rglob("*"):
        try:
            stat = entry.stat()
        except OSError:
            continue

        modified_ts = max(modified_ts, stat.st_mtime)
        if not entry.is_file():
            continue

        file_count += 1
        size_bytes += stat.st_size
        suffix = entry.suffix.lower()

        if suffix == ".sst":
            sst_count += 1
        elif suffix == ".log" or entry.name == "LOG":
            log_count += 1
        elif entry.name.startswith("MANIFEST-"):
            manifest_count += 1

    return size_bytes, file_count, sst_count, log_count, manifest_count, modified_ts


def project_data_files(project_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in project_dir.iterdir()
        if path.is_file() and (path.suffix.lower() in {".sst", ".log"} or path.name == "LOG")
    )


def build_asset_index(root: Path) -> dict[str, list[Path]]:
    asset_index: dict[str, list[Path]] = {}
    for base_name in ("User", "Elektron"):
        base_path = root / base_name
        if not base_path.is_dir():
            continue
        for path in base_path.rglob("*"):
            if not path.is_file():
                continue
            if path.name.startswith("._"):
                continue
            if path.suffix.lower() not in ASSET_EXTENSIONS:
                continue
            asset_index.setdefault(path.name.casefold(), []).append(path)
    return asset_index


def build_asset_catalog(root: Path) -> AssetCatalog:
    asset_index = build_asset_index(root)
    audio_index: dict[str, list[Path]] = {}
    dir_audio_files: dict[Path, list[Path]] = {}
    mapping_lookup: dict[str, list[Path]] = {}
    single_sample_files: list[Path] = []
    single_sample_roots = (
        root / "User" / "Single Samples",
        root / "Elektron" / "Tonverk Factory Library" / "3-Single Samples",
    )

    for base_name in ("User", "Elektron"):
        base_path = root / base_name
        if not base_path.is_dir():
            continue
        for path in base_path.rglob("*"):
            if not path.is_file():
                continue
            if path.name.startswith("._"):
                continue

            suffix = path.suffix.lower()
            if suffix in AUDIO_EXTENSIONS:
                audio_index.setdefault(path.name.casefold(), []).append(path)
                dir_audio_files.setdefault(path.parent, []).append(path)
                if any(single_root in path.parents for single_root in single_sample_roots):
                    single_sample_files.append(path)
            elif suffix in MAPPING_EXTENSIONS:
                for key in mapping_lookup_keys(path):
                    mapping_lookup.setdefault(key, []).append(path)

    audio_dirs = sorted(dir_audio_files)
    audio_dir_segments = [
        (str(directory.relative_to(root)).casefold().split("/"), directory) for directory in audio_dirs
    ]

    for directory, files in dir_audio_files.items():
        files.sort(key=lambda path: path.name.casefold())

    return AssetCatalog(
        asset_index=asset_index,
        audio_index=audio_index,
        audio_dirs=audio_dirs,
        audio_dir_segments=audio_dir_segments,
        dir_audio_files=dir_audio_files,
        mapping_lookup=mapping_lookup,
        single_sample_files=sorted(single_sample_files, key=lambda path: path.name.casefold()),
        single_sample_roots=single_sample_roots,
    )


def mapping_lookup_keys(mapping_path: Path) -> set[str]:
    keys: set[str] = set()
    for value in (mapping_path.stem, mapping_path.parent.name):
        keys.update(mapping_key_variants(value))
    return keys


def normalize_lookup_key(value: str) -> str:
    variants = mapping_key_variants(value)
    return max(variants, key=len) if variants else ""


def mapping_key_variants(value: str) -> set[str]:
    raw = value.casefold().strip(" .")
    if not raw:
        return set()

    variants = {
        raw,
        raw.replace(".", ""),
        re.sub(r"\s+", " ", re.sub(r"[._\-]+", " ", raw)).strip(),
    }

    cleaned_variants = set()
    for variant in variants:
        compact = re.sub(r"\s+", " ", variant).strip()
        cleaned_variants.add(compact)
        cleaned_variants.add(re.sub(r"^[^a-z0-9]+", "", compact))
        cleaned_variants.add(re.sub(r"^[0-9# ]+", "", compact))
        cleaned_variants.add(re.sub(r"[0-9]+$", "", compact).strip())

    return {variant for variant in cleaned_variants if variant}


def resolve_mapping_from_text(
    text: str,
    root: Path,
    catalog: AssetCatalog,
) -> Path | None:
    loaded_from_match = LOADED_FROM_RE.search(text)
    if loaded_from_match is None:
        return None

    tail = text[loaded_from_match.start() : loaded_from_match.start() + 260]

    for match in LOADED_MAPPING_PATH_RE.finditer(tail):
        normalized = normalize_loaded_mapping_path(root, match.group(0))
        if normalized is not None and normalized.exists():
            return normalized

    token_candidates: list[str] = []
    for token_match in TOKEN_RE.finditer(tail):
        for variant in mapping_key_variants(token_match.group(0)):
            if variant in MAPPING_STOPWORDS or variant.startswith("keep"):
                continue
            if variant not in token_candidates:
                token_candidates.append(variant)

    for token in token_candidates:
        matches = catalog.mapping_lookup.get(token, [])
        if len(matches) == 1:
            return matches[0]

    for token in token_candidates:
        if len(token) < 6:
            continue
        if token in MAPPING_STOPWORDS or token.startswith("keep"):
            continue
        if " " not in token and "-" not in token and "_" not in token:
            continue
        fuzzy_matches = [
            path
            for key, paths in catalog.mapping_lookup.items()
            if "keep" not in key
            if token in key or key in token
            for path in paths
        ]
        unique_matches = sorted(set(fuzzy_matches))
        if len(unique_matches) == 1:
            return unique_matches[0]

    return None


def normalize_project_asset_path(root: Path, candidate: str) -> Path | None:
    cleaned = candidate.strip().rstrip(".")
    for marker in ("/User/", "/Elektron/"):
        index = cleaned.find(marker)
        if index != -1:
            relative = cleaned[index + 1 :]
            return root / relative
    if cleaned.startswith("/mnt/sdcard/"):
        return root / cleaned.removeprefix("/mnt/sdcard/").lstrip("/")
    return None


def iter_printable_runs(blob: bytes, minimum_length: int = 4) -> Iterable[str]:
    current: list[str] = []
    for byte in blob:
        if 32 <= byte <= 126:
            current.append(chr(byte))
            continue
        if len(current) >= minimum_length:
            yield "".join(current)
        current = []
    if len(current) >= minimum_length:
        yield "".join(current)


def iter_project_key_chunks(blob: bytes, marker: bytes, fallback_window: int = 1800) -> Iterable[bytes]:
    positions: list[int] = []
    start = 0
    while True:
        offset = blob.find(marker, start)
        if offset == -1:
            break
        positions.append(offset)
        start = offset + 1

    for index, offset in enumerate(positions):
        next_offset = positions[index + 1] if index + 1 < len(positions) else min(len(blob), offset + fallback_window)
        yield blob[offset:next_offset]


def fuzzy_extract_asset_paths(blob: bytes, root: Path, asset_index: dict[str, list[Path]]) -> set[Path]:
    found_paths: set[Path] = set()
    start_markers = (b"/mnt/sdcard/", b"/User/", b"/Elektron/")

    for marker in start_markers:
        for match in re.finditer(re.escape(marker), blob):
            window = blob[match.start() : min(len(blob), match.start() + 1500)]
            squashed = "".join(chr(byte) for byte in window if 32 <= byte <= 126)

            for asset_match in ASSET_PATH_RE.finditer(squashed):
                normalized = normalize_project_asset_path(root, asset_match.group(0))
                if normalized is not None and normalized.exists():
                    found_paths.add(normalized)
                    continue

                candidate_name = Path(asset_match.group(0)).name.rstrip(". ").casefold()
                matches = asset_index.get(candidate_name, [])
                if len(matches) == 1:
                    found_paths.add(matches[0])

            for asset_match in ASSET_BASENAME_RE.finditer(squashed):
                candidate_name = Path(asset_match.group(0)).name.rstrip(". ").casefold()
                matches = asset_index.get(candidate_name, [])
                if len(matches) == 1:
                    found_paths.add(matches[0])

    for run in iter_printable_runs(blob):
        for asset_match in ASSET_BASENAME_RE.finditer(run):
            candidate_name = Path(asset_match.group(0)).name.rstrip(". ").casefold()
            matches = asset_index.get(candidate_name, [])
            if len(matches) == 1:
                found_paths.add(matches[0])

    return found_paths


def expand_mapping_file(
    mapping_path: Path,
    mapping_cache: dict[Path, set[Path]],
) -> set[Path]:
    cached = mapping_cache.get(mapping_path)
    if cached is not None:
        return cached

    resolved_samples: set[Path] = set()
    try:
        text = mapping_path.read_text(errors="ignore")
    except OSError:
        mapping_cache[mapping_path] = resolved_samples
        return resolved_samples

    for sample_name in MAPPING_SAMPLE_RE.findall(text):
        sample_path = (mapping_path.parent / sample_name).resolve()
        if sample_path.exists() and sample_path.is_file() and not sample_path.name.startswith("._"):
            resolved_samples.add(sample_path)

    mapping_cache[mapping_path] = resolved_samples
    return resolved_samples


def extract_project_structure_metrics(project_dir: Path) -> tuple[int, int]:
    family_ids: dict[str, set[int]] = {}

    for data_file in project_data_files(project_dir):
        try:
            blob = data_file.read_bytes()
        except OSError:
            continue

        for match in PROJECT_KEY_RE.finditer(blob):
            family = match.group(1).decode("utf-8", errors="ignore")
            item_id = int(match.group(2).decode("ascii", errors="ignore"))
            family_ids.setdefault(family, set()).add(item_id)

    pattern_count = len(family_ids.get("patterns", set()))
    song_count = len(family_ids.get("songs", set()))
    return pattern_count, song_count


def iter_sample_pool_chunks(blob: bytes, window_size: int = 1800) -> Iterable[bytes]:
    yield from iter_project_key_chunks(blob, b"/project/data/samples/0", fallback_window=window_size)


def iter_sample_mapping_chunks(blob: bytes, window_size: int = 1800) -> Iterable[bytes]:
    yield from iter_project_key_chunks(blob, b"/project/data/sample_mappings/0", fallback_window=window_size)


def iter_wavetable_chunks(blob: bytes, window_size: int = 1800) -> Iterable[bytes]:
    yield from iter_project_key_chunks(blob, b"/project/data/wavetables/0", fallback_window=window_size)


def normalize_loaded_mapping_path(root: Path, candidate: str) -> Path | None:
    cleaned = candidate.strip().rstrip(".")
    if cleaned.endswith(".elm"):
        cleaned = f"{cleaned}ulti"

    if cleaned.startswith("/mnt/sdcard/"):
        cleaned = cleaned.removeprefix("/mnt/sdcard/").lstrip("/")

    if cleaned.startswith(("User/", "Elektron/")):
        return root / cleaned

    return None


def extract_loaded_mapping_paths(
    project_dir: Path,
    root: Path,
    catalog: AssetCatalog,
) -> Counter[Path]:
    mapping_paths: Counter[Path] = Counter()

    for data_file in project_data_files(project_dir):
        try:
            blob = data_file.read_bytes()
        except OSError:
            continue

        for chunk in iter_sample_mapping_chunks(blob):
            text = "\n".join(iter_printable_runs(chunk, minimum_length=3))
            chosen = resolve_mapping_from_text(text, root, catalog)
            if chosen is not None:
                mapping_paths[chosen] += 1

    return mapping_paths


def extract_single_mapping_files(
    project_dir: Path,
    catalog: AssetCatalog,
) -> Counter[Path]:
    single_files: Counter[Path] = Counter()

    for data_file in project_data_files(project_dir):
        try:
            blob = data_file.read_bytes()
        except OSError:
            continue

        for chunk in iter_sample_mapping_chunks(blob):
            runs = list(iter_printable_runs(chunk, minimum_length=3))
            if not runs:
                continue

            text = " ".join(runs)
            lowered = text.casefold()
            if "single" not in lowered and "3-single" not in lowered and "user/si" not in lowered:
                continue

            for index in range(len(runs)):
                window_text = " ".join(runs[index : index + 3])
                if not looks_like_single_sample_context(window_text):
                    continue
                single_sample = resolve_single_sample_run(catalog, window_text)
                if single_sample is not None:
                    single_files[single_sample] += 1

    return single_files


def extract_audio_suffix_candidates(runs: list[str]) -> list[str]:
    suffixes: list[str] = []
    seen: set[str] = set()

    for run in runs:
        for match in AUDIO_FILE_FRAG_RE.finditer(run):
            for candidate in (
                match.group(0).strip(" ."),
                *(filter(None, (
                    NOTE_AUDIO_SUFFIX_RE.search(match.group(0)).group(1)
                    if NOTE_AUDIO_SUFFIX_RE.search(match.group(0))
                    else None,
                    DRUM_AUDIO_SUFFIX_RE.search(match.group(0)).group(1)
                    if DRUM_AUDIO_SUFFIX_RE.search(match.group(0))
                    else None,
                ))),
            ):
                folded = candidate.casefold()
                if folded in seen:
                    continue
                seen.add(folded)
                suffixes.append(folded)

    return suffixes


def best_matching_audio_dir(
    root: Path,
    runs: list[str],
    dir_segments: list[tuple[list[str], Path]],
) -> Path | None:
    candidates: list[tuple[int, int, int, Path]] = []

    for run_index, run in enumerate(runs):
        for match in PATHISH_RE.finditer(run):
            fragment = match.group(0).strip(" ./\\").casefold()
            segments = [segment for segment in fragment.split("/") if segment]
            if segments and ("." in segments[-1] or len(segments[-1]) <= 2 or re.fullmatch(r"[0-9a-f]+", segments[-1])):
                segments = segments[:-1]

            for take in range(min(len(segments), 6), 0, -1):
                suffix = segments[-take:]
                for directory_segments, directory in dir_segments:
                    if len(directory_segments) >= take and directory_segments[-take:] == suffix:
                        candidates.append((take, -run_index, len("/".join(suffix)), directory))

    if not candidates:
        return None

    candidates.sort(reverse=True)
    return candidates[0][3]


def match_audio_file_in_dir(
    catalog: AssetCatalog,
    directory: Path | None,
    suffixes: list[str],
) -> Path | None:
    if directory is None:
        return None

    files = catalog.dir_audio_files.get(directory, [])
    for suffix in suffixes:
        matches = [path for path in files if path.name.casefold().endswith(suffix)]
        if len(matches) == 1:
            return matches[0]

    for suffix in suffixes:
        matches = [path for path in files if suffix in path.name.casefold()]
        if len(matches) == 1:
            return matches[0]

    return None


def resolve_single_sample_path(
    chunk: bytes,
    root: Path,
    catalog: AssetCatalog,
    preferred_dirs: set[Path],
) -> Path | None:
    runs = list(iter_printable_runs(chunk, minimum_length=3))
    suffixes = extract_audio_suffix_candidates(runs)
    if not suffixes:
        return None

    for suffix in suffixes:
        matches = catalog.audio_index.get(Path(suffix).name.casefold(), [])
        if len(matches) == 1:
            return matches[0]

    preferred_segments = [
        (str(directory.relative_to(root)).casefold().split("/"), directory) for directory in sorted(preferred_dirs)
    ]
    preferred_directory = best_matching_audio_dir(root, runs, preferred_segments) if preferred_segments else None
    preferred_match = match_audio_file_in_dir(catalog, preferred_directory, suffixes)
    if preferred_match is not None:
        return preferred_match

    directory = best_matching_audio_dir(root, runs, catalog.audio_dir_segments)
    return match_audio_file_in_dir(catalog, directory, suffixes)


def normalize_audio_match_token(value: str) -> str:
    return re.sub(r"[^a-z0-9#]+", "", value.casefold())


def is_under_any_parent(path: Path, parents: tuple[Path, ...]) -> bool:
    return any(parent == path or parent in path.parents for parent in parents)


def is_single_sample_dir(catalog: AssetCatalog, directory: Path | None) -> bool:
    return directory is not None and is_under_any_parent(directory, catalog.single_sample_roots)


def is_sample_bank_dir(root: Path, directory: Path | None) -> bool:
    if directory is None:
        return False

    try:
        relative = str(directory.relative_to(root)).casefold()
    except ValueError:
        return False

    return (
        relative.startswith("user/multi-sampled instruments/")
        or relative.startswith("user/drum sets/")
        or relative.startswith("elektron/tonverk factory library/1-multi-sampled instruments/")
        or relative.startswith("elektron/tonverk factory library/2-drum sets/")
    )


def looks_like_single_sample_context(text: str, current_dir: Path | None = None) -> bool:
    folded = text.casefold()
    if current_dir is None:
        return True

    return (
        "single" in folded
        or "drum hit" in folded
        or "cymbal" in folded
        or "hihat" in folded
        or "snare" in folded
        or "tom" in folded
        or "clap" in folded
        or "rimshot" in folded
        or "ride" in folded
        or "atlas" in folded
        or "ludde" in folded
        or "tajter" in folded
        or "dynamit" in folded
        or "knock" in folded
        or "choir" in folded
        or "underworld" in folded
        or "moogish" in folded
        or "reddox" in folded
        or "transien" in folded
        or "salten" in folded
        or "myth" in folded
        or "cycle" in folded
    )


def match_audio_token_in_dir(
    catalog: AssetCatalog,
    directory: Path,
    token: str,
) -> Path | None:
    token_key = normalize_audio_match_token(token)
    if not token_key:
        return None

    matches = [
        path
        for path in catalog.dir_audio_files.get(directory, [])
        if token_key in normalize_audio_match_token(path.stem)
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def resolve_unique_audio_path(
    catalog: AssetCatalog,
    token: str,
) -> Path | None:
    token_key = normalize_audio_match_token(Path(token).stem)
    if not token_key:
        return None

    matches: set[Path] = set()
    for paths in catalog.audio_index.values():
        for path in paths:
            if token_key in normalize_audio_match_token(path.stem):
                matches.add(path)

    if len(matches) == 1:
        return next(iter(matches))
    return None


def resolve_single_sample_run(
    catalog: AssetCatalog,
    run: str,
) -> Path | None:
    token = run.strip(" \"$`^%&*()[]{}<>.,:;!?+-_\\")
    token_key = normalize_audio_match_token(token)
    if len(token_key) < 5:
        return None
    if token_key in SINGLE_SAMPLE_RUN_STOPWORDS:
        return None
    if token_key.isdigit():
        return None

    matches = [
        path
        for path in catalog.single_sample_files
        if token_key in normalize_audio_match_token(path.stem)
        or normalize_audio_match_token(path.stem) in token_key
    ]
    unique_matches = sorted(set(matches))
    if len(unique_matches) == 1:
        return unique_matches[0]
    return None


def match_single_sample_window_in_dir(
    catalog: AssetCatalog,
    directory: Path,
    window_text: str,
) -> Path | None:
    token_key = normalize_audio_match_token(window_text)
    if len(token_key) < 5:
        return None

    matches = [
        path
        for path in catalog.dir_audio_files.get(directory, [])
        if token_key in normalize_audio_match_token(path.stem)
        or normalize_audio_match_token(path.stem) in token_key
    ]
    unique_matches = sorted(set(matches))
    if len(unique_matches) == 1:
        return unique_matches[0]
    return None


def extract_sample_pool_file_refs(
    project_dir: Path,
    root: Path,
    catalog: AssetCatalog,
    mapping_dirs: set[Path],
) -> tuple[set[Path], set[Path], set[Path], set[Path]]:
    matched_mapping_files: set[Path] = set()
    matched_mapping_dirs: set[Path] = set()
    direct_files: set[Path] = set()
    inferred_bank_dirs: set[Path] = set()

    for data_file in project_data_files(project_dir):
        try:
            blob = data_file.read_bytes()
        except OSError:
            continue

        for chunk in iter_sample_pool_chunks(blob):
            runs = list(iter_printable_runs(chunk, minimum_length=3))
            current_dir: Path | None = None

            for index, raw_run in enumerate(runs):
                run = raw_run.strip(" &^%\\`>[$")
                if not run:
                    continue

                directory = None
                for window_size in (3, 2, 1):
                    window = runs[index : index + window_size]
                    if not window:
                        continue
                    directory = best_matching_audio_dir(root, [" ".join(window)], catalog.audio_dir_segments)
                    if directory is not None:
                        break
                if directory is not None:
                    current_dir = directory

                window_text = " ".join(runs[index : index + 3])

                for token in FILE_TOKEN_RE.findall(run):
                    if current_dir is not None and current_dir in mapping_dirs:
                        matched = match_audio_token_in_dir(catalog, current_dir, Path(token).stem)
                        if matched is not None:
                            matched_mapping_files.add(matched)
                            matched_mapping_dirs.add(current_dir)
                            continue

                    if is_single_sample_dir(catalog, current_dir):
                        matched = match_audio_token_in_dir(catalog, current_dir, Path(token).stem)
                        if matched is not None:
                            direct_files.add(matched)
                            continue

                    direct_match = resolve_unique_audio_path(catalog, token)
                    if direct_match is not None:
                        direct_files.add(direct_match)

                if current_dir is not None and current_dir in mapping_dirs:
                    inferred_bank_dirs.add(current_dir)

                if is_sample_bank_dir(root, current_dir) and (
                    FILE_TOKEN_RE.search(window_text) or NOTE_TOKEN_RE.search(window_text) or DRUM_TOKEN_RE.search(window_text)
                ):
                    inferred_bank_dirs.add(current_dir)

                if is_single_sample_dir(catalog, current_dir):
                    single_sample = match_single_sample_window_in_dir(catalog, current_dir, window_text)
                    if single_sample is not None:
                        direct_files.add(single_sample)
                        continue

                if looks_like_single_sample_context(window_text, current_dir):
                    single_sample = resolve_single_sample_run(catalog, window_text)
                    if single_sample is not None:
                        direct_files.add(single_sample)

                if current_dir is None or current_dir not in mapping_dirs:
                    continue

                for token in NOTE_TOKEN_RE.findall(run):
                    matched = match_audio_token_in_dir(catalog, current_dir, token)
                    if matched is not None:
                        matched_mapping_files.add(matched)
                        matched_mapping_dirs.add(current_dir)

                for token in DRUM_TOKEN_RE.findall(run):
                    matched = match_audio_token_in_dir(catalog, current_dir, token)
                    if matched is not None:
                        matched_mapping_files.add(matched)
                        matched_mapping_dirs.add(current_dir)

    return matched_mapping_files, matched_mapping_dirs, direct_files, inferred_bank_dirs


def extract_wavetable_metrics(
    project_dir: Path,
    root: Path,
    catalog: AssetCatalog,
) -> tuple[int, int]:
    wavetable_dir = root / "User" / "Wavetables"
    if not wavetable_dir.is_dir():
        return 0, 0

    wavetable_files = [
        path
        for path in catalog.dir_audio_files.get(wavetable_dir, [])
        if path.suffix.lower() == ".wav"
    ]
    if not wavetable_files:
        return 0, 0

    stem_lookup: dict[str, list[Path]] = {}
    for path in wavetable_files:
        key = normalize_audio_match_token(path.stem)
        if key:
            stem_lookup.setdefault(key, []).append(path)

    selected: set[Path] = set()

    for data_file in project_data_files(project_dir):
        try:
            blob = data_file.read_bytes()
        except OSError:
            continue

        for chunk in iter_wavetable_chunks(blob):
            runs = list(iter_printable_runs(chunk, minimum_length=3))
            if not runs:
                continue

            joined = " ".join(runs)
            token_found = False

            for token in FILE_TOKEN_RE.findall(joined):
                key = normalize_audio_match_token(Path(token).stem)
                matches = stem_lookup.get(key, [])
                if len(matches) == 1:
                    selected.add(matches[0])
                    token_found = True

            if token_found:
                continue

            normalized_blob = normalize_audio_match_token(joined)
            for key, matches in stem_lookup.items():
                if len(key) < 5:
                    continue
                if key in normalized_blob and len(matches) == 1:
                    selected.add(matches[0])

    wavetable_bytes = 0
    for wavetable_path in selected:
        try:
            wavetable_bytes += wavetable_path.stat().st_size
        except OSError:
            continue

    return len(selected), wavetable_bytes


def extract_sample_pool_metrics(
    project_dir: Path,
    root: Path,
    catalog: AssetCatalog,
) -> tuple[int, int, int, int]:
    mapping_paths = extract_loaded_mapping_paths(project_dir, root, catalog)
    mapping_dir_counts: Counter[Path] = Counter()
    for mapping_path, count in mapping_paths.items():
        mapping_dir_counts[mapping_path.parent] += count

    mapping_dirs = set(mapping_dir_counts)
    _matched_mapping_files, _matched_mapping_dirs, direct_files, inferred_bank_dirs = extract_sample_pool_file_refs(
        project_dir,
        root,
        catalog,
        mapping_dirs,
    )
    single_file_counts = extract_single_mapping_files(project_dir, catalog)

    sample_pool_bytes = 0
    sample_count = 0

    counted_bank_dirs = set(mapping_dirs) | inferred_bank_dirs
    for bank_dir, count in mapping_dir_counts.items():
        bank_files = catalog.dir_audio_files.get(bank_dir, [])
        sample_count += len(bank_files) * count
        for sample_path in bank_files:
            try:
                sample_pool_bytes += sample_path.stat().st_size * count
            except OSError:
                continue

    # Fallback for bank dirs visible in sample pool but missing a resolved loaded_from entry.
    for bank_dir in inferred_bank_dirs - set(mapping_dir_counts):
        bank_files = catalog.dir_audio_files.get(bank_dir, [])
        sample_count += len(bank_files)
        for sample_path in bank_files:
            try:
                sample_pool_bytes += sample_path.stat().st_size
            except OSError:
                continue

    counted_single_files = set()
    for sample_path, count in single_file_counts.items():
        counted_single_files.add(sample_path)
        sample_count += count
        try:
            sample_pool_bytes += sample_path.stat().st_size * count
        except OSError:
            continue

    # Fallback for direct single refs visible in sample pool but not resolved via sample_mappings.
    for sample_path in direct_files:
        if sample_path in counted_single_files:
            continue
        if sample_path.parent in counted_bank_dirs:
            continue
        sample_count += 1
        try:
            sample_pool_bytes += sample_path.stat().st_size
        except OSError:
            continue

    wavetable_count, wavetable_bytes = extract_wavetable_metrics(project_dir, root, catalog)
    return sample_count, sample_pool_bytes + wavetable_bytes, wavetable_count, wavetable_bytes


def validate_sd_root(path: Path) -> list[str]:
    problems: list[str] = []
    if not path.exists():
        problems.append("Path does not exist.")
    elif not path.is_dir():
        problems.append("Path is not a directory.")

    if problems:
        return problems

    if not (path / "User").exists():
        problems.append("Missing 'User' directory.")
    if not (path / "Elektron").exists():
        problems.append("Missing 'Elektron' directory.")

    if not project_root_candidates(path):
        problems.append("No project directories found under 'User/Projects' or factory library.")

    return problems


def iter_mount_points() -> list[Path]:
    mounts: list[Path] = []

    if os.name == "nt":
        for letter in ascii_uppercase:
            drive = Path(f"{letter}:/")
            if drive.exists():
                mounts.append(drive)
        return mounts

    direct_bases = [Path("/Volumes"), Path("/mnt")]
    nested_bases = [Path("/media"), Path("/run/media")]

    for base in direct_bases:
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.is_dir():
                mounts.append(child)

    for base in nested_bases:
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.is_dir():
                mounts.append(child)
            for grandchild in child.iterdir() if child.is_dir() else []:
                if grandchild.is_dir():
                    mounts.append(grandchild)

    deduped: list[Path] = []
    seen: set[str] = set()
    for mount in mounts:
        try:
            resolved = str(mount.resolve())
        except OSError:
            resolved = str(mount)
        if resolved not in seen:
            seen.add(resolved)
            deduped.append(mount)
    return deduped


def discover_sd_candidates() -> list[SDCandidate]:
    candidates: list[SDCandidate] = []

    for mount in iter_mount_points():
        elektron_dir = mount / "Elektron"
        if not elektron_dir.is_dir():
            continue

        problems = validate_sd_root(mount)
        ready = not problems
        user_projects = 0
        factory_projects = 0

        if ready:
            roots = project_root_candidates(mount)
            user_projects = sum(1 for kind, path in roots if kind == "user" and looks_like_project_dir(path))
            factory_projects = sum(
                1 for kind, path in roots if kind == "factory" and looks_like_project_dir(path)
            )

        try:
            usage = shutil.disk_usage(mount)
            total_bytes = usage.total
            free_bytes = usage.free
        except OSError:
            total_bytes = 0
            free_bytes = 0

        candidates.append(
            SDCandidate(
                path=mount.resolve(),
                label=mount.name or str(mount),
                status="Ready" if ready else "Incomplete",
                user_projects=user_projects,
                factory_projects=factory_projects,
                total_bytes=total_bytes,
                free_bytes=free_bytes,
            )
        )

    return sorted(candidates, key=lambda item: item.path.as_posix().casefold())


def scan_sd_root(root: Path, include_ram: bool = False) -> ScanReport:
    disk = shutil.disk_usage(root)
    projects: list[ProjectRecord] = []
    catalog = build_asset_catalog(root) if include_ram else None

    for kind, project_dir in project_root_candidates(root):
        if not looks_like_project_dir(project_dir):
            continue
        size_bytes, file_count, sst_count, log_count, manifest_count, modified_ts = directory_stats(
            project_dir
        )
        pattern_count, song_count = extract_project_structure_metrics(project_dir)
        if include_ram:
            assert catalog is not None
            sample_count, sample_pool_bytes, wavetable_count, wavetable_bytes = extract_sample_pool_metrics(
                project_dir,
                root,
                catalog,
            )
        else:
            sample_count = None
            sample_pool_bytes = None
            wavetable_count = None
            wavetable_bytes = None
        projects.append(
            ProjectRecord(
                index=len(projects) + 1,
                name=project_dir.name,
                kind=kind,
                path=project_dir,
                size_bytes=size_bytes,
                file_count=file_count,
                sst_count=sst_count,
                log_count=log_count,
                manifest_count=manifest_count,
                modified_ts=modified_ts,
                pattern_count=pattern_count,
                sample_count=sample_count,
                song_count=song_count,
                sample_pool_bytes=sample_pool_bytes,
                wavetable_count=wavetable_count,
                wavetable_bytes=wavetable_bytes,
            )
        )

    return ScanReport(
        root=root,
        total_bytes=disk.total,
        used_bytes=disk.used,
        free_bytes=disk.free,
        projects=projects,
    )


def render_summary(report: ScanReport) -> str:
    user_projects = sum(1 for project in report.projects if project.kind == "user")
    factory_projects = sum(1 for project in report.projects if project.kind == "factory")
    project_bytes = sum(project.size_bytes for project in report.projects)
    return "\n".join(
        [
            f"SD root: {report.root}",
            (
                f"Volume usage: used {human_bytes(report.used_bytes)} / total {human_bytes(report.total_bytes)}"
                f" | free {human_bytes(report.free_bytes)}"
            ),
            (
                f"Projects found: {len(report.projects)} total"
                f" | user {user_projects}"
                f" | factory {factory_projects}"
                f" | project data {human_bytes(project_bytes)}"
            ),
        ]
    )


def render_project_detail(project: ProjectRecord) -> str:
    lines = [
        f"[{project.index}] {project.name}",
        f"Type: {project.kind}",
        f"Path: {project.path}",
        f"Size: {human_bytes(project.size_bytes)}",
        f"Patterns: {project.pattern_count}",
        f"Songs: {project.song_count}",
        f"Last modified: {project.modified_display}",
    ]

    if project.sample_count is not None:
        lines.extend(
            [
                f"Sample bank files: {project.sample_count}",
                f"Wavetables: {project.wavetable_count if project.wavetable_count is not None else '—'}",
                f"Project RAM (files): {human_mb(project.sample_pool_bytes) if project.sample_pool_bytes is not None else '—'}",
                f"Wavetable size: {human_mb(project.wavetable_bytes) if project.wavetable_bytes is not None else '—'}",
            ]
        )

    return "\n".join(lines)


def sort_projects(projects: Iterable[ProjectRecord], field: str, descending: bool) -> list[ProjectRecord]:
    projects = list(projects)

    if field == "name":
        factory_projects = sorted(
            (project for project in projects if project.kind == "factory"),
            key=lambda project: project.name.casefold(),
            reverse=descending,
        )
        other_projects = sorted(
            (project for project in projects if project.kind != "factory"),
            key=lambda project: project.name.casefold(),
            reverse=descending,
        )
        return [*factory_projects, *other_projects] if not descending else [*other_projects, *factory_projects]

    key_map = {
        "index": lambda project: project.index,
        "kind": lambda project: (project.kind, project.name.casefold()),
        "modified": lambda project: project.modified_ts,
        "patterns": lambda project: project.pattern_count,
        "songs": lambda project: project.song_count,
    }
    return sorted(projects, key=key_map[field], reverse=descending)


def filter_projects(projects: Iterable[ProjectRecord], mode: str) -> list[ProjectRecord]:
    if mode == "all":
        return list(projects)
    return [project for project in projects if project.kind == mode]


def render_table(
    projects: list[ProjectRecord],
    page: int,
    page_size: int,
    sort_field: str,
    descending: bool,
    filter_mode: str,
) -> str:
    if not projects:
        return "No projects to display."

    total_pages = max(1, math.ceil(len(projects) / page_size))
    safe_page = min(max(1, page), total_pages)
    start = (safe_page - 1) * page_size
    end = start + page_size
    rows = projects[start:end]

    headers = ["#", "Project", "Patterns", "Songs", "Updated"]
    body = [
        [
            str(project.index),
            project.display_name,
            str(project.pattern_count),
            str(project.song_count),
            project.modified_display,
        ]
        for project in rows
    ]

    widths = []
    for column_index, header in enumerate(headers):
        content_width = max((len(row[column_index]) for row in body), default=0)
        widths.append(max(len(header), content_width))

    def format_row(row: list[str]) -> str:
        return " | ".join(cell.ljust(widths[idx]) for idx, cell in enumerate(row))

    separator = "-+-".join("-" * width for width in widths)
    lines = [
        (
            f"Projects page {safe_page}/{total_pages}"
            f" | sort={sort_field} {'desc' if descending else 'asc'}"
            f" | filter={filter_mode}"
        ),
        format_row(headers),
        separator,
    ]
    lines.extend(format_row(row) for row in body)
    return "\n".join(lines)


def run_plain_interactive(report: ScanReport) -> int:
    page = 1
    page_size = 10
    sort_field = "name"
    descending = False
    filter_mode = "all"

    def current_projects() -> list[ProjectRecord]:
        visible = filter_projects(report.projects, filter_mode)
        return sort_projects(visible, sort_field, descending)

    print(render_summary(report))
    print()
    print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
    print(
        "\nCommands:\n"
        "  summary, list, next, prev, page <n>, pagesize <n>\n"
        "  sort <index|name|kind|modified|patterns|songs> [asc|desc]\n"
        "  filter <all|user|factory>\n"
        "  show <project-index>\n"
        "  rescan\n"
        "  quit\n"
    )

    while True:
        try:
            raw = input("\nCommand> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if not raw:
            continue

        parts = raw.split()
        command = parts[0].lower()
        args = parts[1:]

        if command in {"quit", "q", "exit"}:
            return 0
        if command == "summary":
            print(render_summary(report))
        elif command == "list":
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "next":
            page += 1
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "prev":
            page = max(1, page - 1)
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "page" and len(args) == 1 and args[0].isdigit():
            page = max(1, int(args[0]))
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "pagesize" and len(args) == 1 and args[0].isdigit():
            page_size = max(1, int(args[0]))
            page = 1
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "sort" and args and args[0] in VALID_SORTS:
            sort_field = args[0]
            if len(args) > 1 and args[1] in {"asc", "desc"}:
                descending = args[1] == "desc"
            page = 1
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "filter" and len(args) == 1 and args[0] in VALID_FILTERS:
            filter_mode = args[0]
            page = 1
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        elif command == "show" and len(args) == 1 and args[0].isdigit():
            target_index = int(args[0])
            match = next((project for project in report.projects if project.index == target_index), None)
            if not match:
                print(f"Project index {target_index} not found.")
            else:
                print(render_project_detail(match))
        elif command == "rescan":
            report = scan_sd_root(report.root, include_ram=False)
            page = 1
            print(render_summary(report))
            print()
            print(render_table(current_projects(), page, page_size, sort_field, descending, filter_mode))
        else:
            print("Unknown command.")


if TEXTUAL_AVAILABLE:
    class TonverkLinkApp(App[None]):
        CSS = """
        Screen {
            layout: vertical;
        }

        #path-screen {
            align: center middle;
            height: 1fr;
        }

        #path-panel {
            width: 110;
            height: 24;
            border: round $accent;
            padding: 1 2;
            background: $panel;
        }

        #path-title {
            text-style: bold;
            color: $accent;
            margin-bottom: 1;
        }

        #path-help, #path-error {
            margin-top: 1;
        }

        #path-error {
            color: $error;
        }

        #disks-title {
            margin-top: 1;
            text-style: bold;
            color: $accent;
        }

        #disks {
            height: 8;
        }

        #browser-screen {
            display: none;
            height: 1fr;
        }

        #summary {
            height: 3;
            padding: 0 1;
            background: $panel;
            color: $text;
        }

        #main {
            height: 1fr;
        }

        #table-pane, #details-pane {
            border: round $accent;
            padding: 0 1;
        }

        #table-pane {
            width: 2fr;
        }

        #details-pane {
            width: 1fr;
        }

        #table-title, #details-title {
            height: 1;
            content-align: center middle;
            text-style: bold;
            color: $accent;
        }

        #projects {
            height: 1fr;
        }

        #details {
            height: 1fr;
            padding: 0 1;
        }
        """

        BINDINGS = [
            Binding("q", "quit", "Quit"),
            Binding("r", "rescan", "Rescan"),
            Binding("a", "filter_all", "All"),
            Binding("u", "filter_user", "User"),
            Binding("f", "filter_factory", "Factory"),
            Binding("n", "sort_name", "Name"),
            Binding("p", "sort_patterns", "Patterns"),
            Binding("g", "sort_songs", "Songs"),
            Binding("m", "sort_modified", "Modified"),
            Binding("k", "sort_kind", "Type"),
            Binding("t", "toggle_sort_direction", "Asc/Desc"),
            Binding("enter", "project_action", "Project"),
        ]

        def __init__(self, initial_root: Path | None = None) -> None:
            super().__init__()
            self.root = initial_root
            self.report: ScanReport | None = None
            self.sort_field = "name"
            self.descending = False
            self.filter_mode = "all"
            self.visible_projects: list[ProjectRecord] = []
            self.sd_candidates: list[SDCandidate] = []

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Container(id="path-screen"):
                with Vertical(id="path-panel"):
                    yield Static("Tonverk Link", id="path-title")
                    yield Static("Detected SD card candidates with Elektron data:", id="path-help")
                    yield Static("Press Enter on a selected disk or type a path manually below.", id="path-help-select")
                    yield Static("Detected disks", id="disks-title")
                    yield DataTable(id="disks")
                    yield Input(
                        placeholder="Examples: /Volumes/TONVERK   E:\\   /media/user/TONVERK",
                        id="path-input",
                    )
                    yield Static(
                        "Only disks with an Elektron folder are proposed.\nPress R to rescan mounted disks.",
                        id="path-help-2",
                    )
                    yield Static("", id="path-error")
            with Vertical(id="browser-screen"):
                yield Static("", id="summary")
                with Horizontal(id="main"):
                    with Vertical(id="table-pane"):
                        yield Static("Projects", id="table-title")
                        yield DataTable(id="projects")
                    with Vertical(id="details-pane"):
                        yield Static("Details", id="details-title")
                        yield Static("", id="details")
            yield Footer()

        def on_mount(self) -> None:
            disk_table = self.query_one("#disks", DataTable)
            disk_table.cursor_type = "row"
            disk_table.zebra_stripes = True
            disk_table.add_columns("Label", "Path", "Status", "User", "Factory", "Free / Total")

            table = self.query_one("#projects", DataTable)
            table.cursor_type = "row"
            table.zebra_stripes = True
            table.add_columns("#", "Project", "Patterns", "Songs", "Updated")

            if self.root is not None:
                self.try_activate_root(self.root)
            else:
                self.refresh_sd_candidates()

        def refresh_sd_candidates(self) -> None:
            self.sd_candidates = discover_sd_candidates()
            disk_table = self.query_one("#disks", DataTable)
            disk_table.clear()

            for candidate in self.sd_candidates:
                disk_table.add_row(
                    candidate.label,
                    str(candidate.path),
                    candidate.status,
                    str(candidate.user_projects),
                    str(candidate.factory_projects),
                    f"{human_bytes(candidate.free_bytes)} / {human_bytes(candidate.total_bytes)}"
                    if candidate.total_bytes
                    else "unknown",
                )

            if self.sd_candidates:
                disk_table.move_cursor(row=0, column=0)
                disk_table.focus()
                self.query_one("#path-error", Static).update("")
            else:
                self.query_one("#path-error", Static).update(
                    "No mounted disks with an Elektron folder were detected. Type a path manually."
                )
                self.query_one("#path-input", Input).focus()

        def try_activate_root(self, raw_path: str | Path) -> None:
            path = Path(raw_path).expanduser().resolve()
            problems = validate_sd_root(path)
            if problems:
                self.query_one("#path-error", Static).update("\n".join(f"- {item}" for item in problems))
                self.query_one("#path-input", Input).focus()
                return

            self.root = path
            self.report = scan_sd_root(path, include_ram=False)
            self.query_one("#path-screen", Container).styles.display = "none"
            self.query_one("#browser-screen", Vertical).styles.display = "block"
            self.refresh_view()
            self.query_one("#projects", DataTable).focus()

        def get_visible_projects(self) -> list[ProjectRecord]:
            assert self.report is not None
            visible = filter_projects(self.report.projects, self.filter_mode)
            return sort_projects(visible, self.sort_field, self.descending)

        def build_summary_renderable(self) -> Text:
            assert self.report is not None

            user_projects = sum(1 for project in self.report.projects if project.kind == "user")
            factory_projects = sum(1 for project in self.report.projects if project.kind == "factory")
            disk_bar = make_disk_usage_bar(self.report.used_bytes, self.report.total_bytes)

            text = Text()
            text.append("SD Root: ", style="bold")
            text.append(str(self.report.root))
            text.append("\n")

            text.append("Projects: ", style="bold")
            text.append(
                f"{len(self.report.projects)} total | user {user_projects} | factory {factory_projects} | "
                f"view {len(self.visible_projects)}"
            )
            text.append("\n")

            text.append("Disk: ", style="bold")
            text.append_text(disk_bar)
            text.append(
                f"  used {human_mb(self.report.used_bytes)} ({percent_text(self.report.used_bytes, self.report.total_bytes)})"
            )
            text.append(
                f" | free {human_mb(self.report.free_bytes)} ({percent_text(self.report.free_bytes, self.report.total_bytes)})"
            )
            text.append(
                f" | sort {self.sort_field} {'desc' if self.descending else 'asc'} | filter {self.filter_mode}"
            )
            return text

        def refresh_view(self) -> None:
            assert self.report is not None
            self.visible_projects = self.get_visible_projects()
            self.query_one("#summary", Static).update(self.build_summary_renderable())

            table = self.query_one("#projects", DataTable)
            current_row = table.cursor_row if self.visible_projects else 0
            table.clear()

            for project in self.visible_projects:
                table.add_row(
                    str(project.index),
                    project.display_name,
                    str(project.pattern_count),
                    str(project.song_count),
                    project.modified_display,
                )

            if self.visible_projects:
                target_row = max(0, min(current_row, len(self.visible_projects) - 1))
                table.move_cursor(row=target_row, column=0)
                self.update_details(target_row)
            else:
                self.query_one("#details", Static).update("No projects available for the current filter.")

        def update_details(self, row_index: int | None = None) -> None:
            if not self.visible_projects:
                self.query_one("#details", Static).update("No project selected.")
                return

            table = self.query_one("#projects", DataTable)
            index = table.cursor_row if row_index is None else row_index
            index = max(0, min(index, len(self.visible_projects) - 1))
            project = self.visible_projects[index]
            self.query_one("#details", Static).update(
                (
                    f"{render_project_detail(project)}\n\n"
                    "Keys:\n"
                    "  Up/Down: move selection\n"
                    "  u/f/a: filter user/factory/all\n"
                    "  n/p/g/m/k: sort by name/patterns/songs/modified/type\n"
                    "  t: toggle sort direction\n"
                    "  r: rescan SD card\n"
                    "  Enter: next project screen placeholder\n"
                    "  q: quit"
                )
            )

        def on_input_submitted(self, event: Input.Submitted) -> None:
            if event.input.id == "path-input":
                self.try_activate_root(event.value)

        def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
            if event.data_table.id == "disks" and self.report is None and self.sd_candidates:
                row = event.cursor_row
                if 0 <= row < len(self.sd_candidates):
                    self.try_activate_root(self.sd_candidates[row].path)

        def on_data_table_row_highlighted(self) -> None:
            if self.report is not None:
                self.update_details()

        def action_rescan(self) -> None:
            if self.root is None:
                self.refresh_sd_candidates()
                self.notify("Mounted disks rescanned.")
                return
            self.report = scan_sd_root(self.root, include_ram=False)
            self.refresh_view()
            self.notify("SD card rescan complete.")

        def action_filter_all(self) -> None:
            if self.report is None:
                return
            self.filter_mode = "all"
            self.refresh_view()

        def action_filter_user(self) -> None:
            if self.report is None:
                return
            self.filter_mode = "user"
            self.refresh_view()

        def action_filter_factory(self) -> None:
            if self.report is None:
                return
            self.filter_mode = "factory"
            self.refresh_view()

        def apply_sort(self, field: str) -> None:
            if self.report is None:
                return
            if self.sort_field == field:
                self.descending = not self.descending
            else:
                self.sort_field = field
                self.descending = False
            self.refresh_view()

        def action_sort_name(self) -> None:
            self.apply_sort("name")

        def action_sort_patterns(self) -> None:
            self.apply_sort("patterns")

        def action_sort_songs(self) -> None:
            self.apply_sort("songs")

        def action_sort_modified(self) -> None:
            self.apply_sort("modified")

        def action_sort_kind(self) -> None:
            self.apply_sort("kind")

        def action_toggle_sort_direction(self) -> None:
            if self.report is None:
                return
            self.descending = not self.descending
            self.refresh_view()

        def action_project_action(self) -> None:
            if self.report is None:
                if not self.sd_candidates:
                    value = self.query_one("#path-input", Input).value.strip()
                    if value:
                        self.try_activate_root(value)
                    return
                disk_table = self.query_one("#disks", DataTable)
                row = disk_table.cursor_row
                if 0 <= row < len(self.sd_candidates):
                    self.try_activate_root(self.sd_candidates[row].path)
                return

            if not self.visible_projects:
                return
            project = self.visible_projects[self.query_one("#projects", DataTable).cursor_row]
            self.notify(f"Selected project: {project.name}. Project view comes next.")


def maybe_reexec_in_local_venv(argv: list[str]) -> None:
    if os.environ.get("TONVERK_LINK_NO_REEXEC") == "1":
        return

    candidates = [
        Path(".venv/bin/python"),
        Path(".venv/Scripts/python.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            env = dict(os.environ)
            env["TONVERK_LINK_NO_REEXEC"] = "1"
            os.execve(str(candidate), [str(candidate), *argv], env)


def run_tui(root: Path | None) -> int:
    if not TEXTUAL_AVAILABLE:
        argv = [sys.argv[0]]
        if root is not None:
            argv.extend(["--path", str(root)])
        maybe_reexec_in_local_venv(argv)
        print(
            "Textual is not installed for the current Python interpreter.\n"
            "Install project dependencies or run from the local .venv.",
            file=sys.stderr,
        )
        return 3

    app = TonverkLinkApp(root)
    app.run()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Tonverk Link terminal UI.")
    parser.add_argument("--path", help="Path to the Tonverk SD card root.")
    parser.add_argument("--once", action="store_true", help="Print summary and project table, then exit.")
    parser.add_argument("--plain", action="store_true", help="Use line-based fallback mode.")
    parser.add_argument("--page-size", type=int, default=10, help="Rows per page in --once mode.")
    parser.add_argument("--sort", choices=sorted(VALID_SORTS), default="name", help="Sort field in --once mode.")
    parser.add_argument("--desc", action="store_true", help="Sort descending in --once mode.")
    parser.add_argument("--filter", choices=sorted(VALID_FILTERS), default="all", help="Filter in --once mode.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.path).expanduser().resolve() if args.path else None

    if args.once or args.plain:
        if root is None:
            parser.error("--path is required with --once or --plain")
        problems = validate_sd_root(root)
        if problems:
            print("Invalid SD root:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 2
        report = scan_sd_root(root, include_ram=False)
        if args.once:
            visible = filter_projects(report.projects, args.filter)
            ordered = sort_projects(visible, args.sort, args.desc)
            print(render_summary(report))
            print()
            print(render_table(ordered, 1, args.page_size, args.sort, args.desc, args.filter))
            return 0
        return run_plain_interactive(report)

    return run_tui(root)


if __name__ == "__main__":
    raise SystemExit(main())
