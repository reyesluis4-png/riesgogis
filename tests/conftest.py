# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixtures de pytest: carpetas con datos sintéticos (ver sinteticos.py)."""
import os
import sys

import pytest

AQUI = os.path.dirname(os.path.abspath(__file__))
for p in (AQUI, os.path.dirname(AQUI)):
    if p not in sys.path:
        sys.path.insert(0, p)

from sinteticos import crear_base, crear_fuego  # noqa: E402

@pytest.fixture(scope="session")
def base(tmp_path_factory):
    return crear_base(str(tmp_path_factory.mktemp("base")))


@pytest.fixture(scope="session")
def fuego(tmp_path_factory):
    return crear_fuego(str(tmp_path_factory.mktemp("fuego")))


def pytest_configure(config):
    config.addinivalue_line("markers", "qgis: requiere PyQGIS (se omite si QGIS no está instalado)")
    config.addinivalue_line("markers", "lento: prueba de más de ~30 s")
