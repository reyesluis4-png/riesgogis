# Hoja de ruta

Prioridades del proyecto. Los temas marcados como **🙋 se buscan aportes** son buenos para sumarse; los
marcados como **🌱 buen primer aporte** no requieren conocer todo el código.

## 1. Validación (lo más importante)

Un modelo sin validación es una opinión. Hoy RiesgoGIS se ha contrastado con pocos eventos.

- 🙋 **Perímetros horarios de incendios chilenos** (CONAF, bomberos, universidades). Se necesitan 15 a 20
  eventos para calibrar Kitral con estadística, no con un caso.
- 🙋 **Inundaciones con mancha observada** (DGA, MOP, municipios), para validar HAND y radar.
- 🙋 **Tiempos reales de evacuación** en simulacros SENAPRED, para calibrar la evacuación peatonal.
- 🙋 **Puntos de control altimétrico** (SHOA, IGM) para medir el sesgo de GEM-15 y Copernicus en la costa.
- 🌱 Documentar cada caso como `docs/validacion/<evento>.md`, con método, datos y resultado, aunque sea
  desfavorable.

## 2. Precisión de los modelos

- 🙋 **Propagación casa a casa y pavesas.** En Viña del Mar 2024, el 22 % del área quemada después de
  las 16:30 era urbana, y el modelo no la alcanza. Es la mejora de mayor impacto pendiente.
- 🙋 **Viento a escala de quebrada**, por conservación de masa al estilo WindNinja. El ajuste MicroMet no
  mostró mejora.
- **GOES-16 cada 10 minutos** para reiniciar la propagación entre pasadas VIIRS.
- **Capacidad de respuesta:** carros y brigadas por kilómetro de frente, no solo minutos de viaje.

## 3. Robustez y uso

- 🌱 **Mensajes de error** más claros cuando falla una descarga (hoy algunos muestran el error técnico).
- 🌱 **Caché de descargas** compartido entre ejecuciones (DEM, catastro, OSM).
- **Modo sin conexión:** un paquete de datos por región para trabajar en terreno.
- **Pruebas en Windows** (OSGeo4W) en la integración continua.
- 🌱 **Traducción de la interfaz** al inglés con el sistema de traducción de QGIS (`.ts`/`.qm`).

## 4. Publicación

- Publicar en el repositorio oficial de complementos de QGIS (plugins.qgis.org).
- Documentación en línea (GitHub Pages) con un ejemplo guiado por módulo.
- Registrar el software con DOI (Zenodo) para facilitar su citación.
