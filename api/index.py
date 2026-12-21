"""Vercel serverless entry point untuk ERP Transaction Agent."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.api.main import app  # noqa: E402,F401

__all__ = ["app"]
