# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Resolve manifest file directives into source and target paths, and list a project's source files."""

import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("forge")

RECOGNIZED_SRC_DIRS = {"src", "include", "test", "app"}


def build_path(starting_dir: Path, path_str: str) -> dict:
    """Build a new path from a starting_dir and path_str."""
    result = starting_dir
    is_glob = False
    globs = []
    for piece in path_str.split("/"):
        if "*" in piece or is_glob:
            is_glob = True
        else:
            result /= piece
        if is_glob:
            globs.append(piece)

    glob = "/".join(globs)
    return {"path": result, "glob": None if not glob else glob}


@dataclass
class ProjectFile:
    from_path: Path
    to_path: Path
    onetime: bool
    add_owner_copyright: bool


def collect_source_files(source_directory: Path, target_directory: Path, file_directives: list) -> list[ProjectFile]:
    """Collect project files and folders; process them through generation engine.

    Args:
        source_directory (Path):
        tgt_dir (Path):
        file_paths (list): [{"from": "path", "to": "path"},...]
        config (None | dict): if a dict, try to render file as a template; else copy
        dry_run (bool): If true, treat as a dry-run
        status_list (List[str]): keeps a list of which actions were taken
    """
    project_files: list[ProjectFile] = []

    for f in file_directives:
        onetime = f.get("onetime", False)
        add_owner_copyright = f.get("add_owner_copyright", False)

        to_path_with_glob = build_path(target_directory, f["to"])
        if to_path_with_glob["glob"] is not None:  # TODO: Errors in the manifest shouldn't read out to the user!
            log.error("Glob not allowed in 'to' path. Path must be directory or file.")
            log.error(f"... 'to' path  : {to_path_with_glob['path']}")
            log.error(f"... 'glob' path: {to_path_with_glob['glob']}")
            raise FileNotFoundError
        to_path = to_path_with_glob["path"]
        if to_path.is_dir():
            to_path.mkdir(parents=True, exist_ok=True)
        else:
            to_path.parent.mkdir(parents=True, exist_ok=True)

        from_path_with_glob = build_path(source_directory, f["from"])
        from_path = from_path_with_glob["path"]
        if from_path_with_glob["glob"] is None:
            if from_path.is_dir():
                # Directory name (no name -> source dir) in the "from" field is unused;
                # "to" path will be resolved/created # TODO: What if to_path is "bad" / not a dir?
                to_name = to_path
            elif "oname" in f:
                # Single file output, new name
                to_name = to_path / f["oname"]
            else:
                # Single file output, same name
                to_name = to_path / from_path.name
            project_files.append(ProjectFile(from_path, to_name, onetime, add_owner_copyright))
        else:
            if not to_path.exists():
                to_path.mkdir(parents=True, exist_ok=True)
            glob = from_path_with_glob["glob"]
            for fpath in from_path.glob(glob):
                if fpath.is_dir():
                    continue
                project_files.append(ProjectFile(fpath, to_path / fpath.name, onetime, add_owner_copyright))
    return project_files


def list_files_in(dir_path: Path) -> set:
    """List the paths under dir_path whose top-level entry name starts with a recognized source directory name.

    Only matching top-level entries are descended into.

    Args:
        dir_path (Path): Input path
    Returns:
        set: A set of relative paths in string form
    """
    result: set[str] = set()
    if not dir_path.is_dir():
        return result
    for entry in dir_path.iterdir():
        if not entry.name.startswith(tuple(RECOGNIZED_SRC_DIRS)):
            continue
        result.add(str(entry.relative_to(dir_path)))
        if entry.is_dir():
            result.update(str(item.relative_to(dir_path)) for item in entry.glob("**/*"))
    return result
