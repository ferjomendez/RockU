# Correa manual MDF

Correa transportadora a escala, de accionamiento manual con manivela, para la maqueta de RockU. Reemplaza el diseño anterior de la correa.

## Contenido

| Carpeta | Archivo | Qué es |
|---|---|---|
| `dxf/` | `correa_mdf3_PRUEBA_cortar_primero.dxf` | Corte de prueba, unos 240 x 105 mm. **Se corta primero.** |
| `dxf/` | `correa_mdf3_plancha_1100x350.dxf` | Todas las piezas (77) en una plancha de MDF de 3 mm de 1100 x 350 mm. |
| `fusion/` | `correa_manual_ensamblaje.f3d` | Ensamblaje completo en sólidos, con colores. |
| `fusion/` | `correa_manual_plancha_corte.f3d` | Plancha de corte (boceto "CORTE MDF 3mm") y prueba (boceto "PRUEBA DE CALCE"). |
| `guia/` | `guia_armado_correa.tex` + `figuras/` | Guía de armado paso a paso, para compilar en Overleaf con pdfLaTeX. |

Los DXF están en milímetros y tienen solo contornos cerrados y círculos (línea de corte).

## Datos principales

- MDF de 3 mm, corte láser.
- Medidas: 700 x 170 x 130 mm aprox.
- Correa de foamy blanco de 2 mm, 80 x 1300 mm, con líneas de cinta aislante negra cada 50 mm.
- Transmisión: piñón de 12 dientes y rueda de 32, módulo 2, distancia entre ejes 44 mm.
- Una vuelta de manivela avanza la correa 46,5 mm (4,7 cm/s a una vuelta por segundo).
- Verificado en Fusion: sin interferencias en reposo, engrane sin choques en ambos sentidos y manivela sin choques en 360°.

## Orden de trabajo

1. Cortar `correa_mdf3_PRUEBA_cortar_primero.dxf` y hacer las pruebas de la guía (agujeros, ranuras y engranajes).
2. Si todo calza, cortar `correa_mdf3_plancha_1100x350.dxf`. Si algo falla, no cortar la plancha y ajustar el archivo.
3. Armar siguiendo la guía.
