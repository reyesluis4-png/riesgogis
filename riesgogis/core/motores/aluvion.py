# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: susceptibilidad a aluviones (flujos de detritos) post-incendio.

- Severidad: dNBR (Key & Benson 2006).
- Probabilidad por cuenca: modelo logístico M1 del USGS (Staley et al. 2017)
      logit = -3,63 + 0,41·X1·R15 + 0,67·X2·R15 + 0,70·KF·R15
  X1: proporción de la cuenca quemada con severidad moderada/alta y pendiente >= 23°
  X2: dNBR medio de la cuenca; KF: erodabilidad del suelo; R15: lluvia en 15 min (mm)
- Propensión morfométrica: índice de Melton (Wilford et al. 2004).
- Zona de impacto: HAND bajo cauces peligrosos + abanico en la salida de cada quebrada.
"""
import math

import numpy as np
from osgeo import ogr

from . import Motor, registrar
from ..contexto import Insumo
from ..grilla import rasterizar
from ..hidrologia import acumular, hand_y_drenaje, pendiente_grados, segmentos_cauce
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion

DNBR_MOD = 0.27
PENDIENTE_M1 = 23.0


def prob_m1(x1, x2, kf, r15):
    logit = -3.63 + 0.41 * x1 * r15 + 0.67 * x2 * r15 + 0.70 * kf * r15
    return 1.0 / (1.0 + np.exp(-logit))


def clase_melton(m):
    if not np.isfinite(m):
        return ""
    return "flujo_detritos" if m > 0.6 else ("crecida_detritos" if m >= 0.3 else "crecida")



def preparar_cuencas(ctx, P):
    """Preproceso común (modelo estático y pronóstico): DEM, dNBR, red D8, variables
    M1 por cuenca (X1, X2), Melton, cauces, HAND y fracción quemada de cada cuenca."""
    g = ctx.grilla
    dem = ctx.obtener("dem").datos
    ctx.progreso(15)
    dnbr = ctx.obtener("dnbr").datos.copy()
    dnbr[np.isnan(dem)] = np.nan
    ctx.progreso(35)
    red = ctx.red_hidrica()
    ctx.progreso(55)
    pend = pendiente_grados(dem, g.res)
    dn = np.clip(np.nan_to_num(dnbr.ravel(), nan=0.0), -0.5, 1.5)
    quem_emp = ((dn >= DNBR_MOD) & (pend.ravel() >= PENDIENTE_M1)).astype(float)
    quem = (dn >= 0.10).astype(float)
    area0 = np.where(np.isfinite(red.lleno.ravel()), red.area_celda, 0.0)
    acc = acumular(red.orden, red.abajo, sumas={"qe": quem_emp * area0, "dn": dn * area0,
                                                "q": quem * area0})
    with np.errstate(invalid="ignore", divide="ignore"):
        x1 = acc["qe"] / red.area_m2
        x2 = acc["dn"] / red.area_m2
        frac_quemada = acc["q"] / red.area_m2
    cauce = red.cauces(P["area_cauce_km2"])
    hand, dren = hand_y_drenaje(red.orden, red.abajo, cauce, dem)
    ctx.progreso(65)
    return dict(dem=dem, dnbr=dnbr, red=red, x1=x1, x2=x2, frac_quemada=frac_quemada,
                melton=red.melton(), area_km2=red.area_km2, cauce=cauce, hand=hand, dren=dren)


def zona_impacto(p, prep, P, g):
    """Celdas bajo cauces peligrosos (HAND) + abanicos en la salida de cada quebrada.
    p: probabilidad plana por celda (0 donde no aplica). Devuelve (máscara 2D, n salidas)."""
    dem, red, hand, dren, cauce = prep["dem"], prep["red"], prep["hand"], prep["dren"], prep["cauce"]
    ok = dren >= 0
    peligroso = cauce & (p >= P["p_umbral"]) & (np.nan_to_num(prep["melton"]) >= 0.3)
    z = np.zeros(dem.size, bool)
    z[ok] = (hand[ok] <= P["hand_max_m"]) & peligroso[dren[ok]]
    z = z.reshape(g.forma)
    ab = red.abajo
    exits = np.nonzero(peligroso & ((ab < 0) | ~peligroso[np.maximum(ab, 0)]))[0]
    R = int(math.ceil(P["radio_abanico_m"] / g.res))
    if R > 0 and len(exits):
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
        disco = (yy ** 2 + xx ** 2) * g.res ** 2 <= P["radio_abanico_m"] ** 2
        for e in exits.tolist():
            rr, cc = divmod(e, g.ancho)
            r0, r1 = max(rr - R, 0), min(rr + R + 1, g.alto)
            c0, c1 = max(cc - R, 0), min(cc + R + 1, g.ancho)
            sub = dem[r0:r1, c0:c1]
            dsk = disco[r0 - rr + R:r1 - rr + R, c0 - cc + R:c1 - cc + R]
            with np.errstate(invalid="ignore"):
                z[r0:r1, c0:c1] |= dsk & (sub <= dem[rr, cc] + 3.0)
    return z, int(len(exits))


@registrar
class AluvionPostIncendio(Motor):
    id = "aluvion_postincendio"
    titulo = "Aluvión post-incendio (USGS M1 + Melton)"
    naturaleza = "modelo"
    referencias = [
        'Staley, D.M. et al. (2017). Prediction of spatially explicit rainfall intensity–duration thresholds for post-fire debris-flow generation in the western United States. Geomorphology 278: 149–162 (modelo M1).',
        'Key, C.H. y Benson, N.C. (2006). Landscape Assessment: Sampling and analysis methods. USDA Forest Service, RMRS-GTR-164-CD (dNBR).',
        'Wilford, D.J. et al. (2004). Recognition of debris flow, debris flood and flood hazard through watershed morphometrics. Landslides 1: 61–66 (índice de Melton).',
        'Nobre, A.D. et al. (2011). Height Above the Nearest Drainage – a hydrologically relevant new terrain model. Journal of Hydrology 404: 13–29 (zona de impacto por HAND).',
        'Coeficientes del modelo M1 calibrados en el oeste de EE. UU.; su uso en Chile no está calibrado localmente.',
    ]
    grupo = "Aluviones e inundaciones"
    descripcion = ("Probabilidad de flujo de detritos por quebrada tras un incendio, para "
                   "escenarios de lluvia de 15 minutos, y zona de impacto aguas abajo.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem",
               ayuda="Vacío = Copernicus GLO-30. Use LiDAR o DEM local si lo tiene."),
        Insumo("dnbr", "Severidad del incendio (dNBR)", "amenaza", "raster", "sentinel2_dnbr",
               ayuda="Vacío = Sentinel-2 con las fechas pre/post indicadas.",
               opciones_defecto=dict(pre="2023-12-01/2024-02-01", post="2024-02-06/2024-04-15"),
               opciones_titulos=dict(pre="Fechas ANTES del incendio (AAAA-MM-DD/AAAA-MM-DD)",
                                     post="Fechas DESPUÉS del incendio (AAAA-MM-DD/AAAA-MM-DD)")),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False, ayuda="Vacío = huellas de edificios Microsoft + equipamiento OSM "
               "(si no hay acceso, OSM). Use catastro municipal si lo tiene."),
        Insumo("agua", "Lagos y embalses (se excluyen de la red de drenaje)", "base", "vector",
               "osm_agua", requerido=False, ayuda="Vacío = OpenStreetMap."),
        Insumo("oficial", "Peligro de remoción en masa oficial (comparación)", "amenaza", "vector",
               "sernageomin_peligros", requerido=False, opciones_fijas={"tipo": "remocion"},
               ayuda="Vacío = cartografía de SERNAGEOMIN que cubra el área, si existe."),
    ]
    parametros = [
        Parametro("lluvias_r15", "Escenarios de lluvia (mm en 15 min)", "lista_float", [4.0, 8.0, 12.0],
                  ayuda="Separados por coma. 4 mm/15 min ≈ 16 mm/h."),
        Parametro("kf", "Erodabilidad del suelo KF", "float", 0.25, 0.0, 1.0,
                  ayuda="Supuesto si no hay dato de suelos (CIREN)."),
        Parametro("area_cauce_km2", "Área mínima de cuenca para cauce (km²)", "float", 0.05, 0.005, 5),
        Parametro("area_max_km2", "Área máxima de validez del modelo (km²)", "float", 8.0, 0.5, 100),
        Parametro("p_umbral", "Probabilidad para declarar cauce peligroso", "float", 0.5, 0.05, 0.99),
        Parametro("hand_max_m", "Altura máxima sobre el cauce (HAND, m)", "float", 5.0, 0.5, 30),
        Parametro("radio_abanico_m", "Radio del abanico de descarga (m)", "float", 200.0, 0, 2000),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        r15s = [float(x) for x in P["lluvias_r15"]]
        prep = preparar_cuencas(ctx, P)
        dem, dnbr, red = prep["dem"], prep["dnbr"], prep["red"]
        x1, x2, melton, area_km2 = prep["x1"], prep["x2"], prep["melton"], prep["area_km2"]
        cauce, hand = prep["cauce"], prep["hand"]
        ctx.log("Modelo M1 USGS y zonas de impacto por escenario")
        probs, zonas, salidas_q = {}, {}, {}
        for r in r15s:
            p = prob_m1(x1, x2, P["kf"], r)
            p[~cauce | (area_km2 > P["area_max_km2"])] = np.nan
            probs[r] = p
            zonas[r], salidas_q[r] = zona_impacto(np.nan_to_num(p, nan=0.0), prep, P, g)
            ctx.verificar_cancelacion()
        ctx.progreso(80)

        # ---------------------------------------------------- rasters
        sev = np.zeros(g.forma, "uint8")
        for k, t in enumerate((0.10, 0.27, 0.44, 0.66), start=1):
            sev[dnbr >= t] = k
        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("dnbr", dnbr, "dNBR", "", "dnbr", categoria="amenaza")
        salida.raster("severidad_incendio", sev, "Severidad del incendio (Key & Benson)",
                      "clase", "severidad", "uint8", 0, categoria="amenaza")
        salida.raster("hand", hand, "Altura sobre el cauce (HAND)", "m", "hand", categoria="amenaza")
        for r in r15s:
            et = f"{r:g}".replace(".", "_")
            salida.raster(f"prob_aluvion_r15_{et}mm", probs[r],
                          f"Probabilidad de flujo de detritos ({r:g} mm/15 min)", "probabilidad",
                          "probabilidad", descripcion="Modelo M1 USGS (Staley et al. 2017)")
            salida.raster(f"zona_impacto_r15_{et}mm", zonas[r].astype("uint8"),
                          f"Zona de impacto ({r:g} mm/15 min)", "", "zona", "uint8", 0)

        # ---------------------------------------------------- tramos de cauce
        regs = []
        for sid, (camino, sal) in enumerate(segmentos_cauce(cauce, red.abajo)):
            ln = ogr.Geometry(ogr.wkbLineString)
            for i in camino:
                ln.AddPoint_2D(*g.xy_centro(i))
            rec = dict(tramo=sid, area_km2=round(float(area_km2[sal]), 4),
                       desnivel_m=round(float(red.hmax[sal] - dem.ravel()[sal]), 1),
                       melton=round(float(melton[sal]), 3), clase_melton=clase_melton(melton[sal]),
                       prop_quemada_empinada=round(float(x1[sal]), 3),
                       dnbr_medio=round(float(x2[sal]), 3))
            for r in r15s:
                v = probs[r][sal]
                rec[f"p_r15_{r:g}".replace(".", "_")] = None if np.isnan(v) else round(float(v), 3)
            rec["geometria"] = ln
            regs.append(rec)
        salida.vector("cauces", regs, "Tramos de cauce con probabilidad de aluvión",
                      descripcion="Atributos de la cuenca aportante en la salida de cada tramo")
        ctx.progreso(88)

        # ---------------------------------------------------- exposición
        expo = None
        avisos = []
        oficial = None
        cap_of = ctx.obtener_opcional("oficial")
        if cap_of is not None:
            oficial = rasterizar(cap_of.ruta, g, cap_of.capa) & np.isfinite(dem)
            salida.raster("peligro_oficial", oficial.astype("uint8"), cap_of.meta.titulo, "",
                          "oficial", "uint8", 0, categoria="amenaza", confianza="alta",
                          descripcion=cap_of.meta.fuente)
        cap_exp = ctx.obtener_opcional("exposicion")
        zonas_exp = {f"r15_{r:g}".replace(".", "_"): zonas[r] for r in r15s}
        if oficial is not None:
            zonas_exp["oficial"] = oficial
        evaluar_poblacion(ctx, salida, zonas_exp,
                          {**{f"r15_{r:g}".replace(".", "_"): f"Zona de impacto con {r:g} mm en 15 min" for r in r15s},
                           "oficial": "Peligro oficial"})
        if cap_exp is not None:
            expo = evaluar_exposicion(ctx, salida, cap_exp, zonas_exp)
        else:
            avisos.append("Sin capa de exposición: no se contaron elementos expuestos.")

        # ---------------------------------------------------- resumen y reporte
        km2 = g.res ** 2 / 1e6
        fechas = ctx.cache.get("fechas_s2")
        resumen = dict(
            superficie_quemada_km2=round(float((dnbr >= 0.10).sum() * km2), 2),
            superficie_quemada_mod_alta_km2=round(float((dnbr >= DNBR_MOD).sum() * km2), 2),
            tramos=len(regs), fechas_sentinel2=fechas, escenarios={})
        for r in r15s:
            k = f"r15_{r:g}".replace(".", "_")
            col = f"p_r15_{r:g}".replace(".", "_")
            resumen["escenarios"][f"{r:g} mm/15 min"] = dict(
                tramos_peligrosos=sum(1 for x in regs if (x[col] or 0) >= P["p_umbral"]),
                salidas_quebrada=salidas_q[r],
                zona_impacto_km2=round(float(zonas[r].sum() * km2), 3),
                expuestos=(expo["por_zona"][k] if expo else None))
        if cap_exp is not None and cap_exp.meta.confianza == "baja":
            avisos.append(f"Exposición basada en '{cap_exp.meta.fuente}' (confianza baja): "
                          "los conteos son un mínimo.")
        avisos.append("Modelo M1 calibrado en EE.UU.; KF supuesto = %g." % P["kf"])
        if oficial is not None:
            cmp_ = {}
            for r in r15s:
                z = zonas[r]
                inter = float((z & oficial).sum())
                cmp_[f"{r:g} mm/15 min"] = dict(
                    zona_modelo_dentro_de_oficial_pct=round(100 * inter / max(z.sum(), 1), 1),
                    oficial_cubierto_por_modelo_pct=round(100 * inter / max(oficial.sum(), 1), 1))
            resumen["oficial"] = dict(superficie_km2=round(float(oficial.sum() * km2), 3),
                                      fuente=cap_of.meta.fuente, comparacion=cmp_,
                                      expuestos=(expo["por_zona"].get("oficial") if expo else None))
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        res.reporte_md = self._reporte(resumen, regs, r15s, P, avisos)
        return res

    def _reporte(self, s, regs, r15s, P, avisos):
        L = [f"# {self.titulo}", ""]
        if s.get("fechas_sentinel2"):
            L.append(f"- Sentinel-2: pre **{s['fechas_sentinel2'][0]}**, post **{s['fechas_sentinel2'][1]}**")
        L += [f"- Superficie quemada (dNBR ≥ 0,10): **{s['superficie_quemada_km2']} km²**; "
              f"moderada-alta: **{s['superficie_quemada_mod_alta_km2']} km²**",
              f"- Tramos de cauce: {s['tramos']} (cuenca ≥ {P['area_cauce_km2']} km²)", "",
              f"| Lluvia | Tramos con P ≥ {P['p_umbral']} | Salidas de quebrada | Zona de impacto km² | Expuestos |",
              "|---|---|---|---|---|"]
        for k, v in s["escenarios"].items():
            ex = ", ".join(f"{t}: {n}" for t, n in (v["expuestos"] or {}).items()) or "—"
            L.append(f"| {k} | {v['tramos_peligrosos']} | {v['salidas_quebrada']} | "
                     f"{v['zona_impacto_km2']} | {ex} |")
        mid = r15s[len(r15s) // 2]
        col = f"p_r15_{mid:g}".replace(".", "_")
        top = sorted((x for x in regs if x[col] is not None and x["area_km2"] >= 0.1),
                     key=lambda x: -x[col])[:15]
        L += ["", f"## Tramos más críticos ({mid:g} mm/15 min)", "",
              "| Tramo | Cuenca km² | Melton | Clase | % quemado empinado | dNBR medio | P |",
              "|---|---|---|---|---|---|---|"]
        for x in top:
            L.append(f"| {x['tramo']} | {x['area_km2']} | {x['melton']} | {x['clase_melton']} | "
                     f"{x['prop_quemada_empinada'] * 100:.0f}% | {x['dnbr_medio']} | {x[col]} |")
        if s.get("oficial"):
            o = s["oficial"]
            L += ["", "## Comparación con la cartografía oficial", "",
                  f"Fuente: {o['fuente']} — {o['superficie_km2']} km² de peligro en el área.", "",
                  "| Lluvia | % de la zona modelada dentro de la oficial | % de la oficial cubierta por el modelo |",
                  "|---|---|---|"]
            for k, v in o["comparacion"].items():
                L.append(f"| {k} | {v['zona_modelo_dentro_de_oficial_pct']} | {v['oficial_cubierto_por_modelo_pct']} |")
            if o.get("expuestos"):
                L.append("")
                L.append("Expuestos dentro de la zona oficial: " +
                         ", ".join(f"{t}: {n}" for t, n in o["expuestos"].items()))
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        return "\n".join(L)
