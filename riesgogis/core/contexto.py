# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Contexto de ejecución: une el área de estudio, la grilla, las fuentes elegidas
para cada insumo y las capas ya cargadas. Los motores piden insumos por nombre y el
contexto los resuelve con el adaptador configurado (o con el adaptador por defecto)."""
import os
from dataclasses import dataclass, field

from .grilla import crear_grilla


@dataclass
class Insumo:
    """Insumo que un motor necesita, con sus fuentes posibles."""
    nombre: str
    titulo: str
    categoria: str
    tipo: str                               # raster | vector
    adaptador_defecto: str = None           # None => opcional, se omite si no se indica
    requerido: bool = True
    ayuda: str = ""
    opciones_defecto: dict = field(default_factory=dict)   # visibles en QGIS
    opciones_titulos: dict = field(default_factory=dict)   # etiqueta de cada opción visible
    opciones_fijas: dict = field(default_factory=dict)     # no visibles (ej. tipo de peligro)
    tolerante: bool = False       # si su fuente remota falla, se avisa y se sigue sin ella


class Contexto:
    def __init__(self, aoi_ll, carpeta, params=None, fuentes=None, res=30.0, epsg=None,
                 log=print, cancelado=None, progreso=None):
        self.aoi_ll = tuple(float(v) for v in aoi_ll)
        self.grilla = crear_grilla(self.aoi_ll, epsg, res)
        self.carpeta = os.path.abspath(carpeta)
        os.makedirs(self.carpeta, exist_ok=True)
        self.carpeta_insumos = os.path.join(self.carpeta, "insumos")
        os.makedirs(self.carpeta_insumos, exist_ok=True)
        self.params = dict(params or {})
        self.fuentes = dict(fuentes or {})
        self.capas = {}
        self.cache = {}
        self._log = log or (lambda m: None)
        self._cancelado = cancelado
        self._progreso = progreso
        self.insumos_motor = {}
        self.avisos = []

    # ------------------------------------------------------------ utilidades
    def log(self, msg):
        self._log(msg)

    def aviso(self, msg):
        if msg not in self.avisos:
            self.avisos.append(msg)
        self._log("AVISO: " + msg)

    def cancelado(self):
        return bool(self._cancelado and self._cancelado())

    def verificar_cancelacion(self):
        if self.cancelado():
            raise InterruptedError("Cancelado por el usuario")

    def progreso(self, pct):
        if self._progreso:
            self._progreso(pct)

    def param(self, nombre, defecto=None):
        return self.params.get(nombre, defecto)

    # ------------------------------------------------------------ capas
    def agregar(self, capa):
        self.capas[capa.meta.nombre] = capa
        return capa

    def tiene(self, nombre):
        if nombre in self.capas:
            return True
        ins = self.insumos_motor.get(nombre)
        spec = self.fuentes.get(nombre, ins.adaptador_defecto if ins else None)
        return spec not in (None, "", "ninguna")

    def obtener(self, nombre):
        """Devuelve la capa `nombre`, cargándola con su adaptador si hace falta."""
        if nombre in self.capas:
            return self.capas[nombre]
        from .adaptadores import resolver
        ins = self.insumos_motor.get(nombre)
        spec = self.fuentes.get(nombre, ins.adaptador_defecto if ins else None)
        if spec in (None, "", "ninguna"):
            if ins is None or ins.requerido:
                raise ValueError(f"No se indicó fuente para el insumo requerido '{nombre}'")
            return None
        try:
            capa = resolver(self, nombre, spec, ins)
        except InterruptedError:
            raise
        except Exception as e:
            if ins is not None and (ins.tolerante or not ins.requerido):
                self.aviso(f"«{ins.titulo}» no disponible: {e}")
                self.capas_fallidas = getattr(self, "capas_fallidas", set()) | {nombre}
                return None
            raise
        self.verificar_cancelacion()
        if not getattr(capa.meta, "fecha_acceso", ""):
            from .modelo import ahora_iso
            capa.meta.fecha_acceso = ahora_iso()
        if capa.meta.tipo == "vector" and not capa.ruta:
            self.agregar(capa)          # queda registrada (trazabilidad) aunque esté vacía
            return None
        return self.agregar(capa)

    def obtener_opcional(self, nombre):
        """Capa del insumo o None si no se indicó, falló o no tiene entidades en el área."""
        if nombre in getattr(self, "capas_fallidas", set()):
            return None
        if nombre in self.capas:
            c = self.capas[nombre]
            return c if (c.datos is not None or c.ruta) else None
        return self.obtener(nombre) if self.tiene(nombre) else None

    def red_hidrica(self):
        if "red" not in self.cache:
            from .hidrologia import RedHidrica
            import numpy as np
            dem = self.obtener("dem").datos
            sin_dato = np.isnan(dem)
            agua = self.mascara_agua()
            if agua is not None:
                sin_dato = sin_dato | agua
            self.log("Hidrología D8: relleno de sumideros, direcciones y acumulación")
            self.cache["red"] = RedHidrica(dem, self.grilla.res, sin_dato, cancelado=self.cancelado)
        return self.cache["red"]

    def mascara_agua(self):
        """Lagos y embalses (insumo 'agua') como máscara booleana, o None."""
        if "agua" not in self.cache:
            m = None
            if "agua" in self.insumos_motor:
                cap = self.obtener_opcional("agua")
                if cap is not None:
                    from .grilla import rasterizar
                    m = rasterizar(cap.ruta, self.grilla, cap.capa, todo_tocado=False)
                    import numpy as np
                    m &= np.isfinite(self.obtener("dem").datos)
                    self.log(f"  agua enmascarada: {m.sum() * self.grilla.res ** 2 / 1e6:.2f} km²")
            self.cache["agua"] = m
        return self.cache["agua"]
