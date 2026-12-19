# SPDX-License-Identifier: GPL-3.0-or-later
"""Información oficial SENAPRED por elemento expuesto, contra un servidor que imita los
servicios ArcGIS del Visor Chile Preparado (sin red)."""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from osgeo import ogr

from sinteticos import srs
from riesgogis.core.pipeline import ejecutar

AOI_O = (-71.50, -33.06, -71.46, -33.02)


def _poli(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def _pt(x, y):
    return {"type": "Point", "coordinates": [x, y]}


CAPAS = {   # servicio/capa -> [(geometría, atributos)]
    # estructura real del servicio (dic. 2026): código en `name`, `nombre_pe` vacío, `sector` = comuna
    "Amenaza_por_Tsunami_2024/3": [(_poli(-71.51, -33.07, -71.45, -33.045), {"nom_com": "Viña del Mar", "sector": "Viña del Mar"})],
    "Amenaza_por_Tsunami_2024/0": [(_pt(-71.48, -33.040), {"name": "05109PE021", "nombre_pe": None, "sector": "Viña del Mar", "tipo": "PE"}),
                                   (_pt(-71.30, -32.90), {"name": "05109PE099", "nombre_pe": None, "sector": "Viña del Mar", "tipo": "PE"})],
    "AMENAZA_VOLCÁNICA_2024/2": [(_poli(-71.47, -33.07, -71.45, -33.01), {"peligro": "Alto"}),
                                 (_poli(-71.51, -33.07, -71.45, -33.01), {"peligro": "Bajo"})],
    "AMENAZA_VOLCÁNICA_2024/3": [(_pt(-71.30, -33.00), {"volcan": "Volcán de Prueba", "categoria": "1"})],
    "Amenaza_por_Incendio_Forestal_2024/0": [(_poli(-71.51, -33.07, -71.475, -33.01), {"recurrencia": "Media"})],
}


def _bbox(g):
    c = g["coordinates"]
    pts = c[0] if g["type"] == "Polygon" else [c]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        partes = urllib.parse.unquote(u.path).strip("/").split("/")
        consulta = partes[-1] == "query"
        if consulta:
            partes = partes[:-1]
        clave = f"{partes[-3]}/{partes[-1]}"                 # servicio/FeatureServer/n
        ents = CAPAS.get(clave)
        if ents is None:
            self.send_response(404)
            self.end_headers()
            return
        if not consulta:
            return self._send({"name": clave, "maxRecordCount": 1000})
        if q.get("returnIdsOnly") == "true":
            w, s, e, n = map(float, q["geometry"].split(","))
            ids = [i + 1 for i, (g, _) in enumerate(ents)
                   if not (_bbox(g)[2] < w or _bbox(g)[0] > e or _bbox(g)[3] < s or _bbox(g)[1] > n)]
            return self._send({"objectIds": ids})
        ids = [int(x) for x in q["objectIds"].split(",")]
        return self._send({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": dict(ents[i - 1][1], OBJECTID=i), "geometry": ents[i - 1][0]} for i in ids]})


@pytest.fixture
def servidor():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/arcgis/rest/services"
    srv.shutdown()


def _puntos(d):
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{d}/puntos.gpkg")
    lyr = ds.CreateLayer("puntos", srs(4326), ogr.wkbPoint)
    for c in ("nombre", "tipo"):
        lyr.CreateField(ogr.FieldDefn(c, ogr.OFTString))
    for nombre, tipo, x, y in (("Escuela Costa", "school", -71.49, -33.055),
                               ("Posta Alta", "clinic", -71.465, -33.03),
                               ("Fuera del área", "police", -71.30, -33.04)):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("nombre", nombre)
        f.SetField("tipo", tipo)
        f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT({x} {y})"))
        lyr.CreateFeature(f)
    ds = None


def test_oficial_senapred(tmp_path, servidor):
    _puntos(tmp_path)
    fuentes = {"puntos": {"adaptador": "vector_local", "ruta": f"{tmp_path}/puntos.gpkg", "capa": "puntos"}}
    for ins, adap in (("evacuacion", "senapred_tsunami_evacuacion"), ("puntos_encuentro", "senapred_puntos_encuentro"),
                      ("peligro_volcanico", "senapred_peligro_volcanico"), ("volcanes", "senapred_volcanes"),
                      ("recurrencia_incendios", "senapred_recurrencia_incendios")):
        fuentes[ins] = {"adaptador": adap, "base": servidor}
    r = ejecutar("oficial_senapred", AOI_O, f"{tmp_path}/r", res=30, log=lambda m: None, fuentes=fuentes,
                 params={"radio_volcan_km": 60})
    s = r.resumen
    assert s["elementos"] == 2 and s["dentro_evacuacion_tsunami"] == 1, s
    assert s["peligro_volcanico"] == {"Bajo": 1, "Alto": 1} and s["recurrencia_incendios"] == {"Media": 1}
    assert set(s["estado_capas"].values()) == {"respondió con entidades en el área"}
    ds = ogr.Open(f"{tmp_path}/r/resultados.gpkg")
    e = {f["nombre"]: f for f in ds.GetLayerByName("exposicion_oficial")}
    a, b = e["Escuela Costa"], e["Posta Alta"]
    assert a["tipo"] == "colegio" and a["tsunami_evacuacion"] == "Dentro" and a["tsunami_comuna"] == "Viña del Mar"
    assert a["pe_codigo"] == "05109PE021" and 1800 < a["pe_distancia_m"] < 2050    # ~1,9 km en línea recta
    assert a.GetFieldIndex("pe_nombre") < 0                     # nombre_pe viene vacío: no se crea la columna
    assert a["peligro_volcanico"] == "Bajo" and a["recurrencia_incendios"] == "Media"
    assert b["tsunami_evacuacion"] == "Fuera" and b["peligro_volcanico"] == "Alto"   # se informa la clase mayor
    assert b["recurrencia_incendios"] == "Fuera de zonas clasificadas por SENAPRED"  # nunca una celda vacía
    assert b["volcan_cercano"] == "Volcán de Prueba" and 15 < b["volcan_distancia_km"] < 17
    capas = {ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())}
    assert {"senapred_evacuacion", "senapred_puntos_encuentro", "senapred_peligro_volcanico",
            "senapred_volcanes", "senapred_recurrencia_incendios"} <= capas
    with open(f"{tmp_path}/r/trazabilidad.json", encoding="utf-8") as f:
        t = json.load(f)
    ev = next(x for x in t["entradas"] if x["nombre"] == "evacuacion")
    assert ev["fuente"] == "SENAPRED – Visor Chile Preparado" and ev["oficial"] is True
    assert ev["fecha_dato"] == "2024" and "Amenaza_por_Tsunami_2024/FeatureServer/3" in ev["url"]
    rep = open(f"{tmp_path}/r/reporte.md", encoding="utf-8").read()
    assert "sin modelación de RiesgoGIS" in rep and "Escuela Costa" in rep and "referencial" in rep
    assert "| Volcanes activos | respondió con entidades en el área | 1 |" in rep


def test_sin_entidades_no_es_falta_de_respuesta(tmp_path, servidor):
    """Si SENAPRED responde sin volcanes en el radio, se dice eso; no «sin dato»."""
    _puntos(tmp_path)
    fuentes = {"puntos": {"adaptador": "vector_local", "ruta": f"{tmp_path}/puntos.gpkg", "capa": "puntos"},
               "volcanes": {"adaptador": "senapred_volcanes", "base": servidor, "margen_km": 1}}
    for ins in ("evacuacion", "puntos_encuentro", "peligro_volcanico", "recurrencia_incendios"):
        fuentes[ins] = "ninguna"
    r = ejecutar("oficial_senapred", AOI_O, f"{tmp_path}/r", res=30, log=lambda m: None, fuentes=fuentes)
    assert r.resumen["estado_capas"]["volcanes"] == "respondió sin entidades en el área"
    assert r.resumen["estado_capas"]["evacuacion"] == "no solicitada"
    assert any("SENAPRED respondió sin entidades" in a and "Volcanes activos" in a for a in r.avisos)
    assert not any("no respondió" in a for a in r.avisos)
    ds = ogr.Open(f"{tmp_path}/r/resultados.gpkg")
    f = ds.GetLayerByName("exposicion_oficial").GetNextFeature()
    assert f["volcan_cercano"] == "Ninguno a menos de 60 km" and f.GetFieldIndex("tsunami_evacuacion") < 0


def test_servicio_caido_no_detiene(tmp_path):
    """Si SENAPRED no responde, la orden sigue y avisa que la falta de datos no es falta de amenaza."""
    _puntos(tmp_path)
    fuentes = {"puntos": {"adaptador": "vector_local", "ruta": f"{tmp_path}/puntos.gpkg", "capa": "puntos"}}
    for ins in ("evacuacion", "puntos_encuentro", "peligro_volcanico", "volcanes", "recurrencia_incendios"):
        fuentes[ins] = "ninguna"
    fuentes["evacuacion"] = {"adaptador": "senapred_tsunami_evacuacion", "base": "http://127.0.0.1:9/nada"}
    r = ejecutar("oficial_senapred", AOI_O, f"{tmp_path}/r", res=30, log=lambda m: None, fuentes=fuentes)
    assert r.resumen["elementos"] == 2 and r.resumen["capas_oficiales"] == []
    assert r.resumen["estado_capas"]["evacuacion"] == "no respondió"
    assert any("no respondió" in a and "no significa ausencia de amenaza" in a for a in r.avisos)
    ds = ogr.Open(f"{tmp_path}/r/resultados.gpkg")
    f = ds.GetLayerByName("exposicion_oficial").GetNextFeature()
    assert f["tsunami_evacuacion"] == "Sin dato (servicio de SENAPRED sin respuesta)"
