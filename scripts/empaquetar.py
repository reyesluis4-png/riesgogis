#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Arma dist/riesgogis_<versión>.zip listo para instalar en QGIS o subir a plugins.qgis.org.

Incluye la licencia y el aviso de terceros dentro de la carpeta del complemento (lo exige el
repositorio oficial) y excluye cachés y archivos de desarrollo.  uso: python3 scripts/empaquetar.py"""
import configparser
import os
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(RAIZ, "riesgogis")
EXCLUIR_DIR = {"__pycache__", ".pytest_cache"}
EXCLUIR_EXT = (".pyc", ".pyo", ".orig", ".rej")


def version():
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(os.path.join(PLUGIN, "metadata.txt"), encoding="utf-8")
    return cp.get("general", "version")


def main():
    v = version()
    os.makedirs(os.path.join(RAIZ, "dist"), exist_ok=True)
    destino = os.path.join(RAIZ, "dist", f"riesgogis_{v}.zip")
    n = 0
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for raiz, dirs, archivos in os.walk(PLUGIN):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUIR_DIR)
            for a in sorted(archivos):
                if a.endswith(EXCLUIR_EXT):
                    continue
                ruta = os.path.join(raiz, a)
                z.write(ruta, os.path.relpath(ruta, RAIZ))
                n += 1
        for extra in ("LICENSE", "NOTICE.md", "CHANGELOG.md"):
            z.write(os.path.join(RAIZ, extra), f"riesgogis/{extra}")
            n += 1
    print(f"{destino} ({n} archivos)")


if __name__ == "__main__":
    main()
