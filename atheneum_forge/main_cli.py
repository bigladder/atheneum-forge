# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import logging
from pathlib import Path
from typing import NoReturn

import typer
from typing_extensions import Annotated

from atheneum_forge import forge
from atheneum_forge.engine import registry
from atheneum_forge.engine.errors import ForgeError

console_log = logging.getLogger("forge")

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)

GitInit = Annotated[bool, typer.Option(help="Initialize git repository in project directory.")]
SubmoduleInit = Annotated[
    bool, typer.Option(help="Initialize git submodules in project vendor directory, if applicable.")
]
DryRun = Annotated[bool, typer.Option(help="List the files that would be generated without writing them.")]


def _fail(err: ForgeError) -> NoReturn:
    console_log.error(err)
    raise typer.Exit(code=1) from err


def _report(run: forge.RunResult, dry_run: bool = False) -> None:
    """Log the result of each file; exit with code 1 if a step failed."""
    if dry_run:
        console_log.info("Dry run: nothing was written. Each line shows the planned action.")
    for message in run.setting_messages():
        console_log.info(message)
    for r in run.files:
        console_log.info(f"- {r}")
    if run.step_error:
        _fail(run.step_error)


@app.command("generate")
def generate_project_files(
    project_path: Annotated[Path, typer.Argument(help="Directory location of the project.")],
    git_init: GitInit = True,
    submodule_init: SubmoduleInit = True,
    dry_run: DryRun = False,
) -> None:
    """
    (Re-)Generate project from template files.
    If submodule_init is True, a git repo will be created.
    Initializing submodules will set up the vendor directory.
    """
    options = forge.Options(git_init=git_init, submodule_init=submodule_init, dry_run=dry_run)
    try:
        run = forge.generate(forge.open_project(project_path), options)
    except ForgeError as err:
        _fail(err)
    _report(run, dry_run)


@app.command("init")
def initialize_configuration(  # noqa: PLR0913, PLR0917
    project_path: Annotated[Path, typer.Argument(help="Directory location of the new project.")],
    project_name: Annotated[str, typer.Argument(help="Name of the project.")],
    type: Annotated[str, typer.Option(help=f"Project type: one of {', '.join(registry.project_types())}.")] = "",
    generate: Annotated[
        bool, typer.Option(help="Automatically generate project files alongside configuration.")
    ] = True,
    git_init: GitInit = True,
    submodule_init: SubmoduleInit = True,
    force: Annotated[bool, typer.Option(help="Overwrite project configuration file.")] = False,
) -> None:
    """
    Generate a directory and empty config file for the given project type. (Existing
    configuation files will not be overwritten without the --force flag.)
    """
    options = forge.Options(git_init=git_init, submodule_init=submodule_init, force=force)
    try:
        project = forge.init(project_path, type, project_name, options)
        if not generate:
            if git_init or submodule_init:
                # In a python project the pre-commit tool is only installed once pyproject.toml is read,
                # so it can't be called without file generation.
                console_log.info("Git repository not initialized. Please generate project files first.")
            return
        run = forge.generate(project, options)
    except ForgeError as err:
        _fail(err)
    _report(run)


@app.command("update")
def update_project_files(
    project_path: Annotated[Path, typer.Argument(help="Directory location of the project.")],
    submodule_init: Annotated[
        bool, typer.Option(help="Add vendor submodules for dependencies new to the configuration, if applicable.")
    ] = True,
    dry_run: DryRun = False,
) -> None:
    """
    Update an existing project from its configuration and the current templates, running only the steps that
    run on every update.
    """
    options = forge.Options(git_init=False, submodule_init=submodule_init, dry_run=dry_run)
    try:
        run = forge.update(forge.open_project(project_path), options)
    except ForgeError as err:
        _fail(err)
    _report(run, dry_run)


config_app = typer.Typer(help="Read or change a project's forge.toml.")
app.add_typer(config_app, name="config")


@config_app.command("set")
def set_configuration(
    project_path: Annotated[Path, typer.Argument(help="Directory location of the project.")],
    assignments: Annotated[list[str], typer.Argument(help="One or more parameter=value pairs.")],
) -> None:
    """
    Set parameters in the project's forge.toml. Run update afterward to apply them to the project files.
    """
    edits = {}
    for assignment in assignments:
        name, separator, value = assignment.partition("=")
        if not separator or not name.strip():
            _fail(ForgeError(f"'{assignment}' is not of the form parameter=value."))
        edits[name.strip()] = value.strip()
    try:
        forge.edit_config(forge.open_project(project_path), edits)
    except ForgeError as err:
        _fail(err)
    for name, value in edits.items():
        console_log.info(f"- {name} = {value}")
