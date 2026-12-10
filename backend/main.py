"""Compatibility entry point for existing Uvicorn commands."""

from backend.api.main import app as app

__all__ = ["app"]
