# Validación: dirección de avance del fuego

Generado por `scripts/validar_avance_fuego.py` (reproducible, sin internet).

**Qué se compara.** Con combustible y terreno homogéneos y viento constante, la hora de llegada del modelo tiene solución exacta y la dirección de avance del frente es proporcional a r̂ − e·û (e: excentricidad de la elipse de viento; û: hacia donde sopla). Se compara, celda a celda, la dirección y la velocidad normal al frente que calcula `riesgogis.core.fuego.direccion_avance` a partir de la hora de llegada simulada.

Grilla de 201×201 celdas de 30 m; se excluyen las celdas a menos de 5 celdas de la ignición.

| Caso | Excentricidad | Celdas | Error de dirección (mediana) | p95 | máximo | Error de velocidad (mediana) | p95 |
|---|---|---|---|---|---|---|---|
| Sin viento | 0.00 | 38740 | 2.3° | 7.2° | 8.7° | 0.5 % | 1.3 % |
| Viento 20 km/h del sur | 0.61 | 38740 | 1.9° | 7.9° | 21.1° | 1.4 % | 6.8 % |
| Viento 40 km/h del suroeste | 0.90 | 38740 | 1.5° | 10.8° | 41.9° | 1.8 % | 20.2 % |

![Flechas calculadas y exactas, y distribución del error](avance_fuego.png)

**Lectura.** El error de dirección se concentra en pocos grados. Los máximos aparecen en los flancos de elipses muy alargadas (viento fuerte), donde la propagación por saltos en 32 direcciones discretas facetea el frente. Ese error viene de la discretización del modelo de propagación, no del cálculo de la dirección.

**Límites.** Esta prueba verifica la coherencia geométrica del cálculo, no la exactitud del modelo Kitral frente a incendios reales. Para eso están las validaciones contra focos FIRMS del README.
