# Batería de récords: techo de tamaño de Dijkstra

Herramientas para buscar el mayor problema que el buscador exacto actual
(Tiempo y Equidad acumulativa) puede demostrar óptimo, usando la RAM disponible
de la máquina y ejecutándose **sin OpenCode abierto**.

## Ficheros

- `ejecutar_record.py`: lanzador autónomo. Solo usa la biblioteca estándar de
  Python y el ejecutor C++ (`experiments/ejecutor.cpp`). No necesita numpy,
  pandas, matplotlib ni el entorno virtual de análisis.
- `analisis_techo.py`: genera las tablas CSV, las figuras PNG/SVG y
  `informe-techo.html` a partir de los resultados de la batería. Este sí usa
  numpy, pandas y matplotlib (`../requisitos.txt`).
- Resultados: `results/experimentos_record/`.

## Ejecución recomendada sin OpenCode

Para acercarse al máximo de RAM:

1. Cierra Chrome, editores pesados y cualquier aplicación que no sea necesaria.
2. Cierra OpenCode y abre una consola/TTY (por ejemplo `Ctrl+Alt+F3`), inicia
   sesión y entra en el repositorio.
3. Deja el equipo enchufado y sin suspensión automática. Si el portátil va a
   estar cerrado, configura que no suspenda al cerrar la tapa.
4. Lanza la batería:

```bash
python3 scripts/experimentos/record/ejecutar_record.py --horas 8
```

El script:

- lee `MemAvailable` de `/proc/meminfo`;
- apunta a un presupuesto de proceso de **4096 MiB (4 GiB)** cuando la RAM
  disponible lo permite, dejando solo un margen de seguridad de 256 MiB
  (`--memoria-objetivo-mb` y `--margen-seguridad-mb`);
- deriva el límite de nodos por número de árbitros del presupuesto de memoria;
- vigila el RSS del proceso trabajador y lo detiene si alcanza el techo duro
  (el propio presupuesto de proceso), dejando el margen de seguridad al sistema;
- guarda cada trabajo en `historial.csv`; si se interrumpe o se acaba el
  tiempo, la misma orden reanuda sin repetir lo ya demostrado;
- si se relanza con más RAM disponible, los trabajos censurados se vuelven a
  probar con el límite nuevo y los óptimos ya demostrados se reutilizan.

Opciones útiles:

```bash
# Ver qué presupuesto usaría sin lanzar ningún trabajo
python3 scripts/experimentos/record/ejecutar_record.py --solo-calibracion

# Cambiar el objetivo de proceso o el margen para el sistema
python3 scripts/experimentos/record/ejecutar_record.py --horas 8 --memoria-objetivo-mb 4096 --margen-seguridad-mb 256

# Forzar un presupuesto de proceso concreto (pruebas/validación)
python3 scripts/experimentos/record/ejecutar_record.py --presupuesto-mb 900 --horas 0.02

# Cambiar el directorio de salida
python3 scripts/experimentos/record/ejecutar_record.py --salida results/otra_bateria
```

## Qué busca

Cinco tracks, cada uno con Tiempo y Equidad acumulativa:

| Track | Qué maximiza | Límite de dominio actual |
|---|---|---|
| `refs_M2` | Árbitros con M=2 partidos | 600 árbitros (capacidad del estado) |
| `refs_M1` | Extra: árbitros con M=1 partido | 600 árbitros (capacidad del estado) |
| `matches_R2` | Extra: partidos/plazas con R=2 | 20 partidos = 60 plazas (10 rondas de jornada) |
| `matches_R3` | Extra: partidos/plazas con R=3 | 30 partidos = 90 plazas |
| `matches_R4` | Partidos/plazas con R=4 | 40 partidos = 120 plazas |
| `matches_R5` | Partidos/plazas con R=5 | 50 partidos = 150 plazas |
| `matches_R6` | Partidos/plazas con R=6 | 60 partidos = 180 plazas |
| `balanced` | Equilibrado R ≈ 1,25·M | 400 partidos (límite de ubicaciones/estado) |

Para cada track se registra:

- **récord absoluto**: mayor tamaño con al menos una semilla óptima;
- **récord robusto**: mayor tamaño con las 3 semillas probadas óptimas;
- **récord conjunto**: mayor tamaño con una misma semilla óptima en ambas
  variantes.

Cada candidato se prueba con 3 semillas. La búsqueda usa una escalera
exponencial desde el récord conocido, refinamiento binario al encontrar un
fallo y parada cuando el intervalo queda en un entero o se acumulan dos
fallos consecutivos en el refinamiento. En los tracks de partidos, un récord
que iguale el máximo de 10 rondas se marca como **límite de calendario del
generador**, no como límite de nodos.

## Regenerar el informe

Con el entorno de análisis instalado (`pip install -r scripts/experimentos/requisitos.txt`):

```bash
python3 scripts/experimentos/record/analisis_techo.py
```

Escribe:

- `results/experimentos_record/informe-techo.html`;
- `results/experimentos_record/tablas/*.csv`;
- `results/experimentos_record/figuras/*.png` y `*.svg`.

El informe indica si la última sesión fue parcial o completa, qué presupuesto
de memoria se usó, los récords actuales, la comparación con la batería de
estrés y las gráficas de frontera, tiempo y memoria.
