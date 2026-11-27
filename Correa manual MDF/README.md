# Correa manual MDF

Correa transportadora a escala, de accionamiento manual con manivela, para la maqueta de RockU. Esta carpeta describe la **versión armada**: MDF de 5,5 mm, varilla roscada M6 y sin epoxi.

La versión anterior (MDF de 3 mm, varilla M8 y epoxi) se conserva en `obsoleto/` como historial. **No se construyó.**

## Versión armada

- **Material:** MDF de 5,5 mm, cortado a láser. Todas las piezas de madera salen de una plancha de 1.100 x 350 mm (según la guía).
- **Ejes:** varilla roscada M6. No se usa epóxico: las piezas que giran con un eje quedan apretadas entre dos tuercas.
- **Medidas finales:** 700 x 170 x 130 mm aprox., sin contar la manivela.
- **Correa:** foamy blanco de 80 mm de ancho, lazo de 1.300 mm. La guía la corta a 1.300 mm a propósito, porque el foamy estira.
- **Líneas de la correa:** la guía pide cinta aislante negra atravesada cada 50 mm, para que el sistema de detección sepa si la correa está detenida. Las dos líneas longitudinales de referencia del diseño propuesto para el detector no aparecen en la guía: por confirmar.
- **Velocidad:** una vuelta de manivela avanza la correa 46,5 mm (la guía dice unos 47 mm). A una vuelta por segundo, la correa va a unos 4,7 cm/s.
- **Transmisión:** piñón de 12 dientes y rueda de 32 dientes, con 44 mm entre centros de los ejes. El módulo del engrane no figura en la guía: por confirmar.
- **Rodillos:** cada uno tiene 15 discos (5 normales, 5 de corona y 5 normales), de 82,5 mm de largo. El rodillo motriz lleva una tuerca a 37,5 mm de un extremo.
- **Manivela:** brazo de manivela con pomo de perno M5 de 25 mm.

## Archivos

| Carpeta | Archivo | Qué es |
|---|---|---|
| `dxf/` | `correa_mdf55_1_PRUEBA_cortar_primero.dxf` | Corte de prueba, unos 235 x 100 mm, con seis piezas. **Se corta primero.** Sirve para probar agujeros, ranuras y engranajes. |
| `dxf/` | `correa_mdf55_2_plancha_1100x350.dxf` | Todas las piezas (51) en una plancha de MDF de 5,5 mm de 1.100 x 350 mm. **Es la plancha que usa la guía.** |
| `dxf/` | `correa_mdf55_2_plancha_1000x400.dxf` | Variante de plancha de 1.000 x 400 mm. La guía no la menciona: por confirmar si se usó y si la distribución de piezas es la misma. |
| `dxf/` | `correa_mdf55_2_plancha_775x380.dxf` | Variante de plancha de 775 x 380 mm. La guía no la menciona: por confirmar si se usó y si la distribución de piezas es la misma. |
| `fusion/` | `correa_mdf55_ensamblaje.f3d` | Ensamblaje de la versión armada, en Fusion. |
| `guia/` | `guia_armado_correa.tex` + `figuras/` | Guía de armado paso a paso, para compilar en Overleaf con pdfLaTeX. |

## Piezas de la plancha

Según la tabla de la guía (51 piezas en total):

| N.º | Pieza | Cant. |
|---|---|---|
| 1 | Lateral A (700 x 60 mm, con oreja) | 1 |
| 2 | Lateral B (igual al A) | 1 |
| 3 | Cama de apoyo (530 x 94 mm, 3 pestañas por lado) | 1 |
| 4 | Pie motriz (170 x 80 mm, dos ranuras) | 1 |
| 5 | Pie tensor (igual al motriz) | 1 |
| 6 | Capa de rueda 32 dientes (se pegan 2) | 2 |
| 7 | Capa de piñón 12 dientes (se pegan 2) | 2 |
| 8 | Brazo de manivela | 1 |
| 9 | Disco de 20 mm con agujero de 6,4 mm | 9 |
| 10 | Disco de 20 mm con agujero de 6 mm (pomo) | 2 |
| 11 | Disco de corona de 38,8 mm | 10 |
| 12 | Disco normal de 38 mm | 20 |

Los discos de corona (11) y los normales (12) casi no se distinguen a simple vista. La guía pide marcar con plumón los 10 de corona antes de sacarlos de la plancha.

## Materiales

- Varilla roscada M6 de 1 m, que se corta en tres ejes de 132, 128 y 60 mm, más dos trozos de prueba de 50 mm.
- 9 tuercas M6 (llave de 10 mm).
- 1 perno M5 de 25 mm con su tuerca (llave de 8 mm).
- Cola de carpintero (Grip Bond o cola fría), cianoacrilato (gotita), cinta aislante negra, vela de parafina o grafito en polvo, lija de 120 y 220.
- Foamy blanco (goma EVA), un pliego.

## Orden de trabajo

1. Cortar `correa_mdf55_1_PRUEBA_cortar_primero.dxf` y hacer las pruebas del Paso 1 de la guía. Si algo falla, no cortar la plancha: ajustar el archivo.
2. Si la prueba calza, cortar la plancha de 1.100 x 350 mm (`correa_mdf55_2_plancha_1100x350.dxf`).
3. Lijar, cortar la varilla M6 y preparar las piezas.
4. Pegar en capas las ruedas, el piñón, el bloque de la manivela y el pomo.
5. Armar los dos rodillos.
6. Preparar la correa de foamy y sus líneas.
7. Armar la estructura con los rodillos y la correa, sin pegamento, para poder corregir.
8. Armar la transmisión y la manivela.
9. Tensar y probar. Recién después, pegar los laterales en las ranuras de los pies.

La guía tiene la lista completa de pasos, las figuras y la sección de problemas frecuentes.

## Versión anterior (`obsoleto/`)

Los archivos de la versión de MDF de 3 mm con varilla M8 y epoxi quedaron en `obsoleto/`. No se construyó con ellos y no se deben cortar:

- `correa_mdf3_PRUEBA_cortar_primero.dxf`
- `correa_mdf3_plancha_1100x350.dxf`
- `correa_manual_ensamblaje.f3d`
- `correa_manual_plancha_corte.f3d`

## Por confirmar

- Si se cortó la plancha de 1.000 x 400 mm o la de 775 x 380 mm, o solo la de 1.100 x 350 mm.
- Módulo del engrane.
- Espesor real del foamy y del MDF, y ancho útil de la correa armada.
- Si el lazo de 1.300 mm es la medida de corte o la del recorrido, porque la guía dice que el recorrido real ronda los 1.330 mm.
- Si la correa lleva las dos líneas longitudinales de referencia del diseño del detector, además de las transversales de la guía.
