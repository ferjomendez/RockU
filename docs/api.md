# API del servidor RockU (Flask en la Pi)

Contrato entre el servidor (`pi/servidor.py`) y los dos frontends (`pi/dashboard/index.html` y `mini.html`).
Todo en español, JSON UTF-8, tiempos en milisegundos desde epoch (`t`), duraciones en segundos (`dur_s`).
Puerto 5000. CORS abierto (`Access-Control-Allow-Origin: *`) para poder abrir el panel desde un archivo local.

El sistema vigila el estado de la CARGA: dónde van las rocas (oscuras) respecto de la correa (blanca).
Las dos líneas negras longitudinales de la correa solo sirven de regla: dan el centro de la correa, sus bordes
y los mm por píxel en cada frame. La alineación de la correa ya no es criterio de alarma.

Este documento describe la versión 2 del contrato: correa manual de MDF y foamy blanco de 80 mm, movida con manivela
(26-11-2026). Los cambios respecto de la correa anterior de 150 mm están al final, en "Historial de cambios".

## Geometría de la correa (`GeometriaCorrea`, en `pi/deteccion.py`)

Una sola estructura con toda la geometría física. La leen el detector, el simulador (`pi/simulador.py`), el servidor
(`pi/fuentes.py`) y el panel (vía `geometria` del snapshot). Se guarda en `calibracion.json` bajo la clave `geometria`.
Cambiar de correa no exige tocar código: basta con editar esa clave.

| campo | por defecto | significado |
|---|---|---|
| `ancho_correa_mm` | 80 | ancho útil de la correa de foamy blanco |
| `ancho_linea_mm` | 6 | ancho de cada línea negra longitudinal (cinta negra mate) |
| `borde_a_centro_linea_mm` | 9 | del borde de la correa al centro de cada línea |
| `ancho_marca_mm` | 6 | ancho, en el sentido de avance, de cada marca transversal |
| `pasos_marcas_mm` | 38, 62, 47, 69, 41, 68 | separación entre centros de marcas consecutivas. Suma 325 mm, que divide el lazo (1300 = 4 x 325) |
| `largo_lazo_mm` | 1300 | largo del lazo de la correa |
| `mm_por_vuelta` | 46.5 | avance de la correa por vuelta de manivela |
| `ancho_lateral_mm` | 5.5 | franja oscura del lateral de MDF vista desde arriba, por fuera de cada borde (MDF de 5.5 mm) |

Derivados: `dist_lineas_mm` = 80 - 2 x 9 = 62 mm entre centros; `medio_mm` = 40 (los bordes están en x = ±40);
los centros de las líneas están en x = ±31. El periodo de las marcas es de 325 mm.

Marcas transversales. La secuencia irregular 38, 62, 47, 69, 41, 68 es la recomendada. El detector también tolera
marcas regulares (por ejemplo, la cada 50 mm que indica hoy la guía de armado, pendiente de actualizar). Las marcas
cruzan todo el ancho entre las dos líneas y son delgadas. El periodo de 325 mm tiene que superar el campo visual a lo
largo, para que la correlación de fase no sea ambigua. El detector separa una marca de una roca por la forma: la marca
es delgada y cruza la franja entre líneas, la roca es compacta. El lateral de MDF (`ancho_lateral_mm`) se ve como una
franja oscura delgada fuera de cada borde y no debe contarse como roca.

## Calibración y límites

### Velocidad y detención

Velocidad esperada con manivela: 4 a 15 cm/s (1 a 3 vueltas por segundo a 46.5 mm por vuelta), no constante:
la mano acelera, frena y a veces se detiene para cambiar de posición.

`DETENIDA` es un umbral absoluto con persistencia. El umbral anterior (0.3 de la velocidad nominal, confirmado con
3 frames) marcaba `DETENIDA` con cada parada corta de la manivela. Ahora la correa queda `DETENIDA` solo si la
velocidad está bajo `umbral_vel_mm_s` (15 mm/s, es decir 1.5 cm/s) durante `persistencia_detenida_s` (2.0 s) seguidos.
Una parada más corta no genera evento.

### Umbrales de `calibracion.json`

| campo | valor por defecto | significado |
|---|---|---|
| `version` | 2 | versión del formato (1 = archivo antiguo, ver abajo) |
| `geometria` | objeto `GeometriaCorrea` | geometría física de la correa (ver arriba) |
| `mm_por_px` | (medido) | escala de respaldo (en trabajo, 480 px de ancho); cada frame usa la medida con las líneas |
| `umbral_vel_mm_s` | 15 | velocidad absoluta bajo la cual la correa está detenida (1.5 cm/s) |
| `persistencia_detenida_s` | 2.0 | `DETENIDA` se confirma solo tras 2 s seguidos bajo el umbral |
| `vel_nominal_mm_s` | (medido) | velocidad medida en la grabación normal. Informativa: ya no define el umbral |
| `fps` | (medido) | cuadros por segundo medidos |
| `brillo_correa` | (medido) | percentil 85 del gris (0 a 255) de la correa vacía entre las líneas. Si supera 240 la correa está saturada: `calibrar()` lanza `ValueError` y la calibración no se aplica |
| `brillo_fondo` | (medido) | igual que `brillo_correa`, medido en el fondo lateral fuera de la correa (si no se ve fondo, `brillo_correa`) |
| `umbral_oscuro` | 0.55 | fracción del brillo de la correa bajo la cual un píxel es roca. El brillo se corrige en cada frame con el percentil 85 de la franja entre líneas |
| `borde_margen_mm` | 6 | ancho de la zona de borde, hacia adentro desde el borde |
| `borde_histeresis_mm` | 1.5 | `ROCA_EN_BORDE` se activa con `borde < borde_margen_mm` y se apaga solo con `borde > borde_margen_mm + borde_histeresis_mm` (7.5 mm) |
| `carga_max_mm` | 10 | desvío máximo del centroide de la carga |
| `kernel_apertura_mm` | 8 | diámetro del disco de apertura morfológica. Debe superar el ancho de línea y de marca (6 mm). Se evalúan 8 y 10 con las métricas; configurable |
| `luz_min_rel` | 0.6 | fracción del brillo calibrado bajo la cual el frame tiene `luz_baja` |
| `razon_correa_fondo` | null | brillo de la correa dividido por el del fondo lateral, medido al calibrar. Con ella el brillo de la correa se deriva del fondo, que la carga no tapa. null si al calibrar no se vio fondo (entonces se usa la franja entre las líneas). En un archivo antiguo se calcula con `brillo_correa / brillo_fondo` si son distintos |

`ancho_correa_mm` ya no es un campo suelto: sale de `geometria`.

Recalibrar (`{"accion":"calibrar"}`) en fuente `real` mide 6 s de correa vacía en marcha. Si la calibración falla
(pocas líneas, correa quieta, correa saturada) se conserva la calibración anterior, o se sigue en `CALIBRANDO` si no
había, y el mensaje queda en el log del servidor (`calibración fallida: ...`). `calibracion.json` no se modifica.
Al recalibrar se conservan los campos ajustados a mano: `geometria`, `umbral_oscuro`, `borde_margen_mm`,
`borde_histeresis_mm`, `carga_max_mm`, `luz_min_rel`, `kernel_apertura_mm`, `umbral_vel_mm_s` y `persistencia_detenida_s`.

Archivo antiguo (sin `version` ni `geometria`): `Calibracion.cargar` no falla. Conserva lo medido (`brillo_correa`,
`brillo_fondo`, `fps`, `vel_nominal_mm_s`, `umbral_oscuro`, `luz_min_rel`), descarta lo que dependía de la correa de
150 mm (`mm_por_px`, `umbral_vel_mm_s`, `borde_margen_mm`, `borde_histeresis_mm`, `carga_max_mm`,
`kernel_apertura_mm`), usa los valores nuevos y deja un aviso en el log que nombra los campos descartados y pide recalibrar.

### Límites para el panel

- `limites` del snapshot y del `tick`: `{"vel_min": 1.5, "carga_max": 10, "borde_margen": 6}` por defecto
  (en fuente `real`, de `calibracion.json`). Unidades: cm/s, mm, mm.

## Detección de estados

Estados (claves fijas): `CALIBRANDO`, `NORMAL`, `DETENIDA`, `CARGA_DESCENTRADA`, `ROCA_EN_BORDE`, `ROCA_FUERA`, `SIN_SENAL`.

- `ROCA_FUERA`: el centro de al menos una roca queda más allá del borde de la correa.
- `ROCA_EN_BORDE`: alguna roca entra en la zona de borde (franja de `borde_margen_mm`, 6 mm, hacia adentro desde el borde) o sobresale parcialmente del borde aunque su centro siga dentro.
- `CARGA_DESCENTRADA`: el centroide de las rocas, ponderado por área y promediado en una ventana de 5 s, se aleja del centro de la correa más de `carga_max_mm` (10 mm).
- `DETENIDA`: velocidad bajo `umbral_vel_mm_s` (1.5 cm/s) durante `persistencia_detenida_s` (2 s), ver "Velocidad y detención".
- `SIN_SENAL`: no llega un frame válido del teléfono en 2 s.

Prioridad cuando coinciden: `ROCA_FUERA` > `ROCA_EN_BORDE` > `CARGA_DESCENTRADA` > `DETENIDA` > `NORMAL`.
Todos se confirman por persistencia (varios frames seguidos con el mismo estado crudo).
Mapeo desde `Clasificador`: el estado crudo `SIN_LINEAS` se trata como `SIN_SENAL` solo si tampoco llegan frames; si llegan frames pero no hay líneas, se conserva el último estado confirmado.

Luz insuficiente: si el brillo de la correa en el frame cae bajo `luz_min_rel` (0.6) del brillo calibrado, el detector marca `luz_baja`. Ese brillo no se mide en la franja entre las líneas (una carga densa la oscurece y daría un aviso falso) sino en el fondo lateral, más allá de los laterales de MDF, multiplicado por `razon_correa_fondo`. Si solo se ve fondo a un lado se usa ese lado; si no se ve fondo, la franja. El detector informa cuál usó en `luz_fuente` (`fondo_ambos`, `fondo_izq`, `fondo_der` o `franja`), que usa la evaluación y que por ahora no se expone en la API HTTP. Mientras dure no hay alarmas de roca (`ROCA_FUERA`, `ROCA_EN_BORDE` ni `CARGA_DESCENTRADA`: el estado crudo solo puede ser `DETENIDA` o `NORMAL`) y no se crea ningún estado nuevo: es un aviso aparte (`luz_baja`, `luz_rel`) que el panel y la pantalla muestran como franja o insignia "Luz insuficiente". No se guarda en la base de datos.

Persistencia de referencia en el simulador (ticks de 0.1 s): `ROCA_FUERA` 3, `ROCA_EN_BORDE` 3, `CARGA_DESCENTRADA` 10, `DETENIDA` 20 (2 s), `SIN_SENAL` 20, `NORMAL` 8.

## Unidades

- `vel` en cm/s (el detector entrega mm/s: dividir por 10).
- `carga_lat` en mm: centroide de la carga (ponderado por área, ventana de 5 s) respecto del centro de la correa medido con las líneas. Positivo a la derecha de la imagen. `null` si no hubo rocas sobre la correa en la ventana.
- `n_rocas`: entero, rocas visibles en el último frame (sobre la correa o fuera de ella).
- `borde` en mm: margen mínimo entre cualquier roca y el borde más cercano de la correa, medido desde el punto de la roca más cercano al exterior. Positivo hacia adentro, negativo si la roca sobresale o está fuera. `null` si no hay rocas.

## GET /api/snapshot

Estado completo para pintar el panel al cargar:

```json
{
  "fuente": "sim",
  "t": 1792716000000,
  "estado": "NORMAL",
  "desde": 1792715300000,
  "cand": {"estado": "ROCA_EN_BORDE", "n": 1, "need": 3},
  "medida": {"vel": 8.1, "carga_lat": 3.2, "n_rocas": 2, "borde": 12.4},
  "senal": true,
  "fps": 14.6,
  "latencia_ms": 70,
  "cpu": 31.0,
  "temp_c": 53.0,
  "calibrando": null,
  "silenciada": false,
  "luz_baja": false,
  "luz_rel": 0.98,
  "limites": {"vel_min": 1.5, "carga_max": 10, "borde_margen": 6},
  "geometria": {"ancho_correa": 80, "dist_lineas": 62, "ancho_linea": 6, "ancho_lateral": 5.5},
  "muestras": [{"t": 1792715999000, "vel": 8.0, "carga_lat": 2.9, "n_rocas": 2, "borde": 11.8, "estado": "NORMAL"}],
  "segmentos": [{"estado": "NORMAL", "t0": 1792712400000, "t1": null}],
  "eventos": [{"id": 12, "t": 1792715580000, "tipo": "ROCA_FUERA", "dur_s": 2.4, "detalle": "Roca fuera de la correa, 8.2 mm más allá del borde", "valor": "-8.2 mm", "foto": "/foto/12.jpg", "snap": {"vel": 8.1, "carga_lat": 6.0, "n_rocas": 3, "borde": -8.2}}]
}
```

- `calibrando`: `null` o `{"progreso": 0.0 a 1.0}`
- `luz_baja`: `true` si el brillo de la correa está bajo `luz_min_rel` del calibrado (aviso, no estado). `false` si no se sabe.
- `luz_rel`: brillo de la correa en el frame dividido por el brillo calibrado, con dos decimales (cerca de 1.0 con buena luz). `null` si no se sabe: sin frames del teléfono o, en fuente `real`, antes de la primera calibración.
- `geometria` (campo nuevo, solo en el snapshot, no en el `tick`): medidas en mm que el panel usa para dibujar la correa, las líneas y la escala. En fuente `sim` salen de los valores por defecto.
- `muestras`: una por segundo, últimas 900 (15 min), orden cronológico. Mismos campos que `medida` más `t` y `estado`.
- `segmentos`: tramos de estado de la última hora, `t1` null el tramo abierto.
- `eventos`: más reciente primero, máximo 200; `dur_s` null si sigue en curso; `foto` null si no hay (en `sim` siempre null). `snap` tiene los mismos campos que `medida`.
- En `fuente: "sim"` el servidor genera datos con la misma lógica que `pi/dashboard/js/sim.js` (misma física de rocas, máquina de estados con persistencia, escenarios y ruido; ver "Simulador de datos"). En `fuente: "real"` salen del teléfono, `Detector` y `Clasificador`.

Textos de evento (`detalle`, `valor`), iguales en `fuentes.py` y `sim.js`:

| tipo | detalle | valor |
|---|---|---|
| `DETENIDA` | `Velocidad bajo 1.5 cm/s` | `0.2 cm/s` |
| `CARGA_DESCENTRADA` | `Carga descentrada +12.3 mm (límite 10 mm)` | `+12.3 mm` |
| `ROCA_EN_BORDE` | `Roca a 2.1 mm del borde (margen 6 mm)` | `2.1 mm` |
| `ROCA_EN_BORDE` con `borde` null | `Roca en la zona de borde (margen 6 mm)` | `Sin medida` |
| `ROCA_FUERA` | `Roca fuera de la correa, 8.2 mm más allá del borde` | `-8.2 mm` |
| `ROCA_FUERA` con `borde` null | `Roca fuera de la correa` | `Sin medida` |
| `SIN_SENAL` | `Sin frames del teléfono` | `Sin datos` |

Los números van con un decimal y nunca como `-0.0`. En `ROCA_FUERA` el valor siempre es negativo (hacia afuera): se usa `-abs(borde)`, y si redondea a cero queda `0.0 mm`.

## Foto de evidencia

Al confirmarse `ROCA_FUERA`, `ROCA_EN_BORDE` o `CARGA_DESCENTRADA` en fuente `real`, la Pi pide `/capture` al teléfono (respaldo: el último frame recibido), la guarda en `fotos/<id>.jpg` y el evento lleva `"foto": "/foto/<id>.jpg"`. No hay otro sensor ni nodo externo.

## GET /api/stream (Server-Sent Events)

`Content-Type: text/event-stream`. Al conectar envía primero un evento `snapshot` con el JSON de arriba y luego:

| evento | frecuencia | datos |
|---|---|---|
| `tick` | 5 Hz | `{"t","estado","desde","cand","medida","senal","fps","latencia_ms","cpu","temp_c","calibrando","silenciada","luz_baja","luz_rel","limites"}` (mismos campos que el snapshot, salvo `geometria`) |
| `muestra` | 1 Hz | un objeto de `muestras` |
| `evento` | al confirmarse | un objeto de `eventos` (con `dur_s` null) |
| `evento_fin` | al cerrarse | `{"id","dur_s"}` |
| `estado` | al cambiar | `{"t","prev","next"}` |

Enviar un comentario `: ping` cada 15 s para mantener viva la conexión.

## Otros endpoints

- `GET /api/status`: igual a `tick`, sin historial.
- `GET /api/events?tipo=ROCA_FUERA&desde=<ms>&limite=100`: lista de eventos (mismo formato).
- `GET /api/frame.jpg`: último frame anotado (líneas de referencia, bordes de la correa, zona de borde, rocas con su contorno, centroide de la carga y estado). `404` en fuente `sim`.
- `GET /foto/<id>.jpg`: foto de evidencia.
- `POST /api/cmd`, respuesta `{"ok":true}`:
  - `{"accion":"calibrar"}`
  - `{"accion":"silenciar","valor":true}`
  - `{"accion":"escenario","nombre":"detener"}` (solo `sim`). Nombres: `normal`, `detener`, `descentrada`, `borde`, `fuera`, `senal`, `luz`, `calibrar` (ver "Simulador de datos").
  - `{"accion":"objetivo","vel":8,"carga_lat":0}` (solo `sim`)
  - `{"accion":"auto","valor":true}` (solo `sim`)
- `GET /export/eventos.csv` y `GET /export/muestras.csv`: `?desde=<ms>&hasta=<ms>&sep=;`. `Content-Type: text/csv; charset=utf-8`. UTF-8 con BOM, separador `;` por defecto, decimales con punto.
  - `muestras.csv`: `fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado` (celda vacía si el valor es null).
  - `eventos.csv`: `id;fecha_hora;t_ms;tipo;duracion_s;medida;detalle;foto`, con `tipo` en los estados nuevos.
- `GET /` y `GET /mini`: sirven `pi/dashboard/index.html` y `mini.html`. El resto de `pi/dashboard/` se sirve en la raíz (`/css/...`, `/js/...`, `/fonts/...`).

## Simulador de datos (`FuenteSim` y `sim.js`)

`FuenteSim` (`pi/fuentes.py`) y `Sim` (`pi/dashboard/js/sim.js`) usan la misma mecánica física. Coordenadas en mm:
`x` lateral desde el centro (bordes en ±40), `y` en el sentido de avance. La vista de la cámara del simulador cubre
`|y| <= 90` (180 mm). Paso de 0.1 s. Velocidad nominal: 8 cm/s, modulada por la manivela: el objetivo de velocidad se multiplica por 1 + 0.28 sen(2 pi t / 6.5) + 0.08 sen(2 pi t / 1.4 + 0.9), es decir unos 5 a 11 cm/s, nunca bajo 1.5 cm/s, así que no hay `DETENIDA` falsa.

- Rocas: nacen en `y = -150` cada 28 a 55 mm de avance (con probabilidad 0.06 el hueco es de 200 a 320 mm: tramo vacío), de 12 a 25 mm de ancho, en `x = carga + 20 * g`, con `g` casi gaussiano en -1 a 1 (suma de tres uniformes; desviación de unos 6.7 mm, a lo más 20 mm), sin entrar a la zona de borde (margen mínimo de nacimiento 8 mm, es decir `borde_margen_mm` + 2; antes 14 mm). Avanzan con la correa y se retiran en `y = 150`.
- Medidas: `n_rocas` las rocas en la vista; `borde` el menor `40 - (|x| + ancho/2)` de la vista (ruido 0.3 mm); `carga_lat` el centroide ponderado por área de las rocas sobre la correa en los últimos 5 s (ruido 0.3 mm), null si no hubo. Velocidad y carga siguen a su objetivo con constantes de tiempo de 0.35 s (al frenar), 0.9 s (al acelerar) y 0.9 s (carga).
- `ROCA_FUERA` se decide por la geometría: el centro de una roca en la vista está más allá del borde.

| escenario | qué hace | duración |
|---|---|---|
| `normal` | restaura velocidad 8 cm/s, carga 0, señal y luz; retira la roca caída | inmediato |
| `detener` | objetivo de velocidad 0 | 10 a 15 s |
| `descentrada` | objetivo de carga a un lado, 13 a 18 mm (antes 28 a 36); las rocas nuevas se agrupan alrededor | 12 a 17 s |
| `borde` | la próxima roca (en menos de 55 mm de avance) entra a 1 a 4 mm del borde, del lado de la carga (antes 2 a 7 mm) | lo que tarda en cruzar la vista (unos 2 s a 8 cm/s) |
| `fuera` | la próxima roca (12 a 18 mm) viaja junto al borde con margen de 8 mm. Al llegar a `y` entre -30 y 0 se desliza en unas décimas fuera de la correa hasta quedar con el centro 1 a 4 mm más allá del borde, quieta sobre el fondo. `borde` típico de -7 a -13 mm (`-(d + ancho/2)`) | la roca queda 6 a 9 s y se retira |
| `senal` | el teléfono deja de enviar frames | 6 a 9 s |
| `luz` | el brillo relativo baja a 0.35 a 0.5 (constante de tiempo 0.6 s): `luz_baja` true y sin alarmas de carga | 8 a 12 s |
| `calibrar` | estado `CALIBRANDO` | 6 s |

Ciclo automático: si está activo, la correa en `NORMAL` y sin escenario en curso, lanza uno al azar entre `detener`, `descentrada`, `borde` (doble peso), `fuera` y `senal`. El primero a los 8 a 14 s y luego cada 16 a 30 s de `NORMAL`. `luz` no entra al ciclo, solo se lanza a mano.

### Simulador de imágenes (`pi/simulador.py`)

Escala 0.13 mm/px en 1080 x 1440 px: la vista cubre unos 140 mm de ancho (correa de 80 mm, laterales de MDF y fondo blanco mate a ambos lados) y unos 187 mm a lo largo, menos que el periodo de marcas de 325 mm. Procesado a 480 px de ancho (0.29 mm/px).

## Estados y frontend

El frontend intenta `GET /api/snapshot` (mismo origen o `?api=http://IP:5000`). Si responde, usa `js/remote.js` y deja de usar el simulador del navegador. Si falla, cae al simulador local.

## Base de datos

Tabla `muestras (t, vel, carga_lat, n_rocas, borde, estado)`. Tabla `eventos` sin cambios de columnas (`id, t, tipo, dur_s, detalle, valor, foto, snap`). Si al abrir una base existente la tabla `muestras` tiene el esquema anterior, se migra (se renombra la vieja a `muestras_v1` y se crea la nueva) sin perder los eventos.

## Historial de cambios (respecto de la correa de 150 mm)

Solo para referencia. Los valores vigentes son los de las secciones anteriores.

| concepto | antes (correa de 150 mm) | ahora (correa de 80 mm) |
|---|---|---|
| ancho de la correa | 150 mm | 80 mm |
| líneas longitudinales | 8 mm de ancho, 10 mm del borde, 122 mm entre centros | 6 mm de ancho, 9 mm del borde, 62 mm entre centros |
| marcas transversales | 6 mm, separaciones de 35 a 85 mm, periodo 434 mm | 6 mm, separaciones 38, 62, 47, 69, 41 y 68 mm, periodo 325 mm |
| zona de borde (`borde_margen_mm`) | 10 | 6 |
| histéresis (`borde_histeresis_mm`) | 2 | 1.5 |
| carga máxima (`carga_max_mm`) | 20 | 10 |
| kernel de apertura | 10 mm | 8 mm (se evalúa 8 y 10) |
| umbral de detención | 0.3 de la velocidad nominal (unos 3 cm/s), 3 frames | 15 mm/s (1.5 cm/s) absoluto, 2 s de persistencia |
| velocidad de la correa | 5 a 15 cm/s, con motor | 4 a 15 cm/s, con manivela, no constante |
| roca de la demo | más de 20 mm | 12 a 25 mm |
| velocidad nominal del simulador | 10 cm/s | 8 cm/s |
| fondo | blanco mate | blanco mate (cartulina) sobre la mesa |
