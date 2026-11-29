# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Algoritmo de Processing genérico: se construye a partir de la declaración de un
motor (insumos + parámetros), así cada motor nuevo aparece solo en la caja de
herramientas sin escribir interfaz."""

from qgis.core import (QgsCoordinateReferenceSystem, QgsProcessingAlgorithm,
                       QgsProcessingContext, QgsProcessingException,
                       QgsProcessingLayerPostProcessorInterface, QgsProcessingOutputFile,
                       QgsProcessingOutputString, QgsProcessingParameterBoolean,
                       QgsProcessingParameterExtent,
                       QgsProcessingParameterFile, QgsProcessingParameterFolderDestination,
                       QgsProcessingParameterNumber, QgsProcessingParameterRasterLayer,
                       QgsProcessingParameterString, QgsProcessingParameterVectorLayer,
                       QgsProcessingParameterPoint, QgsProcessingParameterEnum)
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon

from ..interfaz import icono_de, id_grupo, modulo_de

from ..core import ejecutar
from .compat import FLAG_ADVANCED, NUM_DOUBLE, NUM_INTEGER, VECTOR_ANY
from .estilos_qgis import estilizar_capa

_POSTPROC = []          # QGIS no guarda referencia a los post-procesadores: los mantenemos vivos

TITULOS_ADAPTADOR = {
    "copernicus_dem": "Copernicus GLO-30",
    "gem15_dtm": "GEM-15 terreno (Google, 15 m)",
    "gem15_dsm": "GEM-15 superficie (Google, 15 m)",
    "sentinel2_dnbr": "Sentinel-2",
    "osm_exposicion": "OpenStreetMap",
    "osm_agua": "OpenStreetMap",
    "osm_red": "OpenStreetMap (calles, veredas, escaleras)",
    "osm_servicios": "OpenStreetMap (bomberos, salud, policía)",
    "exposicion_auto": "edificios Microsoft + OSM",
    "ms_edificios": "edificios Microsoft",
    "shoa_tsunami": "SHOA (BCN)",
    "sernageomin_peligros": "SERNAGEOMIN",
    "conaf_usos": "CONAF (IDE Minagri)",
    "sentinel2_humedad": "Sentinel-2 más reciente",
    "open_meteo": "Open-Meteo",
    "sentinel1_rtc": "Sentinel-1 (Planetary Computer)",
}
# fuentes de elevación elegibles cuando el insumo DEM queda vacío
FUENTES_DEM = [("copernicus_dem", "Copernicus GLO-30 (30 m, superficie)"),
               ("gem15_dtm", "GEM-15 terreno desnudo (Google, 15 m, experimental)"),
               ("gem15_dsm", "GEM-15 superficie (Google, 15 m, experimental)")]
CON_JSON_OVERPASS = ("osm_exposicion", "osm_agua", "osm_red", "osm_servicios", "exposicion_auto", "ms_edificios", "open_meteo")


class _PostEstilo(QgsProcessingLayerPostProcessorInterface):
    def __init__(self, nombre, motor):
        super().__init__()
        self.nombre, self.motor = nombre, motor

    def postProcessLayer(self, layer, context, feedback):  # noqa: N802
        try:
            estilizar_capa(layer, self.nombre, self.motor)
        except Exception as e:  # el estilo nunca debe hacer fallar el algoritmo
            feedback.pushWarning(f"No se pudo aplicar estilo a {self.nombre}: {e}")


class AlgoritmoMotor(QgsProcessingAlgorithm):
    def __init__(self, motor):
        super().__init__()
        self.motor = motor

    # ----------------------------------------------------------- identidad
    def tr(self, s):
        return QCoreApplication.translate("RiesgoGIS", s)

    def createInstance(self):  # noqa: N802
        return AlgoritmoMotor(self.motor)

    def name(self):
        return self.motor.id

    def displayName(self):  # noqa: N802
        return self.motor.titulo

    def group(self):
        return modulo_de(self.motor.id) or self.motor.grupo

    def groupId(self):  # noqa: N802
        return id_grupo(self.group())

    def shortHelpString(self):  # noqa: N802
        ins = "".join(f"<li><b>{i.titulo}</b>: {i.ayuda or ('vacío = ' + TITULOS_ADAPTADOR.get(i.adaptador_defecto, 'se omite'))}</li>"
                      for i in self.motor.insumos)
        return (f"<p>{self.motor.descripcion}</p><p><b>Insumos</b></p><ul>{ins}</ul>"
                f"<p>Los resultados se guardan en la carpeta indicada: GeoTIFF con estilo, "
                f"<i>resultados.gpkg</i> (incluye tablas de trazabilidad <i>rg_capas</i> y "
                f"<i>rg_ejecuciones</i>), <i>reporte.md</i> y <i>resumen.json</i>.</p>"
                f"<p><i>{self.motor.advertencia}</i></p>")

    def icon(self):
        return QIcon(icono_de(self.motor.id))

    # ----------------------------------------------------------- parámetros
    def _avanzado(self, p):
        p.setFlags(p.flags() | FLAG_ADVANCED)
        return p

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterExtent("EXTENT", self.tr("Área de estudio")))
        for ins in self.motor.insumos:
            defecto = TITULOS_ADAPTADOR.get(ins.adaptador_defecto)
            etiqueta = ins.titulo + (f" [vacío = {defecto}]" if defecto else "")
            if ins.tipo == "servicio":
                pass                              # sin capa: solo sus opciones (ej. meteorología)
            elif ins.tipo == "raster":
                self.addParameter(QgsProcessingParameterRasterLayer(
                    f"IN_{ins.nombre}", etiqueta, optional=True))
            else:
                self.addParameter(QgsProcessingParameterVectorLayer(
                    f"IN_{ins.nombre}", etiqueta, [VECTOR_ANY], optional=True))
            if ins.adaptador_defecto == "copernicus_dem":
                par = QgsProcessingParameterEnum(
                    f"SRC_{ins.nombre}", f"{ins.titulo}: fuente si está vacío",
                    options=[t for _, t in FUENTES_DEM], defaultValue=0)
                if hasattr(par, "setHelp"):
                    par.setHelp("GEM-15 (Google, CC-BY 4.0) da terreno desnudo a 15 m: mejor para cotas de "
                                "tsunami y pendientes de calles. Es experimental; sus huecos (agua, salares) "
                                "se rellenan con Copernicus.")
                self.addParameter(par)
            if not ins.requerido and ins.adaptador_defecto and ins.tipo != "servicio":
                self.addParameter(QgsProcessingParameterBoolean(
                    f"OMITIR_{ins.nombre}", f"No usar {defecto} para «{ins.titulo}» si está vacío",
                    defaultValue=False))
            for k, v in ins.opciones_defecto.items():
                self.addParameter(QgsProcessingParameterString(
                    f"OPT_{ins.nombre}_{k}", ins.opciones_titulos.get(k, f"{ins.titulo}: {k}"),
                    defaultValue=str(v), optional=(str(v) == "")))
            if ins.adaptador_defecto in CON_JSON_OVERPASS:
                self.addParameter(self._avanzado(QgsProcessingParameterFile(
                    f"OSMJSON_{ins.nombre}", f"{ins.titulo}: respuesta ya descargada (JSON de Overpass u Open-Meteo, opcional)",
                    extension="json", optional=True)))
        for p in self.motor.parametros:
            if p.tipo in ("float", "int"):
                kw = dict(type=NUM_DOUBLE if p.tipo == "float" else NUM_INTEGER,
                          defaultValue=p.defecto)
                if p.minimo is not None:
                    kw["minValue"] = p.minimo
                if p.maximo is not None:
                    kw["maxValue"] = p.maximo
                par = QgsProcessingParameterNumber(f"P_{p.nombre}", p.titulo, **kw)
            elif p.tipo == "bool":
                par = QgsProcessingParameterBoolean(f"P_{p.nombre}", p.titulo, defaultValue=p.defecto)
            elif p.tipo == "punto":
                par = QgsProcessingParameterPoint(f"P_{p.nombre}", p.titulo, optional=True)
            else:
                d = ", ".join(f"{x:g}" for x in p.defecto) if p.tipo == "lista_float" else str(p.defecto)
                par = QgsProcessingParameterString(f"P_{p.nombre}", p.titulo, defaultValue=d)
            if p.ayuda and hasattr(par, "setHelp"):
                par.setHelp(p.ayuda)
            self.addParameter(par)
        self.addParameter(self._avanzado(QgsProcessingParameterNumber(
            "RES", "Resolución de análisis (m)", type=NUM_DOUBLE, defaultValue=30.0,
            minValue=1.0, maxValue=500.0)))
        self.addParameter(QgsProcessingParameterBoolean("CARGAR", "Cargar resultados en el proyecto",
                                                        defaultValue=True))
        self.addParameter(QgsProcessingParameterFolderDestination("OUTPUT", "Carpeta de resultados"))
        self.addOutput(QgsProcessingOutputFile("REPORTE", "Reporte"))
        self.addOutput(QgsProcessingOutputString("RESUMEN", "Resumen (JSON)"))

    # ----------------------------------------------------------- ejecución
    def _fuente_capa(self, parameters, nombre, tipo, context, feedback):
        if tipo == "servicio":
            return None
        clave = f"IN_{nombre}"
        if parameters.get(clave) in (None, ""):
            return None
        if tipo == "raster":
            lyr = self.parameterAsRasterLayer(parameters, clave, context)
            if lyr is None:
                return None
            if lyr.providerType() != "gdal":
                raise QgsProcessingException(f"La capa raster '{lyr.name()}' debe ser un archivo (proveedor GDAL)")
            return {"adaptador": "raster_local", "ruta": lyr.source(), "titulo": lyr.name(),
                    "fuente": f"Capa QGIS: {lyr.name()}"}
        ruta = self.parameterAsCompatibleSourceLayerPath(parameters, clave, context,
                                                         ["gpkg", "shp", "geojson"], "gpkg", feedback)
        lyr = self.parameterAsVectorLayer(parameters, clave, context)
        return {"adaptador": "vector_local", "ruta": ruta,
                "titulo": lyr.name() if lyr else nombre,
                "fuente": f"Capa QGIS: {lyr.name() if lyr else ruta}",
                "oficial": nombre == "oficial", "confianza": "alta" if nombre == "oficial" else "media"}

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802
        wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        ext = self.parameterAsExtent(parameters, "EXTENT", context, wgs)
        if ext is None or ext.isEmpty():
            raise QgsProcessingException("Indique un área de estudio")
        aoi = (ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum())
        carpeta = self.parameterAsString(parameters, "OUTPUT", context)
        fuentes = {}
        for ins in self.motor.insumos:
            spec = self._fuente_capa(parameters, ins.nombre, ins.tipo, context, feedback)
            if spec is None:
                if not ins.requerido and parameters.get(f"OMITIR_{ins.nombre}"):
                    spec = "ninguna"
                elif ins.adaptador_defecto:
                    spec = {"adaptador": ins.adaptador_defecto}
                    if ins.adaptador_defecto == "copernicus_dem" and f"SRC_{ins.nombre}" in parameters:
                        i = self.parameterAsEnum(parameters, f"SRC_{ins.nombre}", context)
                        spec = {"adaptador": FUENTES_DEM[i][0] if 0 <= i < len(FUENTES_DEM) else "copernicus_dem"}
                    for k in ins.opciones_defecto:
                        v = self.parameterAsString(parameters, f"OPT_{ins.nombre}_{k}", context)
                        if v:
                            spec[k] = v
                    if ins.adaptador_defecto in CON_JSON_OVERPASS:
                        js = self.parameterAsFile(parameters, f"OSMJSON_{ins.nombre}", context)
                        if js:
                            spec["archivo_json"] = js
                else:
                    spec = "ninguna"
            fuentes[ins.nombre] = spec
        params = {}
        for p in self.motor.parametros:
            k = f"P_{p.nombre}"
            if p.tipo == "float":
                params[p.nombre] = self.parameterAsDouble(parameters, k, context)
            elif p.tipo == "int":
                params[p.nombre] = self.parameterAsInt(parameters, k, context)
            elif p.tipo == "bool":
                params[p.nombre] = self.parameterAsBool(parameters, k, context)
            elif p.tipo == "punto":
                if parameters.get(k) in (None, ""):
                    params[p.nombre] = None
                else:
                    pt = self.parameterAsPoint(parameters, k, context, wgs)
                    params[p.nombre] = [pt.x(), pt.y()]
            elif p.tipo == "lista_float":
                txt = self.parameterAsString(parameters, k, context)
                try:
                    params[p.nombre] = [float(x) for x in txt.replace(";", ",").split(",") if x.strip()]
                except ValueError:
                    raise QgsProcessingException(f"'{p.titulo}' debe ser una lista de números separados por coma")
                if not params[p.nombre]:
                    raise QgsProcessingException(f"'{p.titulo}' está vacío")
            else:
                params[p.nombre] = self.parameterAsString(parameters, k, context)
        res = self.parameterAsDouble(parameters, "RES", context)
        try:
            r = ejecutar(self.motor.id, aoi, carpeta, params, fuentes, res,
                         log=feedback.pushInfo, cancelado=feedback.isCanceled,
                         progreso=feedback.setProgress)
        except InterruptedError:
            raise QgsProcessingException("Cancelado")
        except Exception as e:
            raise QgsProcessingException(f"{type(e).__name__}: {e}")
        for a in r.avisos:
            feedback.pushWarning(a)
        if self.parameterAsBool(parameters, "CARGAR", context):
            self._cargar(r, context)
        import json
        return {"OUTPUT": carpeta, "REPORTE": r.archivos.get("reporte"),
                "RESUMEN": json.dumps(r.resumen, ensure_ascii=False, default=str)}

    @staticmethod
    def prioridad(nombre, tipo):
        """Orden en el panel de capas: QGIS pone ARRIBA las de clave MAYOR."""
        if tipo != "raster":
            return {"personas": 90, "encuentro": 85, "exposicion": 70, "meteo": 60, "congestion": 58,
                    "cauces_horario": 55, "cauces": 50, "tramos": 50, "agua_avance": 47, "frente_fuego": 47,
                    "ignicion": 88, "focos": 87, "area_observada": 46, "poblacion_expuesta": 42, "servicios": 86, "isocronas_bomberos": 52,
                    "respuesta": 41, "multiamenaza": 41,
                    "manzanas": 40}.get(nombre, 45)
        if nombre == "dem":
            return 0                                   # siempre al fondo (es opaco)
        if nombre.startswith(("zona", "prob", "inundacion", "susceptibilidad", "exposicion_tsunami",
                              "peligro", "hora_", "llegada", "validacion", "probabilidad")):
            return 30                                  # resultado principal
        if nombre in ("agua_permanente", "severidad_incendio", "zona_segura"):
            return 20
        return 10                                      # insumos y capas auxiliares

    def _cargar(self, r, context):
        grupo = f"RiesgoGIS · {self.motor.titulo}"
        for i, capa in enumerate(r.capas):
            nombre = capa.meta.nombre
            uri = capa.ruta if capa.meta.tipo == "raster" else f"{capa.ruta}|layername={capa.capa}"
            clave = self.prioridad(nombre, capa.meta.tipo)
            det = QgsProcessingContext.LayerDetails(capa.meta.titulo, context.project(), nombre)
            if hasattr(det, "forceName"):
                det.forceName = True                   # título legible, no el nombre del archivo
            if hasattr(det, "groupName"):
                det.groupName = grupo
            if hasattr(det, "layerSortKey"):
                det.layerSortKey = clave * 100 + i
            pp = _PostEstilo(nombre, self.motor.id)
            _POSTPROC.append(pp)
            det.setPostProcessor(pp)
            context.addLayerToLoadOnCompletion(uri, det)
