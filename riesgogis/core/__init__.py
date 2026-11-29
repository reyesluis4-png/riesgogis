# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Núcleo de RiesgoGIS: independiente de QGIS (solo GDAL/OGR y numpy)."""
from .modelo import Capa, Metadato, Parametro, Resultado, VERSION_ESTANDAR  # noqa: F401
from .motores import MOTORES  # noqa: F401
from .adaptadores import ADAPTADORES  # noqa: F401
from .pipeline import ejecutar  # noqa: F401
