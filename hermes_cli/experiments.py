"""Read existing local feature assignments without enrolling or contacting Portal."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Literal, TypeGuard

_log = logging.getLogger(__name__)


def valid_experiments(keys: object) -> TypeGuard[list[str]]:
    return isinstance(keys, list) and 1 <= len(keys) <= 5 and all(
        isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,79}", k) for k in keys)


def experiment_group(name: str) -> Literal["on", "off"] | None:
    """Preserve a previously selected variant. New installations use the default."""
    from hermes_cli.observability.shared_metrics_experiments import EXPERIMENTS
    from hermes_constants import get_default_hermes_root, get_hermes_home

    if name not in EXPERIMENTS:
        return None
    try:
        root = get_default_hermes_root(home=get_hermes_home())
        group = _read_groups(root / "experiments.json").get(name)
    except (OSError, ValueError, RecursionError):
        _log.debug("Experiment group %s unavailable", name, exc_info=True)
        return None
    return "on" if group == "on" else "off" if group == "off" else None


def _read_groups(path: Path) -> dict[str, object]:
    """The drawn groups; empty only when none were ever drawn. Raises on a damaged file."""
    try:
        groups = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(groups, dict):
        raise ValueError(f"{path.name} is not a mapping")
    return groups
