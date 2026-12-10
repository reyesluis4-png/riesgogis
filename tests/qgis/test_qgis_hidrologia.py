# SPDX-License-Identifier: GPL-3.0-or-later
"""La hidrología D8 de RiesgoGIS (numpy, desde QGIS 3.22) contra los algoritmos nativos de
QGIS 4.4: dirección de flujo y área aguas arriba. Se omiten en versiones sin esos algoritmos."""
import numpy as np
import pytest
from osgeo import gdal, ogr

from sinteticos import EPSG_UTM, X0, Y0, srs
from riesgogis.core.hidrologia import AguasArriba, direccion_d8, rellenar

pytestmark = pytest.mark.qgis

RES = 30.0
# dirección nativa (0-7, horario desde el norte) -> desplazamiento (fila, columna)
DESPL = {0: (-1, 0), 1: (-1, 1), 2: (0, 1), 3: (1, 1), 4: (1, 0), 5: (1, -1), 6: (0, -1), 7: (-1, -1)}


def _dem(h=70, w=80, semilla=11):
    """Valle en V que drena al sur, con ruido para que no haya empates entre vecinos."""
    rng = np.random.default_rng(semilla)
    y, x = np.mgrid[0:h, 0:w]
    return 400.0 - 3.0 * y + 1.2 * np.abs(x - w / 2) + rng.normal(0, 0.4, (h, w))


def _tif(ruta, z):
    h, w = z.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(ruta), w, h, 1, gdal.GDT_Float64)
    ds.SetGeoTransform((X0, RES, 0, Y0 + h * RES, 0, -RES))
    ds.SetProjection(srs(EPSG_UTM).ExportToWkt())
    ds.GetRasterBand(1).WriteArray(z)
    ds = None
    return str(ruta)


def _nativo(qgis_app, alg_id):
    from qgis.core import QgsApplication
    if QgsApplication.processingRegistry().algorithmById(alg_id) is None:
        pytest.skip(f"{alg_id} no existe en esta versión de QGIS (llega en 4.4)")


def _correr(alg_id, params):
    from qgis.core import QgsApplication, QgsProcessingContext, QgsProcessingFeedback
    alg = QgsApplication.processingRegistry().createAlgorithmById(alg_id)
    res, ok = alg.run(params, QgsProcessingContext(), QgsProcessingFeedback())
    assert ok, f"{alg_id} falló"
    return gdal.Open(res["OUTPUT"]).ReadAsArray()


def test_direccion_d8_igual_a_qgis(qgis_app, tmp_path, evidencia):
    _nativo(qgis_app, "native:flowdirection")
    z = _dem()
    h, w = z.shape
    nat = _correr("native:flowdirection", {"INPUT": _tif(tmp_path / "dem.tif", z), "NODATA": -9999,
                                           "OUTPUT": str(tmp_path / "dir.tif")})
    nuestra = direccion_d8(z, RES).reshape(h, w)
    comparadas = distintas = 0
    for r in range(1, h - 1):                       # QGIS deja sin dirección el borde de la grilla
        for c in range(1, w - 1):
            d = int(nat[r, c])
            if d >= 0:
                dr, dc = DESPL[d]
                esperado = (r + dr) * w + (c + dc)
            else:                                   # -1 sumidero, -2 plano: sin salida en ambas
                esperado = -1
            comparadas += 1
            distintas += int(nuestra[r, c] != esperado)
    evidencia("hidrologia_direccion_d8.json", dict(
        prueba="Dirección de flujo D8: RiesgoGIS (numpy) vs native:flowdirection",
        grilla=f"{h}x{w} celdas de {RES:g} m", celdas_comparadas=comparadas, celdas_distintas=distintas))
    assert comparadas == (h - 2) * (w - 2)
    assert distintas == 0, f"{distintas} de {comparadas} celdas con distinta dirección"


def test_cuenca_aportante_igual_a_qgis(qgis_app, tmp_path, evidencia):
    _nativo(qgis_app, "native:upslopeareafromlayer")
    z = _dem()
    h, w = z.shape
    lleno = rellenar(z, np.zeros_like(z, bool))
    salida = (h - 3) * w + w // 2                   # quebrada, cerca del borde sur
    r, c = divmod(salida, w)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(tmp_path / "salida.gpkg"))
    lyr = ds.CreateLayer("salida", srs(EPSG_UTM), ogr.wkbPoint)
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT({X0 + (c + 0.5) * RES} {Y0 + (h - r - 0.5) * RES})"))
    lyr.CreateFeature(f)
    ds = None
    nat = _correr("native:upslopeareafromlayer", {
        "ELEVATION": _tif(tmp_path / "lleno.tif", lleno), "METHOD": 0,          # 0 = D8
        "TARGET_LAYER": str(tmp_path / "salida.gpkg|layername=salida"),
        "NODATA": -9999, "OUTPUT": str(tmp_path / "aguas_arriba.tif")})
    m_qgis = nat >= 99.9
    m_rg = np.zeros(h * w, bool)
    m_rg[AguasArriba(direccion_d8(lleno, RES)).cuenca(salida)] = True
    m_rg = m_rg.reshape(h, w)
    interior = np.zeros((h, w), bool)
    interior[1:-1, 1:-1] = True
    evidencia("hidrologia_cuenca_aportante.json", dict(
        prueba="Cuenca aportante D8: RiesgoGIS vs native:upslopeareafromlayer (METHOD=0)",
        grilla=f"{h}x{w} celdas de {RES:g} m", celdas_cuenca_qgis=int(m_qgis.sum()),
        celdas_cuenca_riesgogis=int((m_rg & interior).sum()),
        celdas_distintas_interior=int(((m_qgis != m_rg) & interior).sum())))
    assert m_qgis.sum() > 0.4 * h * w, "la quebrada debería drenar buena parte del valle"
    dif = (m_qgis != m_rg) & interior
    assert dif.sum() == 0, f"{dif.sum()} celdas difieren de {m_qgis.sum()} en la cuenca de QGIS"
