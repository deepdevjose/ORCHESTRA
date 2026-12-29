# Preparación científica de ORCHESTRA · arco

Revisión de 2064b53, antes de las correcciones. Alcance del piloto en
[src/phd_simulation/arc](../../src/phd_simulation/arc), sus rutas compartidas de
PPO y [resultados congelados](../../results/arc_pilot_v1). Los números entre
paréntesis remiten a las diez preguntas de la revisión.

**Dictamen (10)**. Piloto técnico exploratorio. Se puede describir una
simulación sintética informada por SIASUN, la infraestructura para recoger
decisiones y una prueba con un revisor programado. El piloto no demuestra
beneficio humano, fidelidad al robot físico ni eficacia de una flota autónoma.

## Correcto y listo

* (1,2) simulation.Cell.signals entrega 17 campos. policy.features selecciona
  esos campos por nombre. El riesgo oculto contemporáneo es objetivo supervisado
  de XGBoost y parte de la recompensa del entorno. El actor MLP usa vector(row)
  sin historial de recompensas. No encontré lectura de la etiqueta, consecuencia
  del siguiente ciclo o desgaste oculto en ese vector ni en las entradas del
  predictor de arco. Sensores, alarmas e historial legítimamente correlacionados
  con la etiqueta hacen más fácil predecirla en el mismo generador.
* (3) El manifiesto declara cero sesiones humanas y las tablas dicen proxy.
* (6) El producto A × V tiene dimensiones de W. La simulación acopla las tres
  magnitudes mediante innovaciones correlacionadas y las pone a cero fuera de
  soldadura. La comprobación aritmética sólo acredita consistencia interna.
* (7) dashboard.Fleet.decide exige consentimiento, un robot y el ciclo actual.
  Tras seis ciclos de arranque hay una decisión por avance de la flota, no
  seis. La recomendación ya está visible. plan asigna personal primero a la
  acción humana y después a las reglas de los demás robots. Puede bloquearse.
  La urgencia humana sólo modifica inferencia paralela. PPO no gobierna la flota.
* (8) Para un registro válido, las dos predicciones deterministas de ppo_shadow
  parten de la misma vista previa. plan opera sobre copias. La segunda
  predicción debe cambiar únicamente la entrada de urgencia, incluso si es 0.
* (9) Arco separa los casos sintéticos del ajuste XGBoost (10000–10063), PPO
  (20000–29999) y evaluación (31100–31111, 32200–32211, 33300–33311).
  El control laser_original introduce hazard y ranking retrospectivo a propósito.
  Está aislado en compare.py y no es candidato a despliegue.

## Necesita corrección antes del paper

| Pregunta | Hallazgo comprobable en la versión revisada | Criterio de cierre |
|---|---|---|
| 1,5,6 | SIGNALS contiene 17 nombres, no 20. Los límites están dispersos y la interfaz depende del orden del diccionario. | Un contrato de nombres, unidades, rangos y estados, pruebas de incoherencias y una tabla de las nueve entradas y acciones. |
| 2 | Fleet.view expone la semilla para reconstruir eventos futuros. ArcEnv devuelve el riesgo interno en info, accesible a consumidores aunque PPO no lo use. | Reservar semilla para el registro local y riesgo para recompensa y evaluación. Comprobar invariancia y campos de salida. |
| 3 | ArcEnv.read escribe una regla artificial en human_urgency_score y marca human_review_available. | Separar origen y campos de revisión, conservando el efecto numérico del control. |
| 4 | profile.py filtra antes de segmentar, agrupa marcas duplicadas y acepta segundos parciales. Identidad del tramo y programa se pierden. | Conservar trazabilidad hasta archivo, filas, programa y ventana, cuantificar la pérdida y evitar cruzar discontinuidades al calcular el perfil. |
| 7,8 | replay.py mezcla todo el diccionario human con la vista. Un campo extraño podría sustituir sensores. Faltan controles de duplicidad, procedencia del modelo y concordancia con el registro original. | Restringir la intervención a urgencia válida, comprobar secuencia y registrar identidad y par de entradas del modelo. |
| 9 | compare.laser, runner y maintenance_policy_study reutilizan casos de calibración conforme para ajustar PPO. El radio no entra en el vector, pero los fines se solapan. | Separar por caso las cuatro funciones y verificar disyunción. Identificar versiones y particiones en el nuevo protocolo. |

### Comprobación empírica de HYPERCOG (4)

29 XLSX, 672448 filas, 284087 con tiempo, V, A y alambre positivos. Pearson
corriente–alambre vale 0.729 en esas filas, 0.715 al combinar marcas repetidas
por archivo y 0.502 en los 1144 promedios por segundo del piloto. Centrando
por archivo antes de correlacionar, los valores son 0.808, 0.819 y 0.701.
Hay efecto de escala temporal y agrupación. Program=0, Mode=1808 y Options=0
en todas las filas seleccionadas. No se pueden identificar recetas diferentes
a partir de estos campos. El 0.310 de validate.py se mide ya sobre señales
generadas con carga y desgaste. La diferencia 0.502 → 0.310 no mide la
pérdida por promediar. La moda del incremento positivo es 0.01 s. Hay 15
saltos mayores entre marcas activas dentro de archivo y muchos ceros iniciales.

## Limitación que debe declararse explícitamente

* (2,5,6) La carga, cohorte e historial se suponen conocidos. La desviación
  deriva del desgaste con ruido y la alarma activa prácticamente revela la
  etiqueta de urgencia actual. Distinguir detección contemporánea de predicción
  anticipada de fallos. El estado operativo puede dar pistas sobre la carga.
  La potencia calculada a partir de medias difiere de la media del producto
  si existe covarianza. No hay validación física del acoplamiento corriente,
  voltaje y avance de hilo, ni acceso comprobado a todas las señales.
* (4,9) HYPERCOG y NIST son referencias auxiliares para calibrar el generador.
  No hay conjunto externo independiente de validación física. NIST aporta
  seis desviaciones. Los estados inferidos de los XLSX no son anotaciones del
  soldador. Un segundo externo no equivale necesariamente a un ciclo simulado.
* (7,8) La persona ve la recomendación y elige la máquina. Existen posibles
  sesgos de selección y anclaje. El registro no autentica la pericia de quien
  responde. Una acción distinta en sombra no demuestra aprendizaje ni permite
  atribuir un cambio de producción. Pausar sólo existe en el panel.
* (9,10) Tres semillas, 64 ciclos, presupuesto escogido durante la exploración,
  casos emparejados, una celda por ensayo PPO, sin escasez compartida ni estudio
  humano. En láser ambas políticas acabaron continuando siempre. No inferir
  equivalencia, significación, robustez industrial o una ventaja causal.
  La revisión del piloto ya expuso estos casos. Una prueba confirmatoria
  necesita un protocolo fijado antes de observar nuevos casos independientes.

## Verificación posterior a las correcciones

El diagnóstico anterior queda fechado en 2064b53. La revisión técnica de
arc-v2 cierra los defectos de implementación identificados. El alcance de las
afirmaciones científicas sigue siendo exploratorio.

| Puntos | Evidencia reproducible |
|---|---|
| 1,5,6 | [Contrato y tabla de las nueve entradas](../../src/phd_simulation/arc/README.md). contract.py valida los 17 campos, límites, discretización, fases, posición y producto V×A. El panel obtiene las etiquetas por nombre. Se comprueban valores inválidos y la posición exacta en el vector. |
| 2,3 | Con sensores y contexto fijos, cambiar desgaste y generador aleatorio y prohibir la lectura de risk() conserva la vista. La semilla queda en el registro interno. El entorno de arco separa la métrica de riesgo de info y la regla proxy de los campos humanos. |
| 4 | [Perfil v2](../../src/phd_simulation/arc/profile_v2.json) y temporal.py reproducen el análisis y permiten exportar la trazabilidad por ventana. Se verificaron los hashes de los 54 archivos. |
| 7,8 | test_dashboard.py comprueba prioridad, consentimiento, caducidad, duplicados, integridad de transición, igualdad de los ocho componentes ajenos a la urgencia y rechazo de otro checkpoint. En una prueba adicional con PPO y 12 decisiones programadas se reconstruyeron los 12 pares. Ninguna acción cambió. Son controles de software fuera del registro de participantes. |
| 9 | reserve_scheduler_cases divide por caso antes del ajuste. test_compare.py verifica que no haya cruces ni dependencia del orden de las filas. El manifiesto del comparador identifica las semillas de arco y el criterio de reparto láser. |
| 10 | Pruebas completas de src/phd_simulation y experiments/perlin_issue07/test_compare.py, 99 aprobadas. Ensayo rápido láser con PPO, 180 registros completos, 10 de 10 contrafactuales y aviso de convergencia del MLP auxiliar. Comparador de cuatro condiciones con 128 pasos sólo para verificar ejecución. No se reemplazaron ni recalcularon como resultados finales las tablas v1. |

### Interpretación de la nueva calibración

El nuevo perfil conserva 1064 segundos completos de 100 marcas distintas y
1019 pares contiguos. Se detectan 456 tramos activos antes del filtro de
completitud. No se equiparan tramos a ciclos reales. Se clasifican 387779
filas de tiempo desconocido y 582 mixtas. No se identifica reposo inequívoco.
Se conserva la referencia v1 para comparar. El criterio v2 evita combinar
intervalos discontinuos, pero también excluye transiciones. La asociación
corriente–alambre cambia a 0.188 (0.495 centrando por archivo). No es una
mejora demostrada en la conservación de correlaciones.

Con arc.validate, la correlación simulada corriente–alambre en los primeros
diez ciclos de máquinas nuevas es 0.278 (270 filas activas) y en el conjunto
hasta fallo o fin es −0.035 (1731 filas). La corriente aumenta y el hilo
disminuye en el término de desgaste por hipótesis. La coherencia física
longitudinal sigue sin demostrarse. No se ajustó el desgaste para maximizar
una correlación observada. La comparación es descriptiva, sin tratar las
filas autocorrelacionadas como réplicas independientes. Las ecuaciones del
simulador, las tasas de fallo y los efectos de reparación se mantuvieron.
