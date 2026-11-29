# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Diálogo «Acerca de RiesgoGIS»: lámina con la descripción del complemento, versión y enlaces."""
import configparser
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QScrollArea,
                                 QVBoxLayout)

DIR = os.path.dirname(os.path.dirname(__file__))
IMAGEN = os.path.join(DIR, "img", "acerca.jpg")
SITIO = "https://vectorgeoespacial.com"


def _enum(*nombres):
    """Enumeración compatible con Qt5 (Qt.AlignCenter) y Qt6 (Qt.AlignmentFlag.AlignCenter)."""
    for n in nombres:
        obj = Qt
        try:
            for parte in n.split("."):
                obj = getattr(obj, parte)
            return obj
        except AttributeError:
            continue
    return None


def version():
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(os.path.join(DIR, "metadata.txt"), encoding="utf-8")
        return cp.get("general", "version")
    except Exception:
        return "?"


class DialogoAcerca(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Acerca de RiesgoGIS")
        caja = QVBoxLayout(self)
        caja.setContentsMargins(10, 10, 10, 10)
        pm = QPixmap(IMAGEN)
        # cabe en la pantalla: hasta 85 % del alto disponible, sin agrandar la imagen
        alto_max = 1000
        try:
            pantalla = (parent.screen() if parent is not None and hasattr(parent, "screen") else None)
            if pantalla is None:
                from qgis.PyQt.QtWidgets import QApplication
                pantalla = QApplication.primaryScreen()
            alto_max = int(pantalla.availableGeometry().height() * 0.85) - 70
        except Exception:
            pass
        if not pm.isNull() and pm.height() > alto_max:
            suave = _enum("SmoothTransformation", "TransformationMode.SmoothTransformation")
            # no bajar del 75 % (900 px): el texto de la lámina debe seguir legible; si no cabe, se desplaza
            pm = pm.scaledToHeight(max(alto_max, 900), suave)
        self.imagen = QLabel()
        self.imagen.setPixmap(pm)
        self.imagen.setAlignment(_enum("AlignCenter", "AlignmentFlag.AlignCenter"))
        if pm.isNull():
            self.imagen.setText("RiesgoGIS — Análisis de amenazas naturales y exposición de la población")
        zona = QScrollArea()
        zona.setWidget(self.imagen)
        zona.setWidgetResizable(True)
        zona.setFrameShape(QScrollArea.Shape.NoFrame if hasattr(QScrollArea, "Shape") else QScrollArea.NoFrame)
        barra = 0 if pm.height() <= alto_max else 20      # espacio para la barra de desplazamiento
        zona.setMinimumSize(min(pm.width() + 4 + barra, 940), min(pm.height() + 4, max(alto_max, 300) + 4))
        caja.addWidget(zona)
        pie = QHBoxLayout()
        texto = QLabel(f"Versión {version()} · <a href='{SITIO}'>vectorgeoespacial.com</a>")
        texto.setOpenExternalLinks(True)
        pie.addWidget(texto)
        pie.addStretch(1)
        cerrar = _enum_botones()
        botones = QDialogButtonBox(cerrar)
        boton = botones.button(cerrar)
        if boton is not None:
            boton.setText("Cerrar")
        botones.rejected.connect(self.reject)
        botones.accepted.connect(self.accept)
        pie.addWidget(botones)
        caja.addLayout(pie)


def _enum_botones():
    b = getattr(QDialogButtonBox, "Close", None)
    if b is None:
        b = QDialogButtonBox.StandardButton.Close
    return b


def abrir(parent=None):
    if parent is None:
        try:
            from qgis.utils import iface
            parent = iface.mainWindow()
        except Exception:
            parent = None
    dlg = DialogoAcerca(parent)
    dlg.show()
    return dlg
