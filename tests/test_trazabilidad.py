# SPDX-License-Identifier: GPL-3.0-or-later
"""Regla de oro (docs/PRINCIPIOS.md): todo resultado debe poder justificarse."""
import hashlib
import json
import os
import re

from riesgogis.core.motores import MOTORES
from riesgogis.core.trazabilidad import NATURALEZAS
from sinteticos import RAIZ

# palabras que califican a terceros: un reporte describe, no califica (PRINCIPIOS §2.1)
CALIFICACIONES = re.compile(r"\b(insegur[oa]s?|incumpl\w*|ilegal\w*|negligen\w*|culpab\w*|"
                            r"colapsar[áa]n?|responsable de)\b", re.IGNORECASE)


def test_cada_motor_declara_naturaleza_y_referencias():
    for mid, m in MOTORES.items():
        assert m.naturaleza in NATURALEZAS, f"{mid}: naturaleza '{m.naturaleza}' no válida"
        assert m.referencias and all(len(r) > 20 for r in m.referencias), f"{mid}: faltan referencias"


def test_reportes_describen_sin_calificar():
    carpeta = os.path.join(RAIZ, "riesgogis", "core", "motores")
    for nombre in sorted(os.listdir(carpeta)):
        if nombre.endswith(".py"):
            with open(os.path.join(carpeta, nombre), encoding="utf-8") as f:
                for n, linea in enumerate(f, 1):
                    assert not CALIFICACIONES.search(linea), f"{nombre}:{n}: {linea.strip()}"


def test_adaptadores_declaran_fuente_fecha_licencia_y_confianza():
    """Toda capa que crea un adaptador lleva su fuente, la fecha del dato, la licencia y la
    confianza (revisión del código de cada llamada a Metadato)."""
    import glob
    for ruta in glob.glob(os.path.join(RAIZ, "riesgogis", "core", "adaptadores", "*.py")):
        t = open(ruta, encoding="utf-8").read()
        for m in re.finditer(r"Metadato\(", t):
            i, prof = m.end(), 1
            while prof:
                prof += {"(": 1, ")": -1}.get(t[i], 0)
                i += 1
            llamada = t[m.start():i]
            if "**" in llamada:
                continue
            faltan = [k for k in ("fuente=", "fecha_dato=", "licencia=", "confianza=") if k not in llamada]
            assert not faltan, f"{os.path.basename(ruta)}:{t[:m.start()].count(chr(10)) + 1} sin {faltan}"


def test_ejecucion_deja_trazabilidad_verificable(tmp_path):
    """Una ejecución real escribe trazabilidad.json con huellas SHA-256 correctas de entradas
    y salidas, y el reporte con método, alcance y reproducibilidad."""
    from test_cuencas import AOI_V, _valle
    from riesgogis.core.pipeline import ejecutar
    _valle(tmp_path)
    ejecutar("cuencas_puntos", AOI_V, f"{tmp_path}/r", res=30, log=lambda m: None,
             fuentes={"dem": f"{tmp_path}/valle.tif",
                      "puntos": {"adaptador": "vector_local", "ruta": f"{tmp_path}/puntos.gpkg", "capa": "puntos"},
                      "agua": "ninguna"},
             params={"radio_ajuste_m": 90, "area_min_km2": 0.2})
    with open(f"{tmp_path}/r/trazabilidad.json", encoding="utf-8") as f:
        t = json.load(f)
    assert t["motor"] == "cuencas_puntos" and t["naturaleza"] == "modelo" and t["referencias"]
    assert t["entorno"]["riesgogis"] and t["entorno"]["gdal"]
    assert t["parametros"]["radio_ajuste_m"] == 90
    dem = next(e for e in t["entradas"] if e["nombre"] == "dem")
    assert dem["fecha_acceso"] and dem["fuente"]
    with open(f"{tmp_path}/valle.tif", "rb") as f:
        assert dem["sha256"] == hashlib.sha256(f.read()).hexdigest()       # huella de la entrada
    salidas = {s["nombre"]: s for s in t["salidas"]}
    for nombre in ("resultados.gpkg", "reporte.md", "puntos_aguas_abajo"):
        s = salidas[nombre]
        with open(os.path.join(f"{tmp_path}/r", s["archivo"]), "rb") as f:   # relativo a la carpeta
            assert s["sha256"] == hashlib.sha256(f.read()).hexdigest(), nombre
    rep = open(f"{tmp_path}/r/reporte.md", encoding="utf-8").read()
    for seccion in ("## Fuentes y trazabilidad", "## Método y referencias",
                    "## Alcance y uso de este resultado", "## Reproducibilidad"):
        assert seccion in rep, seccion
    assert "Wilford" in rep and "no califica la seguridad" in rep
    from osgeo import ogr
    ds = ogr.Open(f"{tmp_path}/r/resultados.gpkg")
    ej = ds.GetLayerByName("rg_ejecuciones").GetNextFeature()
    assert ej["version_riesgogis"] and ej["naturaleza"] == "modelo" and "Wilford" in ej["referencias"]
