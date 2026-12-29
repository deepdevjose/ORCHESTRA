# ORCHESTRA · Sensibilidad en arc-v2

**Piloto sintético exploratorio.** Las decisiones aprendidas dependen de la
dinámica supuesta y de la semilla. Las diferencias de producción frente
a empirical son inciertas. Ninguna variante tiene validación física en SIASUN.

## Diseño

[Código y reproducción](../../src/phd_simulation/arc/README.md#sensibilidad-de-corriente-y-alambre-en-arc-v2)
en d251aff. Se ajustaron 36 políticas PPO de 16 384 pasos cada una, con
semillas 11, 22, 33, 44, 55 y 66. Cada semilla tiene 16 casos exclusivos
(8 nuevos y 8 viejos), idénticos entre variantes. Son 96 casos de prueba
distintos, 576 episodios y 36 864 ciclos de evaluación. XGBoost permanece
fijo. Las etiquetas internas se usan en su ajuste sintético, y el riesgo
posterior en la recompensa y evaluación. Ninguno entra directamente al actor.
No hubo participantes ni proxy.

## Resultados por episodio de 64 ciclos

| Perfil o nivel de estrés | Piezas [IC 95 %] | Downtime | Fallos | Riesgo | Mantenimientos | Personas-ciclo | Urgencia media / p90 |
|---|---:|---:|---:|---:|---:|---:|---:|
| empirical | 54.59 [51.77, 57.42] | 9.41 | 0.198 | 17.76 | 2.63 | 9.21 | 27.83 / 51.66 |
| mechanistic | 54.06 [51.30, 56.82] | 9.94 | 0.198 | 17.16 | 3.01 | 9.44 | 27.26 / 51.13 |
| positive | 53.95 [51.08, 56.82] | 10.05 | 0.208 | 16.95 | 2.86 | 10.04 | 27.21 / 51.25 |
| weak | 55.13 [53.96, 56.29] | 8.88 | 0.198 | 17.18 | 2.82 | 9.94 | 26.11 / 41.93 |
| null | 54.59 [51.24, 57.95] | 9.41 | 0.208 | 17.58 | 2.65 | 9.13 | 27.98 / 53.01 |
| negative | 55.36 [54.22, 56.51] | 8.64 | 0.198 | 17.43 | 2.76 | 9.58 | 26.44 / 42.51 |

Downtime cuenta ciclos sin producción, por construcción 64 menos las piezas.
Fallos son eventos nuevos. Riesgo suma el índice interno posterior, sin
unidades probabilísticas. Mantenimientos cuenta órdenes ejecutadas 2–4.
Personal suma ocupación, incluidos los servicios en curso. Urgencia se mide
antes de actuar, en puntos de 0 a 100. Se promedian estadísticas por semilla,
incluido el percentil 90. Los intervalos de urgencia son cerrados a izquierda
y el último incluye 100.

## Estabilidad y perturbaciones

| Variante | ρ residual fijada | r activa | Cambios sucesivos % | Entre semillas % | Frente a empirical % | I ±5 % | Alambre ±5 % |
|---|---:|---:|---:|---:|---:|---:|---:|
| empirical | — | 0.150 | 8.25 | 13.08 | 0 | 0.688 | 0.076 |
| mechanistic | — | 0.006 | 9.49 | 19.61 | 8.74 | 0.815 | 0.076 |
| positive | 0.24 | 0.231 | 8.98 | 14.57 | 6.57 | 0.905 | 0.127 |
| weak | 0.05 | 0.059 | 8.86 | 16.95 | 7.52 | 0.943 | 0.115 |
| null | 0 | 0.005 | 8.32 | 17.66 | 6.47 | 0.752 | 0.140 |
| negative | −0.45 | −0.416 | 8.63 | 19.88 | 8.18 | 0.573 | 0.102 |

r activa promedia las correlaciones de Pearson de corriente y alambre durante
soldadura por semilla. Cambios sucesivos mide la frecuencia de cambio de
acción propuesta dentro de un episodio, sensible también al estado. Las
otras cuatro columnas usan exactamente 654 observaciones de soldadura de
12 casos v2 separados (61000–61011). Entre semillas promedia el desacuerdo
de los 15 pares de políticas de cada variante. Frente a empirical empareja
por semilla. Las dos últimas columnas dan el porcentaje de acciones que
cambió al perturbar cada señal por separado, promediando ambos signos.

**Interpretación.** Al reentrenar con otra hipótesis, el desacuerdo medio
por par fue 4.05–8.74 %. Con semilla 66, null difirió de empirical en 26.45 %
de las decisiones. La variación entre semillas dentro de cada variante
también es considerable. Una perturbación local cambia menos del 1 % de
acciones en promedio por canal y variante. La ruta de las mediciones pasa
por XGBoost y el máximo con la advertencia, que puede ocultar variaciones.
En corriente se modifica también la potencia derivada. La baja sensibilidad
local del actor no demuestra irrelevancia física de ninguna señal.

Todos los IC emparejados de producción y fallos frente a empirical incluyen
cero. Por ejemplo, mechanistic cambia la producción en −0.53 piezas
[−1.29, 0.23]. En positive el riesgo cambia en −0.812 [−1.616, −0.008]
y las órdenes de mantenimiento en +0.240 [0.026, 0.453]. Son contrastes
exploratorios sin ajuste por comparaciones múltiples. No se eligió un perfil
ganador ni se estableció un umbral de equivalencia.

![Sensibilidad e intervalos](sensitivity.png)
![Distribución de urgencias](urgency.png)

## Límites y evidencia reproducible

* IC bilaterales t del 95 % sobre seis medias o diferencias emparejadas
  por semilla (5 grados de libertad). No se tratan ciclos como réplicas.
  Mezclan variación del ajuste y del bloque de casos. Son aproximados,
  pueden salir del soporte en proporciones y condicionan en el banco de
  pruebas fijo. El desacuerdo entre semillas es descriptivo por compartir
  políticas entre pares. Los fallos escasos limitan la precisión.
* Las 1064 ventanas completas proceden de 29 archivos HYPERCOG elegibles.
  Ocho se reservan para reproducción directa de prueba. Los agregados
  históricos v2 se estimaron con el conjunto completo, incluido en la
  calibración del generador usado para entrenar XGBoost. No hay validación
  externa independiente. NIST sólo aporta escala de desviación.
  En las ventanas completas r global es 0.188 y al centrar por archivo
  0.495. Agregación, selección, bloques y cambios de política afectan r.
* Sólo el contraste entre niveles de estrés aísla la covarianza residual
  bajo acciones fijas. El paso a empirical cambia también el acoplamiento
  con carga y desgaste. Cada política se evalúa en su propia dinámica y
  los probes comunes aíslan el desacuerdo de acción, sin estimar producción
  contrafactual. Ninguna prueba mide tasas reales de fallo, reparación o
  eficacia humana. Se evalúa una celda con 10 personas, sin competencia.
* [Manifiesto](manifest.json), [ventanas](windows.csv), [comparación](comparison.csv),
  [IC y diferencias frente a empirical](intervals.csv), [desacuerdo por par](paired_disagreement.csv),
  [figura de sensibilidad](sensitivity.pdf) y [urgencias](urgency.pdf).
  Cada carpeta contiene manifiesto enlazado al global, métricas por semilla,
  trazas comprimidas y acciones sobre probes. Los pesos se regeneran con
  el comando documentado. La identidad de archivos fuente corresponde al
  momento de ejecutar el estudio, antes del rediseño del panel.
