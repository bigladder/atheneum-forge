# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Combine the manifests of a project's layers, in order, into one manifest.

Parameters are combined, and a later layer may change a parameter's default but not its type. Dependencies are
combined by name, and a later layer's dependency replaces an earlier one of the same name. Steps are combined in
order, each once. File directives are concatenated. When several directives generate a target, the last of them
must set `override`, and its file replaces the earlier ones.
"""

from pathlib import Path

from .errors import ManifestError
from .files import collect_source_files
from .manifest import Manifest


def combine(manifests: list[Manifest]) -> Manifest:
    """Combine manifests, each after the ones it extends, into the manifest of a project."""
    parameters: dict[str, dict] = {}
    deps: dict[str, dict] = {}
    steps: list[str] = []
    for manifest in manifests:
        for name, table in manifest.parameters.items():
            earlier = parameters.get(name, {})
            if earlier and earlier["type"] != table["type"]:
                raise ManifestError(
                    manifest.path,
                    f"template-parameters.{name}.type",
                    f"is {table['type']!r}, but an earlier layer declares {name} as {earlier['type']!r}",
                )
            parameters[name] = {**earlier, **table}
        deps.update({dep["name"]: dep for dep in manifest.deps})
        steps.extend(step for step in manifest.steps if step not in steps)
    _check_targets(manifests)
    return Manifest(
        path=manifests[-1].path,
        files=[directive for manifest in manifests for directive in manifest.files],
        parameters=parameters,
        deps=list(deps.values()),
        steps=steps,
        mix_in=manifests[-1].mix_in,
    )


def _check_targets(manifests: list[Manifest]) -> None:
    """Ensure that the last of the directives generating a target sets override when there are several, and that
    each directive setting override generates a target that an earlier directive generates.

    Two layers that both generate a target therefore combine only under a later layer that overrides it.
    Targets are compared as written in the manifests, before parameters are replaced.
    """
    generators: dict[str, list[tuple[Path, int, bool]]] = {}
    for manifest in manifests:
        for index, directive in enumerate(manifest.files):
            targets = {f.to_path.as_posix() for f in collect_source_files(Path(), [directive])}
            if directive.override and not targets & generators.keys():
                raise ManifestError(
                    manifest.path, f"files[{index}].override", "is set, but no earlier layer generates its targets"
                )
            for target in targets:
                generators.setdefault(target, []).append((manifest.path, index, directive.override))
    for target, found in sorted(generators.items()):
        manifest_path, index, override = found[-1]
        if len(found) > 1 and not override:
            raise ManifestError(
                manifest_path,
                f"files[{index}]",
                f"generates {target}, which {found[-2][0]} also generates; "
                "set override = true in this layer or in a layer that extends both",
            )
