# SPDX-License-Identifier: GPL-3.0-or-later
"""Evacuación peatonal por tsunami: modelos de velocidad y orden completa sobre la red sintética."""
from osgeo import ogr

from sinteticos import AOI, srs
from riesgogis.core.evacuacion import tobler, weidmann
from riesgogis.core.pipeline import ejecutar


def test_velocidades():
    assert tobler(0.0) > tobler(0.2) > tobler(0.4)            # cuesta arriba se camina más lento
    assert abs(tobler(-0.05) - max(tobler(x / 100) for x in range(-30, 31))) < 1e-9
    assert weidmann(0.5) > weidmann(2.0) > weidmann(4.0) >= 0  # más densidad, menos velocidad


def test_orden(base, tmp_path):
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{tmp_path}/carta.gpkg")
    lyr = ds.CreateLayer("inundacion", srs(4326), ogr.wkbPolygon)
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(ogr.CreateGeometryFromWkt(
        f"POLYGON(({AOI[0]} {AOI[1]},-71.535 {AOI[1]},-71.535 {AOI[3]},{AOI[0]} {AOI[3]},{AOI[0]} {AOI[1]}))"))
    lyr.CreateFeature(f)
    ds = None
    r = ejecutar("evacuacion_tsunami", AOI, f"{tmp_path}/ev", log=lambda m: None, fuentes={
        "dem": f"{base}/dem.tif", "inundacion": f"{tmp_path}/carta.gpkg", "manzanas": f"{base}/manzanas.gpkg",
        "red": {"adaptador": "osm_red", "archivo_json": f"{base}/red_overpass.json"}},
        params={"cota_segura_m": 80, "duracion_min": 30, "llegada_agua_min": 20, "semilla": 7})
    s = r.resumen
    assert s["personas"] > 0 and s["manzanas"] > 0
    assert s["a_salvo"] + s["alcanzados"] + s["sin_terminar"] == s["personas"]
    assert s["a_salvo"] > 0, "en 20 minutos alguien debe alcanzar la cota segura"
    gp = ogr.Open(f"{tmp_path}/ev/resultados.gpkg")
    nombres = {gp.GetLayer(i).GetName() for i in range(gp.GetLayerCount())}
    assert {"personas", "tramos"} <= nombres, nombres
    assert "A salvo antes del agua" in open(f"{tmp_path}/ev/reporte.md", encoding="utf-8").read()
