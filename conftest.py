"""
Root pytest configuration for VistaProgram.

Purpose: keep the RebarGenerator-vendored engine tests (vistadetail/tests/)
runnable here WITHOUT patching the vendored files — patches get clobbered on
every re-vendor (vistadetail/ is rsynced wholesale from RebarGenerator, the
source of truth for engine math).

Some upstream tests exercise RebarGenerator's APP packages (web/ — 3D layout,
DXF/IFC export, web parity tables), which VistaProgram deliberately does not
vendor. Those are skipped here when `web` is not importable; everything else
in the vendored suite runs as-is.
"""

from __future__ import annotations

import importlib.util

import pytest

# (class name, method name or None-for-all) that require RebarGenerator's
# app packages. Method-precise where the class mixes app and engine tests.
_RG_APP_ONLY = {
    ("TestD91BParity", "test_web_table_matches_engine"),
    ("TestRebar3D", None),
}


def _web_available() -> bool:
    try:
        return importlib.util.find_spec("web") is not None
    except (ImportError, ValueError):
        return False


def pytest_runtest_setup(item: pytest.Item) -> None:
    if "vistadetail" not in str(item.fspath):
        return
    cls = getattr(item, "cls", None)
    if cls is None:
        return
    for cls_name, method in _RG_APP_ONLY:
        if cls.__name__ == cls_name and (method is None or item.name.startswith(method)):
            if not _web_available():
                pytest.skip(
                    "requires RebarGenerator app packages (web/) — "
                    "not vendored into VistaProgram by design"
                )
