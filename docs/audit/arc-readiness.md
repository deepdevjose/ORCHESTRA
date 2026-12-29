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
