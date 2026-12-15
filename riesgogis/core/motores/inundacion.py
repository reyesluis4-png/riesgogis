# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: susceptibilidad a inundación fluvial por HAND (Height Above Nearest Drainage).

Clasifica cada celda según su altura sobre el cauce al que drena (Rennó et al. 2008;
Nobre et al. 2011). Si se entrega una zona inundable oficial (PRC, DOH, MINVU...),
esta se marca como clase 'Oficial' y prevalece sobre el modelo."""
import numpy as np
from osgeo import ogr

from . import Motor, registrar
from ..contexto import Insumo
from ..grilla import rasterizar
from ..hidrologia import hand_y_drenaje, segmentos_cauce
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion

CLASES = {1: "Baja", 2: "Media", 3: "Alta", 4: "Oficial"}


@registrar
class InundacionHAND(Motor):
    id = "inundacion_hand"
    titulo = "Inundación fluvial (HAND)"
    naturaleza = "modelo"
    referencias = [
        'Rennó, C.D. et al. (2008). HAND, a new terrain descriptor using SRTM-DEM. Remote Sensing of Environment 112: 3469–3481.',
        'Nobre, A.D. et al. (2011). Journal of Hydrology 404: 13–29.',
        "O'Callaghan y Mark (1984) para la red D8; Barnes et al. (2014) para el relleno de depresiones.",
        'La zona inundable oficial, cuando se entrega, prevalece sobre el modelo.',
    ]
    grupo = "Aluviones e inundaciones"
    descripcion = ("Susceptibilidad a desborde de ríos y esteros según la altura del terreno "
                   "sobre el cauce al que drena. Integra la zona inundable oficial si se entrega.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("oficial", "Zona inundable oficial", "amenaza", "vector", "sernageomin_peligros",
               requerido=False, opciones_fijas={"tipo": "inundacion"},
               ayuda="Vacío = SERNAGEOMIN si cubre el área. Use polígonos de PRC / DOH si los tiene."),
        Insumo("agua", "Lagos y embalses", "base", "vector", "osm_agua", requerido=False,
               ayuda="Vacío = OpenStreetMap. Se excluyen del análisis y su orilla actúa como cauce."),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False),
    ]
    parametros = [
        Parametro("area_cauce_km2", "Cuenca mínima para considerar río/estero (km²)", "float", 2.0, 0.1, 10000),
        Parametro("hand_alta_m", "HAND clase alta (m)", "float", 1.5, 0.1, 20),
        Parametro("hand_media_m", "HAND clase media (m)", "float", 4.0, 0.2, 30),
        Parametro("hand_baja_m", "HAND clase baja (m)", "float", 8.0, 0.5, 50),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        ctx.progreso(20)
        red = ctx.red_hidrica()
        ctx.progreso(55)
        cauce = red.cauces(P["area_cauce_km2"])
        agua = ctx.mascara_agua()
        if agua is not None and agua.any():
            from ..hidrologia import _dilatar
            orilla = _dilatar(agua) & ~agua & np.isfinite(dem)
            cauce = cauce | orilla.ravel()
        hand, dren = hand_y_drenaje(red.orden, red.abajo, cauce, dem)
        h = hand.reshape(g.forma)
        clase = np.zeros(g.forma, "uint8")
        with np.errstate(invalid="ignore"):
            clase[h <= P["hand_baja_m"]] = 1
            clase[h <= P["hand_media_m"]] = 2
            clase[h <= P["hand_alta_m"]] = 3
        avisos = []
        oficial = None
        cap = ctx.obtener_opcional("oficial")
        if cap is not None:
            oficial = rasterizar(cap.ruta, g, cap.capa) & np.isfinite(dem)
            clase[oficial] = 4
            ctx.log(f"Zona oficial integrada: {oficial.sum() * g.res ** 2 / 1e6:.2f} km²")
        else:
            avisos.append("Sin zona inundable oficial: resultado solo modelado.")
        clase[np.isnan(dem)] = 0
        if agua is not None:
            clase[agua] = 0
        ctx.progreso(75)

        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("hand", hand, "Altura sobre el cauce (HAND)", "m", "hand", categoria="amenaza")
        salida.raster("susceptibilidad_inundacion", clase, "Susceptibilidad a inundación fluvial",
                      "clase", "susceptibilidad", "uint8", 0)

        regs = []
        for sid, (camino, sal) in enumerate(segmentos_cauce(cauce, red.abajo)):
            ln = ogr.Geometry(ogr.wkbLineString)
            for i in camino:
                ln.AddPoint_2D(*g.xy_centro(i))
            regs.append(dict(tramo=sid, area_km2=round(float(red.area_km2[sal]), 3), geometria=ln))
        salida.vector("cauces", regs, "Red de drenaje (ríos y esteros)")
        ctx.progreso(85)

        zonas = {"alta": clase >= 3, "media_o_mas": clase >= 2}
        if oficial is not None:
            zonas["oficial"] = oficial
        evaluar_poblacion(ctx, salida, zonas, {"alta": "Susceptibilidad alta", "media_o_mas": "Media o más",
                                               "oficial": "Zona inundable oficial"})
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None:
            expo = evaluar_exposicion(ctx, salida, cap_exp, zonas)
        km2 = g.res ** 2 / 1e6
        resumen = dict(superficie_km2={CLASES[k]: round(float((clase == k).sum() * km2), 3)
                                       for k in CLASES},
                       tramos=len(regs), expuestos=expo["por_zona"] if expo else None)
        avisos.append("DEM de superficie (DSM) a 30 m: los terraplenes y edificios alteran HAND; "
                      "no representa caudales ni períodos de retorno.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "", "| Clase | Superficie km² |", "|---|---|"]
        L += [f"| {k} | {v} |" for k, v in resumen["superficie_km2"].items()]
        if expo:
            L += ["", "| Zona | Expuestos |", "|---|---|"]
            L += [f"| {z} | " + (", ".join(f"{t}: {n}" for t, n in c.items()) or "0") + " |"
                  for z, c in expo["por_zona"].items()]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
