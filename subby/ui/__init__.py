"""Subby's GTK4 / libadwaita user interface.

The window is a thin shell (window.py) that hosts three self-contained tab
widgets — JimakuTab, GenerateTab, SubPlzTab — and provides the shared services
they call into (toasts, activity log, error handling, reveal-in-files).
"""

from __future__ import annotations

from .app import SubbyApp

__all__ = ["SubbyApp"]
