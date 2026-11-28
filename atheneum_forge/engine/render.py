# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Render copyright headers and prepend them to generated files."""

from pathlib import Path, PurePath

from jinja2 import Environment

from .errors import ForgeError
from .file_types import file_type_for


def render_copyright_string(environment: Environment, config: dict, for_file: Path) -> str:
    """
    Generate copyright headers for the single file.
    """
    copyright_template_file = "copyright.j2"
    template = environment.get_template(copyright_template_file)
    config.update({"comment_characters": file_type_for(PurePath(for_file)).comment})
    return template.render(config).encode("utf-8").decode("utf-8")


COPYRIGHT_INDICATORS = ["Copyright", "copyright", "(C)", "(c)", "©"]


def with_copyright(contents: str, copyright_text: str) -> str:
    """Return contents with copyright_text prepended, unless one of its first two lines holds a copyright notice."""
    head = contents.splitlines(keepends=True)[:2]
    if any(indicator in line for line in head for indicator in COPYRIGHT_INDICATORS):
        return contents
    return copyright_text + contents


def read_text(path: Path) -> str:
    """Read a UTF-8 text file, reporting the file in the error when it cannot be decoded."""
    try:
        with open(path, "r", encoding="utf-8") as text_file:
            return text_file.read()
    except UnicodeDecodeError as u:
        raise ForgeError(f"{u} in file {path}") from u


def prepend_copyright_to_copy(from_path, copyright_text):
    if copyright_text:
        contents = read_text(from_path)
        with open(from_path, "r+", encoding="utf-8") as f:
            f.write(with_copyright(contents, copyright_text))
