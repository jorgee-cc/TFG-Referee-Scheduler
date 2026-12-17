# Batería de estrés y frontera

Segunda batería independiente de la comparación Tiempo frente a Equidad
acumulativa. Usa el mismo ejecutor C++ (`experiments/ejecutor.cpp`) y las
mismas fases reales, pero eleva el presupuesto de nodos hasta 9 millones y
concentra los escenarios en tamaños y combinaciones donde el buscador exacto
empieza a agotar recursos.

Sus resultados viven en `results/experimentos_estres/` y no se mezclan con
`results/experimentos/`.

## Contenido

- `diseno.py`: 220 escenarios en cinco familias:
  - rejilla conjunta de frontera (6–16 árbitros × 3–8 partidos),
  - eje de árbitros (hasta 48 árbitros con 2 y 3 partidos),
  - eje de partidos (hasta 32 partidos con 4–6 árbitros),
  - factorial de estrés de equidad (dos tamaños duros × geografía × pago ×
    restricciones × 4 semillas),
  - lejanía en la frontera (control cercano y tratamientos a 60 min).
- `ejecutar_estres.py`: supervisor con calibración automática de RSS y
  reanudación; reutiliza el supervisor principal cambiando rutas y límites.
- `analisis_estres.py`: tablas, figuras e informe HTML específicos de la
  frontera y la censura.

## Uso

```bash
python scripts/experimentos/estres/ejecutar_estres.py full
python scripts/experimentos/estres/analisis_estres.py
```

El informe queda en `results/experimentos_estres/informe_estres.html`.
Requiere las mismas dependencias de Python que el análisis principal
(`../requisitos.txt`).
