"""Backwards-compatible entry point.

The UI used to live in this single module; it now lives in the ``subby.ui``
package (one file per tab + a thin window shell). This shim keeps
``from subby.app import SubbyApp`` working.
"""

from __future__ import annotations

from .ui import SubbyApp

__all__ = ["SubbyApp"]
