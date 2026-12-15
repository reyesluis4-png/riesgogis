# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: propagación de un incendio forestal desde un punto de ignición, hora a hora,
con combustibles Kitral (desde el Catastro de CONAF), pendiente y meteorología horaria
(pronóstico, pronóstico pasado u observada). Resultado animable con el Controlador
Temporal: el frente del fuego avanza cada intervalo, y cada edificio y manzana queda con
la hora en que el fuego la alcanza."""
import math
from datetime import datetime, timedelta

import numpy as np
from osgeo import gdal, ogr, osr

from . import Motor, registrar
from ..contexto import Insumo
from ..focos import (leer_focos, mascara_focos, validar_por_pasada, validar_conjunto, llegada_en_focos, a_local)
from ..fuego import (direccion_avance, KITRAL, URBANO, NOMBRE_NC, COD, kitral_de_conaf,
                     clima_horario, propagar, humedad_fino)
from ..grilla import rasterizar
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion
from .pronostico import OPC_METEO, TIT_METEO


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _mem_vector():
    drv = ogr.GetDriverByName("MEM")
    if drv is None or not drv.GetMetadataItem("DCAP_VECTOR"):
        drv = ogr.GetDriverByName("Memory")
    return drv.CreateDataSource("")


def kitral_en_grilla(capa, g, carpeta):
    """Raster de códigos Kitral. Acepta un raster de códigos (1-31) o polígonos del Catastro
    CONAF (o cualquier capa con un campo 'kitral' con el código o la sigla, p. ej. PL04)."""
    if capa.datos is not None:
        arr = np.where(np.isfinite(capa.datos), capa.datos, 0).astype("int16")
        return arr, {}
    src = ogr.Open(capa.ruta)
    lyr = src.GetLayerByName(capa.capa) if capa.capa else src.GetLayer(0)
    d = lyr.GetLayerDefn()
    campos = {d.GetFieldDefn(i).GetName().lower(): d.GetFieldDefn(i).GetName() for i in range(d.GetFieldCount())}

    def val(f, *ns):
        for n in ns:
            if n in campos:
                v = f.GetField(campos[n])
                if v not in (None, ""):
                    return str(v)
        return ""
    srs = lyr.GetSpatialRef()
    mem = _mem_vector()
    out = mem.CreateLayer("k", srs, ogr.wkbUnknown)
    out.CreateField(ogr.FieldDefn("cod", ogr.OFTInteger))
    sin_regla = {}
    tabla = {}
    for f in lyr:
        geo = f.GetGeometryRef()
        if geo is None:
            continue
        k = None
        if "kitral" in campos:
            t = val(f, "kitral").strip().upper()
            k = int(t) if t.isdigit() else COD.get(t)
        if k is None:
            uso, sub = val(f, "uso", "uso_tierra"), val(f, "subuso")
            k = kitral_de_conaf(uso, sub, val(f, "estructura"), val(f, "cobertura"),
                                val(f, "tipo_fores", "subtipofor"), val(f, "especi1_ci", "especie"))
            if k is None:
                clave = f"{uso} / {sub}".strip(" /")
                sin_regla[clave] = sin_regla.get(clave, 0) + 1
                k = COD["MT02"]
            tabla[f"{uso} / {sub} / {val(f, 'estructura')} / {val(f, 'cobertura')}".strip(" /")] = k
        nf = ogr.Feature(out.GetLayerDefn())
        nf.SetField("cod", int(k))
        nf.SetGeometry(geo.Clone())
        out.CreateFeature(nf)
    r = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Int16)
    r.SetGeoTransform(g.geotransform)
    r.SetProjection(g.wkt)
    gdal.RasterizeLayer(r, [1], out, options=["ATTRIBUTE=cod"])
    return r.GetRasterBand(1).ReadAsArray().astype("int16"), dict(tabla=tabla, sin_regla=sin_regla)


def _punto_a_celda(g, lon, lat):
    ct = osr.CoordinateTransformation(_srs(4326), _srs(g.epsg))
    x, y, _ = ct.TransformPoint(float(lon), float(lat))
    r, c = g.fila_col(x, y)
    return int(r), int(c), x, y


DIRS_CONJ = (-30, -15, 0, 15, 30)      # desvío de la dirección del viento (°)
FACS_CONJ = (1.0, 1.5)                 # velocidad: Kitral y fase explosiva (Viña 2024, primeras 2,5 h)


def _dentro(g, f):
    ct = osr.CoordinateTransformation(_srs(4326), _srs(g.epsg))
    x, y, _ = ct.TransformPoint(f["lon"], f["lat"])
    gt = g.geotransform
    return gt[0] <= x <= gt[0] + g.ancho * gt[1] and gt[3] + g.alto * gt[5] <= y <= gt[3]


def _poligonos(m, g, atributos):
    mem = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(g.geotransform)
    mem.SetProjection(g.wkt)
    b = mem.GetRasterBand(1)
    b.WriteArray(m.astype("uint8"))
    vds = _mem_vector()
    vl = vds.CreateLayer("o", _srs(g.epsg), ogr.wkbPolygon)
    vl.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(b, b, vl, 0)
    return [dict(atributos, ha=round(f.GetGeometryRef().GetArea() / 1e4, 1), geometria=f.GetGeometryRef().Clone())
            for f in vl]


def _min_vecinos(t):
    """Mínimo en 3×3 (el fuego "alcanza" un edificio si llega a una celda vecina)."""
    m = t.copy()
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                s = np.full_like(t, np.inf)
                s[max(dr, 0):t.shape[0] + min(dr, 0), max(dc, 0):t.shape[1] + min(dc, 0)] = \
                    t[max(-dr, 0):t.shape[0] + min(-dr, 0), max(-dc, 0):t.shape[1] + min(-dc, 0)]
                m = np.minimum(m, s)
    return m


@registrar
class PropagacionIncendio(Motor):
    id = "propagacion_incendio"
    titulo = "Propagación de incendio (Kitral, viento horario)"
    naturaleza = "simulacion"
    referencias = [
        'Sistema de combustibles Kitral según la implementación de Fire2a en Cell2Fire-W (Carrasco-Barra et al., FuelModelKitral.cpp, GPL-3.0), reescrita a partir de sus ecuaciones.',
        'Dijkstra, E.W. (1959). A note on two problems in connexion with graphs. Numerische Mathematik 1: 269–271 (tiempo mínimo de llegada).',
        'Liston, G.E. y Elder, K. (2006). A meteorological distribution system for high-resolution terrestrial modeling (MicroMet). Journal of Hydrometeorology 7: 217–234 (ajuste opcional del viento al relieve).',
        'No modela pavesas, fuego de copa ni combate. Validación contra focos FIRMS publicada en el README.',
    ]
    grupo = "Incendios forestales"
    descripcion = ("Simula hora a hora el avance de un incendio desde un punto de ignición con los "
                   "combustibles Kitral (asignados desde el Catastro de CONAF), la pendiente y el viento, "
                   "humedad y temperatura horarios (pronóstico o fechas pasadas). Entrega el frente animable, "
                   "la hora de llegada del fuego a cada celda, edificio y manzana, y la comparación con la "
                   "cicatriz real si se indica.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("vegetacion", "Combustibles (Catastro CONAF o raster de códigos Kitral)", "amenaza", "vector",
               "conaf_usos", ayuda="Vacío = Catastro de uso de la tierra de CONAF (IDE Minagri), traducido a "
                                   "modelos Kitral. Una capa propia puede traer un campo «kitral» con el código "
                                   "(1-31) o la sigla (PCH1, MT02, PL04…)."),
        Insumo("meteo", "Meteorología horaria", "amenaza", "servicio", "open_meteo",
               ayuda="Open-Meteo. Para una fecha pasada se usa automáticamente el pronóstico emitido en esa fecha.",
               opciones_defecto=dict(OPC_METEO), opciones_titulos=dict(TIT_METEO)),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto", requerido=False,
               tolerante=True),
        Insumo("cicatriz", "Cicatriz real para validar (dNBR o polígono, opcional)", "amenaza", "raster", None,
               requerido=False, ayuda="Raster dNBR del incendio (se considera quemado sobre el umbral)."),
        Insumo("focos", "Focos de calor satelitales (NASA FIRMS, opcional)", "amenaza", "vector", None,
               requerido=False,
               ayuda="CSV de FIRMS (VIIRS 375 m o MODIS 1 km: latitude, longitude, acq_date, acq_time en UTC) o "
                     "capa de puntos con esos campos. Con «Reiniciar» la simulación parte del área observada; sin "
                     "él, los focos validan el avance pasada a pasada."),
    ]
    parametros = [
        Parametro("ignicion", "Punto de ignición", "punto", None,
                  ayuda="Clic en el mapa. En la línea de comandos: lon,lat (WGS84)."),
        Parametro("inicio", "Hora de ignición local (AAAA-MM-DD HH:MM; vacío = próxima hora)", "str", ""),
        Parametro("reinicio", "Reiniciar con los focos observados hasta esta hora local (vacío = no)", "str", "",
                  ayuda="AAAA-MM-DD HH:MM. Se usan todos los focos detectados hasta esa hora: el área observada "
                        "(píxeles unidos y con su interior relleno) arde desde el comienzo y la simulación sigue "
                        "desde ahí. No hace falta el punto de ignición."),
        Parametro("duracion_h", "Horas a simular", "float", 12.0, 1, 72),
        Parametro("paso_animacion_min", "Intervalo del frente animado (min)", "int", 30, 10, 180),
        Parametro("viento", "Viento: 0 = medio horario, 1 = ráfagas (eventos extremos)", "int", 0, 0, 1),
        Parametro("factor_propagacion", "Factor de ajuste de la velocidad (1 = Kitral sin ajuste)", "float", 1.0,
                  0.1, 10, "Multiplica la velocidad de todos los combustibles. Se puede calibrar con un incendio pasado."),
        Parametro("calibrar", "Calibrar viento y factor con la cicatriz (si se indica)", "bool", False),
        Parametro("conjunto", "Conjunto de 10 simulaciones: probabilidad de quema y llegada más temprana", "bool",
                  False,
                  ayuda="Repite la simulación con la dirección del viento ±15° y ±30° y la velocidad ×1 y ×1,5. "
                        "Entrega la probabilidad de quema y una zona de alerta (≥ 10 %). En Viña del Mar y Villa "
                        "Alemana 2024 la zona de alerta cubrió bastante más del área que realmente se quemó que una "
                        "sola simulación, marcando 1,6–1,8 veces más superficie."),
        Parametro("factor_urbano", "Propagación en zona urbana (0 = no arde; 0,1-0,3 = casa a casa)",
                  "float", 0.0, 0, 1),
        Parametro("umbral_dnbr", "Umbral dNBR de área quemada (validación)", "float", 0.10, 0.0, 1.0),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        avisos = []
        # ---------------- ignición y hora
        ig = P.get("ignicion")
        if isinstance(ig, str):
            ig = [float(x) for x in ig.replace(";", ",").split(",")[:2]] if ig.strip() else None
        reinicio = self._fecha(P.get("reinicio"), "Hora de reinicio")
        if not ig and reinicio is None:
            raise ValueError("Indique el punto de ignición (clic en el mapa o lon,lat) o una hora de reinicio "
                             "con focos satelitales.")
        lon = lat = r0 = c0 = x0 = y0 = None
        if ig:
            lon, lat = ig[0], ig[1]
            r0, c0, x0, y0 = _punto_a_celda(g, lon, lat)
            if not (0 <= r0 < g.alto and 0 <= c0 < g.ancho):
                if reinicio is None:
                    raise ValueError("El punto de ignición está fuera del área de análisis.")
                lon = lat = r0 = c0 = None
        inicio = self._fecha(P.get("inicio"), "Hora de ignición")
        if reinicio is not None:
            inicio = reinicio              # la simulación parte del área observada a esa hora
        dur_h = float(P["duracion_h"])
        # para fechas pasadas, el pronóstico emitido entonces (o lo que el usuario haya elegido)
        spec = ctx.fuentes.get("meteo")
        if inicio is not None and inicio < datetime.now() - timedelta(days=1):
            modo = spec.get("modo") if isinstance(spec, dict) else None
            if modo in (None, "", "pronostico"):
                nuevo = dict(spec) if isinstance(spec, dict) else {}
                nuevo.update(adaptador="open_meteo", modo="historico", inicio=f"{inicio:%Y-%m-%d}",
                             fin=f"{inicio + timedelta(hours=dur_h + 1):%Y-%m-%d}")
                ctx.fuentes["meteo"] = nuevo
                ctx.log(f"Fecha pasada: se usa el pronóstico emitido en {inicio:%Y-%m-%d} (modo histórico)")
        dem = ctx.obtener("dem").datos
        ctx.progreso(10)
        met = ctx.obtener("meteo").datos
        if inicio is None:
            ahora = datetime.now(met.horas[0].tzinfo).replace(tzinfo=None)
            inicio = (ahora + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        clima = clima_horario(met, inicio, dur_h + 1)
        if len(clima) < math.ceil(dur_h):
            avisos.append(f"La meteorología cubre solo {len(clima)} h desde la ignición; después se repite la última hora.")
        ctx.progreso(20)
        # ---------------- combustibles
        cap_v = ctx.obtener("vegetacion")
        kit, info_k = kitral_en_grilla(cap_v, g, ctx.carpeta_insumos)
        if info_k.get("sin_regla"):
            avisos.append("Coberturas sin equivalencia Kitral (se asumió MT02): " +
                          ", ".join(f"{k} ({n})" for k, n in info_k["sin_regla"].items()))
        coef = np.zeros(g.forma)
        for k, v in KITRAL.items():
            coef[kit == k] = v[2]
        if P["factor_urbano"] > 0:
            coef[kit == URBANO] = KITRAL[COD["PCH1"]][2] * float(P["factor_urbano"])
        coef[~np.isfinite(dem)] = 0
        if P["viento"] == 1:
            for k in clima:
                if k.get("rafaga") is not None and np.isfinite(k["rafaga"]):
                    k["v"] = k["rafaga"]
        sin_dato = (kit == 0) & np.isfinite(dem)
        if sin_dato.mean() > 0.2:
            avisos.append(f"{sin_dato.mean() * 100:.0f} % del área sin catastro de vegetación: no arde en la simulación.")
        # ---------------- focos satelitales
        tz = met.horas[0].tzinfo
        focos, obs0, info_r = [], None, None
        cap_f = ctx.obtener_opcional("focos")
        if cap_f is not None:
            todos = leer_focos(cap_f.ruta, cap_f.capa, tz)
            focos = [f for f in todos if _dentro(g, f)]
            ctx.log(f"Focos satelitales: {len(focos)} en el área (de {len(todos)})")
            if not focos:
                avisos.append("Ninguno de los focos satelitales cae en el área de análisis.")
        semillas = None
        if reinicio is not None:
            usados = [f for f in focos if a_local(f["t"], tz) <= reinicio]
            if not usados:
                raise ValueError(f"No hay focos satelitales detectados antes de {reinicio:%Y-%m-%d %H:%M} en el "
                                 "área: indique la capa de focos (FIRMS) o una hora posterior a la primera pasada.")
            obs0 = mascara_focos(usados, g) & np.isfinite(dem)
            sem = obs0 & (coef > 0)
            if not sem.any():
                raise RuntimeError("El área observada no tiene combustible: no hay desde dónde seguir.")
            semillas = list(zip(*[a.tolist() for a in np.nonzero(sem)]))
            ult = max(f["t"] for f in usados)
            info_r = dict(hora=f"{reinicio:%Y-%m-%d %H:%M}", focos=len(usados),
                          pasadas=len({(f["t"], f["satelite"]) for f in usados}),
                          ultima_pasada=f"{a_local(ult, tz):%Y-%m-%d %H:%M}",
                          observada_ha=round(float(obs0.sum() * g.res ** 2 / 1e4)),
                          sin_combustible_ha=round(float((obs0 & ~(coef > 0)).sum() * g.res ** 2 / 1e4)))
            ctx.log(f"Reinicio {reinicio:%Y-%m-%d %H:%M}: {len(usados)} focos, {info_r['observada_ha']} ha observadas")
        elif coef[r0, c0] <= 0:
            # el punto cae en no combustible: se usa la celda combustible más cercana (≤ 300 m)
            rr, cc = np.nonzero(coef > 0)
            if not len(rr):
                raise RuntimeError("No hay combustible en el área.")
            d = np.hypot(rr - r0, cc - c0)
            k = int(np.argmin(d))
            if d[k] * g.res > 300:
                raise RuntimeError("El punto de ignición no está en vegetación (ni a menos de 300 m).")
            avisos.append(f"El punto de ignición no es combustible; se usó la vegetación a {d[k] * g.res:.0f} m.")
            r0, c0 = int(rr[k]), int(cc[k])
        if semillas is None:
            semillas = [(r0, c0)]
        # ---------------- calibración opcional con la cicatriz
        calib = None
        cap_c = ctx.obtener_opcional("cicatriz")
        obs = None
        if cap_c is not None:
            if cap_c.datos is not None:
                obs = np.nan_to_num(cap_c.datos, nan=0) > float(P["umbral_dnbr"])
            else:
                obs = rasterizar(cap_c.ruta, g, cap_c.capa)
            obs &= np.isfinite(dem)
        factor = float(P["factor_propagacion"])
        if P["calibrar"]:
            if obs is None or not obs.any():
                avisos.append("Calibración pedida sin cicatriz: se usaron el viento y el factor indicados.")
            else:
                calib = self._calibrar(ctx, coef, dem, g, semillas, clima, dur_h, inicio, obs, P)
                factor = calib["factor"]
                if calib["viento"] == 1 and P["viento"] == 0:
                    for k in clima:
                        if k.get("rafaga") is not None and np.isfinite(k["rafaga"]):
                            k["v"] = k["rafaga"]
                P["viento"] = calib["viento"]
        # ---------------- propagación
        ctx.log(f"Propagación Kitral: {'reinicio' if reinicio else 'ignición'} {inicio:%Y-%m-%d %H:%M}, {dur_h:g} h, grilla {g.ancho}×{g.alto}, "
                f"factor {factor:g}, viento {'ráfagas' if P['viento'] == 1 else 'medio'}")
        t, ros = propagar(coef * factor, dem, g.res, semillas, clima, dur_h * 60, desfase_min=inicio.minute,
                          cancelado=ctx.cancelado, progreso=lambda f: ctx.progreso(30 + 45 * f))
        ctx.progreso(70)
        T = None
        if P.get("conjunto"):
            T = []
            n_m = len(DIRS_CONJ) * len(FACS_CONJ)
            k_m = 0
            for dd in DIRS_CONJ:
                for fa in FACS_CONJ:
                    if dd == 0 and fa == 1.0:
                        T.append(t.astype("float32"))
                    else:
                        cl = [dict(x, dir_desde=(x["dir_desde"] + dd) % 360.0) for x in clima]
                        tm, _ = propagar(coef * factor * fa, dem, g.res, semillas, cl, dur_h * 60,
                                         desfase_min=inicio.minute, cancelado=ctx.cancelado)
                        T.append(tm.astype("float32"))
                    k_m += 1
                    ctx.progreso(70 + 8 * k_m / n_m)
            T = np.array(T)
            ctx.log(f"Conjunto: {n_m} miembros (dirección ±15°/±30°, velocidad ×1/×1,5)")
        ctx.progreso(78)
        quem = np.isfinite(t)
        ha = g.res ** 2 / 1e4
        # ---------------- salidas
        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("combustible_kitral", np.where(kit > 0, kit, 0).astype("uint8"), "Combustibles Kitral",
                      "código", "kitral", "uint8", 0, categoria="amenaza",
                      descripcion="Asignados desde el Catastro de CONAF (ver reporte)")
        salida.raster("llegada_fuego", np.where(quem, t, np.nan),
                      f"Llegada del fuego (min desde {'el reinicio' if reinicio is not None else 'la ignición'})",
                      "min", "llegada_fuego")
        info_conj = None
        if T is not None:
            prob = np.isfinite(T).mean(axis=0)
            orden = np.sort(np.where(np.isfinite(T), T, np.inf), axis=0)
            temprana = orden[1]                       # 2.º menor de 10: percentil 20 de la llegada
            salida.raster("probabilidad_quema", np.where(prob > 0, prob, np.nan),
                          f"Probabilidad de quema en {dur_h:g} h (conjunto de {len(T)})", "fracción",
                          "probabilidad_quema", categoria="amenaza")
            salida.raster("llegada_temprana", np.where(np.isfinite(temprana), temprana, np.nan),
                          "Llegada más temprana plausible (min, percentil 20 del conjunto)", "min", "llegada_fuego",
                          categoria="amenaza")
            info_conj = dict(miembros=len(T), direcciones=list(DIRS_CONJ), factores=list(FACS_CONJ),
                             area_p10_ha=round(float((prob >= 0.1).sum() * ha)),
                             area_p50_ha=round(float((prob >= 0.5).sum() * ha)),
                             area_p90_ha=round(float((prob >= 0.9).sum() * ha)),
                             area_determinista_ha=round(float(quem.sum() * ha)))
        salida.raster("velocidad_fuego", np.where(quem, ros, np.nan), "Velocidad de propagación al llegar",
                      "m/min", "velocidad_fuego")
        este, norte, rapidez = direccion_avance(np.where(quem, t, np.nan), g.res, np.where(quem, ros, np.nan))
        salida.raster("avance_fuego", np.stack([este, norte, rapidez]), "Dirección de avance del fuego",
                      "m/min", "avance_fuego", bandas=["Componente este (m/min)", "Componente norte (m/min)",
                                                       "Velocidad del frente (m/min)"],
                      descripcion="Gradiente de la hora de llegada: dirección normal al frente y su velocidad "
                                  "(1/|∇t|). En QGIS 4.4 o superior se dibuja con flechas (bandas 1 y 2); "
                                  "en versiones anteriores, la velocidad (banda 3)")
        paso = int(P["paso_animacion_min"])
        clase = np.where(quem, np.ceil(np.maximum(t, 1e-6) / paso), 0).astype("int32")
        regs = []
        mem = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Int32)
        mem.SetGeoTransform(g.geotransform)
        mem.SetProjection(g.wkt)
        mem.GetRasterBand(1).WriteArray(clase)
        vds = _mem_vector()
        vl = vds.CreateLayer("f", _srs(g.epsg), ogr.wkbPolygon)
        vl.CreateField(ogr.FieldDefn("k", ogr.OFTInteger))
        gdal.Polygonize(mem.GetRasterBand(1), mem.GetRasterBand(1), vl, 0)
        for f in vl:
            k = f.GetField("k")
            regs.append(dict(minutos=k * paso, hora=inicio + timedelta(minutes=k * paso),
                             hora_local=f"{inicio + timedelta(minutes=k * paso):%d-%m %H:%M}",
                             geometria=f.GetGeometryRef().Clone()))
        if regs:
            salida.vector("frente_fuego", regs, "Avance del fuego (animable)", ogr.wkbPolygon,
                          descripcion=f"Área que alcanza el fuego en cada intervalo de {paso} min")
        if x0 is not None and reinicio is None:
            p = ogr.Geometry(ogr.wkbPoint)
            p.AddPoint_2D(x0, y0)
            salida.vector("ignicion", [dict(hora=inicio, hora_local=f"{inicio:%Y-%m-%d %H:%M}", geometria=p)],
                          "Punto de ignición", ogr.wkbPoint, categoria="amenaza")
        if obs0 is not None:
            salida.vector("area_observada", _poligonos(obs0, g, dict(hora_local=f"{inicio:%Y-%m-%d %H:%M}")),
                          f"Área observada por satélite al reiniciar ({inicio:%d-%m %H:%M})", ogr.wkbPolygon,
                          categoria="amenaza", descripcion="Píxeles VIIRS/MODIS unidos, con el interior relleno")
        val_focos = None
        if focos:
            val_focos = validar_por_pasada(t, inicio, focos, g, tz, dur_h * 60, np.isfinite(dem), base=obs0)
            lleg = llegada_en_focos(t, focos, g)
            ct = osr.CoordinateTransformation(_srs(4326), _srs(g.epsg))
            regs_f = []
            for f, m in zip(focos, lleg):
                hl = a_local(f["t"], tz)
                dm = (hl - inicio).total_seconds() / 60.0
                if dm <= 0:
                    estado = "usado en el reinicio" if reinicio is not None else "antes del inicio"
                elif dm > dur_h * 60:
                    estado = "después del período"
                else:
                    estado = "alcanzado a tiempo" if m <= dm else "no alcanzado"
                x, y, _ = ct.TransformPoint(f["lon"], f["lat"])
                pt = ogr.Geometry(ogr.wkbPoint)
                pt.AddPoint_2D(x, y)
                regs_f.append(dict(hora=hl, hora_local=f"{hl:%d-%m %H:%M}", satelite=f["satelite"], sensor=f["sensor"],
                                   estado=estado, llegada_simulada_min=(round(m, 1) if np.isfinite(m) else None),
                                   geometria=pt))
            salida.vector("focos", regs_f, "Focos de calor satelitales (FIRMS)", ogr.wkbPoint, categoria="amenaza",
                          descripcion="Estado de cada foco respecto de la simulación")
        # ---------------- exposición
        t_cerca = _min_vecinos(t)
        alcanzado = np.isfinite(t_cerca)
        zonas, etq = {}, {}
        for hh in (1, 3, 6, 12, 24):
            if hh < dur_h:
                zonas[f"h{hh}"] = t_cerca <= hh * 60
                etq[f"h{hh}"] = f"Alcanzado en ≤ {hh} h"
        zonas["total"] = alcanzado
        etq["total"] = f"Alcanzado en {dur_h:g} h"
        if T is not None:
            p_cerca = -_min_vecinos(-np.isfinite(T).mean(axis=0))      # máximo en la vecindad
            zonas["prob50"] = p_cerca >= 0.5
            etq["prob50"] = "Conjunto: probable (≥ 50 %)"
            zonas["prob10"] = p_cerca >= 0.1
            etq["prob10"] = "Conjunto: zona de alerta (≥ 10 %)"
        evaluar_poblacion(ctx, salida, zonas, etq)
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None and alcanzado.any():
            horas = np.empty(g.forma, dtype=object)
            horas[:] = None
            horas[alcanzado] = [inicio + timedelta(minutes=float(m)) for m in t_cerca[alcanzado]]
            expo = evaluar_exposicion(ctx, salida, cap_exp, {"alcanzado": alcanzado},
                                      atributos={"hora_impacto": horas, "minutos_desde_ignicion": t_cerca})
        ctx.progreso(88)
        # ---------------- validación con la cicatriz
        val = None
        if obs is not None:
            tp = int((obs & quem).sum())
            val = dict(observada_ha=round(obs.sum() * ha), simulada_ha=round(quem.sum() * ha),
                       coincidente_ha=round(tp * ha),
                       pct_observada_cubierta=round(100 * tp / max(obs.sum(), 1), 1),
                       pct_simulada_correcta=round(100 * tp / max(quem.sum(), 1), 1),
                       dice=round(2 * tp / max(obs.sum() + quem.sum(), 1), 3))
            comp = np.zeros(g.forma, "uint8")
            comp[obs & quem] = 1
            comp[quem & ~obs] = 2
            comp[obs & ~quem] = 3
            salida.raster("validacion", comp, "Simulado vs. quemado real", "clase", "validacion_fuego", "uint8", 0)
        # ---------------- resumen
        por_hora = []
        for hh in range(1, int(math.ceil(dur_h)) + 1):
            m = quem & (t <= hh * 60)
            por_hora.append((hh, round(float(m.sum() * ha)),
                             (inicio + timedelta(hours=hh)).strftime("%d-%m %H:%M")))
        fuel = {}
        for k in np.unique(kit[quem]):
            nombre = KITRAL[k][0] if k in KITRAL else NOMBRE_NC.get(k, "Urbano" if k == URBANO else str(k))
            fuel[nombre] = round(float((kit[quem] == k).sum() * ha))
        resumen = dict(ignicion=(dict(lon=lon, lat=lat, hora=f"{inicio:%Y-%m-%d %H:%M}") if lon is not None
                                 and reinicio is None else None),
                       reinicio=info_r, validacion_focos=val_focos, conjunto=info_conj,
                       validacion_focos_conjunto=(validar_conjunto(T, inicio, focos, g, tz, dur_h * 60,
                                                                   np.isfinite(dem), base=obs0)
                                                  if (T is not None and focos) else None),
                       factor_propagacion=factor, viento="ráfagas" if P["viento"] == 1 else "medio",
                       calibracion=calib,
                       area_ha=round(float(quem.sum() * ha)), duracion_h=dur_h,
                       velocidad_max_m_min=round(float(ros[quem].max()), 1) if quem.any() else 0,
                       velocidad_mediana_m_min=round(float(np.median(ros[quem & (ros > 0)])), 1) if quem.any() else 0,
                       area_por_hora=por_hora, combustibles_ha=fuel,
                       expuestos=(expo["por_zona"].get("alcanzado") if expo else None), validacion=val)
        avisos += [
            "Velocidades de superficie del sistema Kitral (coeficientes de Cell2Fire-W, Fire2a). No modela "
            "pavesas (focos secundarios), que en eventos extremos adelantan el frente varios cientos de metros, "
            "ni fuego de copa ni combate.",
            "Meteorología: promedio del área cada hora (viento vectorial). Las ráfagas y el viento local de "
            "quebradas no están representados.",
            "La equivalencia Catastro CONAF → Kitral es propia de RiesgoGIS y aproximada: para plantaciones sin "
            "edad se supone adulta; puede entregarse un raster o un campo «kitral» con los modelos correctos.",
        ]
        if P["factor_urbano"] <= 0:
            avisos.append("Las zonas urbanas no arden (estándar Kitral). En incendios de interfaz como Viña del "
                          "Mar 2024 el fuego avanzó casa a casa: pruebe con «Propagación en zona urbana» 0,1–0,3.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        if reinicio is not None:
            avisos.append("Reinicio: el área observada se arma con los píxeles de los focos (375 m VIIRS, 1 km "
                          "MODIS); su borde tiene ese margen de error. Si se calibró con un incendio a ciegas, el "
                          "factor suele exagerar tras el reinicio: en Viña del Mar 2024 el Kitral sin ajuste "
                          "reprodujo mejor la noche.")
        res.reporte_md = self._reporte(resumen, clima, inicio, info_k, val, expo, avisos, P)
        return res

    @staticmethod
    def _fecha(txt, nombre):
        txt = str(txt or "").strip()
        if not txt:
            return None
        try:
            return datetime.fromisoformat(txt.replace("T", " "))
        except ValueError:
            raise ValueError(f"{nombre} «{txt}» no válida: use AAAA-MM-DD HH:MM")

    def _calibrar(self, ctx, coef, dem, g, ig, clima, dur_h, inicio, obs, P):
        """Busca el viento (medio o ráfagas) y el factor de velocidad que mejor reproducen la
        cicatriz (índice Dice al final de la simulación). Se hace a doble tamaño de celda para
        que tome pocos minutos; es un ajuste a un solo incendio, no una calibración general."""
        import copy
        c2, z2, o2 = coef[::2, ::2].copy(), dem[::2, ::2], obs[::2, ::2]
        ig2 = sorted({(r // 2, c // 2) for r, c in ig})
        for (r, c), (r2, c2_) in zip(sorted(ig), [(r // 2, c // 2) for r, c in sorted(ig)]):
            if c2[r2, c2_] <= 0:
                c2[r2, c2_] = coef[r, c]
        factores = (1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0)
        filas, mejor = [], None
        n = 0
        for viento in (0, 1):
            cl = copy.deepcopy(clima)
            for k in cl:
                k["v"] = k.get("v_medio", k["v"])
            if viento == 1:
                for k in cl:
                    if k.get("rafaga") is not None and np.isfinite(k["rafaga"]):
                        k["v"] = k["rafaga"]
            for f in factores:
                t, _ = propagar(c2 * f, z2, g.res * 2, ig2, cl, dur_h * 60, desfase_min=inicio.minute,
                                cancelado=ctx.cancelado)
                q = np.isfinite(t)
                tp = int((q & o2).sum())
                dice = 2 * tp / max(q.sum() + o2.sum(), 1)
                filas.append(dict(viento="ráfagas" if viento else "medio", factor=f, dice=round(dice, 3),
                                  cubre_pct=round(100 * tp / max(o2.sum(), 1), 1),
                                  area_ha=round(float(q.sum() * (g.res * 2) ** 2 / 1e4))))
                if mejor is None or dice > mejor[0]:
                    mejor = (dice, viento, f)
                n += 1
                ctx.progreso(20 + 10 * n / (2 * len(factores)))
        ctx.log(f"Calibración: mejor viento {'ráfagas' if mejor[1] else 'medio'}, factor {mejor[2]:g} "
                f"(Dice {mejor[0]:.3f} a {g.res * 2:g} m)")
        return dict(viento=mejor[1], factor=mejor[2], dice=round(mejor[0], 3), pruebas=filas)

    def _reporte(self, s, clima, inicio, info_k, val, expo, avisos, P):
        L = [f"# {self.titulo}", "",
             (f"- Ignición: {s['ignicion']['hora']} en {s['ignicion']['lat']:.4f}, {s['ignicion']['lon']:.4f}"
              if s.get("ignicion") else f"- Reinicio desde lo observado por satélite: {s['reinicio']['hora']}"),
             f"- **Área alcanzada en {s['duracion_h']:g} h: {s['area_ha']:,} ha**".replace(",", "."),
             f"- Velocidad de propagación: mediana {s['velocidad_mediana_m_min']} m/min, "
             f"máxima {s['velocidad_max_m_min']} m/min",
             f"- Viento {s['viento']}; factor de ajuste de la velocidad: {s['factor_propagacion']:g}", ""]
        if s.get("calibracion"):
            c = s["calibracion"]
            L += ["## Calibración con la cicatriz", "",
                  f"Se probaron {len(c['pruebas'])} combinaciones a doble tamaño de celda; la mejor fue viento "
                  f"**{'ráfagas' if c['viento'] else 'medio'}** con factor **{c['factor']:g}** (Dice {c['dice']}). "
                  "Es un ajuste a este incendio: úselo como referencia para eventos con condiciones parecidas.", "",
                  "| Viento | Factor | Dice | % de lo quemado cubierto | Área simulada (ha) |", "|---|---|---|---|---|"]
            L += [f"| {f['viento']} | {f['factor']:g} | {f['dice']} | {f['cubre_pct']} | {f['area_ha']:,} |".replace(",", ".")
                  for f in c["pruebas"]]
            L.append("")
        if val:
            L += ["## Comparación con la cicatriz real", "",
                  f"- Quemado real: {val['observada_ha']:,} ha; simulado: {val['simulada_ha']:,} ha; "
                  f"coinciden: {val['coincidente_ha']:,} ha".replace(",", "."),
                  f"- La simulación cubre el **{val['pct_observada_cubierta']} %** de lo quemado; el "
                  f"{val['pct_simulada_correcta']} % de lo simulado se quemó realmente (índice Dice {val['dice']}).",
                  "- Capa *validacion*: 1 = coinciden, 2 = solo simulado, 3 = solo real.", ""]
        if s.get("reinicio"):
            r = s["reinicio"]
            L += ["## Reinicio con focos satelitales", "",
                  f"- La simulación parte a las **{r['hora']}** desde el área observada: {r['focos']} focos de "
                  f"{r['pasadas']} pasadas (última {r['ultima_pasada']}), **{r['observada_ha']:,} ha**".replace(",", ".") +
                  (f", de las cuales {r['sin_combustible_ha']:,} ha sin combustible Kitral (urbano, agua o sin "
                   "catastro) no siguen ardiendo".replace(",", ".") if r["sin_combustible_ha"] else ""),
                  "- Capa *area_observada*: el área de partida.", ""]
        vf = s.get("validacion_focos")
        if vf:
            nueva = "nueva_acierto_pct" in vf[0]
            L += ["## Validación con focos satelitales (pasada a pasada)", "",
                  "Para cada pasada posterior al inicio se compara el área simulada a esa hora con el área "
                  "observada acumulada (píxeles de todos los focos hasta esa pasada, unidos y rellenos)."
                  + (" «Área nueva» es lo que se quemó después del reinicio: lo que un pronóstico debe "
                     "anticipar. «Persistencia» es el Dice de suponer que el fuego no avanza (referencia "
                     "mínima)." if nueva else ""), "",
                  "| Pasada | Satélite | Horas | Focos | % alcanzados a tiempo | Observada (ha) | Simulada (ha) | Dice |"
                  + (" Área nueva obs. (ha) | % área nueva acertada | Precisión % | Dice persistencia |" if nueva else ""),
                  "|---|---|---|---|---|---|---|---|" + ("---|---|---|---|" if nueva else "")]
            for f in vf:
                L.append(f"| {f['hora_local']} | {f['satelite']} ({f['sensor']}) | {f['horas']:g} | {f['focos']} | "
                         f"{f['alcanzados_pct']} | {f['observada_ha']:,} | {f['simulada_ha']:,} | {f['dice']} |".replace(",", ".")
                         + (f" {f['nueva_observada_ha']:,} | {f['nueva_acierto_pct']} | {f['nueva_precision_pct']} | "
                            f"{f['persistencia_dice']} |".replace(",", ".") if nueva else ""))
            L += ["", "Capa *focos*: cada foco con su estado (alcanzado a tiempo, no alcanzado, usado en el "
                  "reinicio). Pasadas VIIRS cada ~50 min solo de día (13–17 h) y de noche (1–4 h); entre ellas "
                  "no hay observación.", ""]
        if s.get("conjunto"):
            c = s["conjunto"]
            f = lambda x: f"{x:,}".replace(",", ".")      # noqa: E731
            L += ["## Conjunto de simulaciones", "",
                  f"{c['miembros']} simulaciones: dirección del viento {', '.join(f'{d:+d}°' for d in c['direcciones'])} "
                  f"y velocidad × {' / '.join(f'{x:g}' for x in c['factores'])}. La probabilidad de quema es la "
                  "fracción de simulaciones que alcanzan cada celda; la *llegada temprana* es el percentil 20 de la "
                  "hora de llegada (la 2.ª más rápida de 10).", "",
                  "| Zona | Superficie (ha) |", "|---|---|",
                  f"| Simulación central | {f(c['area_determinista_ha'])} |",
                  f"| Probabilidad ≥ 90 % | {f(c['area_p90_ha'])} |",
                  f"| Probable (≥ 50 %) | {f(c['area_p50_ha'])} |",
                  f"| Zona de alerta (≥ 10 %) | {f(c['area_p10_ha'])} |", ""]
            vc = s.get("validacion_focos_conjunto")
            if vc:
                L += ["Contra los focos satelitales (área nueva observada después del inicio):", "",
                      "| Pasada | Horas | Área nueva obs. (ha) | Alerta ≥ 10 %: ha / % cubierto / precisión % | "
                      "Probable ≥ 50 %: ha / % cubierto / precisión % |", "|---|---|---|---|---|"]
                for x in vc:
                    L.append(f"| {x['hora_local']} | {x['horas']:g} | {f(x['nueva_observada_ha'])} | "
                             f"{f(x['area_p10_ha'])} / {x['cubre_p10_pct']} / {x['precision_p10_pct']} | "
                             f"{f(x['area_p50_ha'])} / {x['cubre_p50_pct']} / {x['precision_p50_pct']} |")
                L.append("")
        L += ["## Avance por hora", "", "| Hora | Hora local | Área acumulada (ha) |", "|---|---|---|"]
        L += [f"| {h} | {hl} | {a:,} |".replace(",", ".") for h, a, hl in s["area_por_hora"]]
        L += ["", "## Meteorología usada (media del área)", "",
              "| Hora | Temp. °C | HR % | Viento km/h | Desde | Humedad del combustible fino % |",
              "|---|---|---|---|---|---|"]
        rumbos = ("N", "NE", "E", "SE", "S", "SO", "O", "NO")
        for k in clima[: int(math.ceil(s["duracion_h"])) + 1]:
            L.append(f"| {k['hora']:%d-%m %H:%M} | {k['temp']:.1f} | {k['hr']:.0f} | {k['v']:.0f} | "
                     f"{rumbos[int(((k['dir_desde'] + 22.5) % 360) // 45)]} | {float(humedad_fino(k['hr'], k['temp'])):.1f} |")
        L += ["", "## Combustibles alcanzados (ha)", "", "| Modelo Kitral | Descripción | ha |", "|---|---|---|"]
        for cod, ha in sorted(s["combustibles_ha"].items(), key=lambda x: -x[1]):
            desc = KITRAL[COD[cod]][1] if cod in COD else ""
            L.append(f"| {cod} | {desc} | {ha:,} |".replace(",", "."))
        if expo:
            L += ["", "## Elementos alcanzados", ""] + [f"- {k}: {v}" for k, v in (s["expuestos"] or {}).items()]
        if info_k.get("tabla"):
            L += ["", "<details><summary>Equivalencia Catastro CONAF → Kitral usada</summary>", "",
                  "| Uso / subuso / estructura / cobertura | Kitral |", "|---|---|"]
            L += [f"| {k} | {KITRAL[v][0] if v in KITRAL else NOMBRE_NC.get(v, 'Urbano' if v == URBANO else v)} |"
                  for k, v in sorted(info_k["tabla"].items())]
            L += ["", "</details>"]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        return "\n".join(L)
