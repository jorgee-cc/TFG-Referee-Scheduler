# Batería experimental: Tiempo frente a Equidad acumulativa

Esta carpeta contiene las herramientas de la batería de análisis comparativo de
las dos variantes implementadas. No modifican el buscador, el CLI ni el
cargador: usan la biblioteca real (`construir_instancia_dia`, `buscar_dijkstra`
y `calcular_metricas`) con un proveedor de distancias sintético.

## Ficheros

- `diseno.py`: genera el manifiesto de escenarios con sus semillas y parámetros.
- `ejecutar.py`: compila `experiments/ejecutor.cpp`, ejecuta el piloto de
  calibración y lanza la batería completa de forma reanudable.
- `analisis.py`: consolida los CSV crudos, calcula tablas estadísticas, figuras
  y el informe HTML autocontenido.
- `requisitos.txt`: dependencias de Python solo necesarias para `analisis.py`.

## Uso

```bash
# 1. Compilar y ejecutar piloto + batería completa (reanudable).
#    En un portátil conviene inhibir la suspensión durante la ejecución:
systemd-inhibit --what=sleep:idle --mode=block \
  python scripts/experimentos/ejecutar.py full

# 2. Regenerar el análisis y el informe HTML.
python scripts/experimentos/analisis.py
```

El supervisor guarda un resultado por trabajo en
`results/experimentos/raw/`; si ya existe con el mismo presupuesto de nodos lo
omite. El piloto fija automáticamente el límite bajo de nodos (equidad) y el
factor de memoria del límite alto (escalabilidad) a partir de la censura y del
RSS observado.

## Salidas

- `results/experimentos/informe.html`: informe principal con figuras y tablas.
- `results/experimentos/limpios/`: resultados consolidados, resumen por
  escenario y métricas por árbitro.
- `results/experimentos/tablas/`: tablas estadísticas en CSV.
- `results/experimentos/figuras/`: figuras en PNG y SVG.
- `results/experimentos/calibracion.json`: límites y resumen del piloto.

## Criterios estadísticos

- La unidad de comparación de calidad es el escenario con ambas variantes en
  estado óptimo; los agotamientos se analizan aparte como censura.
- La varianza de €/h y de retribución es poblacional y se calcula entre los
  árbitros activos. La participación y la varianza con ceros se informan aparte.
- Los intervalos de confianza son bootstrap; las pruebas de Wilcoxon son
  descriptivas y se ajustan con Holm dentro de cada tabla.
- En el gradiente de distancia cada tratamiento comparte semilla con su control
  de todos-cerca, de modo que solo cambian los domicilios lejanos.
