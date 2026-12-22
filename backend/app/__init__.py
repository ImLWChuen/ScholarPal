"""ScholarPal backend application package."""

from __future__ import annotations

from typing import Any

__all__ = ["app"]


def __getattr__(name: str) -> Any:
    """Lazy-export `app` to prevent circular imports when Vercel loads `app/main.py` directly."""
    if name == "app":
        from app.main import app

        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
