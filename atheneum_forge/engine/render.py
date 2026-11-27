# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Render copyright headers and prepend them to generated files."""

from pathlib import Path, PurePath

from jinja2 import Environment

from .file_types import file_type_for


def render_copyright_string(environment: Environment, config: dict, for_file: Path) -> str:
    """
    Generate copyright headers for the single file.
    """
    copyright_template_file = "copyright.j2"
    template = environment.get_template(copyright_template_file)
    config.update({"comment_characters": file_type_for(PurePath(for_file)).comment})
    return template.render(config).encode("utf-8").decode("utf-8")


def prepend_copyright_to_copy(from_path, copyright_text):
    if copyright_text:
        copyright_indicators = ["Copyright", "copyright", "(C)", "(c)", "©"]
        already_copyrighted = False
        try:
            with open(from_path, "r", encoding="utf-8") as from_file:
                # Allow copyright information from the first two lines.
                # zip with range(2) stops at EOF, so short files don't raise StopIteration.
                head = [line for _, line in zip(range(2), from_file)]
                for line in head:
                    already_copyrighted = any(c in line for c in copyright_indicators)
                    if already_copyrighted:
                        break
        except UnicodeDecodeError as u:
            raise RuntimeError(f"{u} in file {from_path}")
        with open(from_path, "r+", encoding="utf-8") as f:
            contents = f.read()
            f.seek(0)
            if not already_copyrighted:
                f.write(copyright_text)
            f.write(contents)
