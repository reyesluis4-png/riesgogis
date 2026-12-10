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




@pytest.fixture
def evidencia():
    """Carpeta de evidencias (variable RIESGOGIS_EVIDENCIA, la usa la integración continua) o None.
    Devuelve una función guardar(nombre, datos_dict | bytes_png | QImage)."""
    import json
    carpeta = os.environ.get("RIESGOGIS_EVIDENCIA")

    def guardar(nombre, datos):
        if not carpeta:
            return None
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, nombre)
        if isinstance(datos, dict):
            datos = dict(datos, qgis=qgis_core.Qgis.version())
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump(datos, f, ensure_ascii=False, indent=2)
        else:
            datos.save(ruta)
        return ruta
    return guardar


_ESTADO = {}


def pytest_sessionfinish(session, exitstatus):
    _ESTADO["salida"] = int(exitstatus)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """Algunas versiones de QGIS se caen («Segmentation fault») al destruir sus objetos cuando
    Python termina, después de que todas las pruebas pasaron. Si se inició QGIS, se termina el
    proceso directamente con el resultado real de pytest (el informe y el XML ya están escritos)."""
    if "app" in _APP:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_ESTADO.get("salida", 0))
