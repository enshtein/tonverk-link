#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
import os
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

    TEXTUAL_AVAILABLE = True
except ImportError:
    TEXTUAL_AVAILABLE = False


PROJECT_MARKERS = ("CURRENT", "IDENTITY")
VALID_SORTS = {"index", "name", "kind", "size", "files", "sst", "modified"}
VALID_FILTERS = {"all", "user", "factory"}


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

    @property
    def modified_display(self) -> str:
        return datetime.fromtimestamp(self.modified_ts).strftime("%Y-%m-%d %H:%M")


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


def scan_sd_root(root: Path) -> ScanReport:
    disk = shutil.disk_usage(root)
    projects: list[ProjectRecord] = []

    for kind, project_dir in project_root_candidates(root):
        if not looks_like_project_dir(project_dir):
            continue
        size_bytes, file_count, sst_count, log_count, manifest_count, modified_ts = directory_stats(
            project_dir
        )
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
    return "\n".join(
        [
            f"[{project.index}] {project.name}",
            f"Type: {project.kind}",
            f"Path: {project.path}",
            f"Size: {human_bytes(project.size_bytes)}",
            f"Files: {project.file_count}",
            f"SST files: {project.sst_count}",
            f"Log files: {project.log_count}",
            f"Manifest files: {project.manifest_count}",
            f"Last modified: {project.modified_display}",
        ]
    )


def sort_projects(projects: Iterable[ProjectRecord], field: str, descending: bool) -> list[ProjectRecord]:
    key_map = {
        "index": lambda project: project.index,
        "name": lambda project: project.name.casefold(),
        "kind": lambda project: (project.kind, project.name.casefold()),
        "size": lambda project: project.size_bytes,
        "files": lambda project: project.file_count,
        "sst": lambda project: project.sst_count,
        "modified": lambda project: project.modified_ts,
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

    headers = ["#", "Type", "Project", "Size", "Files", "SST", "Updated"]
    body = [
        [
            str(project.index),
            project.kind,
            project.name,
            human_bytes(project.size_bytes),
            str(project.file_count),
            str(project.sst_count),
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
        "  sort <index|name|kind|size|files|sst|modified> [asc|desc]\n"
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
            report = scan_sd_root(report.root)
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
            height: 4;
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
            Binding("s", "sort_size", "Size"),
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
            table.add_columns("#", "Type", "Project", "Size", "Files", "SST", "Updated")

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
            self.report = scan_sd_root(path)
            self.query_one("#path-screen", Container).styles.display = "none"
            self.query_one("#browser-screen", Vertical).styles.display = "block"
            self.refresh_view()
            self.query_one("#projects", DataTable).focus()

        def get_visible_projects(self) -> list[ProjectRecord]:
            assert self.report is not None
            visible = filter_projects(self.report.projects, self.filter_mode)
            return sort_projects(visible, self.sort_field, self.descending)

        def refresh_view(self) -> None:
            assert self.report is not None
            self.visible_projects = self.get_visible_projects()
            summary = (
                f"{render_summary(self.report)}\n"
                f"View: filter={self.filter_mode} | sort={self.sort_field} "
                f"{'desc' if self.descending else 'asc'} | projects={len(self.visible_projects)}"
            )
            self.query_one("#summary", Static).update(summary)

            table = self.query_one("#projects", DataTable)
            current_row = table.cursor_row if self.visible_projects else 0
            table.clear()

            for project in self.visible_projects:
                table.add_row(
                    str(project.index),
                    project.kind,
                    project.name,
                    human_bytes(project.size_bytes),
                    str(project.file_count),
                    str(project.sst_count),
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
                    "  n/s/m/k: sort by name/size/modified/type\n"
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
            self.report = scan_sd_root(self.root)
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

        def action_sort_size(self) -> None:
            self.apply_sort("size")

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
        report = scan_sd_root(root)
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
