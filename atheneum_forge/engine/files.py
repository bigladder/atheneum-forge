# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Resolve manifest file directives into source and target paths, and list a project's source files."""

import logging
from dataclasses import dataclass
from pathlib import Path

from .manifest import FileDirective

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


TEMPLATE_SUFFIX = ".j2"


@dataclass
class ProjectFile:
    """A source file or directory and the project path it generates; `template` marks a Jinja template.

    `template_name` is the layer's name followed by the source path relative to the layer directory.
    """

    from_path: Path
    to_path: Path
    mode: str
    add_owner_copyright: bool
    template: bool = False
    template_name: str = ""


def is_template(source_path: Path) -> bool:
    """Return whether a source path names a Jinja template, which is marked by the .j2 suffix."""
    return source_path.suffix == TEMPLATE_SUFFIX


def output_name(source_path: Path) -> str:
    """Return the generated file name for a source file: a template's name loses its .j2 suffix."""
    return source_path.stem if is_template(source_path) else source_path.name


def template_name(source_directory: Path, source_path: Path) -> str:
    """Return the layer's name, which is its directory's name, followed by the source path relative to it."""
    return f"{source_directory.name}/{source_path.relative_to(source_directory).as_posix()}"


def collect_source_files(target_directory: Path, file_directives: list[FileDirective]) -> list[ProjectFile]:
    """Expand file directives into source and target file pairs.

    Args:
        target_directory (Path): the project directory that directive targets are relative to
        file_directives (list[FileDirective]): validated manifest file directives, whose sources are relative to
            their layer directories
    """
    project_files: list[ProjectFile] = []

    for f in file_directives:
        source_directory = f.layer_dir
        mode = f.mode
        add_owner_copyright = f.add_owner_copyright

        to_path_with_glob = build_path(target_directory, f.to)
        if to_path_with_glob["glob"] is not None:  # TODO: Errors in the manifest shouldn't read out to the user!
            log.error("Glob not allowed in 'to' path. Path must be directory or file.")
            log.error(f"... 'to' path  : {to_path_with_glob['path']}")
            log.error(f"... 'glob' path: {to_path_with_glob['glob']}")
            raise FileNotFoundError
        to_path = to_path_with_glob["path"]

        from_path_with_glob = build_path(source_directory, f.source)
        from_path = from_path_with_glob["path"]
        if from_path_with_glob["glob"] is None:
            if from_path.is_dir():
                # Directory name (no name -> source dir) in the "from" field is unused;
                # "to" path will be resolved/created # TODO: What if to_path is "bad" / not a dir?
                to_name = to_path
            elif f.oname is not None:
                # Single file output, new name
                to_name = to_path / f.oname
            else:
                # Single file output, same name
                to_name = to_path / output_name(from_path)
            project_files.append(
                ProjectFile(
                    from_path,
                    to_name,
                    mode,
                    add_owner_copyright,
                    is_template(from_path),
                    template_name(source_directory, from_path),
                )
            )
        else:
            glob = from_path_with_glob["glob"]
            for fpath in from_path.glob(glob):
                if fpath.is_dir():
                    continue
                project_files.append(
                    ProjectFile(
                        fpath,
                        to_path / output_name(fpath),
                        mode,
                        add_owner_copyright,
                        is_template(fpath),
                        template_name(source_directory, fpath),
                    )
                )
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
