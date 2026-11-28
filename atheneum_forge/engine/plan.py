# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""The action planned for each project path, and the application of a plan to the project."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from .results import CHANGING_STATUSES, FileResult, FileStatus


@dataclass(frozen=True)
class PlannedFile:
    """The action planned for one project path.

    generated is the content the layer produces for the path, and contents is the content that applying the plan
    writes; they differ when generated content is merged into an existing file. backup is where applying the plan
    copies the existing content before writing.
    """

    status: FileStatus
    path: Path
    generated: str | None = None
    contents: str | None = None
    backup: Path | None = None
    detail: str = ""

    def result(self) -> FileResult:
        return FileResult(self.status, self.path, self.detail)


def apply_plan(plan: list[PlannedFile]) -> list[FileResult]:
    """Carry out each planned action and return the result for each path."""
    for planned in plan:
        if planned.status is FileStatus.MAKE_DIR:
            planned.path.mkdir(parents=True, exist_ok=True)
        elif planned.status in CHANGING_STATUSES and planned.contents is not None:
            _write(planned, planned.contents)
    return [planned.result() for planned in plan]


def _write(planned: PlannedFile, contents: str) -> None:
    planned.path.parent.mkdir(parents=True, exist_ok=True)
    if planned.backup is not None:
        planned.backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(planned.path, planned.backup)
    if planned.status is FileStatus.UPDATE:
        shutil.copyfile(planned.path, planned.path.with_name(planned.path.name + ".ours"))
        planned.path.with_name(planned.path.name + ".theirs").write_text(planned.generated or "", encoding="utf-8")
    planned.path.write_text(contents, encoding="utf-8")
