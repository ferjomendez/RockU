# Sistema de detección para correa transportadora (MVP)

Proyecto: Taller de Innovación, monitoreo de correas transportadoras para minería en Latinoamérica.
Última actualización: 26-11-2026.
Estado: detector de carga, servidor, panel y pantalla listos y probados solo con imágenes sintéticas. En curso: adaptación del detector, simulador y panel a la correa manual de 80 mm. Siguiente: poner la cinta negra y la cartulina blanca en la correa armada, grabar y calibrar.

### Cambio de enfoque (24-11-2026)

La versión anterior vigilaba la correa misma (si estaba desalineada respecto de una referencia calibrada) y detectaba objetos con un sensor ultrasónico en un nodo aparte. Fue un error de enfoque: en operación lo que provoca derrames y detenciones es cómo va la carga. Desde ahora el sistema vigila el estado de la carga, es decir, dónde van las rocas (oscuras) respecto de la correa (blanca). Se mantienen la medición de velocidad y la detección de correa detenida. El nodo ultrasónico se eliminó del diseño y todas las detecciones salen de la cámara.

## 1. Hardware

- Raspberry Pi 4 Model B (BCM2711), microSD 32 GB, Raspberry Pi OS 64 bits (Debian 13 trixie), usuario `fer`, hostname `correa-fm-uai`
- **Cámara: teléfono Samsung Galaxy S25 Ultra (Android 16)** con la app propia CorreaCam. Es el único sensor del sistema de detección
- Pantalla genérica 3.5" con touch XPT2046 (modelo exacto por confirmar: solo GPIO o con HDMI)
- Correa manual de MDF de 5.5 mm y foamy blanco, movida con manivela (sección 4). No tiene motor y no se comunica con la Pi. Fondo lateral blanco mate y rocas oscuras
- Opcional: módulo RTC DS3231 (I2C), buzzer o LED por GPIO
- Computador de trabajo: Windows (Android Studio)

Versiones anteriores del prototipo usaron otra placa como cámara y un sensor de distancia. Se descartaron y ya no forman parte del sistema.

## 2. Alcance del MVP

Detecciones, todas desde la imagen del teléfono:
- Correa detenida o en movimiento, con su velocidad
- Roca fuera de la correa (`ROCA_FUERA`)
- Roca en el borde de la correa o sobresaliendo de él (`ROCA_EN_BORDE`)
- Carga descentrada (`CARGA_DESCENTRADA`)

Fuera del MVP (fase 2): rocas claras o de color parecido a la correa, rocas menores al kernel de apertura, estimación de volumen o tonelaje, rasgaduras, modelos de ML, cámara oficial de Raspberry Pi por CSI (queda como mejora futura en el informe).

## 3. Arquitectura

### Red
- Desarrollo: todo en el WiFi de casa (Pi y teléfono en 192.168.1.x). IP vista hasta ahora para el teléfono: 192.168.1.84.
- Demo final: la Pi crea su propio WiFi (punto de acceso) y el teléfono se conecta a ella. El teléfono pierde sus datos móviles mientras esté en esa red.
- En la demo hay que fijar la IP del teléfono (reserva DHCP en la Pi) para que la Pi lo encuentre siempre.

### Teléfono (cámara) con la app CorreaCam
App propia en Kotlin (CameraX + servidor HTTP NanoHTTPD), servicio en primer plano que sigue activo con la pantalla apagada. Puerto 8080:
- `GET /capture`: último frame JPEG
- `GET /status`: JSON con IP, resolución, fps y uptime
- `GET /config`: ajustes y valores reales (exposición, ISO, foco)
  - `?lock=1|0`: bloquea o libera exposición, balance de blancos y foco
  - `?exp=<ms>&iso=<n>`: exposición manual (`exp=auto` vuelve a automático)
  - `?quality=30..100`, `?maxfps=1..30`, `?rot=0|90|180|270`
- `GET /`: página con vista en vivo y botones de control, útil para apuntar, enfocar y calibrar

Decisiones de imagen:
- Resolución del frame: 1080x1440 (vertical), calidad JPEG 85, tope de 15 fps.
- Exposición, balance de blancos y foco bloqueados durante la operación, para que los algoritmos no se degraden por autoajuste. Con exposición bloqueada, el brillo de la correa vacía es una referencia estable para segmentar rocas.
- Exposición corta (objetivo menor a 5 ms) para evitar desenfoque por movimiento. Requiere buena iluminación (ver sección 4).
- Con luz de red de 50 Hz, usar exposición de 10 ms o 20 ms para evitar bandas de parpadeo, o usar lámparas LED de corriente continua.
- Cámara trasera principal, fija sobre la correa mirando hacia abajo, con fondo visible a ambos lados de la correa.

### Raspberry Pi (nodo de análisis)
Un solo proceso Python con hilos:
1. **Captura:** pide frames al teléfono a ~8 a 10 fps. Si no llega un frame válido en 2 s, estado `SIN_SENAL`.
2. **Preprocesado:** escala de grises y reducción a resolución de trabajo (480 px de ancho). La resolución completa se usa solo para las fotos de evidencia.
3. **Velocidad:** `cv2.phaseCorrelate` entre frames consecutivos sobre la zona de la correa. Entrega la velocidad en mm/s. Como la correa se mueve a mano con manivela, la velocidad no es constante y se frena un momento cuando la mano cambia de posición. Por eso `DETENIDA` no se marca por un frame ni por una parada corta: la velocidad tiene que quedar bajo 1.5 cm/s (umbral absoluto, `umbral_vel_mm_s` = 15) durante 2 s seguidos (`persistencia_detenida_s` = 2.0). El umbral anterior (0.3 de la velocidad nominal, con 3 frames) marcaba detenida con cada frenada de la mano.
4. **Líneas de referencia:** ubica las dos líneas negras longitudinales (6 mm de ancho, con el centro a 9 mm de cada borde, 62 mm entre centros). De ellas salen, en cada frame, el centro de la correa, sus dos bordes (la correa mide 80 mm, los centros de las líneas están a ±31 mm del centro) y la escala en mm/px. Las líneas son solo una regla, no un criterio de alarma. Si en un frame faltan (una roca las tapa o hay un reflejo), se usa la última posición suavizada. El estado crudo `SIN_LINEAS` aparece solo tras ~2 s seguidos sin líneas.
5. **Segmentación de rocas:**
   - Umbral de oscuridad: píxel de roca si es más oscuro que 0.55 x el brillo de referencia de su zona. Hay dos referencias calibradas, la correa (franja entre las líneas) y el fondo lateral, y cada una se corrige frame a frame con el percentil 85 de su región. Se descartó Otsu porque con la correa vacía o con pocas rocas el histograma no es bimodal y el umbral inventa rocas.
   - Apertura morfológica con un disco de 8 mm (`kernel_apertura_mm`, configurable; se evalúan 8 y 10 mm). Debe superar el ancho de las líneas y de las marcas (6 mm cada una) para borrarlas de la correa.
   - Tamaño mínimo de roca: el límite depende del kernel. Con el kernel de 8 mm, en simulación, el mínimo con detección total es 12 mm.
   - Se buscan rocas en toda la imagen, sobre la correa y en el fondo lateral.
   - Roca sobre una línea de referencia: la cinta es más oscura que las rocas, así que se separa por nivel de gris y el margen al borde se mide sobre la roca sola.
   - Marcas transversales y laterales de MDF: se separan de las rocas por forma. Una marca es delgada y cruza toda la franja entre líneas; un lateral de MDF es una franja fija fuera del borde. Ninguno de los dos debe contarse como roca.
   - Luz insuficiente: si el brillo de la correa cae bajo `luz_min_rel` (0.6) del calibrado, se marca `luz_baja` y, mientras dure, no se emiten alarmas de roca ni de carga descentrada. Es un aviso aparte ("Luz insuficiente" en el panel y la pantalla, campos `luz_baja` y `luz_rel` en la API), no un estado.
6. **Métricas de carga:**
   - Por roca: centro, área y margen hasta el borde más cercano (punto de la roca más cercano al exterior; positivo hacia adentro, negativo si sobresale o está fuera).
   - `ROCA_FUERA` (instantáneo): el centro de alguna roca queda más allá del borde.
   - `ROCA_EN_BORDE` (instantáneo): alguna roca entra en la franja de borde (`borde_margen_mm`, 6 mm hacia adentro) o sobresale aunque su centro siga dentro. Con histéresis: entra con un margen menor a 6 mm y sale con uno mayor a 7.5 mm (`borde_histeresis_mm` = 1.5).
   - `CARGA_DESCENTRADA` (ventana): centroide de las rocas sobre la correa, ponderado por área y promediado en 5 s, a más de `carga_max_mm` (10 mm) del centro. La ventana existe porque las rocas pasan de a pocas y un frame aislado no representa la carga.
7. **Máquina de estados** con confirmación por persistencia (varios frames seguidos con el mismo estado crudo). Prioridad cuando coinciden: `ROCA_FUERA` > `ROCA_EN_BORDE` > `CARGA_DESCENTRADA` > `DETENIDA` > `NORMAL`.
8. **Foto de evidencia:** al confirmarse `ROCA_FUERA`, `ROCA_EN_BORDE` o `CARGA_DESCENTRADA`, la Pi pide `/capture` al teléfono en resolución completa (respaldo: el último frame recibido) y la guarda en `fotos/<id>.jpg` asociada al evento.

Estados: `CALIBRANDO`, `NORMAL`, `DETENIDA`, `CARGA_DESCENTRADA`, `ROCA_EN_BORDE`, `ROCA_FUERA`, `SIN_SENAL`.

El contrato de la API, los textos de eventos y los campos de calibración están en `docs/api.md`.

## 4. Correa manual de 80 mm (versión armada)

La correa se arma con la guía de `Correa manual MDF/guia/` (MDF de 5.5 mm, varilla M6, sin epoxi). Es un lazo de foamy blanco que se mueve con una manivela. Medidas de diseño, que el detector toma de `geometria` en `calibracion.json`:

**Geometría y colores**
- Ancho útil: 80 mm. Largo del lazo: 1300 mm. Una vuelta de manivela avanza 46.5 mm.
- Material: foamy blanco mate. Evitar brillos.
- Laterales de MDF de 5.5 mm, que se ven desde arriba como una franja oscura delgada a cada lado. El detector no debe tomarla como roca.
- Fondo bajo y junto a la correa: **cartulina blanca mate** sobre la mesa. Una roca que cae fuera de la correa tiene que verse oscura contra el fondo; con un fondo oscuro desaparecería. El borde de la correa no se busca por contraste con el fondo: sale de las líneas longitudinales.
- Velocidad con manivela: 4 a 15 cm/s, no constante.

**Marcas (regla y movimiento)**
- Dos líneas negras longitudinales de 6 mm de ancho (cinta negra mate), con el centro a 9 mm de cada borde (62 mm entre centros). Son la regla del sistema: centro, bordes y mm/px en cada frame. La cinta tiene que ser más oscura que las rocas, para poder separar una roca que la toca.
- Marcas transversales negras de 6 mm de ancho, que cruzan el ancho entre las líneas. Secuencia recomendada de separaciones entre centros: 38, 62, 47, 69, 41 y 68 mm (suman 325 mm, periodo que divide el lazo de 1300 mm en 4 repeticiones). El periodo debe ser mayor que el campo visual para que no haya ambigüedad en la correlación de fase. El detector también tolera marcas regulares.
- Nota: la guía de armado todavía indica marcas cada 50 mm y debe actualizarse a la secuencia recomendada.
- Regla práctica: ninguna marca más gruesa que el kernel de apertura (8 mm), para que no se confunda con una roca.

**Rocas para la demo**
- Oscuras: gris oscuro o negras, mate. Piedras pintadas con pintura mate sirven.
- Tamaño de 12 a 25 mm. El mínimo detectable con el kernel de 8 mm, en simulación, es 12 mm.
- Evitar rocas claras, brillantes o de color parecido a la correa: no se segmentan.
- Las rocas deben ser más claras que la cinta de las líneas de referencia (gris oscuro o negro mate, nunca tan oscuras como la cinta).
- Pocas rocas por vez y separadas entre sí; rocas pegadas se ven como una sola.

**Cámara e iluminación**
- Teléfono a 25 a 30 cm sobre la correa, centrado, paralelo a ella y mirando hacia abajo. El campo visible se mide al montar. Debe verse fondo a ambos lados de la correa para detectar rocas fuera.
- Orientación: dejar el eje de avance de la correa a lo largo del lado largo de la imagen vertical. Si hace falta, se gira con `rot`.
- Dos lámparas LED de corriente continua (sin regulación PWM), laterales a ~45 grados y difusas. La luz dura produce sombras de las rocas, que se suman a su área, y reflejos en el fondo blanco.
- Soporte rígido para el teléfono (trípode o brazo), sin vibración. Teléfono alimentado por USB para que no se descargue ni se caliente con la batería.

**Velocidad**
- Con manivela, de 4 a 15 cm/s (1 a 3 vueltas por segundo). La mano acelera, frena y a veces se detiene para cambiar de posición. Por eso `DETENIDA` exige 1.5 cm/s durante 2 s seguidos. Una correa que va por debajo de ese umbral sostenido se reporta `DETENIDA`.

**Por confirmar con la correa armada (Fer)**: espesor real del foamy y del MDF, ancho útil medido, posición real de las cintas y si la correa lleva puntos negros (la geometría nueva no los incluye).

## 5. Salidas

### Registro
- SQLite: tabla `muestras (t, vel, carga_lat, n_rocas, borde, estado)` y tabla `eventos (id, t, tipo, dur_s, detalle, valor, foto, snap)`.
- Foto de evidencia de cada evento de carga.

### Servidor web (Flask)
- Panel con estado actual, velocidad, posición de la carga, margen al borde, número de rocas, historial y frame anotado (líneas de referencia, bordes, zona de borde, rocas y centroide de la carga).
- API: `/api/snapshot`, `/api/stream` (SSE), `/api/status` y `/api/events`.
- Descargas: `/export/eventos.csv` y `/export/muestras.csv`, con filtro por rango de fechas.

### Pantalla 3.5"
- Chromium en modo kiosco mostrando una página liviana (480x320) con el estado en grande.
- Botones táctiles: Calibrar, Silenciar alarma y Exportar. Exportar no copia archivos: indica que los CSV se descargan desde el panel web.

### Exportación CSV
- `muestras.csv`: una fila por segundo, columnas `fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado` (celda vacía si no hay rocas para `carga_lat_mm` o `borde_mm`).
- `eventos.csv`: una fila por evento, columnas `id;fecha_hora;t_ms;tipo;duracion_s;medida;detalle;foto`.
- UTF-8 con BOM y separador configurable (coma o punto y coma) para que Excel en español lo abra bien.
- La exportación se hace por la descarga CSV del panel web (`/export/eventos.csv` y `/export/muestras.csv`). La exportación a USB (copiar CSV y fotos a un pendrive y desmontarlo de forma segura) no está implementada y queda como mejora futura.
- Online: descargas directas desde la web de la Pi. Subida automática a internet (Google Sheets o servidor propio) queda como módulo opcional y requiere Ethernet o un adaptador WiFi USB, porque el WiFi integrado lo ocupa el punto de acceso.

### Alertas
- Buzzer o LED por GPIO (opcional).

### Calibración
- Se hace con la correa **vacía y en marcha** (manivela girando). Botón en pantalla o web, o `analizar.py calibrar`. Ya no hace falta una grabación con la correa detenida: el umbral de velocidad es absoluto (1.5 cm/s).
- Guarda en `calibracion.json`: la geometría de la correa (`geometria`), `version` 2, escala de respaldo (`mm_por_px`), umbral de velocidad (1.5 cm/s) y su persistencia (2 s), velocidad nominal medida, fps, **brillo de la correa vacía** (`brillo_correa`, mediana entre frames del percentil 85 de la franja entre las líneas), **brillo del fondo** (`brillo_fondo`) y los parámetros de carga: `umbral_oscuro` (0.55), `borde_margen_mm` (6), `borde_histeresis_mm` (1.5), `carga_max_mm` (10), `kernel_apertura_mm` (8) y `luz_min_rel` (0.6). Detalle en `docs/api.md`.
- Se rechaza si el brillo de la correa supera 240 (saturación): hay que bajar la exposición y repetir.
- Los márgenes se pueden ajustar a mano en el archivo sin volver a calibrar.
- Hay que recalibrar si cambia la iluminación, la exposición bloqueada o la altura del teléfono.

## 6. Resultados medidos (para el informe)

Registro histórico de la etapa de puesta en marcha. Medida desde la Pi con 50 frames consecutivos por WiFi:

| Fuente | Resolución | Frames OK | Velocidad | Tamaño medio |
|---|---|---|---|---|
| Teléfono S25 Ultra (app CorreaCam) | 1080x1440 | 50/50 | 10.3 fps (app: hasta 15 fps) | 120 KB |

Observaciones sobre el teléfono: con poca luz, la exposición automática eligió 30 ms con ISO ~1000. Con exposición manual se puede fijar un tiempo corto, pero exige más iluminación.

### Detector de carga (simulación)

Todas las cifras siguientes son de simulación (`pi/simulador.py`, correa de 80 mm, 1080x1440 px, 10 fps), no de la correa real. Se regeneraron desde cero y salen de `docs/metricas/metricas.json`, `docs/metricas_dificil/metricas_dificil.json` y `docs/metricas_dificil/pruebas_luz.json`.

- Condiciones: kernel de apertura de 8 mm, persistencia de 3 frames (20 frames, 2 s, para `DETENIDA`), calibración con la correa vacía simulada (0.293 mm por píxel, brillo de la correa 224, brillo del fondo 228, razón correa/fondo 0.982, umbral de detención 15 mm/s). Se excluyen los primeros 8 frames de cada escenario (24 si parte detenida) y 8 frames a cada lado de un cambio de la verdad.
- Exactitud: set limpio 100.00% (2617 frames, 38 escenarios; 98.14% sin excluir transiciones). Set difícil 99.71% (3484 frames, 66 escenarios): degradaciones 100.00% (2414 frames) y frontera 99.07% (1070 frames). Referencia de la versión de 150 mm, solo para comparar: 100% limpio y 98.10% difícil. Se cumplen los criterios (limpio igual o mayor a 99%, difícil no menor a 98.10%).
- Kernel: con 8 mm el set limpio da 100.00% y con 10 mm da 96.94%. El tamaño mínimo de roca con acierto total es 12 mm con 8 mm y 18 mm con 10 mm. Ninguno da rocas falsas en la correa vacía (0 de 520 frames). Se usa 8 mm.
- Tamaño mínimo de roca (kernel de 8 mm): 100% de detección desde 12 mm, 50% a 10 mm, 0% a 6 y 7 mm.
- Errores de medición en el set limpio (medio y percentil 95): velocidad 0.46% y 0.83%, centro de la carga 0.22 mm y 0.66 mm, margen al borde en escenas 0.60 mm y 2.19 mm. En el difícil: 0.47% y 1.90%, 0.29 mm y 0.85 mm, 0.62 mm y 1.93 mm.
- Sensibilidades: `ROCA_EN_BORDE` al 100% hasta 5.5 mm de margen y 0% desde 6.5 mm (histéresis: enciende a 6.0 mm, apaga a 7.5 mm). `CARGA_DESCENTRADA` desde 10 mm de desplazamiento (0% hasta 9 mm). `DETENIDA` al 100% hasta 14 mm/s y 0% desde 16 mm/s.
- Confirmación de un cambio de estado: entre 0.13 s y 0.22 s de media, y 0.47 s para `DETENIDA`.
- Luz independiente de la carga: con carga densa (rocas tapando 30%, 50% y 70% de la franja entre las líneas) 468 frames con 0 avisos de luz falsos y 100.00% de acierto con las alarmas de roca activas. Luz baja real (0.55 y 0.40): 100.0% de 500 frames contando el aviso como correcto, y 33.6% exigiendo además detectar la roca (en los 332 frames con alarma real las alarmas quedan suprimidas por diseño). Con luz a 0.65 y una roca fuera: 100% y sin aviso.

Falla abierta: 3 segundos sin líneas (`sin_lineas_3s`) acierta 80.77%, porque pasa a `SIN_LINEAS`. Con carga cubriendo 90% de la franja el acierto de estado baja a 59.6% (carga normal) y 94.2% (roca fuera), sin avisos falsos.

## 7. Riesgos y detalles a cuidar

- La Pi 4 no tiene reloj de tiempo real. Sin internet los timestamps salen mal tras cada reinicio. Solución: sincronizar la hora desde el navegador que abre el panel, o usar un RTC DS3231.
- La pantalla por GPIO ocupa el bus SPI. Confirmar pines libres cuando se conozca el modelo.
- Si la correa es lisa, la detección de detención por cámara no funciona sin marcas visibles.
- **Sombras de las rocas:** con luz lateral dura, la sombra se segmenta como parte de la roca, agranda su área y corre su centro hacia un lado. Puede adelantar `ROCA_EN_BORDE` o sesgar el centroide de la carga. Usar luz difusa desde ambos lados.
- **Rocas pequeñas bajo el kernel:** la apertura morfológica borra las rocas más chicas que el disco. El mínimo medido en simulación con el kernel de 8 mm es 12 mm (100% de detección desde ese tamaño, 50% a 10 mm). Achicar el kernel puede dejar pasar marcas de la correa como falsas rocas. Rango de la demo: de 12 a 25 mm.
- **Rocas claras:** una roca clara o de color parecido a la correa no supera el umbral de oscuridad y no se ve. El sistema solo detecta carga oscura.
- **Reflejos en el fondo blanco:** un fondo satinado o una lámpara mal ubicada producen zonas saturadas o sombras que pueden tapar una roca caída o crear manchas oscuras. Fondo mate y luz difusa.
- **Poca luz:** si el brillo de la correa cae bajo 0.6 del calibrado, el sistema solo da el aviso de luz y suprime las alarmas de roca y carga. Por diseño. En la demo hay que asegurar iluminación estable y recalibrar si cambia.
- **Saturación:** la calibración se rechaza si el brillo de la correa supera 240. Exponer la cámara sin saturar.
- **Carga muy densa:** si las rocas tapan una parte grande de la franja entre las líneas, el percentil 85 de brillo podría bajar y activar un aviso de luz falso. Con la luz derivada del fondo lateral, en simulación no hubo avisos falsos con rocas tapando 30%, 50% y 70% de la franja (0 de 468 frames).
- **Cinta de referencia y rocas:** separar una roca que toca la línea depende de que la cinta sea más oscura que las rocas. Si en la correa real se parecen, el margen al borde vuelve a medirse mal cerca de la línea.
- **Velocidad muy baja:** el umbral de detención es absoluto (1.5 cm/s durante 2 s). Con manivela, el rango esperado es de 4 a 15 cm/s.
- **Líneas tapadas:** si las rocas tapan las líneas de referencia por mucho tiempo, el sistema sigue con la última posición suavizada; tras unos 2 s seguidos sin líneas pasa a `SIN_LINEAS` y conserva el último estado confirmado.
- **Rocas pegadas:** dos rocas en contacto se segmentan como una sola, con el centro entre ambas.
- **Marcas y laterales:** las marcas transversales y los laterales de MDF se distinguen de las rocas por forma. Si las marcas se pegan más anchas que 6 mm o los laterales cambian de color, revisar la clasificación.
- Teléfono como cámara: se calienta con la cámara activa, necesita alimentación continua, y Android puede cerrar el servicio si el sistema se queda sin recursos. La app corre como servicio en primer plano de tipo cámara y debe iniciarse con la app visible.
- El servidor del teléfono no tiene autenticación: solo usar en una red cerrada (punto de acceso de la Pi).
- El bloqueo de exposición y foco funciona, pero se debe volver a bloquear (y recalibrar) si cambia la iluminación o la distancia.
- Parpadeo de la luz de red (50 Hz) con exposiciones cortas: usar LED DC o exposición de 10 ms o 20 ms.
- Todo lo validado hasta ahora es con imágenes sintéticas. Los umbrales pueden cambiar con la correa real.

## 8. Orden de trabajo

Se confirma cada paso antes de avanzar al siguiente.

1. [Hecho] Puesta en marcha: Raspberry Pi OS, SSH, OpenCV, Flask y SQLite instalados.
1b. [Hecho] Cámara del teléfono: app CorreaCam con `/capture`, `/status`, `/config`, bloqueo de exposición, blancos y foco, y exposición manual. Medida desde la Pi: 50/50 frames a 10.3 fps.
2. [Hecho, en adaptación] Algoritmos de detección: velocidad por correlación de fase, líneas de referencia, segmentación de rocas, métricas de carga y máquina de estados. `grabar.py`, `analizar.py` y simulador de correa con rocas. Validado solo con imágenes sintéticas. En curso: adaptación a la correa de 80 mm.
3. [Hecho, en adaptación] Integración de captura, análisis y estados con SQLite, servidor web, panel, pantalla, foto de evidencia y exportación CSV. Probado con simulador y teléfono falso.
4. [Siguiente] Poner la cinta negra (dos líneas longitudinales y marcas transversales) y la cartulina blanca mate en la correa armada según la sección 4, grabar las cinco etiquetas (`normal`, `detenida`, `carga_descentrada`, `roca_en_borde`, `roca_fuera`), calibrar y ajustar umbrales con la correa real.
5. Punto de acceso WiFi de la Pi con IP fija para el teléfono.
6. Ensayo completo de la demo con la correa manual en marcha.

## 9. Pendientes por confirmar

- Modelo exacto de la pantalla (solo GPIO o con HDMI, serigrafía del PCB tipo "MPI3501").
- Si se usará RTC DS3231.
- Si se quiere el módulo de subida automática a internet.
- Material de la cartulina de fondo y de las rocas, y soporte para el teléfono.
- Tamaño mínimo de roca medido con la correa real y el kernel de 8 mm (Fase 2).
- Espesor real del foamy y del MDF, ancho útil y posición de las cintas en la correa armada.
- Si la correa lleva puntos negros (la geometría nueva no los incluye).
- Etapa 2 de la app (`/stream`, batería, temperatura, aviso de desconexión), de baja prioridad.
