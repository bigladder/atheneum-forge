# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Build and run the shell commands that follow file generation."""

import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("forge")

GIT_INIT = "git_init"
SUBMODULE_INIT = "submodule_init"


def setup_vendor(config: dict, target_directory: Path, dry_run: bool = False) -> list:
    """Return the list of commands necessary to set up vendor directory.

    Args:
        config (dict): must contain the key "deps" which is a list:
                       [{"name": "dep_name", "git_url": "", "git_checkout": "branch/sha/tag name"}, ...]
        tgt_dir (Path): Path to directory where setup should occur. (root path)
        dry_run (bool, optional): if True doesn't touch the file system.

    Returns:
        list: list of commands where a command is {"dir": Path, "cmds": list(str)}
    """
    cmds = []
    for dep in sorted(config.get("deps", []), key=lambda d: d["name"]):
        dep_name = dep["name"]
        tgt_dep = target_directory / "vendor" / dep_name
        if dry_run or not tgt_dep.exists():
            cmd = f"git submodule add {dep['git_url']} vendor/{dep_name}"
            cmds.append(cmd)
            cmd = " && ".join(
                [
                    f"cd vendor/{dep_name}",
                    "git fetch",
                    f"git checkout {dep['git_checkout']}",
                    "cd ../..",
                ]
            )
            cmds.append(cmd)
    if len(cmds) == 0:
        return []
    return [{"dir": target_directory, "cmds": cmds}]


def run_commands(commands: list) -> list[str]:
    """
    Run a list of commands.
    A command is documented as for setup_vendor.

    Returns:
        list[str]: the stdout of each command, in execution order.

    Raises:
        CalledProcessError: The subprocess had a nonzero return code.
    """
    responses: list[str] = []
    for c in commands:
        for cmd in c["cmds"]:
            if not c["dir"].exists():
                c["dir"].mkdir(parents=True)
            log.info(cmd)
            result = subprocess.run(cmd, cwd=c["dir"], shell=True, check=False, capture_output=True, encoding="utf8")
            result.check_returncode()
            log.info(result.stdout)  # Only reached if success code (0) returned
            responses.append(result.stdout)
    return responses


def is_git_repo(target_directory: Path) -> bool:
    """Return whether the top level of the git repository containing target_directory is the working directory."""
    try:
        toplevel = run_commands([{"dir": target_directory, "cmds": ["git rev-parse --show-toplevel"]}])[0]
    except subprocess.CalledProcessError:
        return False
    log.debug("is_git_repo: toplevel: %s", toplevel)
    log.debug("is_git_repo: os.getcwd(): %s", os.getcwd())
    # git emits a trailing newline and forward-slash paths; normalize before comparing.
    return Path(toplevel.strip()) == Path(os.getcwd())


def init_git_repo(target_directory: Path, config: dict) -> list:
    """Return the commands that create a git repository with an initial commit, unless one exists."""
    if is_git_repo(target_directory):
        return []
    return [
        {
            "dir": target_directory,
            "cmds": ["git init --initial-branch=main", "git add .", 'git commit -m "Initial commit"'],
        }
    ]


def init_pre_commit_uv(target_directory: Path, config: dict) -> list:
    """Return the command that installs the pre-commit hooks; uv run syncs the virtual environment first."""
    return [{"dir": target_directory, "cmds": ["uv run pre-commit install"]}]


def vendor_submodules(target_directory: Path, config: dict) -> list:
    """Return the commands that add the configured dependencies; warn about vendor folders no dependency names."""
    listed = {dep["name"] for dep in config.get("deps", [])}
    vendor = target_directory / "vendor"
    if vendor.is_dir():
        for folder in sorted(p for p in vendor.iterdir() if p.is_dir() and p.name not in listed):
            log.warning(f"{folder} is not a dependency in forge.toml; remove its submodule if it is no longer used.")
    return setup_vendor(config, target_directory)


@dataclass(frozen=True)
class Step:
    """A built-in step that a manifest names in its steps list.

    `commands` builds the step's commands from the target directory and the configuration. `option` names
    the front-end option that enables the step. An `every_run` step runs whenever files are generated;
    any other step runs only when a project is initialized.
    """

    commands: Callable[[Path, dict], list]
    option: str
    every_run: bool


STEPS = {
    "git-init": Step(init_git_repo, GIT_INIT, every_run=False),
    "pre-commit-uv": Step(init_pre_commit_uv, GIT_INIT, every_run=False),
    "vendor-submodules": Step(vendor_submodules, SUBMODULE_INIT, every_run=True),
}


def step_commands(  # noqa: PLR0913, PLR0917
    names: list[str], target_directory: Path, config: dict, options: set[str], initializing: bool
) -> list:
    """Return the commands of the named steps, in order, whose option is in options and which run now."""
    commands: list = []
    for name in names:
        step = STEPS[name]
        if step.option in options and (initializing or step.every_run):
            commands.extend(step.commands(target_directory, config))
    return commands
