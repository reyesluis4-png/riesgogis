# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: resumen multiamenaza por manzana y ficha comunal.

No calcula amenazas: junta los resultados de otras órdenes de RiesgoGIS (o rásters
equivalentes) y los lleva a cada manzana del Censo con su población. Cada amenaza se
expresa en tres niveles (1 baja, 2 media, 3 alta); el nivel de la manzana es el más alto
que cubre al menos el porcentaje indicado de su superficie. El índice multiamenaza es la
suma de niveles (0 a 3 por amenaza)."""
import os

import numpy as np
from osgeo import ogr

from . import Motor, registrar
from ..contexto import Insumo
from ..modelo import Parametro, Resultado
from ..poblacion import CAMPOS, NOMBRES, fracciones, manzanas_en_grilla

AMENAZAS = {
    "tsunami": ("Tsunami", "exposicion_tsunami.tif de «Tsunami (cota)»: clases 1-3 y 4 = carta oficial"),
    "inundacion": ("Inundación fluvial", "susceptibilidad_inundacion.tif de «Inundación fluvial (HAND)», "
                                         "o inundacion_observada.tif del radar"),
    "aluvion": ("Aluvión", "zona_impacto_*.tif de «Aluvión post-incendio» o prob_max_pronostico.tif del pronóstico"),
    "incendio": ("Incendio", "distancia_combustible_alto.tif (recomendado) o peligro_incendio.tif de «Incendio en "
                             "interfaz», o llegada_fuego.tif de «Propagación»"),
}
NIVEL_TXT = {0: "—", 1: "Baja", 2: "Media", 3: "Alta"}


def niveles(arr, nombre_archivo):
    """Convierte un resultado de RiesgoGIS a niveles 0-3 según el tipo de archivo."""
    n = os.path.basename(str(nombre_archivo or "")).lower()
    a = np.asarray(arr, float)
    out = np.zeros(a.shape, "uint8")
    ok = np.isfinite(a)
    if "llegada_fuego" in n:                 # minutos desde la ignición
        out[ok & (a <= 360)] = 2
        out[ok & (a <= 180)] = 3
        out[ok & (a > 360)] = 1
    elif "prob" in n:                        # probabilidad 0-1
        out[ok & (a > 0.05)] = 1
        out[ok & (a >= 0.25)] = 2
        out[ok & (a >= 0.5)] = 3
    elif "distancia_combustible" in n:       # metros al combustible de peligro alto (interfaz)
        out[ok & (a <= 400)] = 1
        out[ok & (a <= 100)] = 2
        out[ok & (a <= 30)] = 3
    elif "peligro_incendio" in n:            # 1 baja (urbano, agrícola) … 4 muy alta
        out[ok & (a >= 2)] = 1
        out[ok & (a >= 3)] = 2
        out[ok & (a >= 4)] = 3
    elif "zona_impacto" in n or "inundacion_observada" in n or "peligro_oficial" in n:
        out[ok & (a > 0)] = 3                # presencia = nivel alto
    else:                                    # clases 1-3 (4 = oficial o «muy alta» => alta)
        out[ok & (a >= 1)] = np.clip(a[ok & (a >= 1)], 1, 3).astype("uint8")
    return out


@registrar
class Multiamenaza(Motor):
    id = "multiamenaza_manzanas"
    titulo = "Resumen multiamenaza por manzana"
    naturaleza = "agregacion"
    referencias = [
        'Marco de Sendai para la Reducción del Riesgo de Desastres 2015–2030 (UNDRR): amenaza, exposición y vulnerabilidad.',
        'Población por manzana del Censo 2024 (INE). Hereda los supuestos de cada resultado de amenaza que agrega.',
    ]
    grupo = "Análisis integrado y respuesta"
    descripcion = ("Junta los resultados de tsunami, inundación, aluvión e incendio en cada manzana con su "
                   "población (Censo 2024): nivel de cada amenaza, índice multiamenaza, ranking de manzanas "
                   "prioritarias y ficha comunal con personas, mayores de 60 y viviendas por amenaza.")
    insumos = [Insumo("poblacion", "Manzanas con población (Censo 2024, INE)", "exposicion", "vector", None,
                      ayuda="Capa de manzanas con el campo n_per (u otro campo de población reconocido).")] + [
        Insumo(k, f"{t}: resultado de RiesgoGIS (opcional)", "amenaza", "raster", None, requerido=False,
               ayuda=a, opciones_fijas=dict(remuestreo="near"))
        for k, (t, a) in AMENAZAS.items()]
    parametros = [
        Parametro("area_minima_pct", "Superficie mínima de la manzana para asignar un nivel (%)", "float",
                  10.0, 0.0, 100.0),
        Parametro("ranking", "Manzanas en el ranking del reporte", "int", 20, 5, 200),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        cap_p = ctx.obtener("poblacion")
        regs, idx, campos = manzanas_en_grilla(cap_p, g, ctx.params.get("campo_poblacion"))
        if not regs:
            raise RuntimeError("No hay manzanas en el área de estudio.")
        claves = [c for c in CAMPOS if c in campos]
        presentes = {}
        for k in AMENAZAS:
            cap = ctx.obtener_opcional(k)
            if cap is None or cap.datos is None:
                continue
            presentes[k] = niveles(cap.datos, cap.meta.url or cap.meta.titulo)
        if not presentes:
            raise ValueError("Indique al menos un resultado de amenaza (tsunami, inundación, aluvión o incendio).")
        ctx.progreso(40)
        umbral = float(P["area_minima_pct"]) / 100.0
        nivel = {}
        for k, arr in presentes.items():
            nv = np.zeros(len(regs), "uint8")
            for lv in (1, 2, 3):
                fr = fracciones(regs, idx, arr >= lv, g)
                nv[fr >= max(umbral, 1e-9)] = lv
            nivel[k] = nv
        indice = sum(nivel.values()).astype(int)
        n_alta = sum((v == 3).astype(int) for v in nivel.values())
        n_alguna = sum((v >= 1).astype(int) for v in nivel.values())
        # prioridad: índice ponderado por las personas de la manzana (sin población no se prioriza)
        puntaje = np.array([indice[i] * regs[i]["personas"] for i in range(len(regs))], float)
        orden = sorted(range(len(regs)), key=lambda i: (-puntaje[i], -indice[i], -n_alta[i]))
        rank = {i: r + 1 for r, i in enumerate(o for o in orden if puntaje[o] > 0)}
        recs = []
        for i, r in enumerate(regs):
            rec = dict(cod_manzana=r["cod"], **{c: r[c] for c in claves})
            for k in AMENAZAS:
                if k in nivel:
                    rec[f"nivel_{k}"] = int(nivel[k][i])
            rec.update(indice=int(indice[i]), amenazas_altas=int(n_alta[i]), amenazas=int(n_alguna[i]),
                       puntaje=round(float(puntaje[i]), 1),
                       ranking=rank.get(i), geometria=r["geom"])
            recs.append(rec)
        salida.vector("multiamenaza", recs, "Índice multiamenaza por manzana", ogr.wkbMultiPolygon,
                      categoria="resultado",
                      descripcion="Nivel de cada amenaza (0-3), índice (suma) y ranking por manzana")
        ctx.progreso(80)
        # ---------------- ficha comunal
        ficha = {}
        for k, nv in nivel.items():
            ficha[AMENAZAS[k][0]] = {NIVEL_TXT[lv]: dict(manzanas=int((nv == lv).sum()),
                                                        **{c: int(sum(r[c] for r, x in zip(regs, nv) if x == lv))
                                                           for c in claves}) for lv in (3, 2, 1)}
        mult = {}
        for m in (1, 2, 3):
            sel = n_alguna >= m
            mult[f"{m}+"] = dict(manzanas=int(sel.sum()), **{c: int(sum(r[c] for r, s in zip(regs, sel) if s))
                                                            for c in claves})
        total = {c: int(sum(r[c] for r in regs)) for c in claves}
        top = [dict(ranking=rank[i], cod_manzana=regs[i]["cod"], indice=int(indice[i]),
                    **{AMENAZAS[k][0]: NIVEL_TXT[int(nivel[k][i])] for k in nivel},
                    **{c: int(regs[i][c]) for c in claves})
               for i in orden[: int(P["ranking"])] if puntaje[i] > 0]
        resumen = dict(manzanas=len(regs), amenazas=[AMENAZAS[k][0] for k in nivel], total=total,
                       por_amenaza=ficha, multiples=mult, ranking=top)
        avisos = ctx.avisos + [
            "Los niveles provienen de otras órdenes, cada una con sus propios supuestos y fechas: revise sus "
            "reportes. Un nivel «Alta» de aluvión o tsunami no es comparable en frecuencia con uno de incendio.",
            "La población se reparte de forma pareja dentro de cada manzana (Censo 2024: residentes)."]
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        res.reporte_md = self._reporte(resumen, claves, nivel, P, avisos)
        return res

    def _reporte(self, s, claves, nivel, P, avisos):
        fmt = lambda x: f"{x:,}".replace(",", ".")   # noqa: E731
        L = [f"# {self.titulo}", "",
             f"- Manzanas analizadas: {fmt(s['manzanas'])}; amenazas incluidas: {', '.join(s['amenazas'])}",
             "- Población total: " + "; ".join(f"{NOMBRES[c]} {fmt(s['total'][c])}" for c in claves),
             f"- Nivel de una manzana: el más alto que cubre al menos {P['area_minima_pct']:g} % de su superficie.",
             "", "## Ficha comunal: población por amenaza y nivel", "",
             "| Amenaza | Nivel | Manzanas | " + " | ".join(NOMBRES[c] for c in claves) + " |",
             "|---|---|---|" + "---|" * len(claves)]
        for a, d in s["por_amenaza"].items():
            for lv, x in d.items():
                L.append(f"| {a} | {lv} | {fmt(x['manzanas'])} | " + " | ".join(fmt(x[c]) for c in claves) + " |")
        L += ["", "## Manzanas con varias amenazas", "",
              "| Amenazas (cualquier nivel) | Manzanas | " + " | ".join(NOMBRES[c] for c in claves) + " |",
              "|---|---|" + "---|" * len(claves)]
        for m, x in s["multiples"].items():
            L.append(f"| {m} | {fmt(x['manzanas'])} | " + " | ".join(fmt(x[c]) for c in claves) + " |")
        nombres_a = [a for a in s["amenazas"]]
        L += ["", f"## Manzanas prioritarias (las {len(s['ranking'])} de mayor índice × personas)", "",
              "| # | Manzana | Índice | " + " | ".join(nombres_a) + " | " + " | ".join(NOMBRES[c] for c in claves) + " |",
              "|---|---|---|" + "---|" * (len(nombres_a) + len(claves))]
        for r in s["ranking"]:
            L.append(f"| {r['ranking']} | {r['cod_manzana']} | {r['indice']} | " +
                     " | ".join(r[a] for a in nombres_a) + " | " + " | ".join(fmt(r[c]) for c in claves) + " |")
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos]
        L += ["", f"> {self.advertencia}"]
        return "\n".join(L)
