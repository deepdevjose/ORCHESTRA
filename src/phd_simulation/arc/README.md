# SIASUN arc v1 · contrato experimental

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
ejecutar `python3 -m src.phd_simulation.arc.profile`. El JSON conserva hashes,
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

## Panel local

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

data/arc_sessions/Pxx.jsonl queda fuera de Git. Cada línea contiene el
contexto, la vista previa, elección, confianza, urgencia válida sólo en ese
ciclo, hora UTC, personal solicitado, ejecución y siguiente estado de los
seis robots. El historial permite seguir intervenciones de varios ciclos.
Se reconstruye desde la semilla y se comprueban las transiciones al reiniciar.
--ppo permite inferencia paralela con un modelo de arco local de confianza.
ppo_shadow guarda las acciones antes y después de aplicar la urgencia humana.
La ejecución respeta la elección humana y las restricciones de recursos.
Conservar los archivos localmente y aplicar el protocolo de consentimiento
del estudio antes de recoger datos de investigación.
