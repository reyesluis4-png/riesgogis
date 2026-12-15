# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: inundación OBSERVADA con radar (Sentinel-1 u otro SAR del usuario).

Detección de cambios en retrodispersión (dB): el agua lisa refleja la señal lejos del
satélite y se ve oscura. Una celda se marca inundada si
  - en el evento queda bajo el umbral de agua (Otsu automático acotado, o fijo), y
  - se oscurece al menos `umbral_cambio_db` respecto de la referencia seca,
  - no es agua permanente (OSM o ya oscura en la referencia),
  - la pendiente es baja y la altura sobre el cauce (HAND) es moderada
    (exclusiones usuales para eliminar sombras de radar y falsos positivos en laderas).
Luego se limpia el ruido (apertura morfológica y tamaño mínimo de mancha).

El resultado se compara con las clases del modelo de inundación HAND (validación) y se
cruza con la exposición. Limitaciones: es una foto del instante de la pasada; en zonas
urbanas el agua puede AUMENTAR la señal (doble rebote) y no detectarse; la vegetación
inundada tampoco se detecta bien en banda C."""
import numpy as np
from osgeo import gdal, ogr, osr

from . import Motor, registrar
from ..contexto import Insumo
from ..hidrologia import _dilatar, hand_y_drenaje, pendiente_grados
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion


def media_movil(arr, k):
    """Promedio k×k ignorando NaN (filtro de moteado simple, en potencia lineal)."""
    if k <= 1:
        return arr
    v = np.isfinite(arr)
    a = np.where(v, arr, 0.0)
    p = k // 2
    A = np.pad(a, p, mode="edge").cumsum(0).cumsum(1)
    V = np.pad(v.astype(float), p, mode="edge").cumsum(0).cumsum(1)
    A = np.pad(A, ((1, 0), (1, 0)))
    V = np.pad(V, ((1, 0), (1, 0)))
    h, w = arr.shape

    def caja(S):
        return S[k:k + h, k:k + w] - S[:h, k:k + w] - S[k:k + h, :w] + S[:h, :w]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = caja(A) / caja(V)
    out[~v] = np.nan
    return out


def filtrar_db(db, k):
    lin = 10 ** (db / 10.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return 10 * np.log10(media_movil(lin, k))


def otsu(valores, lo=-30.0, hi=5.0, bins=256):
    v = valores[np.isfinite(valores)]
    v = v[(v > lo) & (v < hi)]
    if v.size < 100:
        return None
    h, e = np.histogram(v, bins=bins, range=(lo, hi))
    c = (e[:-1] + e[1:]) / 2
    w0 = np.cumsum(h)
    w1 = w0[-1] - w0
    m0 = np.cumsum(h * c) / np.maximum(w0, 1)
    m1 = (np.sum(h * c) - np.cumsum(h * c)) / np.maximum(w1, 1)
    var = w0 * w1 * (m0 - m1) ** 2
    return float(c[int(np.argmax(var))])


def erosion(m):
    return ~_dilatar(~m)


def quitar_pequenas(m, min_celdas):
    if min_celdas <= 1 or not m.any():
        return m
    try:
        from scipy.ndimage import label
        lab, n = label(m, structure=np.ones((3, 3), bool))
        tam = np.bincount(lab.ravel())
        ok = tam >= min_celdas
        ok[0] = False
        return ok[lab]
    except ImportError:              # sin scipy: la apertura morfológica ya quita lo más fino
        return m


def poligonizar(mascara, grilla, ruta, capa):
    drv = gdal.GetDriverByName("MEM")
    src = drv.Create("", grilla.ancho, grilla.alto, 1, gdal.GDT_Byte)
    src.SetGeoTransform(grilla.geotransform)
    src.SetProjection(grilla.wkt)
    b = src.GetRasterBand(1)
    b.WriteArray(mascara.astype("uint8"))
    ds = ogr.GetDriverByName("GPKG").Open(ruta, 1) if __import__("os").path.exists(ruta) else \
        ogr.GetDriverByName("GPKG").CreateDataSource(ruta)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(grilla.epsg)
    lyr = ds.CreateLayer(capa, srs, ogr.wkbPolygon, options=["OVERWRITE=YES"])
    lyr.CreateField(ogr.FieldDefn("valor", ogr.OFTInteger))
    gdal.Polygonize(b, b, lyr, 0)
    lyr.CreateField(ogr.FieldDefn("area_ha", ogr.OFTReal))
    lyr.StartTransaction()
    n = 0
    for f in lyr:
        f.SetField("area_ha", round(f.GetGeometryRef().GetArea() / 1e4, 3))
        lyr.SetFeature(f)
        n += 1
    lyr.CommitTransaction()
    ds = None
    return n


def _a_db(arr):
    v = arr[np.isfinite(arr)]
    if v.size and np.nanmedian(v) > 0:          # potencia lineal -> dB
        with np.errstate(divide="ignore", invalid="ignore"):
            arr = 10 * np.log10(arr)
        arr[~np.isfinite(arr)] = np.nan
    return arr


@registrar
class InundacionObservada(Motor):
    id = "inundacion_observada"
    titulo = "Inundación observada con radar (Sentinel-1)"
    naturaleza = "observacion"
    referencias = [
        'Detección de cambios en retrodispersión de radar Sentinel-1 (RTC, Microsoft Planetary Computer) entre una fecha de evento y una de referencia.',
        'Otsu, N. (1979). A threshold selection method from gray-level histograms. IEEE Transactions on Systems, Man, and Cybernetics 9(1): 62–66 (umbral automático).',
        'Representa el instante de la pasada del satélite, no el máximo de la inundación.',
    ]
    grupo = "Aluviones e inundaciones"
    descripcion = ("Mapa del agua presente en el momento de la pasada del radar (de día, de noche y con "
                   "nubes), por comparación con imágenes previas secas de la misma órbita. Compara el "
                   "resultado con el modelo HAND y cuenta los elementos expuestos.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("sar", "Radar Sentinel-1 (evento y referencia)", "amenaza", "servicio", "sentinel1_rtc",
               opciones_defecto=dict(evento="", referencia="",
                                     polarizacion="VV"),
               opciones_titulos=dict(evento="Radar: fechas del EVENTO, obligatorio (AAAA-MM-DD/AAAA-MM-DD, ej. 2023-06-24/2023-06-27)",
                                     referencia="Radar: fechas de REFERENCIA seca, ANTES del evento "
                                                "(AAAA-MM-DD/AAAA-MM-DD; vacío = 4 meses previos)",
                                     polarizacion="Radar: polarización (VV recomendada, o VH)"),
               ayuda="Planetary Computer, gratuito. Se usa la misma órbita en evento y referencia."),
        Insumo("sar_evento", "Radar propio: imagen del EVENTO (opcional)", "amenaza", "raster", None,
               requerido=False, ayuda="GeoTIFF de otro proveedor SAR (dB o potencia lineal). "
               "Si se entrega junto con la referencia, reemplaza a Sentinel-1."),
        Insumo("sar_referencia", "Radar propio: imagen de REFERENCIA (opcional)", "amenaza", "raster", None,
               requerido=False),
        Insumo("agua", "Agua permanente (lagos, embalses)", "base", "vector", "osm_agua", requerido=False),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False),
    ]
    parametros = [
        Parametro("umbral_agua_db", "Umbral de agua en dB (0 = automático Otsu)", "float", 0.0, -30, 0),
        Parametro("umbral_permanente_db", "Umbral de agua permanente en la referencia (dB)", "float",
                  -20.0, -30, -10),
        Parametro("umbral_cambio_db", "Oscurecimiento mínimo respecto de la referencia (dB)", "float",
                  3.0, 0.5, 15),
        Parametro("pendiente_max", "Pendiente máxima (°)", "float", 5.0, 1, 30),
        Parametro("hand_max_m", "Altura máxima sobre el cauce, HAND (m)", "float", 15.0, 1, 100),
        Parametro("area_cauce_km2", "Cuenca mínima para cauce en HAND (km²)", "float", 2.0, 0.1, 10000),
        Parametro("filtro", "Ventana del filtro de moteado (celdas)", "int", 3, 1, 9),
        Parametro("min_celdas", "Tamaño mínimo de mancha inundada (celdas)", "int", 5, 1, 1000),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        valido = np.isfinite(dem)
        ctx.progreso(15)
        ev_l, ref_l = ctx.obtener_opcional("sar_evento"), ctx.obtener_opcional("sar_referencia")
        if ev_l is not None and ref_l is not None:
            evt, ref = _a_db(ev_l.datos.copy()), _a_db(ref_l.datos.copy())
            info = dict(fecha_evento=ev_l.meta.fecha_dato or "evento", fechas_referencia=[ref_l.meta.fecha_dato],
                        orbita=None, sentido=None, polarizacion="propia", hora_evento="")
            fuente = ev_l.meta.fuente
        else:
            ctx.obtener("sar")
            s = ctx.cache["sar"]
            evt, ref, info, fuente = s["evento_db"], s["referencia_db"], s, "Sentinel-1 RTC (Planetary Computer)"
        ctx.progreso(45)
        evt_f, ref_f = filtrar_db(evt, P["filtro"]), filtrar_db(ref, P["filtro"])
        cambio = evt_f - ref_f
        umbral = P["umbral_agua_db"]
        auto = None
        nota_umbral = "fijo"
        if not umbral:
            auto = otsu(evt_f[valido])
            if auto is None or auto > -12.0:
                # histograma sin una población de agua: Otsu separa tipos de tierra, no agua
                umbral, nota_umbral = -18.0, "sin población de agua; valor típico de agua en VV"
            else:
                umbral = float(np.clip(auto, -24.0, -15.0))
                nota_umbral = "Otsu, acotado a −24…−15 dB"
        ctx.log(f"Umbral de agua: {umbral:.1f} dB ({nota_umbral})")

        # exclusiones
        pend = pendiente_grados(dem, g.res)
        red = ctx.red_hidrica()
        cauce = red.cauces(P["area_cauce_km2"])
        hand, _ = hand_y_drenaje(red.orden, red.abajo, cauce, dem)
        hand = hand.reshape(g.forma)
        agua_osm = ctx.mascara_agua()
        permanente = (ref_f < min(umbral, P["umbral_permanente_db"])) & valido
        if agua_osm is not None:
            permanente |= agua_osm
        with np.errstate(invalid="ignore"):
            cand = (evt_f < umbral) & (cambio <= -P["umbral_cambio_db"]) & valido & ~permanente
            excl_pend = cand & (pend > P["pendiente_max"])
            excl_hand = cand & (hand > P["hand_max_m"])     # HAND indefinido (drena al mar) no excluye
            inund = cand & ~excl_pend & ~excl_hand
        inund = _dilatar(erosion(inund)) & inund                 # apertura: quita pixeles sueltos
        inund = quitar_pequenas(inund, int(P["min_celdas"]))
        ctx.progreso(70)

        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("sar_evento_db", evt_f, f"Radar evento {info['fecha_evento']} (dB, filtrado)", "dB",
                      "sar", categoria="amenaza")
        salida.raster("sar_referencia_db", ref_f, "Radar referencia (dB, filtrado)", "dB", "sar",
                      categoria="base")
        salida.raster("cambio_db", cambio, "Cambio de retrodispersión evento − referencia", "dB", "cambio_db")
        salida.raster("agua_permanente", permanente.astype("uint8"), "Agua permanente", "", "agua", "uint8", 0,
                      categoria="base")
        salida.raster("inundacion_observada", inund.astype("uint8"),
                      f"Inundación observada {info['fecha_evento']}", "", "inundado", "uint8", 0,
                      categoria="amenaza", confianza="media")
        n_pol = poligonizar(inund, g, salida.gpkg, "inundacion_observada") if inund.any() else 0
        if n_pol:
            from ..modelo import Capa, Metadato
            salida.capas.append(Capa(Metadato(nombre="inundacion_observada_pol", categoria="amenaza",
                                              tipo="vector", titulo="Manchas de inundación observada",
                                              fuente=f"RiesgoGIS / {fuente}", fecha_dato=str(info["fecha_evento"])),
                                     ruta=salida.gpkg, capa="inundacion_observada"))
        ctx.progreso(80)

        # validación contra el modelo HAND (mismos cortes que el motor de inundación)
        clases = {"Alta (HAND ≤ 1,5 m)": hand <= 1.5, "Media (1,5–4 m)": (hand > 1.5) & (hand <= 4),
                  "Baja (4–8 m)": (hand > 4) & (hand <= 8), "Fuera (> 8 m)": hand > 8,
                  "Sin cauce aguas abajo": np.isnan(hand)}
        km2 = g.res ** 2 / 1e6
        tot = max(int(inund.sum()), 1)
        valid_hand = {k: dict(km2=round(float((inund & m).sum() * km2), 3),
                              pct_de_lo_observado=round(100 * float((inund & m).sum()) / tot, 1))
                      for k, m in clases.items()}
        if inund.any():
            evaluar_poblacion(ctx, salida, {"inundado": inund}, {"inundado": "Inundación observada"})
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None and inund.any():
            expo = evaluar_exposicion(ctx, salida, cap_exp, {"inundado": _dilatar(inund)})
        cambio_med = float(np.nanmedian(cambio[valido]))
        resumen = dict(cambio_mediano_db=round(cambio_med, 1), nota_umbral=nota_umbral,
                       fecha_evento=info["fecha_evento"], hora_pasada=info.get("hora_evento"),
                       referencia=info["fechas_referencia"], orbita=info.get("orbita"),
                       sentido=info.get("sentido"), polarizacion=info.get("polarizacion"),
                       umbral_agua_db=round(umbral, 1), umbral_otsu_db=None if auto is None else round(auto, 1),
                       inundado_km2=round(float(inund.sum() * km2), 3), manchas=n_pol,
                       excluido_pendiente_km2=round(float(excl_pend.sum() * km2), 3),
                       excluido_hand_km2=round(float(excl_hand.sum() * km2), 3),
                       agua_permanente_km2=round(float(permanente.sum() * km2), 3),
                       validacion_hand=valid_hand,
                       expuestos=(expo["por_zona"].get("inundado") if expo else None))
        avisos = ["Foto del instante de la pasada: el agua pudo haber subido o bajado antes o después.",
                  "En zonas urbanas el agua puede aumentar la señal (doble rebote) y quedar sin detectar; "
                  "la vegetación inundada tampoco se detecta bien en banda C.",
                  "Elementos expuestos: dentro de la mancha o a una celda de ella."]
        if cambio_med >= 1.5:
            avisos.insert(0, f"El terreno se ve {cambio_med:.1f} dB más brillante que en la referencia "
                          "(mediana): suelo y vegetación mojados. El radar detecta agua estancada, no "
                          "suelo saturado ni escurrimiento en cauces angostos.")
        if not inund.any():
            avisos.insert(0, "No se detectó agua nueva con los umbrales usados.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        a = ctx.aoi_ll
        L = [f"# {self.titulo}", "",
             f"- Área (lon/lat): {a[0]:.4f}, {a[1]:.4f} a {a[2]:.4f}, {a[3]:.4f}",
             f"- Pasada del evento: **{info['fecha_evento']}** {str(info.get('hora_evento', ''))[11:16]} UTC, "
             f"órbita {info.get('orbita')} {info.get('sentido') or ''}, polarización {info.get('polarizacion')}",
             f"- Referencia seca: {', '.join(map(str, info['fechas_referencia']))}",
             f"- Cambio mediano de la señal en tierra: {resumen['cambio_mediano_db']:+.1f} dB",
             f"- Umbral de agua: {umbral:.1f} dB ({nota_umbral}" + (f"; Otsu {auto:.1f} dB)" if auto is not None else ")") +
             f"; oscurecimiento mínimo {P['umbral_cambio_db']:g} dB",
             f"- **Inundación observada: {resumen['inundado_km2']} km²** en {n_pol} manchas",
             f"- Excluido por pendiente: {resumen['excluido_pendiente_km2']} km²; por altura sobre el cauce: "
             f"{resumen['excluido_hand_km2']} km²; agua permanente: {resumen['agua_permanente_km2']} km²"]
        if expo:
            L.append("- Elementos expuestos: " + (", ".join(f"{t}: {n}" for t, n in
                                                         (resumen["expuestos"] or {}).items()) or "0"))
        L += ["", "## Validación del modelo HAND con lo observado", "",
              "| Clase del modelo HAND | km² inundados observados | % de lo observado |", "|---|---|---|"]
        L += [f"| {k} | {v['km2']} | {v['pct_de_lo_observado']} |" for k, v in valid_hand.items()]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
