"""Widgets module."""

from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import BaseWidgetSpec, ProseWidgetSpec

__all__ = [
    "BaseWidgetSpec",
    "ProseWidgetSpec",
    "WidgetRegistry",
]
