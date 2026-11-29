# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Acceso HTTP con la librería estándar (sin requests), con reintentos."""
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "RiesgoGIS/0.1 (QGIS plugin; vectorgeoespacial.com)"


def _ctx():
    return ssl.create_default_context()


def http(url, datos=None, json_body=None, cabeceras=None, timeout=120,
         reintentos=4, espera=5, log=None):
    h = {"User-Agent": USER_AGENT}
    h.update(cabeceras or {})
    cuerpo = None
    if json_body is not None:
        cuerpo = json.dumps(json_body).encode()
        h["Content-Type"] = "application/json"
    elif datos is not None:
        cuerpo = urllib.parse.urlencode(datos).encode()
    ultimo = None
    for intento in range(reintentos + 1):
        try:
            req = urllib.request.Request(url, data=cuerpo, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
                return r.read()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                ConnectionError) as e:
            ultimo = e
            code = getattr(e, "code", None)
            if code is not None and code < 500 and code not in (429, 408):
                raise
            razon = getattr(e, "reason", e)
            if isinstance(razon, ConnectionRefusedError) or "Tunnel connection failed: 403" in str(razon):
                raise ConnectionError(f"Sin acceso a {url.split('/')[2]} ({razon})")
            if intento < reintentos:
                if log:
                    log(f"  {url.split('/')[2]} no disponible ({e}); reintento en {espera}s")
                time.sleep(espera)
                espera *= 2
    raise ConnectionError(f"No se pudo acceder a {url}: {ultimo}")


def http_json(url, **kw):
    return json.loads(http(url, **kw).decode("utf-8"))


def _rfc3339_rango(fecha):
    """'2024-01-01/2024-02-01' -> rango RFC 3339 completo, como exige la API STAC."""
    partes = fecha.split("/")
    out = []
    for i, p in enumerate(partes):
        p = p.strip()
        if len(p) == 10:
            p += "T00:00:00Z" if i == 0 else "T23:59:59Z"
        out.append(p)
    return "/".join(out)


def stac_buscar(api, colecciones, bbox, fecha=None, consulta=None, limite=100, log=None):
    """Búsqueda STAC (POST /search) con paginación simple."""
    body = {"collections": colecciones, "bbox": list(bbox), "limit": limite}
    if fecha:
        body["datetime"] = _rfc3339_rango(fecha)
    if consulta:
        body["query"] = consulta
    items, url = [], api.rstrip("/") + "/search"
    for _ in range(10):
        r = http_json(url, json_body=body, log=log)
        items += r.get("features", [])
        nxt = next((l for l in r.get("links", []) if l.get("rel") == "next"), None)
        if not nxt or len(items) >= 500:
            break
        url = nxt["href"]
        body = nxt.get("body", body)
    return items
