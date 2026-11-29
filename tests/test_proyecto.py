# SPDX-License-Identifier: GPL-3.0-or-later
"""Coherencia del proyecto: licencia, encabezados, metadata.txt, menú, iconos y registro de cambios."""
import configparser
import os
import re
import xml.etree.ElementTree as ET

import pytest

from sinteticos import RAIZ
from riesgogis.core import MOTORES
from riesgogis.core.adaptadores import ADAPTADORES
from riesgogis.interfaz import ICONO_AYUDA, ICONO_PLUGIN, ICONO_SEPARAR, MODULOS, ruta_icono

PLUGIN = os.path.join(RAIZ, "riesgogis")


def _py(carpeta):
    for raiz, _, fs in os.walk(carpeta):
        for f in fs:
            if f.endswith(".py"):
                yield os.path.join(raiz, f)


def _meta():
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(os.path.join(PLUGIN, "metadata.txt"), encoding="utf-8")
    return cp["general"]


def test_licencia_gpl3():
    texto = open(os.path.join(RAIZ, "LICENSE"), encoding="utf-8").read()
    assert "GNU GENERAL PUBLIC LICENSE" in texto and "Version 3, 29 June 2007" in texto


@pytest.mark.parametrize("carpeta", ["riesgogis", "tests"])
def test_encabezado_spdx(carpeta):
    sin = [os.path.relpath(p, RAIZ) for p in _py(os.path.join(RAIZ, carpeta))
           if "SPDX-License-Identifier: GPL-3.0-or-later" not in open(p, encoding="utf-8").read(400)]
    assert not sin, f"archivos sin encabezado de licencia: {sin}"


def test_metadata():
    m = _meta()
    for campo in ("name", "qgisMinimumVersion", "description", "about", "version", "author", "email",
                  "repository", "tracker", "homepage", "icon", "changelog"):
        assert m.get(campo, "").strip(), f"metadata.txt: falta «{campo}»"
    assert re.fullmatch(r"\d+\.\d+\.\d+", m["version"])
    assert m["changelog"].strip().startswith(m["version"]), "el changelog debe empezar por la versión actual"
    assert os.path.exists(os.path.join(PLUGIN, m["icon"]))


def test_changelog_md_al_dia():
    ruta = os.path.join(RAIZ, "CHANGELOG.md")
    assert f"## {_meta()['version']}" in open(ruta, encoding="utf-8").read()


def test_menu_cubre_todos_los_motores():
    en_menu = [mid for _, _, items in MODULOS for mid, _, _ in items]
    assert len(en_menu) == len(set(en_menu)), "un motor aparece dos veces en el menú"
    assert set(en_menu) == set(MOTORES), f"fuera del menú: {set(MOTORES) - set(en_menu)}"


def test_iconos_svg_validos():
    nombres = {ICONO_PLUGIN, ICONO_SEPARAR, ICONO_AYUDA}
    for _, ico_mod, items in MODULOS:
        nombres.add(ico_mod)
        nombres.update(ico for _, ico, _ in items)
    for n in nombres:
        raiz = ET.parse(ruta_icono(n)).getroot()
        assert raiz.tag.endswith("svg") and raiz.get("viewBox"), n


def test_adaptadores_por_defecto_existen():
    for m in MOTORES.values():
        for ins in m.insumos:
            if ins.adaptador_defecto:
                assert ins.adaptador_defecto in ADAPTADORES, (m.id, ins.nombre, ins.adaptador_defecto)


def test_sin_rutas_personales():
    patron = re.compile(r"C:\\\\Users|/home/claude|/mnt/user-data|scratchpad", re.I)
    malos = [os.path.relpath(p, RAIZ) for p in _py(PLUGIN) if patron.search(open(p, encoding="utf-8").read())]
    assert not malos, malos
