# SPDX-License-Identifier: GPL-3.0-or-later
"""Análisis integrado: resumen multiamenaza por manzana y tiempo de respuesta de emergencia."""
import numpy as np
import pytest
from osgeo import ogr

from sinteticos import AOI, raster
from riesgogis.core.motores.multiamenaza import niveles
from riesgogis.core.pipeline import ejecutar

silencio = dict(log=lambda m: None)


@pytest.mark.parametrize("archivo, valores, esperado", [
    ("llegada_fuego.tif", [100, 300, 500, np.nan], [3, 2, 1, 0]),
    ("prob_max_pronostico.tif", [0.01, 0.1, 0.3, 0.6], [0, 1, 2, 3]),
    ("distancia_combustible_alto.tif", [10, 50, 300, 900], [3, 2, 1, 0]),
    ("peligro_incendio.tif", [1, 2, 3, 4], [0, 1, 2, 3]),
    ("zona_impacto_r15.tif", [0, 1, 1, 0], [0, 3, 3, 0]),
    ("exposicion_tsunami.tif", [0, 1, 2, 4], [0, 1, 2, 3]),
])
def test_niveles(archivo, valores, esperado):
    assert niveles(np.array(valores, float), archivo).tolist() == esperado


def _gt():
    return (AOI[0] - 0.01, 0.0005, 0, AOI[3] + 0.01, 0, -0.0005)


def test_multiamenaza(base, tmp_path):
    n_x, n_y = int((AOI[2] - AOI[0] + 0.02) / 0.0005), int((AOI[3] - AOI[1] + 0.02) / 0.0005)
    xx = np.tile(np.arange(n_x), (n_y, 1))
    ts = raster(f"{tmp_path}/exposicion_tsunami.tif", np.where(xx < 120, 3.0, 0.0), _gt())    # franja costera alta
    fu = raster(f"{tmp_path}/llegada_fuego.tif", np.where(xx > 200, 120.0, np.nan), _gt())    # fuego al este
    r = ejecutar("multiamenaza_manzanas", AOI, f"{tmp_path}/m", fuentes={
        "poblacion": f"{base}/manzanas.gpkg", "tsunami": ts, "incendio": fu,
        "inundacion": "ninguna", "aluvion": "ninguna"}, **silencio)
    s = r.resumen
    assert s["manzanas"] == 96 and set(s["amenazas"]) == {"Tsunami", "Incendio"}
    assert s["por_amenaza"]["Tsunami"]["Alta"]["manzanas"] > 0 and s["por_amenaza"]["Incendio"]["Alta"]["manzanas"] > 0
    assert s["ranking"] and s["ranking"][0]["ranking"] == 1
    ds = ogr.Open(f"{tmp_path}/m/resultados.gpkg")
    lyr = ds.GetLayerByName("multiamenaza")
    assert lyr.GetFeatureCount() == 96 and lyr.GetLayerDefn().GetFieldIndex("indice") >= 0
    assert "Ficha comunal" in open(f"{tmp_path}/m/reporte.md", encoding="utf-8").read()


def test_multiamenaza_sin_amenazas(base, tmp_path):
    with pytest.raises(ValueError, match="al menos un resultado"):
        ejecutar("multiamenaza_manzanas", AOI, str(tmp_path), fuentes={
            "poblacion": f"{base}/manzanas.gpkg", "tsunami": "ninguna", "incendio": "ninguna",
            "inundacion": "ninguna", "aluvion": "ninguna"}, **silencio)


def test_respuesta(base, tmp_path):
    r = ejecutar("respuesta_emergencia", AOI, str(tmp_path), fuentes={
        "poblacion": f"{base}/manzanas.gpkg", "dem": f"{base}/dem.tif",
        "red": {"adaptador": "osm_red", "archivo_json": f"{base}/red_overpass.json"},
        "servicios": {"adaptador": "osm_servicios", "archivo_json": f"{base}/servicios_overpass.json"},
        "amenaza": "ninguna"}, **silencio)
    s = r.resumen
    assert s["servicios"].get("bomberos") == 1, "la central de alarmas no cuenta como base de respuesta"
    ds = ogr.Open(f"{tmp_path}/resultados.gpkg")
    lyr = ds.GetLayerByName("respuesta")
    mins = [f.GetField("min_bomberos") for f in lyr]
    assert len(mins) == 96 and all(m is not None and m >= 0 for m in mins)
    assert max(mins) > min(mins), "las manzanas lejanas deben tardar más"
