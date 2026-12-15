# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: exposición a tsunami por cota y distancia a la costa ("bañera" conectada).

Las celdas bajo la cota de referencia, conectadas al mar por terreno también bajo esa
cota y dentro de una distancia máxima de la costa, se clasifican en tres franjas.
La cota de 30 m s.n.m. es la referencia usada en Chile para líneas de seguridad en
ausencia de carta de inundación. Si se entrega la carta SHOA o la zona de evacuación
de SENAPRED, esta prevalece como clase 'Oficial'."""
import numpy as np

from . import Motor, registrar
from ..contexto import Insumo
from ..grilla import proximidad_m, rasterizar
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion

CLASES = {1: "Baja", 2: "Media", 3: "Alta", 4: "Oficial"}


def _conectadas(mascara, semilla):
    """Componentes de `mascara` que tocan `semilla` (8-vecinos)."""
    try:
        from scipy.ndimage import label
        lab, _ = label(mascara | semilla, structure=np.ones((3, 3), bool))
        ids = np.unique(lab[semilla])
        return np.isin(lab, ids[ids > 0]) & mascara
    except ImportError:                      # sin scipy: inundación iterativa
        act = semilla.copy()
        while True:
            p = np.pad(act, 1)
            h, w = act.shape
            nuevo = act.copy()
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nuevo |= p[1 + dr:1 + dr + h, 1 + dc:1 + dc + w]
            nuevo &= (mascara | semilla)
            if (nuevo == act).all():
                return act & mascara
            act = nuevo


@registrar
class TsunamiCota(Motor):
    id = "tsunami_cota"
    titulo = "Tsunami (cota y distancia a la costa)"
    naturaleza = "modelo"
    referencias = [
        'Criterio de cota y conectividad con el mar («bañera»), sin modelación hidrodinámica: no representa la altura real de las olas ni su llegada.',
        'La Carta de Inundación por Tsunami del SHOA o la zona de evacuación oficial, cuando se entregan, prevalecen sobre el modelo.',
    ]
    grupo = "Tsunamis"
    descripcion = ("Primer filtro de exposición a tsunami: terreno bajo la cota de referencia, "
                   "conectado al mar y cerca de la costa. Integra la carta oficial si se entrega.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación (con mar como sin-dato)", "base", "raster",
               "copernicus_dem"),
        Insumo("oficial", "Carta de inundación por tsunami SHOA", "amenaza", "vector",
               "shoa_tsunami", requerido=False,
               ayuda="Vacío = cartas SHOA publicadas por BCN-SIIT. Puede usar la zona de evacuación SENAPRED."),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False),
    ]
    parametros = [
        Parametro("cota_alta_m", "Cota franja alta (m s.n.m.)", "float", 10.0, 1, 100),
        Parametro("cota_media_m", "Cota franja media (m s.n.m.)", "float", 20.0, 1, 100),
        Parametro("cota_max_m", "Cota de referencia / línea de seguridad (m s.n.m.)", "float", 30.0, 1, 100),
        Parametro("distancia_max_km", "Distancia máxima a la costa (km)", "float", 5.0, 0.1, 50),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        ctx.progreso(30)
        mar = np.isnan(dem)
        avisos = []
        clase = np.zeros(g.forma, "uint8")
        dist = np.full(g.forma, np.nan, "float32")
        if not mar.any():
            avisos.append("El área no contiene mar (celdas sin dato del DEM): no se evalúa "
                          "el modelo de cota.")
        else:
            dist = proximidad_m(mar, g)
            ctx.progreso(50)
            with np.errstate(invalid="ignore"):
                bajo = (dem <= P["cota_max_m"]) & (dist <= P["distancia_max_km"] * 1000)
            con = _conectadas(bajo, mar)
            with np.errstate(invalid="ignore"):
                clase[con] = 1
                clase[con & (dem <= P["cota_media_m"])] = 2
                clase[con & (dem <= P["cota_alta_m"])] = 3
        oficial = None
        cap = ctx.obtener_opcional("oficial")
        if cap is not None:
            oficial = rasterizar(cap.ruta, g, cap.capa) & ~mar
            clase[oficial] = 4
        else:
            avisos.append("Sin carta oficial SHOA/SENAPRED: resultado solo modelado (bañera).")
        ctx.progreso(70)
        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("distancia_costa", dist, "Distancia a la costa", "m", None, categoria="amenaza")
        salida.raster("exposicion_tsunami", clase, "Exposición a tsunami por cota",
                      "clase", "susceptibilidad", "uint8", 0)
        zonas = {"alta": clase >= 3, "cualquiera": clase >= 1}
        if oficial is not None:
            zonas["oficial"] = oficial
        evaluar_poblacion(ctx, salida, zonas, {"alta": "Exposición alta (cota baja)", "cualquiera": "Cualquier clase",
                                               "oficial": "Carta de inundación SHOA"})
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None:
            expo = evaluar_exposicion(ctx, salida, cap_exp, zonas)
        km2 = g.res ** 2 / 1e6
        resumen = dict(superficie_km2={CLASES[k]: round(float((clase == k).sum() * km2), 3)
                                       for k in CLASES},
                       expuestos=expo["por_zona"] if expo else None)
        avisos.append("Modelo estático: no considera run-up, batimetría ni rugosidad. "
                      "La carta SHOA siempre prevalece.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "", "| Franja | Superficie km² |", "|---|---|"]
        L += [f"| {k} | {v} |" for k, v in resumen["superficie_km2"].items()]
        if expo:
            L += ["", "| Zona | Expuestos |", "|---|---|"]
            L += [f"| {z} | " + (", ".join(f"{t}: {n}" for t, n in c.items()) or "0") + " |"
                  for z, c in expo["por_zona"].items()]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
