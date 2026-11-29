# SPDX-License-Identifier: GPL-3.0-or-later
"""Adaptador GEM-15 sin red: nombres de teselas (comprobados contra el catálogo STAC publicado),
lectura desde un árbol local que imita el bucket, relleno con Copernicus y orden a 15 m."""
import json
import os

import numpy as np
import pytest
from osgeo import gdal

from sinteticos import srs
from riesgogis.core.adaptadores import gem15, remotos, resolver
from riesgogis.core.contexto import Contexto
from riesgogis.core.modelo import Capa, Metadato

AOI_QVA = (-71.52, -33.13, -71.29, -32.99)


@pytest.mark.parametrize("w, s, celda, grupo", [
    (-72, -34, "wm72sm34", "m40_m80"), (-61, -21, "wm61sm21", "m30_m70"), (-70, -30, "wm70sm30", "m30_m70"),
    (-80, 8, "wm80s8", "p0_m80"), (5, 45, "w5s45", "p40_p0")])
def test_nombres(w, s, celda, grupo):
    assert gem15.celda(w, s) == celda and gem15.grupo(w, s) == grupo


def test_teselas():
    assert gem15.teselas(AOI_QVA) == [("m40_m80", "wm72sm34"), ("m40_m80", "wm72sm33")]
    assert gem15.teselas((-71.6, -33.5, -70.9, -33.2)) == [("m40_m80", "wm72sm34"), ("m40_m80", "wm71sm34")]


@pytest.fixture
def bucket_falso(tmp_path, monkeypatch):
    """Tesela wm72sm34 con un plano de 100 a 300 m y un 'lago' sin dato; la wm72sm33 no existe."""
    raiz = tmp_path / "gem15"
    w, h = 2400, 1200
    z = (100 + 200 * np.mgrid[0:h, 0:w][1] / w).astype("float32")
    z[500:560, 900:1000] = np.nan
    for prod in ("dtm", "dsm"):
        carpeta = raiz / "m40_m80" / "wm72sm34" / prod / "zall"
        carpeta.mkdir(parents=True)
        mem = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Float32)
        mem.SetGeoTransform((255000.0, 15, 0, 6345000.0, 0, -15))
        mem.SetProjection(srs(32719).ExportToWkt())
        mem.GetRasterBand(1).WriteArray(z + (8 if prod == "dsm" else 0))
        mem.GetRasterBand(1).SetNoDataValue(float("nan"))
        gdal.Translate(str(carpeta / "mosaic.tif"), mem, format="COG")
    it = raiz / "stac" / "gem-15" / "m40_m80" / "wm72sm34"
    it.mkdir(parents=True)
    json.dump({"assets": {p: {"href": str(raiz / "m40_m80" / "wm72sm34" / p / "zall" / "mosaic.tif")}
                          for p in ("dtm", "dsm")}}, open(it / "wm72sm34.json", "w"))
    monkeypatch.setattr(gem15, "RAIZ", str(raiz))

    def copernicus_falso(ctx, nombre, insumo, mar_bajo=0.5, **_):
        return Capa(Metadato(nombre=nombre, categoria="base", tipo="raster", titulo="Copernicus (prueba)",
                             fuente="prueba"), datos=np.full(ctx.grilla.forma, 55.0, "float32"))
    monkeypatch.setattr(remotos, "copernicus_dem", copernicus_falso)
    return raiz


def test_adaptador(bucket_falso, tmp_path):
    ctx = Contexto(AOI_QVA, str(tmp_path / "c1"), res=15, epsg=32719, log=lambda m: None)
    cap = resolver(ctx, "dem", "gem15_dtm", None)
    z = cap.datos
    assert cap.meta.resolucion_m == 15 and "CC-BY 4.0" in cap.meta.licencia and "produced by Google" in cap.meta.licencia
    assert not np.isnan(z).any(), "todo hueco debe quedar relleno"
    assert 0.05 < np.isclose(z, 55.0).mean() < 0.6
    assert any("rellenó con Copernicus" in a for a in ctx.avisos)
    assert "wm72sm34" in cap.meta.fuente and "wm72sm33" not in cap.meta.fuente
    dsm = resolver(ctx, "dsm", {"adaptador": "gem15_dsm"}, None).datos
    ok = ~np.isclose(z, 55.0)
    assert abs(float(np.nanmean(dsm[ok] - z[ok])) - 8) < 0.5


def test_sin_relleno_y_sin_teselas(bucket_falso, tmp_path):
    ctx = Contexto(AOI_QVA, str(tmp_path / "c2"), res=30, epsg=32719, log=lambda m: None)
    assert np.isnan(resolver(ctx, "dem", {"adaptador": "gem15_dtm", "relleno": False}, None).datos).any()
    lejos = (-70.9, -33.6, -70.7, -33.4)
    ctx3 = Contexto(lejos, str(tmp_path / "c3"), res=30, log=lambda m: None)
    assert np.allclose(resolver(ctx3, "dem", "gem15_dtm", None).datos, 55.0)
    assert any("Copernicus GLO-30 completo" in a for a in ctx3.avisos)
    with pytest.raises(RuntimeError, match="GEM-15 no tiene teselas"):
        resolver(Contexto(lejos, str(tmp_path / "c4"), res=30, log=lambda m: None), "dem",
                 {"adaptador": "gem15_dtm", "relleno": False}, None)


def test_orden_tsunami_15m(bucket_falso, tmp_path):
    from riesgogis.core.pipeline import ejecutar
    ejecutar("tsunami_cota", (-71.50, -33.12, -71.40, -33.05), str(tmp_path), res=15, log=lambda m: None,
             fuentes={"dem": "gem15_dtm", "oficial": "ninguna", "exposicion": "ninguna", "poblacion": "ninguna"})
    txt = open(os.path.join(tmp_path, "reporte.md"), encoding="utf-8").read()
    assert "GEM-15" in txt and "CC-BY 4.0" in txt
    assert abs(gdal.Open(os.path.join(tmp_path, "dem.tif")).GetGeoTransform()[1] - 15) < 1e-6
