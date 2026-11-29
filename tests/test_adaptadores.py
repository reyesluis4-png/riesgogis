# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prueba sin red de los adaptadores ArcGIS REST (SHOA, SERNAGEOMIN, CONAF, genérico) y de
huellas de edificios Microsoft, con un servidor HTTP local que imita esos servicios.
    python tests/test_adaptadores.py"""
import gzip
import io
import json
import os
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from riesgogis.core.adaptadores import arcgis, edificios  # noqa: E402
from riesgogis.core.contexto import Contexto, Insumo  # noqa: E402
from osgeo import ogr  # noqa: E402

AOI = (-71.56, -33.06, -71.48, -32.98)


def cuadrado(x, y, d=0.004):
    return [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]


POLIS = [dict(id=i + 1, coords=cuadrado(-71.55 + 0.01 * i, -33.05 + 0.005 * i)) for i in range(7)]
POLIS.append(dict(id=99, coords=cuadrado(-70.0, -30.0)))          # fuera del área


def fc(ids, esri=False):
    sel = [p for p in POLIS if p["id"] in ids]
    if esri:
        return {"geometryType": "esriGeometryPolygon", "spatialReference": {"wkid": 4326},
                "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"},
                           {"name": "PELIGRO_GRADO", "type": "esriFieldTypeString"}],
                "features": [{"attributes": {"OBJECTID": p["id"], "PELIGRO_GRADO": "Alto"},
                              "geometry": {"rings": p["coords"]}} for p in sel]}
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"OBJECTID": p["id"], "inund_mts": "5"},
         "geometry": {"type": "Polygon", "coordinates": p["coords"]}} for p in sel]}


def ms_tile():
    lines = []
    for i in range(50):
        x, y = -71.55 + 0.0015 * i, -33.02
        lines.append(json.dumps({"type": "Feature", "properties": {"height": 6.5, "confidence": 0.9},
                                 "geometry": {"type": "Polygon", "coordinates": cuadrado(x, y, 0.0002)}}))
    lines.append(json.dumps({"type": "Feature", "properties": {"height": -1},
                             "geometry": {"type": "Polygon", "coordinates": cuadrado(-72.5, -33.9, 0.0002)}}))
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as g:
        g.write(("\n".join(lines) + "\n").encode())
    return buf.getvalue()


LLAMADAS = []
_DS = []


def capa(ruta):
    ds = ogr.Open(ruta)
    _DS.append(ds)          # mantener vivo el datasource
    return ds.GetLayer(0)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, ctype="application/json"):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        p = u.path.rstrip("/")
        LLAMADAS.append(p)
        base = f"http://127.0.0.1:{self.server.server_port}"
        if p == "/ms/dataset-links.csv":
            qk = sorted(edificios.quadkeys_aoi(AOI))
            filas = "Location,QuadKey,Url,Size,UploadDate\n" + "".join(
                f"Chile,{k},{base}/ms/tile_{k}.csv.gz,1KB,2023-01-01\n" for k in qk) + \
                f"Peru,123,{base}/ms/no.csv.gz,1KB,2023\n"
            return self._send(filas.encode(), "text/csv")
        if p.startswith("/ms/tile_"):
            return self._send(ms_tile(), "application/gzip")
        if p == "/rest/services/Publico":
            return self._send({"services": [
                {"name": "Publico/Remocion_Vina", "type": "MapServer"},
                {"name": "Publico/M78_PeligrosVolcanOsorno", "type": "MapServer"},
                {"name": "Publico/Remocion_Aysen", "type": "MapServer"}]})
        if p == "/rest/services/Peligros_Geologicos":
            return self._send({"error": {"code": 404, "message": "no existe"}})
        if p.endswith("/MapServer") or p.endswith("/FeatureServer"):
            lejos = "Aysen" in p or "Osorno" in p
            ext = ({"xmin": -74, "ymin": -46, "xmax": -72, "ymax": -44} if lejos else
                   {"xmin": 250000, "ymin": 6320000, "xmax": 290000, "ymax": 6360000})
            ext["spatialReference"] = {"wkid": 4326} if lejos else {"wkid": 32719}
            return self._send({"fullExtent": ext, "layers": [{"id": 0, "name": "x"}]})
        if p.endswith("/layers"):
            return self._send({"layers": [
                {"id": 0, "name": "Área remoción en masa", "type": "Feature Layer",
                 "geometryType": "esriGeometryPolygon", "extent": {"xmin": -72, "ymin": -34, "xmax": -71, "ymax": -32,
                                                                   "spatialReference": {"wkid": 4326}}},
                {"id": 1, "name": "Puntos de remoción", "type": "Feature Layer",
                 "geometryType": "esriGeometryPoint"},
                {"id": 2, "name": "Inundación por desborde", "type": "Feature Layer",
                 "geometryType": "esriGeometryPolygon"}]})
        if p.endswith("/query"):
            esri_only = "Remocion_Vina" in p                # este servicio no soporta GeoJSON
            if q.get("returnIdsOnly") == "true":
                w, s, e, n = map(float, q["geometry"].split(","))
                ids = [pp["id"] for pp in POLIS
                       if w <= pp["coords"][0][0][0] <= e and s <= pp["coords"][0][0][1] <= n]
                return self._send({"objectIdFieldName": "OBJECTID", "objectIds": ids})
            ids = [int(x) for x in q["objectIds"].split(",")]
            if q["f"] == "geojson" and esri_only:
                return self._send({"error": {"code": 400, "message": "Invalid format"}})
            return self._send(fc(ids, esri=(q["f"] == "json")))
        if "/MapServer/" in p or "/FeatureServer/" in p:     # info de capa
            return self._send({"name": "Capa de prueba", "maxRecordCount": 3,
                               "geometryType": "esriGeometryPolygon"})
        self.send_response(404)
        self.end_headers()


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    tmp = tempfile.mkdtemp()
    os.environ["RIESGOGIS_CACHE"] = os.path.join(tmp, "cache")
    logs = []
    ctx = Contexto(AOI, os.path.join(tmp, "ctx"), log=logs.append)
    ins = Insumo("oficial", "Oficial", "amenaza", "vector", None, requerido=False)

    # 1) genérico + paginación por objectIds (maxRecordCount=3 -> 3 lotes) + GeoJSON
    c = arcgis.arcgis_rest(ctx, "oficial", ins, f"{base}/rest/services/SIIT/Tsunamis/FeatureServer/1")
    n = capa(c.ruta).GetFeatureCount()
    assert n == 7, n
    print("OK arcgis_rest: 7 entidades en 3 lotes, la de fuera del área excluida")

    # 2) SHOA con URL simulada
    c = arcgis.shoa_tsunami(ctx, "shoa", ins, url=f"{base}/rest/services/SIIT/Tsunamis/FeatureServer/1")
    assert c.meta.oficial and c.meta.confianza == "alta"
    print("OK shoa_tsunami: metadatos oficiales")

    # 3) SERNAGEOMIN: descubre solo la capa poligonal de remoción del servicio que cubre el área,
    #    ignora volcanes, servicios lejanos y puntos; servicio sin GeoJSON -> Esri JSON
    c = arcgis.sernageomin_peligros(ctx, "rm", ins, tipo="remocion", base=f"{base}/rest/services",
                                    carpetas="Publico,Peligros_Geologicos")
    lyr = capa(c.ruta)
    servicios = {f.GetField("rg_servicio") for f in lyr}
    assert servicios == {"Publico/Remocion_Vina"}, servicios
    assert lyr.GetFeatureCount() == 7
    assert not any("Aysen/MapServer/layers" in x for x in LLAMADAS), "consultó un servicio fuera del área"
    print("OK sernageomin_peligros: 1 servicio pertinente, Esri JSON, filtros por extensión y tipo")
    c = arcgis.sernageomin_peligros(ctx, "inu", ins, tipo="inundacion", base=f"{base}/rest/services",
                                    carpetas="Publico")
    assert {f.GetField("rg_capa") for f in capa(c.ruta)} == {"Inundación por desborde"}
    print("OK sernageomin_peligros tipo inundación")

    # 4) Microsoft: quadkeys, índice, caché y recorte al área
    qk = edificios.quadkeys_aoi(AOI)
    assert all(len(k) == 9 and k[0] == "2" for k in qk), qk
    ins_e = Insumo("exposicion", "Exposición", "exposicion", "vector", None, requerido=False)
    c = edificios.ms_edificios(ctx, "exposicion", ins_e, incluir_equipamiento=False,
                               url_indice=f"{base}/ms/dataset-links.csv")
    lyr = capa(c.ruta)
    n = lyr.GetFeatureCount()
    esperados = sum(1 for i in range(50) if -71.55 + 0.0015 * i <= AOI[2]) * len(qk)
    assert n == esperados, (n, esperados)
    f = lyr.GetNextFeature()
    assert f.GetField("tipo") == "edificio" and abs(f.GetField("altura_m") - 6.5) < 1e-6
    antes = len(LLAMADAS)
    edificios.ms_edificios(ctx, "exposicion", ins_e, incluir_equipamiento=False,
                           url_indice=f"{base}/ms/dataset-links.csv")
    assert len(LLAMADAS) == antes, "no usó la caché"
    print(f"OK ms_edificios: {len(qk)} tesela(s), {n} huellas, caché funcionando")

    srv.shutdown()
    print("TODAS LAS PRUEBAS DE ADAPTADORES OK")


def test_todo(tmp_path, monkeypatch):
    """Ejecuta la batería completa del módulo en una carpeta temporal (pytest)."""
    monkeypatch.setattr(sys, "argv", ["pytest", str(tmp_path)])
    main()


if __name__ == "__main__":
    main()
