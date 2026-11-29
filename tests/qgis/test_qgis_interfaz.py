# SPDX-License-Identifier: GPL-3.0-or-later
"""Interfaz en QGIS: algoritmos de Processing (grupos, iconos, selector de DEM), menú con
submenús, diálogo «Acerca de» y desmontaje limpio del complemento."""
import pytest

pytestmark = pytest.mark.qgis


def test_algoritmos(qgis_app):
    from qgis.core import QgsApplication
    from riesgogis.core import MOTORES
    from riesgogis.interfaz import MODULOS
    reg = QgsApplication.processingRegistry()
    algs = reg.providerById("riesgogis").algorithms()
    assert len(algs) == len(MOTORES)
    assert {a.group() for a in algs} == {m[0] for m in MODULOS}
    for a in algs:
        assert not a.icon().isNull(), a.name()
        if a.parameterDefinition("IN_dem") is not None:
            p = a.parameterDefinition("SRC_dem")
            assert p is not None and len(p.options()) == 3 and "GEM-15 terreno" in p.options()[1], a.name()
    fuego = reg.algorithmById("riesgogis:propagacion_incendio")
    assert fuego.groupId() == "incendios_forestales"
    assert fuego.parameterDefinition("P_ignicion").flags() & fuego.parameterDefinition("P_ignicion").FlagOptional \
        if hasattr(fuego.parameterDefinition("P_ignicion"), "FlagOptional") else True


def test_menu_acerca_y_unload(qgis_app):
    from qgis.PyQt.QtWidgets import QMainWindow, QMenu, QToolBar
    from riesgogis.core import MOTORES
    from riesgogis.interfaz import MODULOS
    from riesgogis.plugin import RiesgoGISPlugin

    class Iface:
        def __init__(self):
            self.v = QMainWindow()
            self.m = QMenu("Complementos", self.v)
            self.b = QToolBar(self.v)

        def mainWindow(self): return self.v  # noqa: E704,N802
        def pluginMenu(self): return self.m  # noqa: E704,N802
        def pluginToolBar(self): return self.b  # noqa: E704,N802
        def addToolBarIcon(self, a): self.b.addAction(a)  # noqa: E704,N802
        def removeToolBarIcon(self, a): self.b.removeAction(a)  # noqa: E704,N802

    iface = Iface()
    pl = RiesgoGISPlugin(iface)
    pl.initGui()
    subs = [a for a in pl.menu.actions() if a.menu() is not None]
    assert [a.text() for a in subs] == [m[0] for m in MODULOS]
    assert sum(len(a.menu().actions()) for a in subs) == len(MOTORES)
    assert all(not h.icon().isNull() for a in subs for h in a.menu().actions())
    planas = [a.text() for a in pl.menu.actions() if a.menu() is None and not a.isSeparator()]
    assert planas == ["Separar capas de un GeoPackage (Censo, IDE)…", "Estándar de datos y ayuda", "Acerca de RiesgoGIS…"]
    next(a for a in pl.menu.actions() if a.text() == "Acerca de RiesgoGIS…").trigger()
    qgis_app.processEvents()
    assert pl._dlg_acerca.isVisible() and not pl._dlg_acerca.imagen.pixmap().isNull()
    pl._dlg_acerca.close()
    pl.unload()
    assert not iface.m.actions(), "al desactivar no debe quedar el menú en Complementos"
