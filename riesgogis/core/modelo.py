# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""
Modelo de datos común de RiesgoGIS (el "estándar").

Toda información que entra o sale del sistema es una `Capa` con un `Metadato`
obligatorio. Las capas se clasifican según el marco de Sendai / UNDRR:

    amenaza         -> fenómeno peligroso (terreno, cauces, incendios, cartas oficiales)
    exposicion      -> lo que puede ser afectado (edificios, predios, redes, equipamiento)
    vulnerabilidad  -> susceptibilidad al daño (vegetación, materialidad, población)
    base            -> insumos neutros (DEM, imágenes)
    resultado       -> productos de un motor de cálculo

Los metadatos se guardan en la tabla `rg_capas` del GeoPackage de resultados y
cada corrida en `rg_ejecuciones`, de modo que cualquier resultado sea trazable
hasta sus fuentes.
"""
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

VERSION_ESTANDAR = "0.1"

CATEGORIAS = ("amenaza", "exposicion", "vulnerabilidad", "base", "resultado")
CONFIANZA = ("alta", "media", "baja")
TIPOS = ("raster", "vector", "servicio")


@dataclass
class Metadato:
    nombre: str                       # identificador corto, sin espacios (ej. "dem")
    categoria: str                    # uno de CATEGORIAS
    tipo: str                         # "raster" | "vector"
    titulo: str = ""                  # nombre legible
    fuente: str = ""                  # organismo / producto (ej. "Copernicus GLO-30")
    url: str = ""                     # origen exacto o ruta local
    fecha_dato: str = ""              # fecha de los datos (ISO 8601), no de descarga
    fecha_acceso: str = ""            # cuándo RiesgoGIS obtuvo o leyó el dato (automático)
    resolucion_m: float = None        # tamaño de celda o escala equivalente
    unidad: str = ""                  # unidad del valor (m, grados, probabilidad...)
    licencia: str = ""
    confianza: str = "media"          # alta: oficial/medida; media: modelada; baja: supuesta
    oficial: bool = False             # True si proviene de un organismo competente
    descripcion: str = ""

    def validar(self):
        errores = []
        if not self.nombre or " " in self.nombre:
            errores.append("nombre vacío o con espacios")
        if self.categoria not in CATEGORIAS:
            errores.append(f"categoría inválida '{self.categoria}'")
        if self.tipo not in TIPOS:
            errores.append(f"tipo inválido '{self.tipo}'")
        if self.confianza not in CONFIANZA:
            errores.append(f"confianza inválida '{self.confianza}'")
        if not self.fuente:
            errores.append("falta la fuente")
        if errores:
            raise ValueError(f"Metadato '{self.nombre}': " + "; ".join(errores))
        return self

    def a_dict(self):
        return asdict(self)


@dataclass
class Capa:
    """Raster en la grilla común (`datos`) o vector en un archivo (`ruta`, `capa`)."""
    meta: Metadato
    datos: object = None              # numpy.ndarray alineado a la Grilla
    ruta: str = None                  # archivo vectorial (GPKG, SHP, GeoJSON...) o raster escrito
    capa: str = None                  # nombre de capa dentro del archivo vectorial
    nodata: float = None

    def __post_init__(self):
        self.meta.validar()


@dataclass
class Parametro:
    """Parámetro configurable de un motor (se traduce a la UI de QGIS y a la CLI)."""
    nombre: str
    titulo: str
    tipo: str = "float"               # float | int | str | lista_float | bool
    defecto: object = None
    minimo: float = None
    maximo: float = None
    ayuda: str = ""


@dataclass
class Resultado:
    motor: str
    capas: list = field(default_factory=list)       # Capas producidas
    resumen: dict = field(default_factory=dict)     # cifras clave (serializable a JSON)
    reporte_md: str = ""
    archivos: dict = field(default_factory=dict)    # nombre -> ruta escrita
    avisos: list = field(default_factory=list)


def ahora_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
