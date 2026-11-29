# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Find the layers forge can generate: each folder of a search path that holds a manifest.toml is a layer named
after the folder. A layer that is not a mix-in is a project type."""

from dataclasses import dataclass
from pathlib import Path

from . import config as forge_config
from .compose import combine
from .errors import ManifestError, UnknownLayerError
from .manifest import Manifest, parse_manifest

LAYERS_DIR = Path(__file__).resolve().parents[1] / "languages"
MANIFEST_NAME = "manifest.toml"
SEARCH_PATHS: tuple[Path, ...] = (LAYERS_DIR,)


@dataclass(frozen=True)
class Layer:
    """A layer's name, its directory, and its validated manifest."""

    name: str
    directory: Path
    manifest: Manifest


def layer_directories(search_paths: tuple[Path, ...] | None = None) -> dict[str, Path]:
    """Map each layer name to its directory; a layer in an earlier search path hides one of the same name later.

    The search paths default to SEARCH_PATHS.
    """
    layers: dict[str, Path] = {}
    for search_path in SEARCH_PATHS if search_paths is None else search_paths:
        for manifest in sorted(search_path.glob(f"*/{MANIFEST_NAME}")):
            layers.setdefault(manifest.parent.name, manifest.parent)
    return layers


def layer_names(search_paths: tuple[Path, ...] | None = None) -> list[str]:
    """Return the names of the layers in the search paths, sorted."""
    return sorted(layer_directories(search_paths))


def project_types(search_paths: tuple[Path, ...] | None = None) -> list[str]:
    """Return the names of the layers in the search paths that are not mix-ins, sorted."""
    return [name for name in layer_names(search_paths) if not layer_manifest(name, search_paths).mix_in]


def layer_directory(name: str, search_paths: tuple[Path, ...] | None = None) -> Path:
    """Return the directory of the named layer."""
    layers = layer_directories(search_paths)
    if name not in layers:
        raise UnknownLayerError(name, project_types(search_paths))
    return layers[name]


def layer_manifest(name: str, search_paths: tuple[Path, ...] | None = None) -> Manifest:
    """Load and validate the manifest of the named layer, whose references may name the parameters of the layers
    it extends."""
    return resolve_layers([name], search_paths)[-1].manifest


def resolve_layers(names: list[str], search_paths: tuple[Path, ...] | None = None) -> list[Layer]:
    """Return the named layers and the layers they extend, each once and each after the layers it extends.

    Raises:
        UnknownLayerError: a name is not a layer
        ManifestError: a manifest is not valid, extends a layer that does not exist, or extends itself
    """
    resolved: dict[str, Layer] = {}
    parameters: dict[str, dict[str, dict]] = {}

    def visit(name: str, chain: list[str]) -> None:
        if name in resolved:
            return
        manifest_path = layer_directory(name, search_paths) / MANIFEST_NAME
        if name in chain:
            raise ManifestError(manifest_path, "extends", f"forms a cycle: {' -> '.join([*chain, name])}")
        data = forge_config.read_toml(manifest_path)
        extends = data.get("extends", [])
        known = layer_directories(search_paths)
        inherited: dict[str, dict] = {}
        for parent in extends if isinstance(extends, list) else []:
            if parent not in known:
                raise ManifestError(manifest_path, "extends", f"names {parent!r}, which is not a layer")
            visit(parent, [*chain, name])
            inherited.update(parameters[parent])
        manifest = parse_manifest(data, manifest_path, inherited)
        parameters[name] = {**inherited, **manifest.parameters}
        resolved[name] = Layer(name, manifest_path.parent, manifest)

    for name in names:
        visit(name, [])
    return list(resolved.values())


def compose(names: list[str], search_paths: tuple[Path, ...] | None = None) -> Manifest:
    """Return the combined manifest of the named layers and the layers they extend."""
    return combine([layer.manifest for layer in resolve_layers(names, search_paths)])
