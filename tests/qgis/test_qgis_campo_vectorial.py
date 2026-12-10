# SPDX-License-Identifier: GPL-3.0-or-later
"""Dirección de avance del fuego como flechas (QgsRasterVectorFieldRenderer, QGIS 4.4+) y su
respaldo en versiones anteriores (velocidad en la banda 3). Guarda la imagen como evidencia."""
import math

import numpy as np
import pytest
from osgeo import gdal

from sinteticos import EPSG_UTM, X0, Y0, srs
from riesgogis.core.fuego import direccion_avance, propagar

pytestmark = pytest.mark.qgis
N, RES = 121, 30.0


def _avance(tmp_path):
    """Incendio en combustible homogéneo con viento de 20 km/h del suroeste."""
    c0 = N // 2
    t, ros = propagar(np.full((N, N), 0.004), np.zeros((N, N)), RES, [(c0, c0)],
                      [dict(hr=30, temp=28, v=20, dir_desde=225)] * 30, 90)
    este, norte, vel = direccion_avance(t, RES, ros)
    ruta = str(tmp_path / "avance_fuego.tif")
    ds = gdal.GetDriverByName("GTiff").Create(ruta, N, N, 3, gdal.GDT_Float32)
    ds.SetGeoTransform((X0, RES, 0, Y0 + N * RES, 0, -RES))
    ds.SetProjection(srs(EPSG_UTM).ExportToWkt())
    for k, a in enumerate((este, norte, vel), start=1):
        ds.GetRasterBand(k).SetNoDataValue(float("nan"))
        ds.GetRasterBand(k).WriteArray(a)
    ds = None
    from riesgogis.core.estilos import escribir_qml
    escribir_qml(ruta, "avance_fuego")
    return ruta, este, norte


def _capa(ruta):
    from qgis.core import QgsRasterLayer
    from riesgogis.qgis_proc.estilos_qgis import estilizar_capa
    capa = QgsRasterLayer(ruta, "Dirección de avance del fuego")
    assert capa.isValid()
    estilizar_capa(capa, "avance_fuego", "propagacion_incendio")
    return capa


def _dibujar(capas, extension, px=900):
    from qgis.core import QgsMapRendererSequentialJob, QgsMapSettings
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor
    ms = QgsMapSettings()
    ms.setLayers(capas)
    ms.setDestinationCrs(capas[0].crs())
    ms.setExtent(extension)
    ms.setOutputSize(QSize(px, px))
    ms.setBackgroundColor(QColor("white"))
    job = QgsMapRendererSequentialJob(ms)
    job.start()
    job.waitForFinished()
    return job.renderedImage()


def _contar(img, rgb, tol=40):
    """Píxeles cercanos al color `rgb` (muestreo cada 2 px)."""
    n = 0
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            n += abs(c.red() - rgb[0]) + abs(c.green() - rgb[1]) + abs(c.blue() - rgb[2]) < tol
    return n


def test_flechas_en_qgis_44(qgis_app, tmp_path, evidencia):
    import qgis.core as qc
    if not hasattr(qc, "QgsRasterVectorFieldRenderer"):
        pytest.skip("QgsRasterVectorFieldRenderer llega en QGIS 4.4")
    ruta, este, norte = _avance(tmp_path)
    capa = _capa(ruta)
    assert capa.renderer().type() == "vectorfield"
    assert capa.renderer().usesBands() == [1, 2]
    lleg = qc.QgsRasterLayer(ruta, "velocidad")              # fondo: velocidad (banda 3, estilo de respaldo)
    lleg.loadNamedStyle(ruta[:-4] + ".qml")
    img = _dibujar([capa, lleg], capa.extent())
    oscuros = _contar(img, (127, 29, 29))                    # color de las flechas (#7f1d1d)
    evidencia("avance_fuego_flechas.png", img)
    # dirección media en el área quemada: viento del SO, el conjunto del fuego avanza al NE
    m = np.isfinite(este)
    rumbo = math.degrees(math.atan2(np.nansum(este[m]), np.nansum(norte[m]))) % 360
    evidencia("avance_fuego_flechas.json", dict(
        prueba="Dirección de avance del fuego con QgsRasterVectorFieldRenderer (flechas)",
        renderer=capa.renderer().type(), bandas=capa.renderer().usesBands(),
        pixeles_de_flecha=oscuros, rumbo_medio_grados=round(rumbo, 1), rumbo_esperado_grados=45.0))
    assert oscuros > 200, "no se dibujaron flechas"
    assert abs(rumbo - 45) < 10


def test_respaldo_sin_campo_vectorial(qgis_app, tmp_path):
    import qgis.core as qc
    if hasattr(qc, "QgsRasterVectorFieldRenderer"):
        pytest.skip("esta versión dibuja flechas; el respaldo es para QGIS < 4.4")
    ruta, _, _ = _avance(tmp_path)
    capa = _capa(ruta)
    assert capa.renderer().type() == "singlebandpseudocolor"
    assert capa.renderer().usesBands() == [3]
