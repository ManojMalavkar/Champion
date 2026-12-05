"""CR-19: YAML that refuses a key given twice in one mapping, at any level.

Linux 2 Dec 2026: config/config.yaml had two ``pydyna:`` sections (lines 80 and 105); ``yaml.safe_load``
silently kept the last, so every key of the first section was ignored (the DPF server got 7200 s idle).
Every YAML file Champion reads for its settings goes through ``load``: config.yaml, access.yaml, the
program manifest and the config examples.
"""

from __future__ import annotations

from typing import Any

import yaml


class DuplicateKeyError(yaml.constructor.ConstructorError):
    """A key given twice in one mapping; ``key``, ``first`` and ``second`` are 1-based lines."""

    def __init__(self, key: Any, first: int, second: int, mark) -> None:
        self.key, self.first, self.second = key, first, second
        super().__init__(None, None, f"duplicate key {key!r} (line {first} and line {second}); YAML would keep "
                                     "only the last, so merge them into one", mark)

    def short(self) -> str:
        return (f"key {self.key!r} appears twice (line {self.first} and line {self.second}); YAML would keep only "
                "the last and ignore the first. Merge them into one")


class UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that refuses a key given twice in one mapping."""


def _unique_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    seen: dict[Any, int] = {}
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        line = key_node.start_mark.line + 1
        try:
            if key in seen:
                raise DuplicateKeyError(key, seen[key], line, key_node.start_mark)
        except TypeError:  # an unhashable key: SafeLoader reports it below
            continue
        seen[key] = line
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load(text_or_stream: Any) -> Any:
    """Like ``yaml.safe_load``, but a repeated key raises ``DuplicateKeyError``."""
    return yaml.load(text_or_stream, Loader=UniqueKeyLoader)  # noqa: S506 - a SafeLoader subclass
