# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""GEM-15 (Google Research): elevación casi global a 15 m desde estéreo óptico submétrico.

- gem15_dtm: terreno desnudo (sin edificios ni vegetación).
- gem15_dsm: superficie (con edificios y vegetación; banda «dsm», media de la celda).

COG públicos en Google Cloud Storage, teselas de 1° en UTM local, alturas sobre el geoide
EGM96, licencia CC-BY 4.0 («This dataset is produced by Google»). Producto experimental:
los cuerpos de agua (+9 m), salares y superficies sin textura quedan sin dato; esos huecos se
rellenan con Copernicus GLO-30 (relleno=True) y el reporte informa qué porcentaje se rellenó.
"""
import math
import os

import numpy as np

from . import adaptador
from ..grilla import leer_en_grilla, mosaico
from ..modelo import Capa, Metadato
from ..red import http_json

RAIZ = os.environ.get("RIESGOGIS_GEM15_RAIZ",
                      "https://storage.googleapis.com/climate-and-sustainability/gem-15")
FICHA = ("https://developers.google.com/earth-engine/datasets/catalog/"
         "projects_climate-and-sustainability_assets_gem-15_v1")
ATRIBUCION = "This dataset is produced by Google"


def _s(v):
    return f"m{abs(v)}" if v < 0 else f"{v}"


def celda(oeste, sur):
    """Identificador de la tesela de 1° cuya esquina suroeste es (oeste, sur): wm72sm34."""
    return f"w{_s(oeste)}s{_s(sur)}"


def grupo(oeste, sur):
    """Bloque de 10° que contiene la tesela: m40_m80 (latitud, longitud)."""
    gs, gw = math.floor(sur / 10) * 10, math.floor(oeste / 10) * 10
    f = lambda v: f"m{abs(v)}" if v < 0 else f"p{v}"     # noqa: E731
    return f"{f(gs)}_{f(gw)}"


def teselas(aoi_ll):
    """(grupo, celda) de todas las teselas de 1° que tocan el área."""
    lo0, la0, lo1, la1 = aoi_ll
    out = []
    for s in range(math.floor(la0), math.floor(la1 - 1e-9) + 1):
        for w in range(math.floor(lo0), math.floor(lo1 - 1e-9) + 1):
            if -61 <= s < 84:
                out.append((grupo(w, s), celda(w, s)))
    return out


def _leer_json(url):
    if url.startswith(("http://", "https://")):
        return http_json(url, reintentos=2)
    import json
    with open(url, encoding="utf-8") as fh:
        return json.load(fh)


def _href(raiz, g, c, producto):
    """URL del COG; se lee el ítem STAC para confirmar que la tesela existe."""
    item = f"{raiz}/stac/gem-15/{g}/{c}/{c}.json"
    try:
        it = _leer_json(item)
    except Exception:                       # 404 o sin red: la tesela no está publicada
        return None
    href = it.get("assets", {}).get(producto, {}).get("href")
    if href and not href.startswith(("http", "/")) and not os.path.isabs(href):
        href = f"{raiz}/{g}/{c}/{producto}/zall/mosaic.tif"
    return href


def _gem15(ctx, nombre, producto, relleno=True, mar_bajo=0.5):
    raiz = RAIZ
    arrs, usadas, faltan = [], [], []
    for g, c in teselas(ctx.aoi_ll):
        href = _href(raiz, g, c, producto)
        if href is None:
            faltan.append(c)
            continue
        ctx.log(f"  GEM-15 {producto.upper()} tesela {c}")
        try:
            arrs.append(leer_en_grilla(href, ctx.grilla, "bilinear", banda=1))
            usadas.append(c)
        except Exception as e:
            ctx.log(f"  no se pudo leer {c}: {e}")
            faltan.append(c)
        ctx.verificar_cancelacion()
    dem = mosaico(arrs) if arrs else np.full(ctx.grilla.forma, np.nan, "float32")
    huecos = np.isnan(dem)
    rellenado = 0.0
    if huecos.any() and relleno:
        from .remotos import copernicus_dem
        try:
            cop = copernicus_dem(ctx, nombre, None, mar_bajo=None).datos
            dem = np.where(huecos, cop, dem).astype("float32")
            rellenado = float(huecos.mean() * 100)
        except Exception as e:
            ctx.aviso(f"GEM-15: no se pudieron rellenar los huecos con Copernicus ({e}).")
    if mar_bajo is not None:
        dem[dem <= mar_bajo] = np.nan        # mar y cuerpos de agua costeros (igual que Copernicus)
    if not usadas:
        if not relleno or rellenado == 0:
            raise RuntimeError("GEM-15 no tiene teselas para el área (cobertura 60°S-84°N; sin Rusia, "
                               "China, Mongolia ni Groenlandia) o no hay acceso a storage.googleapis.com.")
        ctx.aviso("GEM-15 no tiene datos para el área: se usó Copernicus GLO-30 completo.")
    elif rellenado >= 1:
        ctx.aviso(f"GEM-15: {rellenado:.1f} % del área sin dato (agua, salares o superficies sin "
                  "textura) se rellenó con Copernicus GLO-30.")
    titulo = ("Terreno desnudo GEM-15 (DTM, 15 m)" if producto == "dtm"
              else "Modelo de superficie GEM-15 (DSM, 15 m)")
    meta = Metadato(
        nombre=nombre, categoria="base", tipo="raster", titulo=titulo,
        fuente=f"GEM-15 v1 (Google Research), teselas {', '.join(usadas) or 'ninguna'}"
               + (f"; relleno Copernicus GLO-30 en {rellenado:.1f} %" if rellenado else ""),
        url=FICHA, fecha_dato="imágenes estéreo hasta 2024", resolucion_m=15, unidad="m",
        licencia=f"CC-BY 4.0 — {ATRIBUCION}", confianza="media",
        descripcion=("Experimental. Alturas sobre EGM96. " +
                     ("Sin edificios ni vegetación (modelo de aprendizaje profundo); menos fiable bajo "
                      "bosque denso. " if producto == "dtm" else "Incluye edificios y vegetación. ") +
                     "Sesgos regionales de algunos metros frente a lidar: contraste con puntos de "
                     "control si necesita cotas absolutas."))
    return Capa(meta, datos=dem)


@adaptador("gem15_dtm", "raster", "GEM-15 terreno desnudo (Google, 15 m)", remoto=True)
def gem15_dtm(ctx, nombre, insumo, relleno=True, mar_bajo=0.5, **_):
    return _gem15(ctx, nombre, "dtm", relleno=relleno, mar_bajo=mar_bajo)


@adaptador("gem15_dsm", "raster", "GEM-15 superficie (Google, 15 m)", remoto=True)
def gem15_dsm(ctx, nombre, insumo, relleno=True, mar_bajo=0.5, **_):
    return _gem15(ctx, nombre, "dsm", relleno=relleno, mar_bajo=mar_bajo)
