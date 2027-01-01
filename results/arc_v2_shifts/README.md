# Frecuencia de predicción por piezas · arc-v2

**Para el piloto se propone empezar con N = 5.** En seis órdenes de 5000
piezas, exigir una inferencia por pieza elegible habría requerido 29 928
consultas. Hacerla cada cinco reduce ese número a 5616 (81.2 % menos).
Si se acepta un aviso en las cinco piezas previas, la cobertura observada
pasa de 749/819 a 732/819 fallos. Si se necesita información de la pieza
inmediatamente anterior, la cobertura cae a 132/819. La alternativa adaptativa
con tope 5 alcanza 743/819 en esa última ventana a costa de 17 234 consultas.
La decisión depende de la antigüedad aceptable y del coste de inferencia.

| Cadencia | Consultas | Lecturas con alerta | Última pieza | Últimas 5 | Últimas 10 | Últimas 20 |
|---|---:|---:|---:|---:|---:|---:|
| Cada 1 | 29928 | 14638 | 749 | 749 | 749 | 749 |
| Cada 5 | 5616 | 2866 | 132 | 732 | 732 | 732 |
| Cada 10 | 2534 | 1323 | 79 | 255 | 716 | 716 |
| Cada 20 | 1113 | 700 | 2 | 42 | 467 | 676 |
| Adaptativa hasta 5 | 17234 | 13306 | 743 | 743 | 743 | 743 |
| Adaptativa hasta 10 | 13742 | 11956 | 735 | 736 | 736 | 736 |

Cada una de las cuatro últimas columnas cuenta fallos con al menos una
lectura programada de urgencia Orchestra ≥35 en esa ventana, antes del
fallo y dentro del mismo turno desde la última avería. El denominador
es el mismo conjunto de 819 eventos en todas las filas. Las lecturas con
alerta pueden repetirse y no equivalen al número de solicitudes humanas.

## Método y límites

* Desde la raíz, ejecutar `python3 -m src.phd_simulation.arc.cadence` para
  reproducir [los resultados por semilla](cadence.csv). Las semillas base
  son 501, 511, 521, 531, 541 y 551, con seis robots consecutivos por orden.
  Se usa 60/40 y pesos 2/1. Se excluyen las 72 piezas finales de cuota
  (6 órdenes × 6 robots × 2 turnos).
* Se calcula una trayectoria sintética por máquina, con servicio urgente
  únicamente tras alarma, sin competencia por recursos. Se evalúan las
  seis reglas sobre las mismas trayectorias. Cada regla accede a la última
  predicción que habría solicitado. Todas pueden leer la advertencia
  observable y la carga. La variante adaptativa consulta cada pieza con
  advertencia ≥0.35 o predicción previa ≥35. Si la carga es ≥0.8, la
  advertencia ≥0.2 o aún no hay predicción, usa la mitad entera de N
  (mínimo 1). En otro caso usa N. Es una hipótesis de programación.
* Es una comparación retrospectiva de muestreo con resultados instantáneos.
  No estima latencia, fallos evitados, tiempo útil de intervención, precisión
  diagnóstica, falsas alarmas ni efecto de decisiones humanas. En vivo se
  descartan resultados caducados y una intervención cambia la trayectoria.
  Ninguna frecuencia queda validada para el SIASUN físico.
* [Operación y registro del panel](../../src/phd_simulation/arc/README.md#panel-local).
  Los resultados anteriores de PPO conservan su definición de paso.
