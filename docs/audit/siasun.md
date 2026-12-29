# ORCHESTRA · transición a soldadura por arco

Diagnóstico local sobre d0e80a8 (rama feat/expert-dashboard). Los números 0.4–0.6
siguen la transcripción. Los archivos históricos permanecen como evidencia del
simulador láser. Las rutas de código siguientes son relativas a src/.

* 0.4. src/orchestra_laser/failure_criterion.py aplica riesgo residual > 0.82
  para las cinco acciones en ambos entornos. Alcanzar el umbral depende de la
  reducción efectiva y del bloqueo. test_smoke.py cubre el borde y las acciones.
* 0.5. phd_simulation/simulator.py genera 17 entradas sintéticas para XGBoost.
  expert_dashboard.py modifica señales ópticas futuras por intervención, en una
  sesión secuencial con stock fraccionario. expert_policy.py aprende acciones.
  Los registros láser v1 y el contrato v3 son incompatibles. ui/ ofrece la
  vista de flota láser. review.py usa un experto simulado y selecciona sobre
  todo el lote, con acceso indirecto al futuro al ordenar prioridades.
* 0.6. phd_simulation/environment.py entrega siete valores a PPO. Urgencia
  ajustada o predicha con retorno a la etiqueta, incertidumbre, carga,
  disponibilidad, edad de mantenimiento, coste y hazard más 0.01 por paso
  diferido. El aplazamiento aumenta 1 al continuar o 0.25 al inspeccionar o
  quedar bloqueado y vuelve al retraso configurado tras servicio completo.
  Tanto maintenance_urgency_score como failure_hazard derivan del mismo estado
  oculto. El simulador puede usarlo para consecuencias y etiquetas de entrenamiento.
  El actor debe desconocerlo. maintenance_policy_study.py ya anula el hazard
  en una comparación. runner.py usa los mismos casos de test para ajustar y
  evaluar PPO. scripts/train_ppo.py repite esa práctica y su agente humano
  heredado recibe la etiqueta. process_instability_score también es privilegiado.

## Clasificación de las entradas heredadas

Todas son sintéticas. Observable indica una magnitud potencialmente medible
con instrumentación adecuada. Ninguna de estas 17 es el estado latente interno
(latent_health, latent_fault_severity). Una magnitud medible no implica que
esté conectada al controlador del robot.

| Campo de phd_simulation/schema.py | Naturaleza en el modelo láser | Correspondencia de arco |
|---|---|---|
| laser_power_w | observable | retirar, potencia eléctrica V×A es otra magnitud |
| welding_speed_mm_s | observable | movimiento TCP, confirmar acceso |
| focal_position_error_mm | observable óptica | retirar |
| shielding_gas_flow_l_min | observable periférica | caudal externo si se instrumenta |
| melt_pool_temp_c | observable térmica | sin equivalencia comprobada |
| back_reflection_intensity | observable óptica | retirar |
| plume_intensity | observable óptica | retirar |
| spatter_count | recuento derivado | requeriría instrumentación |
| vibration_rms | resumen derivado | requeriría acelerómetro |
| robot_path_error_mm | derivada nominal/real | verificar marco y consigna |
| bead_width_mm | medición de calidad | verificar sensor y momento |
| bead_height_mm | medición de calidad | verificar sensor y momento |
| porosity_risk | proxy sintético | excluir |
| visual_defect_score | proxy sintético | excluir |
| lens_contamination_level | proxy sintético de degradación óptica | retirar |
| cooling_system_alarm | evento observable | sin equivalencia directa |
| time_since_lens_cleaning_h | contador de historial | retirar |

El nuevo escenario debe conservar su propia versión, calibración y sesiones.
Los experimentos anteriores se reproducen con el commit de referencia.

## Corrección de observaciones

Los dos entornos láser usan decision.resolve_urgency. Una revisión válida
del ciclo precede a Orchestra y al predictor. Se descarta el ajuste por
ranking de lotes futuros. Para pruebas de dinámica sin predictor se devuelve
50 con fuente unscored. El séptimo componente pasa a ser aplazamiento
normalizado (edad normalizada a 100 en la ruta heredada). El consumo de stock
usa urgencia resuelta. La etiqueta queda para consecuencias y aprendizaje
supervisado. Se imputan ausencias con estadísticas de entrenamiento.
En el piloto v1, runner y maintenance_policy_study ajustaban PPO sobre casos
de calibración separados del ajuste del predictor y del test. La
[revisión científica](arc-readiness.md) separa también la calibración conforme
del ajuste de PPO en las nuevas ejecuciones. El comando heredado divide
el subconjunto reservado en dos y elimina el proxy privilegiado del revisor.
Reentrenar las políticas. Los pesos antiguos tenían semántica diferente.
