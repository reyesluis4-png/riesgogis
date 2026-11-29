# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
import os

from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QMenu

try:                                    # Qt6 / QGIS 4: QAction vive en QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:                     # Qt5 / QGIS 3
    from qgis.PyQt.QtWidgets import QAction

from .core import MOTORES
from .interfaz import ICONO_AYUDA, ICONO_PLUGIN, ICONO_SEPARAR, MODULOS, ruta_icono
from .qgis_proc.provider import RiesgoGISProvider

MENU = "&RiesgoGIS"


class RiesgoGISPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.acciones = []
        self.menu = None
        self.dir = os.path.dirname(__file__)

    def initProcessing(self):  # noqa: N802
        reg = QgsApplication.processingRegistry()
        previo = reg.providerById("riesgogis")
        if previo is not None:                 # recarga en caliente: se reemplaza el proveedor anterior
            reg.removeProvider(previo)
        self.provider = RiesgoGISProvider()
        if not reg.addProvider(self.provider):
            self.provider = None               # QGIS lo rechazó (y destruyó): no se vuelve a tocar

    def initGui(self):  # noqa: N802
        self.initProcessing()
        ventana = self.iface.mainWindow()
        icono = QIcon(ruta_icono(ICONO_PLUGIN))
        self.menu = QMenu("RiesgoGIS", ventana)
        self.menu.setIcon(icono)
        self.submenus = []
        for modulo, ico_mod, items in MODULOS:
            sub = self.menu.addMenu(QIcon(ruta_icono(ico_mod)), modulo)
            self.submenus.append(sub)
            for motor_id, ico, etiqueta in items:
                motor = MOTORES.get(motor_id)
                if motor is None:
                    continue
                a = QAction(QIcon(ruta_icono(ico)), etiqueta + "…", ventana)
                a.setToolTip(motor.descripcion)
                a.setStatusTip(motor.titulo)
                a.triggered.connect(lambda _=False, m=motor_id: self._abrir(m))
                sub.addAction(a)
                self.acciones.append(a)
        # motores registrados que aún no están en la tabla de módulos: no se pierden
        en_tabla = {mid for _, _, items in MODULOS for mid, _, _ in items}
        otros = [m for m in MOTORES.values() if m.id not in en_tabla]
        if otros:
            sub = self.menu.addMenu(icono, "Otros")
            for m in otros:
                a = QAction(icono, m.titulo + "…", ventana)
                a.triggered.connect(lambda _=False, mid=m.id: self._abrir(mid))
                sub.addAction(a)
                self.acciones.append(a)
        self.menu.addSeparator()
        sep = QAction(QIcon(ruta_icono(ICONO_SEPARAR)), "Separar capas de un GeoPackage (Censo, IDE)…", ventana)
        sep.setToolTip("Un archivo por capa, con filtro por atributo o por la extensión del mapa")
        sep.triggered.connect(self._separar)
        self.menu.addAction(sep)
        self.acciones.append(sep)
        doc = QAction(QIcon(ruta_icono(ICONO_AYUDA)), "Estándar de datos y ayuda", ventana)
        doc.triggered.connect(self._ayuda)
        self.menu.addAction(doc)
        self.acciones.append(doc)
        acerca = QAction(icono, "Acerca de RiesgoGIS…", ventana)
        acerca.triggered.connect(self._acerca)
        self.menu.addAction(acerca)
        self.acciones.append(acerca)
        # se guarda la acción que crea addMenu: setMenu() del botón cambia menuAction() del menú
        self.accion_menu = self.iface.pluginMenu().addMenu(self.menu)
        # botón de la barra: abre el mismo menú con un clic
        principal = QAction(icono, "RiesgoGIS", ventana)
        principal.setMenu(self.menu)
        principal.triggered.connect(self._menu_en_boton)
        self.iface.addToolBarIcon(principal)
        self.acciones.append(principal)
        self.principal = principal
        try:
            from qgis.PyQt.QtWidgets import QToolButton
            boton = self.iface.pluginToolBar().widgetForAction(principal)
            modo = getattr(QToolButton, "InstantPopup", None)
            if modo is None:
                modo = QToolButton.ToolButtonPopupMode.InstantPopup
            if boton is not None:
                boton.setPopupMode(modo)
        except Exception:                       # la barra puede no existir (QGIS sin interfaz)
            pass

    def _menu_en_boton(self):
        from qgis.PyQt.QtGui import QCursor
        self.menu.popup(QCursor.pos())

    def unload(self):
        if self.provider:
            try:
                QgsApplication.processingRegistry().removeProvider(self.provider)
            except RuntimeError:               # el objeto C++ ya no existe
                pass
            self.provider = None
        if self.menu:
            self.iface.pluginMenu().removeAction(getattr(self, "accion_menu", None) or self.menu.menuAction())
            self.menu.deleteLater()
            self.menu = None
        self.iface.removeToolBarIcon(self.principal)
        self.acciones = []

    def _abrir(self, motor_id):
        import processing
        processing.execAlgorithmDialog(f"riesgogis:{motor_id}")

    def _ayuda(self):
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.join(self.dir, "ESTANDAR.md")))

    def _acerca(self):
        from .herramientas.acerca import abrir
        self._dlg_acerca = abrir(self.iface.mainWindow())

    def _separar(self):
        from .herramientas.separar_gpkg import abrir
        self._dlg_separar = abrir()
