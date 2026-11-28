# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Errors that forge raises for problems a user or a layer author can fix; their messages are meant for display."""

from pathlib import Path


class ForgeError(Exception):
    """The base class of the errors that front ends report to the user."""


class ManifestError(ForgeError):
    """A manifest does not conform to the manifest schema."""

    def __init__(self, manifest_path: Path, key: str, problem: str):
        super().__init__(f"{manifest_path}: {key}: {problem}")


class UnknownLayerError(ForgeError):
    """A project type names no layer."""

    def __init__(self, name: str, known: list[str]):
        super().__init__(f"Unknown project type {name!r}; the project types are {known}.")


class ProjectNotFoundError(ForgeError):
    """A project directory or its forge.toml does not exist."""


class ConfigurationExistsError(ForgeError):
    """A project already has a forge.toml, and overwriting it was not requested."""


class ConfigurationInvalidError(ForgeError):
    """A project's forge.toml cannot be read or does not match its layer's parameters."""


class CommandFailedError(ForgeError):
    """A command run by a step returned a nonzero exit code."""
