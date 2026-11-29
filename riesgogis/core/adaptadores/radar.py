# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Radar de apertura sintética (SAR): Sentinel-1 con corrección radiométrica de terreno
(RTC, gamma0, 10 m) desde Microsoft Planetary Computer (CC BY 4.0, cobertura global).

Busca la pasada del evento y hasta tres pasadas de referencia ANTERIORES de la MISMA
órbita relativa y sentido (ascendente/descendente), para que la geometría de iluminación
sea comparable. Las escenas del mismo día se mosaican. Devuelve retrodispersión en dB:
la del evento como capa, y la referencia (mediana de las fechas) en ctx.cache['sar']."""
from collections import defaultdict

import numpy as np

from . import adaptador
from ..grilla import leer_en_grilla, mosaico
from ..modelo import Capa, Metadato
from ..red import http_json, stac_buscar

PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
PC_TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/{coleccion}"
COLECCION = "sentinel-1-rtc"
NODATA = -32768.0


def token_sas(coleccion=COLECCION, url=None, log=None):
    """Token de lectura anónimo de Planetary Computer (vigencia ~1 h)."""
    d = http_json((url or PC_TOKEN).format(coleccion=coleccion), timeout=60, log=log)
    return d["token"]


def a_db(lineal):
    with np.errstate(divide="ignore", invalid="ignore"):
        db = 10.0 * np.log10(lineal)
    db[~np.isfinite(db)] = np.nan
    return db


def _grupos(items):
    """{(fecha, orbita, sentido): [items]}"""
    g = defaultdict(list)
    for it in items:
        p = it["properties"]
        g[(p["datetime"][:10], p.get("sat:relative_orbit"), p.get("sat:orbit_state"))].append(it)
    return g


def _leer(ctx, items, pol, token):
    arrs = []
    for it in items:
        a = it["assets"].get(pol.lower()) or it["assets"].get(pol.upper())
        if a is None:
            continue
        href = a["href"] + (("&" if "?" in a["href"] else "?") + token if token else "")
        arrs.append(leer_en_grilla(href, ctx.grilla, "average", nodata_origen=NODATA))
        ctx.verificar_cancelacion()
    if not arrs:
        raise RuntimeError(f"Las escenas no tienen polarización {pol}")
    lin = mosaico(arrs)
    lin[lin <= 0] = np.nan
    return lin


@adaptador("sentinel1_rtc", "servicio", "Sentinel-1 RTC (Planetary Computer): evento y referencia", remoto=True)
def sentinel1_rtc(ctx, nombre, insumo, evento, referencia="", polarizacion="VV", orbita=None,
                  max_referencias=3, url_stac=None, firmar=True, url_token=None, **_):
    import os
    api = url_stac or os.environ.get("RIESGOGIS_STAC_S1") or PC_STAC    # catálogo propio o de pruebas
    if os.environ.get("RIESGOGIS_S1_FIRMAR") == "0":
        firmar = False
    pol = polarizacion.upper()
    if not evento or "/" not in evento:
        raise ValueError("Falta la fecha del EVENTO. Indíquela como AAAA-MM-DD/AAAA-MM-DD "
                         "(por ejemplo 2023-06-24/2023-06-27 para la crecida del Mataquito).")
    ev = stac_buscar(api, [COLECCION], ctx.aoi_ll, fecha=evento, log=ctx.log)
    if not ev:
        raise RuntimeError(f"Sentinel-1 no pasó sobre el área entre {evento.replace('/', ' y ')}. "
                           "Amplíe el rango del evento (la revisita es de 6 a 12 días).")
    g_ev = _grupos(ev)
    if orbita:
        g_ev = {k: v for k, v in g_ev.items() if str(k[1]) == str(orbita)} or g_ev
    # se prefiere la pasada con más escenas (mejor cobertura) y, a igualdad, la más temprana
    clave_ev = sorted(g_ev, key=lambda k: (-len(g_ev[k]), k[0]))[0]
    f_ev, orb, sentido = clave_ev
    ctx.log(f"  pasada del evento: {f_ev}, órbita {orb} {sentido} ({len(g_ev[clave_ev])} escena/s)")
    from datetime import date, timedelta

    def buscar_ref(rango):
        r = stac_buscar(api, [COLECCION], ctx.aoi_ll, fecha=rango, log=ctx.log)
        return {k: v for k, v in _grupos(r).items() if k[1] == orb and k[2] == sentido and k[0] < f_ev}

    d_ev = date.fromisoformat(f_ev)
    auto = f"{d_ev - timedelta(days=120)}/{d_ev - timedelta(days=1)}"
    g_ref = buscar_ref(referencia) if referencia and "/" in referencia else {}
    if not g_ref:
        if referencia:
            ctx.aviso(f"La referencia {referencia} no tiene pasadas de la órbita {orb} {sentido} ANTERIORES "
                      f"al evento ({f_ev}); se buscó automáticamente en {auto.replace('/', ' a ')}.")
        else:
            ctx.log(f"  referencia automática: {auto}")
        g_ref = buscar_ref(auto)
    if not g_ref:
        raise RuntimeError(f"No hay pasadas de Sentinel-1 de la órbita {orb} {sentido} en los 4 meses "
                           f"anteriores al evento ({f_ev}); indique un período de referencia más amplio.")
    fechas_ref = sorted(g_ref, key=lambda k: k[0], reverse=True)[:int(max_referencias)]
    token = token_sas(url=url_token, log=ctx.log) if firmar else None
    evt = _leer(ctx, g_ev[clave_ev], pol, token)
    refs = [_leer(ctx, g_ref[k], pol, token) for k in fechas_ref]
    if len(refs) > 1:
        with np.errstate(all="ignore"), __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore", RuntimeWarning)
            ref_lin = np.nanmedian(np.stack(refs), axis=0)
    else:
        ref_lin = refs[0]
    ctx.log(f"  referencia: {', '.join(k[0] for k in fechas_ref)} (mediana)")
    ctx.cache["sar"] = dict(evento_db=a_db(evt), referencia_db=a_db(ref_lin), fecha_evento=f_ev,
                            fechas_referencia=[k[0] for k in fechas_ref], orbita=orb, sentido=sentido,
                            polarizacion=pol, hora_evento=g_ev[clave_ev][0]["properties"]["datetime"])
    meta = Metadato(nombre=nombre, categoria="amenaza", tipo="raster",
                    titulo=f"Sentinel-1 {pol} {f_ev} (dB)",
                    fuente="Sentinel-1 RTC gamma0 (ESA Copernicus; Microsoft Planetary Computer)",
                    url=f"{api}/collections/{COLECCION}", fecha_dato=f_ev, resolucion_m=10,
                    unidad="dB", licencia="CC BY 4.0", confianza="media",
                    descripcion=f"Órbita relativa {orb} {sentido}; referencia {', '.join(k[0] for k in fechas_ref)}")
    return Capa(meta, datos=ctx.cache["sar"]["evento_db"])
