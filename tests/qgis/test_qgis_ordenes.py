# SPDX-License-Identifier: GPL-3.0-or-later
"""Órdenes ejecutadas desde Processing: carga de capas, orden en el panel y frente animable."""
import json
import os

import pytest

from sinteticos import AOI, EPSG_UTM, X0, Y0, focos_csv

pytestmark = pytest.mark.qgis


def _cargar(alg, ctx, fb, res, params=None):
    """Carga los resultados en el proyecto como lo hace el diálogo de Processing."""
    from qgis.core import QgsApplication, QgsProject
    reg = QgsApplication.processingRegistry()
    if hasattr(reg, "handleAlgorithmResults"):          # QGIS 4.x en desarrollo: carga hecha en C++
        reg.handleAlgorithmResults(alg, ctx, params or {}, fb)
    else:                                               # QGIS 3.x y 4.0: módulo de Python
        from processing.gui.Postprocessing import handleAlgorithmResults
        try:
            handleAlgorithmResults(alg, ctx, fb, False, res)
        except TypeError:
            handleAlgorithmResults(alg, ctx, fb)
    return [n.name() for n in QgsProject.instance().layerTreeRoot().findLayers()]


def _contexto(proyecto):
    from qgis.core import QgsProcessingContext, QgsProcessingFeedback
    ctx = QgsProcessingContext()
    ctx.setProject(proyecto)
    return ctx, QgsProcessingFeedback()


def test_tsunami_con_poblacion(base, proyecto, tmp_path):
    from qgis.core import QgsApplication
    alg = QgsApplication.processingRegistry().createAlgorithmById("riesgogis:tsunami_cota")
    ctx, fb = _contexto(proyecto)
    res, ok = alg.run({"EXTENT": f"{AOI[0]},{AOI[2]},{AOI[1]},{AOI[3]} [EPSG:4326]", "IN_dem": f"{base}/dem.tif",
                       "IN_exposicion": f"{base}/edificios.gpkg|layername=edificios",
                       "IN_poblacion": f"{base}/manzanas.gpkg", "OMITIR_oficial": True, "RES": 30,
                       "OUTPUT": str(tmp_path / "ts")}, ctx, fb)
    assert ok
    assert json.loads(res["RESUMEN"])["poblacion_expuesta"]
    nombres = _cargar(alg, ctx, fb, res)
    assert nombres and nombres[-1] == "Elevación", nombres


def test_propagacion_reinicio_y_frente_animable(fuego, proyecto, tmp_path):
    from qgis.core import (QgsApplication, QgsDateTimeRange, QgsFeatureRequest, QgsVectorLayer,
                           QgsVectorLayerTemporalContext)
    from qgis.PyQt.QtCore import QDate, QDateTime, QTime
    csv = focos_csv(str(tmp_path))
    uri = "file:///" + csv.lstrip("/") + "?delimiter=,&xField=longitude&yField=latitude&crs=EPSG:4326"
    capa = QgsVectorLayer(uri, "focos FIRMS", "delimitedtext")
    assert capa.isValid() and capa.featureCount() == 19
    proyecto.addMapLayer(capa)
    lo0, la0, lo1, la1 = fuego["aoi"]
    alg = QgsApplication.processingRegistry().createAlgorithmById("riesgogis:propagacion_incendio")
    ctx, fb = _contexto(proyecto)
    res, ok = alg.run({"EXTENT": f"{lo0},{lo1},{la0},{la1} [EPSG:4326]", "IN_dem": f"{fuego['dir']}/dem.tif",
                       "IN_vegetacion": f"{fuego['dir']}/conaf.gpkg", "OPT_meteo_modo": "historico",
                       "OSMJSON_meteo": f"{fuego['dir']}/meteo.json", "OMITIR_exposicion": True,
                       "IN_focos": capa.id(), "P_reinicio": "2024-02-02 15:00", "P_duracion_h": 3,
                       "P_paso_animacion_min": 30, "RES": 30, "OUTPUT": str(tmp_path / "f")}, ctx, fb)
    assert ok
    r = json.loads(res["RESUMEN"])
    assert r["reinicio"]["focos"] == 16 and r["validacion_focos"][0]["alcanzados_pct"] == 100.0
    nombres = [n for n in _cargar(alg, ctx, fb, res) if n != "focos FIRMS"]
    assert nombres[0] == "Focos de calor satelitales (FIRMS)" and nombres[-1] == "Elevación", nombres
    capas = {l.name(): l for l in proyecto.mapLayers().values()}
    fr = capas["Avance del fuego (animable)"]
    assert fr.temporalProperties().isActive()
    t = QDateTime(QDate(2024, 2, 2), QTime(16, 0, 0))
    filtro = fr.temporalProperties().createFilterString(QgsVectorLayerTemporalContext(),
                                                        QgsDateTimeRange(t, t.addSecs(1800), True, False))
    vis = len(list(fr.getFeatures(QgsFeatureRequest().setFilterExpression(filtro))))
    assert 0 < vis < fr.featureCount(), "un cuadro de la animación debe mostrar solo una foto del frente"
    assert os.path.exists(tmp_path / "f" / "reporte.md")
    assert EPSG_UTM and X0 and Y0


def test_cuencas_puntos_criticos(proyecto, tmp_path):
    from qgis.core import QgsApplication
    from test_cuencas import AOI_V, _valle
    _valle(tmp_path)
    alg = QgsApplication.processingRegistry().createAlgorithmById("riesgogis:cuencas_puntos")
    ctx, fb = _contexto(proyecto)
    res, ok = alg.run({"EXTENT": f"{AOI_V[0]},{AOI_V[2]},{AOI_V[1]},{AOI_V[3]} [EPSG:4326]",
                       "IN_dem": str(tmp_path / "valle.tif"),
                       "IN_puntos": str(tmp_path / "puntos.gpkg|layername=puntos"),
                       "OMITIR_agua": True, "P_radio_ajuste_m": 90, "P_area_min_km2": 0.2, "RES": 30,
                       "OUTPUT": str(tmp_path / "cu")}, ctx, fb)
    assert ok
    assert json.loads(res["RESUMEN"])["con_cuenca"] == 1
    nombres = _cargar(alg, ctx, fb, res)
    assert "Cuencas aportantes a puntos críticos" in nombres, nombres
    capa = next(c for c in proyecto.mapLayers().values() if c.name() == "Cuencas aportantes a puntos críticos")
    assert capa.renderer().classAttribute() == "clase_melton"


def test_oficial_senapred(proyecto, tmp_path):
    import threading
    from http.server import ThreadingHTTPServer
    from qgis.core import QgsApplication
    from test_oficial import AOI_O, H, _puntos
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/arcgis/rest/services"
    _puntos(tmp_path)
    alg = QgsApplication.processingRegistry().createAlgorithmById("riesgogis:oficial_senapred")
    assert alg is not None
    ctx, fb = _contexto(proyecto)
    from riesgogis.core.adaptadores import arcgis
    viejo = arcgis.URL_SENAPRED
    try:
        for clave in arcgis.SENAPRED:                 # apunta las fuentes al servidor de prueba
            getattr(arcgis, clave).__defaults__ = (base, 0)
        res, ok = alg.run({"EXTENT": f"{AOI_O[0]},{AOI_O[2]},{AOI_O[1]},{AOI_O[3]} [EPSG:4326]",
                           "IN_puntos": str(tmp_path / "puntos.gpkg|layername=puntos"), "RES": 30,
                           "OUTPUT": str(tmp_path / "of")}, ctx, fb)
    finally:
        for clave in arcgis.SENAPRED:
            getattr(arcgis, clave).__defaults__ = (viejo, 0)
        srv.shutdown()
    assert ok and json.loads(res["RESUMEN"])["dentro_evacuacion_tsunami"] == 1
    nombres = _cargar(alg, ctx, fb, res)
    assert "Elementos expuestos con información oficial SENAPRED" in nombres, nombres
    capa = next(c for c in proyecto.mapLayers().values()
                if c.name() == "Elementos expuestos con información oficial SENAPRED")
    assert capa.renderer().classAttribute() == "tsunami_evacuacion"
