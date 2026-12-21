"""Fixture test lokal untuk ERP Transaction Agent.

Fallback ringan agar `@pytest.mark.asyncio` tetap berjalan di environment yang
belum memasang pytest-asyncio. Di CI, pytest-asyncio yang terpasang tetap dipakai.
"""

from __future__ import annotations

import asyncio
import inspect

import pytest


def pytest_pyfunc_call(pyfuncitem):
    """Jalankan test async tanpa plugin pytest-asyncio (fallback)."""
    if "asyncio" not in pyfuncitem.keywords:
        return None
    if pyfuncitem.config.pluginmanager.hasplugin("asyncio"):
        return None
    func = pyfuncitem.obj
    if not inspect.iscoroutinefunction(func):
        return None
    kwargs = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}
    asyncio.run(func(**kwargs))
    return True
