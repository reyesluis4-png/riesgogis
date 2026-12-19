# SPDX-License-Identifier: GPL-3.0-or-later
"""Órdenes clásicas sobre datos locales (sin red) y registro de motores."""
import os

import numpy as np
import pytest
from osgeo import gdal, ogr

from sinteticos import AOI
from riesgogis.core import MOTORES, ejecutar
from riesgogis.core.modelo import Metadato

# cada motor registrado debe aparecer en alguna prueba: al agregar uno nuevo, súmelo aquí
CUBIERTOS = {
    "aluvion_postincendio": "test_nucleo", "inundacion_hand": "test_nucleo", "tsunami_cota": "test_nucleo",
    "incendio_interfaz": "test_nucleo", "condiciones_72h": "test_pronostico", "aluvion_pronostico": "test_pronostico",
    "inundacion_observada": "test_radar", "propagacion_incendio": "test_fuego", "evacuacion_tsunami": "test_evacuacion",
    "multiamenaza_manzanas": "test_resumen", "respuesta_emergencia": "test_resumen",
    "cuencas_puntos": "test_cuencas", "oficial_senapred": "test_oficial",
}


def test_todos_los_motores_tienen_prueba():
    faltan = set(MOTORES) - set(CUBIERTOS)
    assert not faltan, f"motores sin prueba: {sorted(faltan)}"
    assert not set(CUBIERTOS) - set(MOTORES), "CUBIERTOS nombra motores que ya no existen"


def test_metadatos_invalidos():
    with pytest.raises(ValueError):
        Metadato("mal nombre", "otra", "raster", fuente="x").validar()


def _fuentes(d):
    exp = {"adaptador": "vector_local", "ruta": f"{d}/edificios.gpkg", "capa": "edificios"}
    ofi = {"ruta": f"{d}/edificios.gpkg", "capa": "oficial", "adaptador": "vector_local", "oficial": True,
           "confianza": "alta", "fuente": "Carta sintética"}
    agua = {"adaptador": "vector_local", "ruta": f"{d}/edificios.gpkg", "capa": "lago"}
    caida = {"adaptador": "arcgis_rest", "url": "http://127.0.0.1:9/rest/services/x/MapServer/0"}
    return {
        "aluvion_postincendio": dict(dem=f"{d}/dem.tif", dnbr=f"{d}/dnbr.tif", exposicion=exp, agua=agua, oficial=caida),
        "inundacion_hand": dict(dem=f"{d}/dem.tif", oficial=ofi, exposicion=exp, agua=agua),
        "tsunami_cota": dict(dem={"ruta": f"{d}/dem.tif", "nodata": -9999}, oficial=ofi, exposicion=exp,
                             poblacion=f"{d}/manzanas.gpkg"),
        "incendio_interfaz": dict(dem=f"{d}/dem.tif", exposicion=exp, cicatriz=f"{d}/dnbr.tif",
                                  vegetacion={"adaptador": "vector_local", "ruta": f"{d}/edificios.gpkg", "capa": "veg"}),
    }


@pytest.mark.parametrize("motor", ["aluvion_postincendio", "inundacion_hand", "tsunami_cota", "incendio_interfaz"])
def test_orden(base, tmp_path, motor):
    r = ejecutar(motor, AOI, str(tmp_path), fuentes=_fuentes(base)[motor], log=lambda m: None)
    gp = ogr.Open(f"{tmp_path}/resultados.gpkg")
    nombres = [gp.GetLayer(i).GetName() for i in range(gp.GetLayerCount())]
    assert "rg_capas" in nombres and "rg_ejecuciones" in nombres
    txt = open(f"{tmp_path}/reporte.md", encoding="utf-8").read()
    assert "| Licencia |" in txt, "la tabla de fuentes debe mostrar la licencia de cada insumo"
    if motor == "aluvion_postincendio":
        assert any("no disponible" in a for a in r.avisos), "una fuente caída debe tolerarse con aviso"
        from riesgogis.core.grilla import crear_grilla, rasterizar
        lago = rasterizar(f"{base}/edificios.gpkg", crear_grilla(AOI), "lago", todo_tocado=False)
        p = gdal.Open(f"{tmp_path}/prob_aluvion_r15_8mm.tif").ReadAsArray()
        assert lago.sum() > 100 and not np.isfinite(p[lago]).any(), "hay cauces sobre el lago"
    if motor == "incendio_interfaz":
        sup = r.resumen["superficie_km2"]
        assert sup["Alta"] + sup["Muy alta"] > 0 and r.resumen["validacion"]["por_clase"]
    if motor == "inundacion_hand":
        assert r.resumen["superficie_km2"]["Oficial"] > 0
    if motor == "tsunami_cota":
        pob = r.resumen["poblacion_expuesta"]
        assert pob and "poblacion_expuesta" in nombres
        assert os.path.exists(f"{tmp_path}/exposicion_tsunami.tif")
