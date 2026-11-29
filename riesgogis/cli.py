# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Ejecución sin QGIS (desde OSGeo4W Shell o cualquier Python con GDAL):

  python -m riesgogis.cli listar
  python -m riesgogis.cli aluvion_postincendio --aoi -71.565 -33.175 -71.355 -32.975 \
      --salida resultados --param lluvias_r15=4,8,12 --fuente exposicion=mis_edificios.gpkg
  python -m riesgogis.cli tsunami_cota --aoi ... --fuente oficial=carta_shoa.shp
"""
import argparse
import json
import sys

from .core import ADAPTADORES, MOTORES, ejecutar


def _valor(p, txt):
    if p.tipo == "lista_float":
        return [float(x) for x in txt.replace(";", ",").split(",") if x.strip()]
    if p.tipo == "float":
        return float(txt)
    if p.tipo == "int":
        return int(txt)
    if p.tipo == "bool":
        return txt.lower() in ("1", "true", "si", "sí", "yes")
    return txt


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("listar", "-h", "--help"):
        print("Motores:")
        for m in MOTORES.values():
            print(f"  {m.id:24s} {m.titulo}")
            for i in m.insumos:
                print(f"      insumo {i.nombre:12s} defecto={i.adaptador_defecto}  {i.titulo}")
            for p in m.parametros:
                print(f"      param  {p.nombre:18s} = {p.defecto}  {p.titulo}")
        print("Adaptadores:", ", ".join(sorted(ADAPTADORES)))
        return 0
    motor = MOTORES[argv[0]]
    ap = argparse.ArgumentParser(prog=f"riesgogis {motor.id}")
    ap.add_argument("--aoi", nargs=4, type=float, required=True, metavar=("O", "S", "E", "N"))
    ap.add_argument("--salida", required=True)
    ap.add_argument("--res", type=float, default=30.0)
    ap.add_argument("--epsg", type=int)
    ap.add_argument("--param", action="append", default=[], help="nombre=valor")
    ap.add_argument("--fuente", action="append", default=[],
                    help="insumo=adaptador|ruta|ninguna  o  insumo={json}")
    a = ap.parse_args(argv[1:])
    defs = {p.nombre: p for p in motor.parametros}
    params = {}
    for kv in a.param:
        k, v = kv.split("=", 1)
        params[k] = _valor(defs[k], v)
    fuentes = {}
    for kv in a.fuente:
        k, v = kv.split("=", 1)
        fuentes[k] = json.loads(v) if v.strip().startswith("{") else v
    r = ejecutar(motor.id, a.aoi, a.salida, params, fuentes, a.res, a.epsg)
    print(json.dumps(r.resumen, ensure_ascii=False, indent=2, default=str))
    for av in r.avisos:
        print("AVISO:", av)
    return 0


if __name__ == "__main__":
    sys.exit(main())
