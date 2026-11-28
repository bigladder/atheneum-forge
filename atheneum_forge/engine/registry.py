# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Find the layers forge can generate: each folder of a search path that holds a manifest.toml is a layer named
after the folder."""

from pathlib import Path

from .manifest import Manifest, load_manifest

LAYERS_DIR = Path(__file__).resolve().parents[1] / "languages"
MANIFEST_NAME = "manifest.toml"


class UnknownLayerError(RuntimeError):
    """A project type names no layer."""

    def __init__(self, name: str, known: list[str]):
        super().__init__(f"Unknown project type {name!r}; the project types are {known}.")


def layer_directories(search_paths: tuple[Path, ...] = (LAYERS_DIR,)) -> dict[str, Path]:
    """Map each layer name to its directory; a layer in an earlier search path hides one of the same name later."""
    layers: dict[str, Path] = {}
    for search_path in search_paths:
        for manifest in sorted(search_path.glob(f"*/{MANIFEST_NAME}")):
            layers.setdefault(manifest.parent.name, manifest.parent)
    return layers


def layer_names(search_paths: tuple[Path, ...] = (LAYERS_DIR,)) -> list[str]:
    """Return the names of the layers in the search paths, sorted."""
    return sorted(layer_directories(search_paths))


def layer_directory(name: str, search_paths: tuple[Path, ...] = (LAYERS_DIR,)) -> Path:
    """Return the directory of the named layer."""
    layers = layer_directories(search_paths)
    if name not in layers:
        raise UnknownLayerError(name, sorted(layers))
    return layers[name]


def layer_manifest(name: str, search_paths: tuple[Path, ...] = (LAYERS_DIR,)) -> Manifest:
    """Load and validate the manifest of the named layer."""
    return load_manifest(layer_directory(name, search_paths) / MANIFEST_NAME)
