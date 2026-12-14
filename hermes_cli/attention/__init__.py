"""Operator attention. CLI and interactive clients share one profile-local report."""

from .cli import build_parser, render, startup

__all__ = ["build_parser", "render", "startup"]
