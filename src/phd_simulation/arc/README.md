# SIASUN arc v2 · contrato experimental

[Revisión científica](../../../docs/audit/arc-readiness.md). Para reproducir
las cifras congeladas de arc_pilot_v1 usar el código de 2064b53. El perfil
y la partición láser de las ejecuciones nuevas son diferentes.

[Auditoría y retirada de las 17 señales láser](../../../docs/audit/siasun.md).
Todas las señales son sintéticas. El manual identifica una función, sin confirmar
que esté cableada ni que exista acceso remoto en la instalación. Las referencias
usan páginas físicas del PDF A.0 en docs/Welding arm Models and Documents/Manuals.
A = SX322003 (162 páginas, SHA256 2e3efe5f6aaafdc6cece4ed440fd44cbfa367852fe1607d16fa6eb231bd673e8).
G = SX322001 (330 páginas, SHA256 4184a92ef2f0a5cea03c35fa076b0cd29c38acb8173e0db98e6141c0068cec5f).
Lectura local de las tablas con pdftotext -layout, sin OCR ni cambios a los PDF.

| Señal Orchestra | Referencia | Apoyo | Unidad y rango | Generación propuesta |
|---|---|---|---|---|
| current_a | A16 tabla 1-5 | HYPERCOG F | A 0–510 | proceso conjunto |
| voltage_v | A16–17 | HYPERCOG E | V 0–51 | proceso conjunto |
| wire_m_min | A17 | HYPERCOG G | m/min 0–25.5 | proceso conjunto |
| arc_ok | A18 tabla 1-7 | — | bit | arco establecido |
| welding | A18 | — | bit | fase activa |
| collision | A18,101 | — | bit | evento externo |
| touch | A18 | — | bit | preparación de pieza |
| welder_ready | A18 | — | bit | disponibilidad |
| welder_error | A18 | — | bit | error de fuente |
| alarm_code | A101–102 | — | 0,6500,6501,6502 | sin aviso, colisión, error, arco perdido |
| servo | G35 | — | 0/1/2 | apagado, encendido, habilitado |
| program | G35 | — | 0/1/2 | parado, pausa, ejecución |
| tcp_x_mm | G161 | — | mm, recorrido simulado | consigna más desvío |
| deviation_mm | derivada de posición vs consigna G161 | NIST XLSX | mm ≥ 0 | escala externa y desgaste |
| power_w | derivada de A16–17 | HYPERCOG E,F | W 0–26010 | producto de promedios V×A, aproximación |
| pieces | contador Orchestra | — | piezas ≥ 0 | producción completada |
| service_age | historial Orchestra | — | ciclos ≥ 0 | desde el servicio completado |

Los tres primeros límites son conversiones SKS de referencia. Fronius TPSi
indica máximos distintos (6553.5, 655.35, 327.67). El perfil elegido es un
supuesto de simulación. Las entradas son estados lógicos tras normalización
de polaridad, con colisión externa. No se asumen direcciones físicas. Las
últimas cuatro magnitudes son derivadas o de historial. Se excluye corriente
de seguimiento por falta de calibración. La tabla sustituye el conjunto
completo, sin forzar equivalencias individuales.

## Perfil auxiliar

Desde la raíz con Python 3.11+ y dependencias de src/phd_simulation/requirements.txt
ejecutar `python3 -m src.phd_simulation.arc.temporal --windows /tmp/arc-windows.csv`
con una ruta nueva. La salida estándar reproduce profile_v2.json. El CSV
identifica archivo, filas de hoja, timestamps, programa, modo, opciones,
tramo continuo, fase inferida y uso efectivo de cada ventana. Cada cambio de
fase o configuración, retroceso o salto mayor de 10 ms corta el tramo.
Las marcas repetidas se promedian y sólo se admiten segundos con 100 marcas
distintas en soldadura aproximada. Los retardos se calculan sobre pares
adyacentes del mismo tramo. Las medias y covarianzas resumen ventanas
elegibles de distintos archivos. Segmento es un identificador derivado,
sin equivalencia comprobada con un ciclo industrial o receta. Las marcas
de tiempo cero tienen estado desconocido. Con tiempo positivo y tres canales
a cero se marcaría reposo aproximado, condición ausente en estos XLSX.

El comando histórico `python3 -m src.phd_simulation.arc.profile` conserva hashes,
tamaños en filas y diagnósticos de tiempo por archivo. Comparar con profile.json.
Se usa la primera hoja de los XLSX welding_log, tiempo y tres canales positivos,
promedio por marca repetida y luego por segundo dentro de cada archivo. El
retardo usa segundos consecutivos del mismo archivo. Se mezclan recetas y
ventanas parciales. Las filas positivas son un filtro de actividad aproximado.
Los seis CSV de proceso se auditan por separado, sin interpretar AI3/AI4.
NIST aporta las seis desviaciones tabuladas en mm. Los CSV de UR5 carecen de
cabecera, sólo se inspecciona el primer campo temporal y se deduplica por hash.
Estas fuentes no identifican tasas de fallo, vida útil ni efectos de reparación.

## Dinámica y límites

simulation.py usa un AR(1) vectorial con diagonal D de retardos y covarianza
de innovación C − D C D. Las medias de un segundo se transfieren a oportunidades
de producción discretas. Un ciclo es una oportunidad, sin equivalencia de tiempo
industrial validada. NIST aporta la escala mediana de desviación absoluta, sin
inferir una trayectoria de envejecimiento. El recorrido de prueba repite diez
puntos cada 10 mm. Las tres entradas analógicas valen cero fuera de soldadura
por convención de la simulación.

Son hipótesis para pruebas aceleradas todos los coeficientes de carga, deriva,
riesgo y reparación en Cell. El desgaste inicial uniforme es 0.01–0.06 o
0.46–0.69. Aumenta por intento de producción con carga y edad. Al superar 0.25
la deriva cuadrática modifica las señales y el error de posición. El riesgo
interno es desgaste² + 0.10 carga + 0.003 aplazamiento, limitado a uno.
La regla común >0.82 genera pérdida de arco. Se inyectan además eventos
exógenos de colisión y error de fuente con probabilidad 0.002 cada uno por
intento. Las alarmas quedan enclavadas hasta servicio mayor o urgente. La
recuperación requiere pasar por READY antes de producir. Los límites,
duraciones y dotaciones del escenario no constituyen instrucciones de operación.

policy.py ajusta XGBoost sobre las 17 señales de máquinas sintéticas con semillas
10000–10063 y etiquetas de riesgo interno. El máximo entre predicción y un
índice de desviación o alarma produce la urgencia Orchestra. La predicción
no es una probabilidad de avería validada. PPO recibe nueve observaciones
normalizadas, en el orden de vector(). No se expone la salud, la deriva
interna, el riesgo de referencia ni una etiqueta DEGRADED.

### De la medición a la acción

Los 17 campos de contract.FIELDS, en el orden de la tabla, alimentan
policy.features y XGBoost. Todos afectan potencialmente a PPO por la ruta
de urgencia. El contexto de planificación se añade por separado. Esta tabla
es el contrato de policy.OBSERVATIONS, con índices desde cero.

| Índice y campo | Entrada anterior a la acción | Transformación |
|---|---|---|
| 0 urgency | urgencia humana vigente del mismo ciclo, Orchestra, predicción XGBoost, por prioridad | dividir por 100. Orchestra usa max(predicción, 100 × warning) |
| 1 warning | deviation_mm y alarm_code | 1 con alarma, si no limitar (desvío / mediana NIST − 1) / 3 a [0,1] |
| 2 load | carga de producción conocida | fracción actual |
| 3 free_staff | personal libre | dividir por 10 |
| 4 service_age | service_age | dividir por 100 y saturar a 1 |
| 5 deferred | contador de intentos y aplazamientos | dividir por 100 y saturar a 1 |
| 6 alarm | alarm_code | 1 si distinto de cero |
| 7 welding | welding | bit |
| 8 busy | ciclos de trabajo pendientes | dividir por 3 |

En compare.ArcEnv, PPO elige 0 continuar, 1 inspección, 2 preventivo,
3 mayor o 4 urgente. Cell.advance resuelve el bloqueo, ejecuta y genera la
consecuencia. El riesgo se usa después para recompensa y métricas. El proxy
sólo interviene en el índice 0 con indicador proxy_used. El panel usa una
regla distinta (action_from_urgency a 35, 52, 68 y 84, con excepciones por
ocupación, alarma y fase). En el panel la decisión humana sustituye esa
recomendación para el robot elegido y también permite 5 pausar.

## Sensibilidad de corriente y alambre en arc-v2

[Resultados y limitaciones](../../../results/arc_v2_sensitivity/README.md).
El experimento cambia únicamente `Cell.process` durante WELDING y HIGH_LOAD.
La fábrica de ArcEnv conserva Cell por defecto. El dashboard, el XGBoost
congelado, el contrato de señales y la dinámica de desgaste siguen en v2.
Desde la raíz, con las dependencias anteriores y una ruta nueva, ejecutar

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python3 -m src.phd_simulation.arc.sensitivity /tmp/arc-study --workers 5
python3 -m src.phd_simulation.arc.summarize /tmp/arc-study
```

Por defecto se reconstruye windows.csv a partir de data. También se puede
poner una copia del CSV publicado en un directorio vacío antes del primer
comando. Se validan las huellas del CSV y del inventario. Para explorar otra
configuración usar `--config ruta.json` con una copia de sensitivity.json.
Los nombres de los cuatro niveles identifican variantes de stress_test.
La cadena literal `null` en los CSV se lee con `keep_default_na=False`.

* **empirical** usa tripletas simultáneas de HYPERCOG en V, A y m/min.
  Divide archivos elegibles ordenados, reservando índices 0, 4, 8, … para
  evaluación. Muestrea con reemplazo tramos continuos equiprobables, sin
  interpolación, hasta cubrir el episodio. El reloj avanza también fuera de
  soldadura, donde se ocultan las muestras. Puede haber saltos entre tramos.
  No añade deriva ni ajusta los tres canales a la carga sintética.
* **mechanistic** propone consignas sintéticas de tensión, corriente y
  alambre iguales a las medias v2 más (0.5, 8, 0.6) × (carga − 0.7). HIGH_LOAD
  empieza en 0.8 y sigue la misma ley continua. Fuera de fase activa las
  salidas son cero. Con deriva d y ruido AR v2, V = Vc + εV + 2d,
  I = Ic × [1 + k × (Vc / max(V, 1) − 1)] + εI + 32d y
  W = Wc + εW − 2d. k = 0.5 ensaya una compensación parcial de potencia.
  Las consignas c nunca entran en PPO. Estas ecuaciones son hipótesis.
* **stress_test** conserva la media, carga, deriva, varianzas, covarianzas con
  voltaje y retardos de v2. Sustituye C[I,W] y C[W,I] por ρ σI σW. Exige
  que C y C − D C D admitan Cholesky. Con las mismas normales y el orden
  V, I, W sólo cambia W para la misma trayectoria de acciones. El flujo de
  números aleatorios de planta permanece independiente. ρ describe residuos
  estacionarios, mientras r_active se estima sobre los niveles observados.

En cada variante las tres lecturas simuladas se limitan según el contrato
y la potencia se deriva como V × I. Se entrena PPO desde cero con compare.fit.
Los archivos steps contienen acción propuesta y ejecutada (vacía si se
bloqueó), señales y urgencia previas, consecuencias y riesgo posterior.
Los probes registran acciones propuestas sobre un banco común generado con
Cell en orden de caso y ciclo, continuando salvo ante alarmas. En cada
perturbación se recalculan potencia, XGBoost y urgencia. Sólo cambia la
primera entrada de PPO. Los probes no se usan para entrenar.

## Panel local

[Vista inicial en Firefox](../../../results/arc_v2_sensitivity/dashboard.png).
La flota mantiene tres robots nuevos y tres viejos. Las tarjetas muestran
urgencia observable en puntos, corriente, tensión, alimentación de alambre,
potencia aproximada en kW y aplazamientos. No se simula un termómetro ni
se revela la salud interna. La cola incluye robots disponibles para revisión
con urgencia ≥35. En 68 empieza el nivel alto. El operador puede seleccionar
cualquier tarjeta, incluso sin alerta. Fleet abre las 17 señales del robot.

Las gráficas de proceso muestran hasta 64 observaciones, incluidas las de
arranque. La escala común expresa porcentajes de 510 A, 51 V, 25.5 m/min
y 100 puntos de urgencia. Pasar el cursor muestra las unidades originales.
Downtime acumula oportunidades sin pieza de todos los robots desde el
arranque. La utilización de personal es la ocupación al inicio del ciclo.
La confianza la aporta el revisor. Expert rationale admite hasta 300 caracteres
opcionales y se guarda en human.rationale. Evitar datos personales.
Sessions muestra las últimas 64 revisiones y sus consecuencias inmediatas.
El panel conserva el controlador base v2, independiente del estudio de
sensibilidad fuera de línea.

Desde la raíz, ejecutar
`python3 -m src.phd_simulation.arc.dashboard --participant P01`
y abrir http://127.0.0.1:8766 . Opciones --order 5000 y --audit fijan el
contexto mostrado durante la sesión. Usar un código anónimo distinto por
participante y escenario. El servidor se limita a localhost, un operador
y un proceso por sesión. No hay mando de equipos físicos.

Tras seis ciclos de arranque, cada decisión avanza la flota un ciclo. Se
atiende primero al robot revisado y después por urgencia. Una inspección
requiere una persona durante un ciclo. Preventivo, mayor y urgente necesitan
2, 2 y 3 personas como mínimo durante 1, 2 y 3 ciclos respectivamente.
Las personas vuelven al siguiente ciclo tras finalizar. Sin cupo se bloquea
la acción. Continuar con riesgo se registra al elegir continuar frente a
una alerta. Pausar interrumpe un ciclo. El objetivo de piezas y la auditoría
son contexto para el experto, sin efecto automático en el controlador.

data/arc_sessions/arc-v2/Pxx.jsonl queda fuera de Git. Cada línea contiene el
contexto, la vista previa, elección, confianza, urgencia válida sólo en ese
ciclo, hora UTC, personal solicitado, ejecución y siguiente estado de los
seis robots. El historial permite seguir intervenciones de varios ciclos.
Se reconstruye desde la semilla y se comprueban las transiciones al reiniciar.
--ppo permite inferencia paralela con un modelo de arco local de confianza.
ppo_shadow guarda las acciones antes y después de aplicar la urgencia humana.
ppo_inputs contiene los dos vectores y ppo_checkpoint identifica el archivo
por SHA-256. Sólo se admiten pesos con el contrato y el perfil de esta versión.
replay reconstruye las transiciones y verifica los pares existentes contra el
mismo modelo. Si no se usó --ppo en la captura, calcula el par a posteriori.
El código de participante debe coincidir con el archivo. Mantener el mismo
checkpoint durante la sesión. El registro interno contiene la semilla, excluida
de la vista del participante. El registro es local y no autentica la identidad.
La ejecución respeta la elección humana y las restricciones de recursos.
Conservar los archivos localmente y aplicar el protocolo de consentimiento
del estudio antes de recoger datos de investigación.

## Reproducción del piloto

Desde la raíz, Python 3.15.3, NumPy 2.5.5, pandas 3.1.2, scikit-learn 1.10.0,
XGBoost 3.5.0, Gymnasium 1.4.0, Stable-Baselines3 2.9.2 y PyTorch 2.16.0
en la ejecución de referencia.

```bash
python3 -m pytest -q src/phd_simulation experiments/perlin_issue07/test_compare.py
python3 -m src.phd_simulation.arc.validate
python3 -m src.phd_simulation.arc.compare /tmp/orchestra-pilot
python3 -m src.phd_simulation.arc.dashboard --participant P01 --ppo /tmp/orchestra-pilot/arc_clean_11.zip
python3 -m src.phd_simulation.arc.replay /tmp/orchestra-pilot/arc_clean_11.zip
```

compare requiere un directorio nuevo y guarda episodios, medias, manifiesto y
pesos de arco. En cada semilla (11,22,33) se entrenan cuatro políticas CPU
con 16384 pasos y se evalúan de modo determinista durante 64 ciclos. En láser
el predictor usa entrenamiento. Antes de calibrar, se reservan para PPO
los casos de índice impar de la lista ordenada de casos de calibración
(desde cero). Se calibra con los pares y se evalúa sólo sobre test.
laser_original reconstruye el vector privilegiado anterior y el ajuste de
revisión de lote como control negativo aislado. No reproduce los pesos ni
la reutilización histórica del test. laser_clean excluye ambos canales. La
diferencia no aísla el efecto individual de cada uno.

En arco se evalúa una celda a la vez, con 10 personas y sin competencia.
Las semillas de PPO en entrenamiento [20000,30000) y evaluación [31100,33312)
son disjuntas. Se emparejan seis nuevas y seis viejas por semilla. El reward
es producción menos downtime, 0.1 por persona-ciclo, 10 por fallo y dos veces
el riesgo interno. arc_proxy modifica sólo la urgencia durante soldadura cada
cuatro ciclos (+12 si carga <0.7, −8 en otro caso). Es una regla de prueba
arbitraria, sin decisiones de participantes. La revisión humana efectiva se
evalúa por separado mediante replay, que contrasta dos predicciones de acción
sobre cada estado registrado. El cambio de acción no estima resultados
contrafactuales ni causalidad. Pausar es una opción exclusiva del humano.

No comparar magnitudes de downtime o riesgo entre dominios. En arco se
cuentan ciclos improductivos y eventos nuevos. En láser el downtime es una
penalización fraccionaria y el fallo es una superación por ciclo del umbral.
validate mide cambios relativos de potencia en el láser heredado y V×A
durante producción de arco hasta el primer fallo o 64 ciclos. No son la misma
magnitud física. Ninguna comparación valida fidelidad industrial.
