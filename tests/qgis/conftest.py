# SPDX-License-Identifier: GPL-3.0-or-later
"""QGIS sin interfaz para las pruebas de tests/qgis (se omiten si PyQGIS no está instalado)."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qgis_core = pytest.importorskip("qgis.core")

_APP = {}


@pytest.fixture
def qgis_app():
    if "app" not in _APP:
        app = qgis_core.QgsApplication([], True)
        app.initQgis()
        sys.path.append(os.environ.get("QGIS_PLUGINS", "/usr/share/qgis/python/plugins"))
        from processing.core.Processing import Processing
        Processing.initialize()
        _APP["app"] = app
    from riesgogis.qgis_proc.provider import RiesgoGISProvider
    reg = qgis_core.QgsApplication.processingRegistry()
    if reg.providerById("riesgogis") is None:      # otra prueba (unload del complemento) pudo quitarlo
        prov = RiesgoGISProvider()
        reg.addProvider(prov)
        _APP["prov"] = prov
    return _APP["app"]


@pytest.fixture
def proyecto(qgis_app):
    p = qgis_core.QgsProject.instance()
    p.clear()
    yield p
    p.clear()


