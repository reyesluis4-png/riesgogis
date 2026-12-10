# SPDX-License-Identifier: GPL-3.0-or-later
"""Resumen en Markdown de la carpeta de evidencias de una ejecución de pruebas (lo muestra GitHub
Actions en la página de la ejecución). Uso: python3 scripts/resumen_evidencia.py evidencia"""
import glob
import json
import os
import sys
import xml.etree.ElementTree as ET


def main(carpeta):
    L = []
    xml = os.path.join(carpeta, "resultados_pytest.xml")
    if os.path.exists(xml):
        s = ET.parse(xml).getroot()
        s = s if s.tag == "testsuite" else s.find("testsuite")
        tot, fal, err, omi = (int(s.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
        L += [f"### Pruebas: {tot - fal - err - omi} aprobadas, {fal + err} fallidas, {omi} omitidas", ""]
    archivos = sorted(glob.glob(os.path.join(carpeta, "*.json")))
    if archivos:
        L += ["| Evidencia | QGIS | Resultado |", "|---|---|---|"]
        for ruta in archivos:
            with open(ruta, encoding="utf-8") as f:
                d = json.load(f)
            prueba = d.pop("prueba", os.path.basename(ruta))
            qgis = d.pop("qgis", "")
            L.append(f"| {prueba} | {qgis} | " + "; ".join(f"{k}: {v}" for k, v in d.items()) + " |")
        L += ["", "Las imágenes y los archivos JSON están en el artefacto «evidencia» de esta ejecución."]
    elif not L:
        L.append("Sin evidencias.")
    print("\n".join(L))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "evidencia")
