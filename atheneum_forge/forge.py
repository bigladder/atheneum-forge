# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""The forge service: the operations that the command-line tool and the text interface share.

The service holds no state; each operation takes the Project it acts on. Problems the user can fix are raised as
ForgeError subclasses, whose messages are meant for display.
"""

from dataclasses import dataclass, field
from pathlib import Path
from subprocess import CalledProcessError
from typing import Any

from jinja2 import Environment, FileSystemLoader

from atheneum_forge.engine import render, steps
from atheneum_forge.engine.errors import CommandFailedError, ForgeError
from atheneum_forge.engine.results import FileResult
from atheneum_forge.project_factory import Project


@dataclass(frozen=True)
class Options:
    """Choices for one run of forge.

    git_init enables the git steps and submodule_init the dependency steps; adding submodules needs a git
    repository, so submodule_init enables the git steps as well. A dry run reports the files without writing them
    and runs no steps. force lets init overwrite an existing configuration.
    """

    git_init: bool = True
    submodule_init: bool = True
    dry_run: bool = False
    force: bool = False


@dataclass
class RunResult:
    """The settings changed since the last run, the result of each generated file, and the failure of a step,
    which leaves the generated files in place."""

    files: list[FileResult] = field(default_factory=list)
    step_error: CommandFailedError | None = None
    changed_settings: dict[str, tuple[Any, Any]] = field(default_factory=dict)

    def setting_messages(self) -> list[str]:
        """Describe each changed setting in a sentence."""
        messages = []
        for name, (old, new) in self.changed_settings.items():
            if old is None:
                messages.append(f"Setting {name} was added with the value {new!r}.")
            elif new is None:
                messages.append(f"Setting {name} was removed; its value was {old!r}.")
            else:
                messages.append(f"Setting {name} changed from {old!r} to {new!r}.")
        return messages


def init(project_path: Path, layer: str, project_name: str = "", options: Options = Options()) -> Project:
    """Write the configuration of a new project of the given layer; the name defaults to the directory name."""
    if not layer:
        raise ForgeError("No project type specified.")
    if not project_name:
        project_name = Path(project_path).resolve().name
    return Project.create(project_path, layer, project_name, options.force)


def open_project(project_path: Path) -> Project:
    """Open the existing project at project_path."""
    return Project.open(project_path)


def generate(project: Project, options: Options = Options()) -> RunResult:
    """Generate the project's files, then run the steps that the options enable."""
    return _run(project, options, initializing=True)


def update(project: Project, options: Options = Options(git_init=False)) -> RunResult:
    """Generate the project's files again, then run the enabled steps that run on every run."""
    return _run(project, options, initializing=False)


def edit_config(project: Project, edits: dict[str, str]) -> None:
    """Set parameters in the project's configuration and reload it."""
    project.edit_config(edits)


def add_owner_copyright(project: Project, source_path: Path) -> None:
    """Prepend the project's copyright notice to each file in source_path that lacks one."""
    environment = Environment(
        loader=FileSystemLoader(Path(__file__).parent, encoding="utf-8"), keep_trailing_newline=True
    )
    for file in source_path.iterdir():
        render.prepend_copyright_to_copy(file, render.render_copyright_string(environment, project.configuration, file))


def _run(project: Project, options: Options, initializing: bool) -> RunResult:
    changed_settings = project.changed_settings()
    result = RunResult(files=project.generate(options.dry_run), changed_settings=changed_settings)
    if options.dry_run:
        return result
    enabled = set()
    if options.git_init or options.submodule_init:
        enabled.add(steps.GIT_INIT)
    if options.submodule_init:
        enabled.add(steps.SUBMODULE_INIT)
    try:
        steps.run_commands(project.step_commands(enabled, initializing))
    except CalledProcessError as err:
        detail = f": {err.stderr.strip()}" if err.stderr else ""
        result.step_error = CommandFailedError(f"'{err.cmd}' failed with exit code {err.returncode}{detail}")
    return result
