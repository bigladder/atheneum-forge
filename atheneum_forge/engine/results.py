# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""The outcome of generating one file, which front ends display."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class FileStatus(Enum):
    """What generation did, or in a dry run plans to do, to a file; the value is the label front ends display."""

    MAKE_DIR = "MAKE DIR"
    COPY = "COPY"
    RENDER = "RENDER"
    UPDATE = "UPDATE"
    REPLACE = "REPLACE"
    UP_TO_DATE_DIR = "UP-TO-DATE(dir)"
    UP_TO_DATE = "UP-TO-DATE(file)"
    SKIPPED_ONETIME = "SKIPPED (one-time)"
    SKIPPED_NO_SOURCE = "SKIPPED (no source file)"
    SKIPPED_BY_CONFIG = "SKIPPED (skip list)"
    OUTDATED_ONETIME = "OUTDATED (one-time)"
    NOT_GENERATED = "NO LONGER GENERATED"


CHANGING_STATUSES = {FileStatus.MAKE_DIR, FileStatus.COPY, FileStatus.RENDER, FileStatus.UPDATE, FileStatus.REPLACE}


@dataclass(frozen=True)
class FileResult:
    """The status of one generated path, with any detail the user needs, such as where a backup was written."""

    status: FileStatus
    path: Path
    detail: str = ""

    @property
    def changed(self) -> bool:
        """Whether generation wrote to the project for this path."""
        return self.status in CHANGING_STATUSES

    def __str__(self) -> str:
        line = f"{self.status.value:<20}: {self.path}"
        return f"{line} ({self.detail})" if self.detail else line
