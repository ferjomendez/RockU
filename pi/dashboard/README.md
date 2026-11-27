# Panel y pantalla de RockU

Interfaz web que vigila el estado de la carga sobre la correa: rocas oscuras sobre la correa blanca de 80 mm. Las dos líneas negras longitudinales (6 mm de ancho, con el centro a 9 mm de cada borde) son solo la regla: dan el centro de la correa, sus bordes y la escala en mm. Fuera de la correa el fondo es blanco mate (cartulina), con la franja oscura delgada de los laterales de MDF entre medio.

Los frontends hablan con `pi/servidor.py` (contrato en `docs/api.md`). Si el servidor no responde, usan el simulador del navegador (`js/sim.js`), así que se pueden abrir sin Pi, sin teléfono y sin correa.

## Cómo verlo

Abrir `index.html` (panel completo) o `mini.html` (pantalla de 3.5", 480x320) directamente en el navegador. Desde un archivo local se usa el simulador del navegador; servido por la Pi se usa la API.

- `index.html?auto=0` desactiva el ciclo automático de situaciones.
- `?api=http://IP:5000` apunta a una Pi concreta; `?fuente=local` fuerza el simulador del navegador.
- En `mini.html` hay atajos de teclado para la demo: 1 normal, 2 detener, 3 carga descentrada, 4 roca en borde, 5 roca fuera, 6 cortar señal, 7 calibrar, 8 bajar la luz.

## Medidas

| campo | unidad | significado |
|---|---|---|
| `vel` | cm/s | velocidad de la correa (con manivela, de 4 a 15 cm/s, no constante) |
| `carga_lat` | mm | centroide de la carga (ponderado por área, ventana de 5 s) respecto del centro; positivo a la derecha de la imagen; `null` sin rocas sobre la correa |
| `n_rocas` | entero | rocas visibles en el último frame, sobre la correa o fuera |
| `borde` | mm | margen mínimo entre una roca y el borde más cercano; negativo si sobresale o está fuera; `null` sin rocas |

Límites (`limites` del servidor): `vel_min` 1.5 cm/s, `carga_max` 10 mm, `borde_margen` 6 mm. La geometría de la correa (`geometria` del snapshot: ancho 80 mm, líneas a 62 mm entre centros, ancho de línea 6 mm, lateral 5.5 mm) es la que usa el panel para dibujar la escena y la escala.

## Estados y colores

Prioridad: roca fuera, roca en borde, carga descentrada, detenida, normal. Cada estado se confirma por persistencia (ticks de 0.1 s): roca fuera 3, roca en borde 3, carga descentrada 10, detenida 20 (2 s), sin señal 20, normal 8.

| estado | tono | color claro / oscuro | motivo |
|---|---|---|---|
| `NORMAL` | `ok` | verde `#0B8A4B` / `#2FC47A` | sin cambios |
| `DETENIDA` | `stop` | rojo `#D6342A` / `#FF6256` | sin cambios |
| `CARGA_DESCENTRADA` | `warn` | ámbar `#B87400` / `#F5B031` | advertencia: la correa sigue operando pero la carga va cargada a un lado |
| `ROCA_EN_BORDE` | `obj` | azul `#0072EF` / `#4C9AF7` | aviso puntual sobre una roca concreta, mismo azul de la zona de borde dibujada en la escena |
| `ROCA_FUERA` | `out` (nuevo) | frambuesa `#C2185B` / `#FF5C8A` | alarma máxima; rojo derivado del de alarma pero más frío y oscuro, para que no se confunda con el rojo anaranjado de detenida |
| `SIN_SENAL` | `off` | gris `#5B6A80` / `#8D9BB0` | sin cambios |
| `CALIBRANDO` | `idle` | gris | sin cambios |

Los tokens están en `css/tokens.css` (`--out`, `--out-soft` y `[data-tone="out"]`); la pantalla de la Pi usa el fondo sólido `#C2185B` para roca fuera.

## Vista de la cámara

`js/scene.js` dibuja la correa vista desde arriba avanzando de arriba hacia abajo: fondo blanco mate, franja oscura de los laterales de MDF, correa blanca de 80 mm con las dos líneas de referencia, marcas cortas transversales que avanzan con la correa, la zona de borde sombreada en azul (ancho `borde_margen`), las rocas oscuras e irregulares, la línea de centro y la del centroide de la carga (ámbar si supera `carga_max`), y una regla en mm con el límite de la carga. Las rocas en la zona de borde llevan un visor azul y las que quedan fuera, sobre el fondo, uno frambuesa. En detenida la correa queda quieta.

Con la fuente `sim` del servidor la escena se genera a partir de la medida (rocas alrededor de `carga_lat`, una roca en el borde o fuera según el estado). Con la fuente `real` se muestra `/api/frame.jpg`, que ya viene anotado.

## Escenarios del simulador

`normal`, `detener`, `descentrada`, `borde`, `fuera`, `senal`, `luz`, `calibrar`, iguales a los de `POST /api/cmd` y con la misma mecánica que `FuenteSim` en `pi/fuentes.py` (parámetros en `docs/api.md`, sección Simulador de datos). El ajuste manual envía `{"accion":"objetivo","vel":..,"carga_lat":..}`.

- `detener`: la velocidad baja a 0 durante 10 a 15 s.
- `descentrada`: la carga se desplaza entre 13 y 18 mm a un lado durante 12 a 17 s.
- `borde`: la próxima roca entra entre 1 y 4 mm del borde y cruza la vista.
- `fuera`: la próxima roca (12 a 18 mm) viaja junto al borde con margen de 8 mm y, a media vista, cae al fondo con el centro 1 a 4 mm más allá del borde (borde típico de -7 a -13 mm). Queda ahí 6 a 9 s.
- `senal`: se cortan los frames 6 a 9 s.
- `luz`: el brillo de la correa baja a 0.35 a 0.5 del calibrado durante 8 a 12 s. Se muestra el aviso "Luz insuficiente" (franja en el panel de estado, insignia en la cámara y en la barra de la pantalla de la Pi), la escena se oscurece y no hay alarmas de carga. No es un estado.

## Archivos

| Archivo | Contenido |
|---|---|
| `index.html`, `css/dashboard.css`, `js/dashboard.js` | Panel completo |
| `mini.html`, `css/mini.css`, `js/mini.js` | Pantalla de la Pi (se escala a la ventana, en la Pi vale 1) |
| `css/tokens.css` | Colores del logo, fuente y tonos de estado compartidos |
| `js/sim.js` | Simulador, textos de evento y máquina de estados con persistencia |
| `js/remote.js` | Fuente remota (`/api/snapshot`, `/api/stream`) con la misma interfaz que el simulador |
| `js/scene.js` | Dibujo de la correa vista desde arriba (también las miniaturas de evidencia) |

En la pantalla de la Pi: Chromium en modo kiosco apuntando a `http://localhost:5000/mini`.
