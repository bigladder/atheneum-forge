# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Build and run the shell commands that follow file generation."""

import logging
import subprocess
from pathlib import Path

log = logging.getLogger("forge")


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
