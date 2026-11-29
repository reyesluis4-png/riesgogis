# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Separar un GeoPackage de varias capas (p. ej. la cartografía del Censo 2024 del INE)
en un archivo por capa, con filtro opcional por atributo o por la extensión del mapa.

En QGIS (3.22 a 4.x): abra *Complementos → Consola de Python → Mostrar editor*, abra este
archivo y pulse *Ejecutar script*. Aparece el formulario.

Sin QGIS (OSGeo4W Shell o Python con GDAL):
    python separar_gpkg.py CPV24.gpkg salida/ --capas Manzanas_CPV24 Comunal_CPV24 \
        --where "COMUNA = 'VALPARAÍSO'" --formato GPKG

Autor: Vector Geoespacial (RiesgoGIS). Usa solo GDAL/OGR, incluido en QGIS."""
import os
import re
import sys

from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()

FORMATOS = {  # etiqueta: (driver, extensión)
    "GeoPackage (un archivo por capa)": ("GPKG", ".gpkg"),
    "GeoPackage (un solo archivo con las capas elegidas)": ("GPKG1", ".gpkg"),
    "Shapefile (nombres de campo hasta 10 letras)": ("ESRI Shapefile", ".shp"),
    "GeoJSON": ("GeoJSON", ".geojson"),
    "FlatGeobuf": ("FlatGeobuf", ".fgb"),
}


# --------------------------------------------------------------------- núcleo (sin Qt)
def listar_capas(ruta):
    """[(nombre, tipo de geometría, número de entidades, código EPSG o '', [campos])]"""
    ds = ogr.Open(ruta)
    if ds is None:
        raise ValueError(f"No se pudo abrir {ruta}")
    out = []
    for i in range(ds.GetLayerCount()):
        ly = ds.GetLayer(i)
        srs = ly.GetSpatialRef()
        epsg = ""
        if srs is not None:
            srs.AutoIdentifyEPSG()
            epsg = srs.GetAuthorityCode(None) or ""
        defn = ly.GetLayerDefn()
        campos = [defn.GetFieldDefn(k).GetName() for k in range(defn.GetFieldCount())]
        out.append((ly.GetName(), ogr.GeometryTypeToName(ly.GetGeomType()),
                    ly.GetFeatureCount(), epsg, campos))
    return out


def nombre_archivo(capa):
    s = re.sub(r"[^\w\-]+", "_", capa, flags=re.UNICODE).strip("_")
    return s or "capa"


def _extension_en_capa(ruta, capa, extension):
    """extension = (xmin, ymin, xmax, ymax, wkt_o_epsg) -> caja en el SRC de la capa."""
    if extension is None:
        return None
    xmin, ymin, xmax, ymax, src = extension
    ds = ogr.Open(ruta)
    srs_capa = ds.GetLayerByName(capa).GetSpatialRef()
    if srs_capa is None or src in (None, ""):
        return (xmin, ymin, xmax, ymax)
    s = osr.SpatialReference()
    if isinstance(src, int) or str(src).isdigit():
        s.ImportFromEPSG(int(src))
    else:
        s.SetFromUserInput(str(src))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    c = srs_capa.Clone()
    c.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if s.IsSame(c):
        return (xmin, ymin, xmax, ymax)
    ct = osr.CoordinateTransformation(s, c)
    return ct.TransformBounds(xmin, ymin, xmax, ymax, 21)


def separar(origen, capas, carpeta, formato="GeoPackage (un archivo por capa)", where=None,
            extension=None, sobrescribir=True, progreso=None, cancelado=None, log=print):
    """Copia cada capa a la carpeta. Devuelve [(capa, ruta, entidades o None, error o None)].
    where: filtro SQL (se aplica solo a las capas que tienen los campos que menciona).
    extension: (xmin, ymin, xmax, ymax, src) para quedarse con lo que la intersecta."""
    driver, ext = FORMATOS[formato]
    un_archivo = driver == "GPKG1"
    if un_archivo:
        driver = "GPKG"
    os.makedirs(carpeta, exist_ok=True)
    info = {c[0]: c for c in listar_capas(origen)}
    total = sum(max(info[c][2], 1) for c in capas) or 1
    hecho = 0
    resultados = []
    destino_unico = os.path.join(carpeta, os.path.splitext(os.path.basename(origen))[0] + "_seleccion.gpkg")
    if un_archivo and sobrescribir and os.path.exists(destino_unico):
        gdal.GetDriverByName("GPKG").Delete(destino_unico)
    for k, capa in enumerate(capas):
        if cancelado and cancelado():
            log("Cancelado.")
            break
        n_capa = max(info[capa][2], 1)
        destino = destino_unico if un_archivo else os.path.join(carpeta, nombre_archivo(capa) + ext)
        if not un_archivo and os.path.exists(destino):
            if not sobrescribir:
                resultados.append((capa, destino, None, "ya existe (no se sobrescribió)"))
                hecho += n_capa
                continue
            gdal.GetDriverByName(driver).Delete(destino)
        # el filtro solo se aplica si la capa tiene todos los campos que nombra
        w = None
        if where:
            campos = set(f.lower() for f in info[capa][4])
            palabras = set()
            for comillas, simple in re.findall(r'"([^"]+)"|\b([^\W\d]\w*)\b', where):
                palabras.add((comillas or simple).lower())
            reservadas = {"and", "or", "not", "in", "like", "ilike", "is", "null", "between", "true", "false"}
            faltan = [p for p in palabras - reservadas if p not in campos and not _es_literal(p, where)]
            if faltan:
                log(f"  {capa}: el filtro no aplica (no tiene {', '.join(sorted(faltan))}); se copia completa")
            else:
                w = where

        def cb(pct, _msg, _data, base=hecho, n=n_capa):
            if progreso:
                progreso(min(100.0, 100.0 * (base + pct * n) / total))
            return 0 if (cancelado and cancelado()) else 1
        opciones = dict(format=driver, layerName=capa if driver == "GPKG" else None,
                        geometryType="PROMOTE_TO_MULTI" if driver in ("ESRI Shapefile",) else None,
                        where=w, callback=cb,
                        layerCreationOptions=(["SPATIAL_INDEX=YES"] if driver in ("GPKG", "FlatGeobuf") else
                                              ["ENCODING=UTF-8"] if driver == "ESRI Shapefile" else None))
        caja = _extension_en_capa(origen, capa, extension)
        if caja is not None:
            opciones["spatFilter"] = list(caja)
        if un_archivo and os.path.exists(destino):
            opciones["accessMode"] = "overwrite"
        opciones = {a: b for a, b in opciones.items() if b is not None}
        try:
            ds = gdal.VectorTranslate(destino, origen, options=gdal.VectorTranslateOptions(
                layers=[capa], **opciones))
            ly = ds.GetLayerByName(capa) if driver == "GPKG" else ds.GetLayer(0)
            n = ly.GetFeatureCount()
            ds = None
            resultados.append((capa, destino, n, None))
            log(f"  {capa}: {n} entidades → {destino}")
        except Exception as e:                                  # sigue con las demás capas
            resultados.append((capa, destino, None, str(e)))
            log(f"  {capa}: ERROR {e}")
        hecho += n_capa
        if progreso:
            progreso(100.0 * hecho / total)
    return resultados


def _es_literal(palabra, where):
    """True si la palabra aparece solo dentro de comillas simples (es un valor, no un campo)."""
    sin_literales = re.sub(r"'(?:[^']|'')*'", " ", where)
    return not re.search(r"\b" + re.escape(palabra) + r"\b", sin_literales, flags=re.IGNORECASE)


# --------------------------------------------------------------------- formulario (QGIS)
def _enum(ruta):
    """Enumeraciones de Qt6 (QGIS 4) con alcance completo y su forma corta de Qt5 (QGIS 3).
    _enum('Qt.ItemFlag.ItemIsUserCheckable')"""
    from qgis.PyQt import QtCore, QtWidgets
    partes = ruta.split(".")
    base = QtCore.Qt if partes[0] == "Qt" else getattr(QtWidgets, partes[0])
    obj = base
    try:
        for p in partes[1:]:
            obj = getattr(obj, p)
        return obj
    except AttributeError:
        return getattr(base, partes[-1])


def crear_dialogo(iface=None, ruta_inicial=None):
    from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
                                     QPushButton, QTableWidget, QTableWidgetItem, QFileDialog, QComboBox,
                                     QCheckBox, QProgressBar, QPlainTextEdit)

    CHECK = _enum("Qt.ItemFlag.ItemIsUserCheckable")
    ENABLED = _enum("Qt.ItemFlag.ItemIsEnabled")
    CHECKED = _enum("Qt.CheckState.Checked")
    UNCHECKED = _enum("Qt.CheckState.Unchecked")
    STRETCH = _enum("QHeaderView.ResizeMode.Stretch")
    CONTENTS = _enum("QHeaderView.ResizeMode.ResizeToContents")
    NO_EDIT = _enum("QAbstractItemView.EditTrigger.NoEditTriggers")

    class Dialogo(QDialog):
        def __init__(self):
            super().__init__(iface.mainWindow() if iface else None)
            self.setWindowTitle("Separar capas de un GeoPackage")
            self.resize(760, 640)
            self._cancelar = False
            self._capas = []
            L = QVBoxLayout(self)
            g = QGridLayout()
            g.addWidget(QLabel("GeoPackage de origen:"), 0, 0)
            self.origen = QLineEdit()
            g.addWidget(self.origen, 0, 1)
            b = QPushButton("Examinar…")
            b.clicked.connect(self.elegir_origen)
            g.addWidget(b, 0, 2)
            g.addWidget(QLabel("Carpeta de salida:"), 1, 0)
            self.carpeta = QLineEdit()
            g.addWidget(self.carpeta, 1, 1)
            b = QPushButton("Examinar…")
            b.clicked.connect(self.elegir_carpeta)
            g.addWidget(b, 1, 2)
            g.addWidget(QLabel("Formato:"), 2, 0)
            self.formato = QComboBox()
            self.formato.addItems(list(FORMATOS))
            g.addWidget(self.formato, 2, 1, 1, 2)
            L.addLayout(g)
            self.tabla = QTableWidget(0, 5)
            self.tabla.setHorizontalHeaderLabels(["Capa", "Geometría", "Entidades", "EPSG", "Campos"])
            hh = self.tabla.horizontalHeader()
            hh.setSectionResizeMode(0, CONTENTS)
            hh.setSectionResizeMode(4, STRETCH)
            self.tabla.setEditTriggers(NO_EDIT)
            self.tabla.itemSelectionChanged.connect(self.mostrar_campos)
            L.addWidget(self.tabla, 1)
            h = QHBoxLayout()
            for txt, val in (("Marcar todas", True), ("Desmarcar todas", False)):
                b = QPushButton(txt)
                b.clicked.connect(lambda _=False, v=val: self.marcar(v))
                h.addWidget(b)
            h.addStretch(1)
            L.addLayout(h)
            g2 = QGridLayout()
            g2.addWidget(QLabel("Filtro (opcional):"), 0, 0)
            self.where = QLineEdit()
            self.where.setPlaceholderText("Ej.: COMUNA = 'VALPARAÍSO'   ·   CUT IN ('05101','05109')")
            g2.addWidget(self.where, 0, 1)
            self.campos = QLabel("")
            self.campos.setWordWrap(True)
            self.campos.setStyleSheet("color:#555")
            g2.addWidget(self.campos, 1, 1)
            self.solo_ext = QCheckBox("Solo lo que está en la extensión actual del mapa")
            g2.addWidget(self.solo_ext, 2, 1)
            self.cargar = QCheckBox("Agregar los resultados al proyecto")
            self.cargar.setChecked(True)
            g2.addWidget(self.cargar, 3, 1)
            if iface is None:
                self.solo_ext.setEnabled(False)
                self.cargar.setEnabled(False)
            L.addLayout(g2)
            self.barra = QProgressBar()
            self.barra.setRange(0, 100)
            L.addWidget(self.barra)
            self.registro = QPlainTextEdit()
            self.registro.setReadOnly(True)
            self.registro.setMaximumHeight(130)
            L.addWidget(self.registro)
            h = QHBoxLayout()
            h.addStretch(1)
            self.b_ejecutar = QPushButton("Separar")
            self.b_ejecutar.clicked.connect(self.ejecutar)
            self.b_cancelar = QPushButton("Cancelar")
            self.b_cancelar.setEnabled(False)
            self.b_cancelar.clicked.connect(lambda: setattr(self, "_cancelar", True))
            b = QPushButton("Cerrar")
            b.clicked.connect(self.close)
            for x in (self.b_ejecutar, self.b_cancelar, b):
                h.addWidget(x)
            L.addLayout(h)
            self.origen.editingFinished.connect(lambda: self.leer(self.origen.text()))
            if ruta_inicial:
                self.origen.setText(ruta_inicial)
                self.leer(ruta_inicial)

        # -- acciones
        def log(self, m):
            self.registro.appendPlainText(m)
            from qgis.PyQt.QtWidgets import QApplication
            QApplication.processEvents()

        def elegir_origen(self):
            r, _ = QFileDialog.getOpenFileName(self, "GeoPackage de origen", os.path.dirname(self.origen.text()),
                                               "GeoPackage (*.gpkg);;Todos (*.*)")
            if r:
                self.origen.setText(r)
                self.leer(r)

        def elegir_carpeta(self):
            r = QFileDialog.getExistingDirectory(self, "Carpeta de salida",
                                                 self.carpeta.text() or os.path.dirname(self.origen.text()))
            if r:
                self.carpeta.setText(r)

        def leer(self, ruta):
            self.tabla.setRowCount(0)
            if not ruta or not os.path.exists(ruta):
                return
            try:
                self._capas = listar_capas(ruta)
            except Exception as e:
                self.log(f"No se pudo leer: {e}")
                return
            self.tabla.setRowCount(len(self._capas))
            for i, (nom, geom, n, epsg, campos) in enumerate(self._capas):
                it = QTableWidgetItem(nom)
                it.setFlags(CHECK | ENABLED)
                it.setCheckState(CHECKED)
                self.tabla.setItem(i, 0, it)
                for j, v in enumerate((geom, f"{n:,}".replace(",", "."), epsg, ", ".join(campos)), start=1):
                    self.tabla.setItem(i, j, QTableWidgetItem(str(v)))
            if not self.carpeta.text():
                self.carpeta.setText(os.path.join(os.path.dirname(ruta),
                                                  os.path.splitext(os.path.basename(ruta))[0] + "_capas"))
            self.log(f"{len(self._capas)} capas en {os.path.basename(ruta)}")

        def mostrar_campos(self):
            filas = {i.row() for i in self.tabla.selectedItems()}
            if filas:
                f = min(filas)
                self.campos.setText(f"Campos de {self._capas[f][0]}: {', '.join(self._capas[f][4])}")

        def marcar(self, v):
            for i in range(self.tabla.rowCount()):
                self.tabla.item(i, 0).setCheckState(CHECKED if v else UNCHECKED)

        def elegidas(self):
            return [self.tabla.item(i, 0).text() for i in range(self.tabla.rowCount())
                    if self.tabla.item(i, 0).checkState() == CHECKED]

        def ejecutar(self):
            capas = self.elegidas()
            if not capas:
                self.log("Marque al menos una capa.")
                return
            if not self.carpeta.text():
                self.log("Indique la carpeta de salida.")
                return
            ext = None
            if self.solo_ext.isChecked() and iface is not None:
                r = iface.mapCanvas().extent()
                crs = iface.mapCanvas().mapSettings().destinationCrs()
                ext = (r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum(), crs.toWkt())
                self.log(f"Extensión del mapa ({crs.authid()}): {r.toString(2)}")
            self._cancelar = False
            self.b_ejecutar.setEnabled(False)
            self.b_cancelar.setEnabled(True)
            self.barra.setValue(0)

            def prog(p):
                self.barra.setValue(int(p))
                from qgis.PyQt.QtWidgets import QApplication
                QApplication.processEvents()
            try:
                res = separar(self.origen.text(), capas, self.carpeta.text(), self.formato.currentText(),
                              self.where.text().strip() or None, ext, progreso=prog,
                              cancelado=lambda: self._cancelar, log=self.log)
            finally:
                self.b_ejecutar.setEnabled(True)
                self.b_cancelar.setEnabled(False)
            ok = [r for r in res if r[3] is None]
            self.log(f"Listo: {len(ok)} de {len(capas)} capas en {self.carpeta.text()}")
            self.resultados = res
            if self.cargar.isChecked() and iface is not None:
                from qgis.core import QgsVectorLayer, QgsProject
                for capa, ruta, n, err in ok:
                    fuente = f"{ruta}|layername={capa}" if ruta.endswith(".gpkg") else ruta
                    ly = QgsVectorLayer(fuente, capa, "ogr")
                    if ly.isValid():
                        QgsProject.instance().addMapLayer(ly)

    return Dialogo()


def abrir(ruta_inicial=None):
    """Muestra el formulario dentro de QGIS. Si la capa activa es un GeoPackage, lo propone."""
    try:
        from qgis.utils import iface
    except ImportError:
        iface = None
    if ruta_inicial is None and iface is not None and iface.activeLayer() is not None:
        src = iface.activeLayer().source().split("|")[0]
        if src.lower().endswith(".gpkg"):
            ruta_inicial = src
    d = crear_dialogo(iface, ruta_inicial)
    d.show()
    globals()["_dialogo_separar"] = d          # que no lo recoja el recolector de basura
    return d


# --------------------------------------------------------------------- línea de comandos
def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="Separa las capas de un GeoPackage")
    p.add_argument("origen")
    p.add_argument("carpeta", nargs="?")
    p.add_argument("--capas", nargs="*", help="nombres de capa (por defecto todas)")
    p.add_argument("--where", help="filtro SQL, ej. \"COMUNA = 'VALPARAÍSO'\"")
    p.add_argument("--bbox", nargs=5, metavar=("XMIN", "YMIN", "XMAX", "YMAX", "EPSG"),
                   help="solo lo que intersecta la caja (en el EPSG indicado)")
    p.add_argument("--formato", default="GPKG", choices=["GPKG", "GPKG1", "SHP", "GeoJSON", "FlatGeobuf"])
    p.add_argument("--listar", action="store_true", help="solo lista las capas")
    a = p.parse_args(argv)
    capas = listar_capas(a.origen)
    if a.listar or not a.carpeta:
        for nom, geom, n, epsg, campos in capas:
            print(f"{nom:28s} {geom:16s} {n:>9}  EPSG:{epsg}  campos: {', '.join(campos)}")
        return
    clave = {"GPKG": 0, "GPKG1": 1, "SHP": 2, "GeoJSON": 3, "FlatGeobuf": 4}[a.formato]
    bbox = None
    if a.bbox:
        bbox = tuple(float(v) for v in a.bbox[:4]) + (int(a.bbox[4]),)
    elegidas = a.capas or [c[0] for c in capas]

    def prog(x):
        sys.stdout.write(f"\r{x:5.1f} %")
        sys.stdout.flush()
    res = separar(a.origen, elegidas, a.carpeta, list(FORMATOS)[clave], a.where, bbox, progreso=prog,
                  log=lambda m: print("\n" + m))
    print()
    errores = [r for r in res if r[3]]
    sys.exit(1 if errores else 0)


if __name__ in ("__main__", "__console__"):
    try:
        from qgis.utils import iface as _iface
        _en_qgis = _iface is not None
    except ImportError:
        _en_qgis = False
    if _en_qgis:
        abrir()
    else:
        main()
