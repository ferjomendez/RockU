<p align="center">
  <img src="docs/img/logo.png" width="300" alt="Logo de RockU">
</p>

<h1 align="center">RockU: monitoreo de correas transportadoras</h1>

Prototipo a escala de un sistema de monitoreo para correas transportadoras de minería en Latinoamérica. Vigila el estado de la carga, es decir, dónde van las rocas respecto de la correa, y detecta las situaciones que suelen terminar en derrames y detenciones no planificadas:

- Roca fuera de la correa: una roca cayó o quedó más allá del borde.
- Roca en el borde: una roca va pegada al borde o sobresale de él.
- Carga descentrada: el material viaja cargado hacia un lado de la correa.

Además mide la velocidad de la correa y avisa si se detiene.

<p align="center">
  <img src="docs/img/dashboard.png" width="900" alt="Panel web de RockU con la vista de la correa, el estado de la carga y las medidas en tiempo real">
</p>
<p align="center"><em>Panel web de RockU en modo simulador.</em></p>

Proyecto del Taller de Innovación (UAI). Esta es la parte técnica del prototipo: visión por computador sobre una correa a escala, con un teléfono Android como cámara y una Raspberry Pi como nodo de análisis. La correa es una correa manual de MDF y foamy blanco, movida con una manivela, sin motor.

### Cambio de enfoque

La primera versión medía si la correa misma estaba desalineada respecto de una referencia calibrada y usaba un sensor ultrasónico para detectar objetos. Ese enfoque se abandonó porque lo que importa en operación es dónde va la carga. Ahora las dos líneas de la correa solo sirven de regla (centro, bordes y escala de cada frame) y todas las alarmas de carga salen de la imagen.

## Cómo funciona

```
                 HTTP /capture
 Teléfono Android ---------------> Raspberry Pi
 (app CorreaCam,                   (análisis de carga, estados,
  cámara con 3A bloqueado)          SQLite, panel web,
                                    pantalla 3.5", CSV)
```

1. La app del teléfono sirve frames JPEG por HTTP con exposición, balance de blancos y enfoque bloqueados.
2. La Pi pide frames a ~10 fps y en cada uno:
   - **Velocidad y detención:** correlación de fase (`cv2.phaseCorrelate`) entre frames consecutivos sobre la zona de la correa. Como la correa se mueve a mano, la velocidad no es constante: `DETENIDA` solo se confirma si la velocidad queda bajo 1.5 cm/s durante 2 s seguidos. Una parada corta de la mano no genera alarma.
   - **Regla de la correa:** ubica las dos líneas negras longitudinales y de ellas saca el centro de la correa, sus bordes y los mm por píxel del frame. Si en un frame no se ven (por ejemplo, porque una roca las tapa), usa la última posición suavizada. Solo después de unos 2 s seguidos sin líneas lo informa.
   - **Rocas:** segmenta lo que es más oscuro que la correa blanca y mide la posición de cada roca respecto de los bordes.
3. Con eso evalúa tres condiciones de carga:
   - `ROCA_FUERA`: el centro de alguna roca queda más allá del borde de la correa. Se evalúa frame a frame.
   - `ROCA_EN_BORDE`: alguna roca entra en la franja de borde (6 mm hacia adentro, configurable) o sobresale del borde aunque su centro siga dentro. Se evalúa frame a frame, con histéresis: se activa con un margen menor a 6 mm y se apaga recién cuando el margen supera 7.5 mm (`borde_histeresis_mm` = 1.5), para que no parpadee con una roca justo en el límite.
   - `CARGA_DESCENTRADA`: el centroide de las rocas, ponderado por área y promediado en una ventana de 5 s, se aleja del centro de la correa más de 10 mm (configurable). La ventana existe porque las rocas pasan de a pocas y un solo frame no dice cómo viene cargada la correa.
4. Una máquina de estados con confirmación por persistencia decide entre `CALIBRANDO`, `NORMAL`, `DETENIDA`, `CARGA_DESCENTRADA`, `ROCA_EN_BORDE`, `ROCA_FUERA` y `SIN_SENAL`. Si coinciden varias condiciones manda la más grave: `ROCA_FUERA` > `ROCA_EN_BORDE` > `CARGA_DESCENTRADA` > `DETENIDA` > `NORMAL`.
   - **Luz insuficiente:** si el brillo de la correa cae bajo 0.6 del calibrado (`luz_min_rel`), la API marca `luz_baja` (con `luz_rel`, el brillo relativo) y el panel muestra el aviso "Luz insuficiente". Mientras dura no se emiten alarmas de roca ni de carga descentrada, porque con tan poca luz la segmentación no es confiable. Es un aviso, no un estado: la velocidad y la detención siguen funcionando.
5. Al confirmarse `ROCA_FUERA`, `ROCA_EN_BORDE` o `CARGA_DESCENTRADA`, la Pi pide una foto de evidencia al teléfono (`/capture`) y la guarda junto al evento.
6. La Pi registra todo en SQLite y lo expone en un panel web, una pantalla táctil y exportación a CSV (USB o descarga web).

En la demo final la Pi actúa como punto de acceso WiFi, con IP fija para el teléfono.

### Segmentación de rocas

- Umbral de oscuridad: un píxel es roca si es más oscuro que 0.55 veces el brillo de referencia de su zona. Hay dos referencias guardadas en la calibración, una para la correa (franja entre las líneas) y otra para el fondo lateral, y cada una se corrige en cada frame con el percentil 85 de su región. Así el umbral sigue los cambios de luz en la correa y en el fondo por separado. No se usa Otsu, porque con la correa vacía inventaría rocas.
- Roca sobre una línea de referencia: la cinta negra es más oscura que las rocas, así que se separa de la roca por nivel de gris y el margen al borde se mide bien aunque la roca toque o cruce la línea.
- Apertura morfológica con un disco de 8 mm (`kernel_apertura_mm`, configurable; se evalúan 8 y 10 mm). Debe ser mayor que el ancho de las líneas y de las marcas transversales (6 mm cada una), para borrarlas de la correa. Las marcas se separan de las rocas por forma: son delgadas y cruzan toda la franja entre líneas.
- Consecuencia: hay un tamaño mínimo de roca. Con el kernel de 8 mm, en simulación, el mínimo con detección total es 12 mm. El límite depende del kernel y se puede ajustar en la calibración.

## Estado del proyecto

| Componente | Estado |
|---|---|
| Raspberry Pi 4 con Raspberry Pi OS 64-bit, SSH, OpenCV, Flask | Listo |
| App Android (captura, `/status`, `/config`, bloqueo 3A, exposición manual) | Listo |
| Detector de carga (líneas de referencia, segmentación de rocas, estados) | En adaptación a la correa de 80 mm, probado solo con imágenes sintéticas |
| Scripts de grabación y análisis offline, con simulador de correa y rocas | En adaptación a la correa de 80 mm, probado con imágenes sintéticas |
| Panel web, pantalla 3.5" y simulador en el navegador | En adaptación a la correa de 80 mm |
| Servidor Flask con API, SSE, SQLite, foto de evidencia y exportación CSV | Listo, probado con simulador y teléfono falso |
| Métricas de simulación de la correa de 80 mm | Listo (regeneradas en simulación, ver Resultados) |
| Prueba con la correa real y ajuste de umbrales | Pendiente |
| Calibración con la correa y la iluminación reales | Pendiente |
| Pi como punto de acceso WiFi | Pendiente |

## Hardware

- Raspberry Pi 4 Model B, microSD de 32 GB
- Teléfono Android (probado con Samsung S25 Ultra) como cámara
- Pantalla 3.5" SPI con touch XPT2046 (modelo exacto por confirmar)
- Correa manual de MDF de 5.5 mm y foamy blanco, movida con manivela, con cinta negra y rocas oscuras (ver "La correa a escala"). No tiene motor y no se comunica con la Pi.

## Estructura del repositorio

```
app/            App Android (Kotlin, CameraX, NanoHTTPD)
pi/             Código para la Raspberry Pi (Python)
  deteccion.py    Velocidad, GeometriaCorrea, líneas de referencia, segmentación de rocas, calibración y clasificador de estados
  grabar.py       Graba frames etiquetados desde el teléfono
  analizar.py     Modos medir, calibrar y evaluar sobre grabaciones
  simulador.py    Genera correas sintéticas con rocas para probar los algoritmos
  test_sintetico.py  Suite de pruebas con imágenes sintéticas
  evaluar_metricas.py, evaluar_dificil.py  Métricas del detector (escenas limpias y degradadas)
  graficos_ppt.py Gráficos para la presentación a partir de las métricas
  servidor.py     Servidor Flask: API, stream SSE, panel y CSV
  fuentes.py      Fuente simulada y fuente real (teléfono y detector)
  registro.py     Registro SQLite y exportación CSV
  test_servidor.py  Pruebas del servidor
  dashboard/      Panel web y pantalla de 3.5"
Correa manual MDF/  Correa manual de MDF de 5.5 mm: guía de armado, DXF de corte y ensamblaje en Fusion (ver su README). La versión anterior de 3 mm queda en obsoleto/
docs/           Plan del sistema (plan_sistema_deteccion.md) y API (api.md)
firmware/       Descartado, se conserva como historial (prueba del motor de una versión anterior)
Perfboard controlador motor/  Descartado, se conserva como historial (placa del controlador del motor de una versión anterior)
```

## La correa a escala

La correa es una correa manual: un lazo de foamy blanco de 80 mm de ancho y 1300 mm de largo, que gira sobre dos rodillos y una cama de apoyo. Una vuelta de manivela avanza 46.5 mm. Los laterales son de MDF de 5.5 mm. El algoritmo depende de estas marcas y colores, así que conviene respetarlos:

- Ancho útil: 80 mm. Largo del lazo: 1300 mm. Blanca mate.
- Velocidad con manivela: de 4 a 15 cm/s (1 a 3 vueltas por segundo), no constante. La mano acelera, frena y a veces se detiene para cambiar de posición. Por eso `DETENIDA` exige una velocidad bajo 1.5 cm/s durante 2 s seguidos: un umbral relativo a la velocidad nominal marcaba detenida cada vez que se frenaba la mano.
- Dos líneas negras longitudinales de 6 mm de ancho (cinta negra mate), con el centro a 9 mm de cada borde: 62 mm entre centros. Son la regla del sistema: dan el centro, los bordes y la escala en cada frame. La cinta tiene que ser más oscura que las rocas, para poder separar una roca que la toca.
- Marcas transversales negras de 6 mm que cruzan el ancho entre las líneas. Secuencia recomendada de separaciones entre centros: 38, 62, 47, 69, 41 y 68 mm, que suman 325 mm (periodo de 325 mm, 4 repeticiones en el lazo de 1300 mm). El periodo es mayor que el campo visual para que no haya ambigüedad en la medición de velocidad. El detector también tolera marcas regulares.
- Nota: la guía de armado todavía indica marcas cada 50 mm y debe actualizarse a la secuencia recomendada.
- Laterales de MDF de 5.5 mm: se ven desde arriba como una franja oscura delgada a cada lado de la correa. El detector no debe tomarlas como roca.
- Fondo: cartulina blanca mate sobre la mesa, a ambos lados de la correa. Así una roca que cae fuera de la correa se ve oscura contra el fondo; un fondo oscuro la escondería.
- Rocas oscuras (gris oscuro o negro mate), de 12 a 25 mm, más oscuras que el blanco de la correa y más claras que la cinta de las líneas. Las rocas claras no contrastan con la correa y no se detectan. Pocas por vez y separadas entre sí.
- Ninguna marca de la correa más gruesa que el kernel de apertura, para que no se confunda con una roca. Kernel de 8 mm (se evalúa 8 y 10 mm).
- Exponer la cámara sin saturar la correa blanca: la calibración se rechaza si el brillo de la correa supera 240.
- Teléfono a 25 a 30 cm sobre la correa, mirando hacia abajo, con el avance de la correa a lo largo del lado largo de la imagen y con fondo visible a ambos lados.
- Dos lámparas LED de corriente continua a unos 45 grados, difusas. Las luces alimentadas con corriente alterna parpadean a 50 Hz y afectan la imagen. La luz dura genera sombras de las rocas y reflejos en el fondo blanco.
- Por confirmar con la correa armada (Fer): espesor real del foamy y del MDF, ancho útil medido y posición real de las cintas.

Todas estas medidas están en la sección `geometria` de `calibracion.json` (ver [`docs/api.md`](docs/api.md)): cambiar de correa no exige tocar código.

## Puesta en marcha

### 1. App del teléfono

1. Abrir la carpeta del repositorio en Android Studio y compilar `app`.
2. Instalar en el teléfono y otorgar permisos de cámara y notificaciones.
3. Pulsar el botón de inicio. La app muestra la IP y el puerto (8080).
4. Desde un navegador en la misma red abrir `http://IP_DEL_TELEFONO:8080/`. Desde ahí se bloquea el 3A (exposición, balance de blancos y enfoque) y se puede fijar la exposición manual.

Endpoints:

| Ruta | Descripción |
|---|---|
| `/` | Página de control con imagen en vivo |
| `/capture` | Último frame en JPEG |
| `/status` | Estado en JSON (resolución, fps, bloqueo) |
| `/config` | Parámetros: `lock=1\|0`, `exp=<ms>\|auto`, `iso`, `quality`, `maxfps`, `rot` |

### 2. Raspberry Pi

Requisitos: Raspberry Pi OS 64-bit, `python3-opencv`, `python3-numpy`, `python3-requests`, `python3-flask`.

```bash
sudo apt install python3-opencv python3-numpy python3-requests python3-flask
scp -r pi/*.py pi/dashboard usuario@host.local:~/correa/
```

`servidor.py` busca la carpeta `dashboard/` junto a sí mismo, así que deben quedar en la misma carpeta. En cambio, `calibracion.json`, `rockU.db` y `fotos/` se guardan en la carpeta desde la que arranca el servidor (la carpeta de trabajo), salvo que se indiquen otras rutas con `--calibracion`, `--db` y `--dir-fotos`.

### 3. Grabar y calibrar

Con el 3A bloqueado en el teléfono y la correa armada. La grabación `normal` se hace con la correa vacía y en movimiento, porque de ella sale el brillo de referencia de la correa.

```bash
cd ~/correa
python3 grabar.py normal --segundos 20 --url http://IP_DEL_TELEFONO:8080
python3 grabar.py detenida --segundos 10 --url http://IP_DEL_TELEFONO:8080   # opcional
python3 grabar.py carga_descentrada --segundos 15 --url http://IP_DEL_TELEFONO:8080
python3 grabar.py roca_en_borde --segundos 15 --url http://IP_DEL_TELEFONO:8080
python3 grabar.py roca_fuera --segundos 15 --url http://IP_DEL_TELEFONO:8080

python3 analizar.py calibrar videos/normal_<fecha> --detenida videos/detenida_<fecha> -o calibracion.json
python3 analizar.py evaluar videos/roca_fuera_<fecha> -c calibracion.json
```

`analizar.py` recibe una sola carpeta por comando; reemplaza `<fecha>` por la carpeta concreta que creó `grabar.py`.

La grabación `detenida` es opcional, igual que `--detenida` en `analizar.py calibrar`. Solo sirve para subir el umbral de detención (15 mm/s) si la imagen quieta tiene ruido: `calibrar()` usa el mayor entre 15 mm/s y 3 veces el ruido de velocidad medido en la grabación detenida. Sin ella el umbral queda en 15 mm/s.

`grabar.py` guarda cada grabación en `videos/<etiqueta>_<fecha>/` con los frames, `indice.csv` y `meta.json`, y avisa si el 3A no está bloqueado.

La calibración guarda en `calibracion.json` la geometría de la correa (`geometria`), la escala, el umbral de velocidad (1.5 cm/s, absoluto) con su persistencia (2 s), el brillo de la correa vacía (`brillo_correa`) y del fondo (`brillo_fondo`) y los márgenes (`borde_margen_mm` = 6, `borde_histeresis_mm` = 1.5, `carga_max_mm` = 10, `kernel_apertura_mm` = 8, `umbral_oscuro`, `luz_min_rel`). Se rechaza si la correa sale saturada (brillo sobre 240): en ese caso hay que bajar la exposición en el teléfono y repetir. El detalle de cada campo está en [`docs/api.md`](docs/api.md).

### 4. Probar sin hardware

```bash
cd pi
python3 test_sintetico.py
```

Genera escenarios sintéticos (correa normal a distintas velocidades, detenida, carga descentrada, rocas en el borde y fuera de la correa, luz insuficiente, transiciones entre estados), calibra y evalúa. Requiere `numpy` y `opencv-python`.

### 5. Servidor web, panel y pantalla

El servidor Flask (`pi/servidor.py`) sirve el panel (`pi/dashboard/`), la API, el stream en vivo (SSE) y las exportaciones CSV. Registra muestras y eventos en SQLite. La API está en [`docs/api.md`](docs/api.md).

```bash
pip install -r pi/requirements.txt        # en la Pi: sudo apt install python3-flask python3-opencv python3-numpy python3-requests
cd pi

# Simulador, sin teléfono ni correa (panel en http://IP_DE_LA_PI:5000/)
python3 servidor.py --fuente sim

# Correa real: teléfono con CorreaCam y calibración guardada
python3 servidor.py --fuente real --telefono http://192.168.1.84:8080 --calibracion calibracion.json
```

- Panel completo: `http://IP_DE_LA_PI:5000/`. Pantalla de 3.5": `http://localhost:5000/mini`.
- Sin `calibracion.json` la fuente real parte en `CALIBRANDO`. Con la correa vacía y en movimiento, pulsa Calibrar en el panel o en la pantalla: mide unos segundos, guarda el archivo y sigue sola.
- Foto de evidencia: al confirmarse `ROCA_FUERA`, `ROCA_EN_BORDE` o `CARGA_DESCENTRADA`, la Pi pide `/capture` al teléfono (si falla, usa el último frame recibido) y la guarda en `fotos/`. El evento la enlaza en el panel.
- Exportación: `/export/eventos.csv` y `/export/muestras.csv`, con `?desde=<ms>&hasta=<ms>&sep=;`. UTF-8 con BOM, para abrir directo en Excel. Columnas de `muestras.csv`: `fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado`.
- La base de datos queda en `rockU.db` (en sim, `rockU_sim.db`). Se conservan 30 días de muestras (`--dias-muestras`).
- Pruebas: `python3 pi/test_servidor.py`.

**Pantalla en modo kiosco (Raspberry Pi OS con labwc).** Agrega esta línea a `~/.config/labwc/autostart`:

```bash
chromium --kiosk --noerrdialogs --disable-infobars --check-for-update-interval=31536000 http://localhost:5000/mini &
```

Con escritorio X11 (`~/.config/lxsession/LXDE-pi/autostart`), la misma línea con `@` al inicio. Para que el servidor arranque solo, usa el servicio de ejemplo [`docs/rockU.service`](docs/rockU.service):

```bash
sudo cp docs/rockU.service /etc/systemd/system/
sudo systemctl enable --now rockU
```

## Resultados (simulación)

Todos los resultados de esta sección son de simulación (`pi/simulador.py`, correa de 80 mm, frames de 1080x1440 px con desenfoque de movimiento, ruido, compresión JPEG, gradiente de luz y rocas oscuras de 12 a 25 mm sobre correa y fondo blancos). Todavía no hay correa real que los confirme. Se regeneraron desde cero (frames nuevos, sin reutilizar los de la versión de 150 mm) y cada cifra sale de `docs/metricas/metricas.json`, `docs/metricas_dificil/metricas_dificil.json` o `docs/metricas_dificil/pruebas_luz.json`.

**Condiciones.** Kernel de apertura de 8 mm (el del detector), 10 fps, persistencia de 3 frames para confirmar un estado y de 20 frames (2 s) para `DETENIDA`. Calibración con la correa vacía simulada, en marcha y detenida: 0.293 mm por píxel, brillo de la correa 224, brillo del fondo 228, razón correa/fondo 0.982, umbral de detención 15 mm/s. Exclusión de frames: los primeros 8 de cada escenario (24 si parte detenida, porque la verdad confirmada tarda 2 s) y 8 frames (0.8 s) a cada lado de un cambio de la verdad. Con esa exclusión se evalúan 2617 frames del set limpio (38 escenarios) y 3484 del difícil (66 escenarios: 45 con degradaciones y 21 en la frontera de los umbrales). Sin excluir las transiciones (medida estricta) el set limpio da 98.14% sobre 3126 frames.

| Set | Exactitud | Frames |
|---|---|---|
| Limpio | 100.00% | 2617 |
| Difícil, todo | 99.71% | 3484 |
| Difícil, degradaciones | 100.00% | 2414 |
| Difícil, frontera | 99.07% | 1070 |

Referencia, solo como comparación (no es la misma correa ni el mismo detector): la versión de 150 mm dio 100% en el set limpio y 98.10% en el difícil. Criterios de la Fase 2: limpio igual o mayor a 99% (cumplido) y difícil no menor a 98.10% (cumplido). En el set limpio la precisión, el recall y el F1 son 1.00 en las cinco clases.

**Elección del kernel (8 mm contra 10 mm, mismos frames).**

| Kernel | Exactitud limpio | Estricta | Correa vacía, frames con roca falsa | Tamaño mínimo (100% de acierto) |
|---|---|---|---|---|
| 8 mm | 100.00% | 98.14% | 0 de 520 | 12 mm |
| 10 mm | 96.94% | 94.66% | 0 de 520 | 18 mm |

Las cifras de 10 mm están en `docs/metricas/metricas_kernel10.json` (mismos frames, `evaluar --kernel 10`). Con 10 mm el recall de `ROCA_EN_BORDE` baja a 77.2% y el error de borde en escenas llega a 19.6 mm. Gana 8 mm, que es el valor del detector.

**Tamaño mínimo de roca (kernel de 8 mm).** Se detecta en el 100% de los frames desde 12 mm, en el 50% a 10 mm y en el 0% a 6 y 7 mm. El rango de la demo (12 a 25 mm) queda justo en el límite: una roca de 12 mm es la más chica que el detector ve con seguridad.

**Correa vacía.** 520 frames de 8 escenarios (marcas irregulares, regulares y anchas, en marcha, con manivela y detenida): 0 frames con alguna roca falsa.

**Errores de medición** (error absoluto frame a frame contra la verdad del simulador):

| Magnitud | Limpio, medio | Limpio, percentil 95 | Difícil, medio | Difícil, percentil 95 |
|---|---|---|---|---|
| Velocidad (%) | 0.46 | 0.83 | 0.47 | 1.90 |
| Centro de la carga (mm) | 0.22 | 0.66 | 0.29 | 0.85 |
| Margen al borde en escenas (mm) | 0.60 | 2.19 | 0.62 | 1.93 |

En el barrido de roca aislada de 20 mm el error del margen al borde es 0.52 mm de media y 3.19 mm en el percentil 95. Si la roca toca la línea de referencia, la media es 0.18 mm.

**Sensibilidades** (frames sueltos o secuencias cortas, simulación):

- Margen al borde: `ROCA_EN_BORDE` en el 100% de los frames hasta 5.5 mm de margen, 43.8% a 6 mm y 0% desde 6.5 mm. La histéresis enciende a 6.0 mm y apaga a 7.5 mm.
- Carga descentrada: 0% hasta 9 mm de desplazamiento y 100% desde 10 mm.
- Velocidad: `DETENIDA` en el 100% de los frames hasta 14 mm/s y 0% desde 16 mm/s (umbral de 15 mm/s).

**Tiempo de confirmación de un cambio de estado.** Normal 0.22 s de media (una transición no se confirmó), detenida 0.47 s (máximo 0.5 s), carga descentrada 0.13 s, roca en borde 0.15 s y roca fuera 0.20 s.

**Luz independiente de la carga.** El brillo de la correa se deriva del fondo lateral, no de la franja entre las líneas.

- Carga densa: con rocas tapando 30%, 50% y 70% de la franja entre las líneas y luz normal, 468 frames con 0 avisos de luz falsos y 100.00% de acierto de estado, con las alarmas de roca activas. En una prueba de estrés con 90% de cobertura no hubo avisos falsos, pero el acierto de estado fue 59.6% (carga normal) y 94.2% (roca fuera); con 97% fue 100.00%.
- Luz baja real (ganancia 0.55 y 0.40): contando el aviso de luz como correcto, 100.0% de 500 frames. Exigiendo además detectar la roca, 33.6% (los frames de movimiento sin alarma pasan, los 332 frames con alarma real quedan suprimidos por diseño, es decir 0.0% de roca detectada en ellos).
- Luz a 0.65 del calibrado con una roca fuera real: 100% de acierto y sin aviso.

**Fallas y limitaciones abiertas (simulación):**

1. Rocas chicas: las menores que 12 mm no se detectan de forma confiable con el kernel de 8 mm.
2. Con luz bajo 0.6 del calibrado el sistema no avisa de rocas: solo da el aviso de luz.
3. Tres segundos sin líneas visibles: el escenario `sin_lineas_3s` acierta 80.77% (10 frames pasan a `SIN_LINEAS`). Es la única falla del set difícil. Con ráfagas de hasta 1 s sin líneas no hay fallas.
4. Una correa más lenta que 1.5 cm/s sostenido durante 2 s se reporta `DETENIDA`. Con la manivela el rango esperado es de 4 a 15 cm/s.
5. Carga casi total: con 90% de la franja cubierta el acierto de estado baja (ver arriba).
6. Una roca que cruza la línea hacia afuera mide el margen al borde con 4.38 mm de error máximo en escenas.

Son resultados de simulación. Falta validarlos con la correa real.

## Mejoras futuras

- Cámara CSI de la Raspberry Pi en lugar del teléfono.
- Estimación del volumen o tonelaje de carga a partir del área de rocas.
- Detección de rocas claras o de color parecido a la correa (por textura o con otra iluminación).
- Detección de rocas pequeñas con mayor resolución o un kernel adaptativo.
- Detección de rasgaduras en la correa.
- Modelos de aprendizaje automático para segmentar y clasificar la carga.
- Exportación a USB desde la pantalla: copiar los CSV y las fotos a un pendrive (hoy se descargan desde el panel web).

## Documentación

El diseño completo, los riesgos y el orden de trabajo están en [`docs/plan_sistema_deteccion.md`](docs/plan_sistema_deteccion.md). El contrato de la API, el CSV y la calibración están en [`docs/api.md`](docs/api.md). La guía de armado de la correa está en `Correa manual MDF/guia/`.

## Licencia

Distribuido bajo la licencia MIT. Ver [`LICENSE`](LICENSE).
