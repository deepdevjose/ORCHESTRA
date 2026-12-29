# Piloto de software · arco v1

[Protocolo y comandos](../../src/phd_simulation/arc/README.md).
138 episodios, 69 pares por semilla y caso en total, sin revisión humana.
Medias por episodio de 64 ciclos en means.csv y detalle en episodes.csv.
Los campos vacíos no aplican. El perfil es auxiliar y el desgaste hipotético.

* En láser las dos políticas deterministas degeneraron en continuar siempre.
  Ambas registraron 40.06 superaciones de umbral por episodio de media.
  Este resultado no permite estimar el beneficio de la información privilegiada.
* En arco, 36 casos por condición, el proxy mantuvo 0.278 fallos por episodio.
  Subió el downtime de 9.14 a 9.58 ciclos y bajó la producción de 54.86 a 54.42.
  El riesgo interno acumulado pasó de 17.32 a 16.97. No demuestra beneficio
  humano. El primer ensayo exploratorio con 4096 pasos dio cero mantenimientos
  en ambas variantes de arco. Se amplió a 16384 y en láser se aplicó el
  ranking del control sobre el lote de evaluación completo.
* simulation.json mide continuidad temporal bajo otra política fija. La
  correlación de corriente y alambre pasó de 0.502 en la referencia auxiliar
  a 0.310 en la mezcla de trayectorias simuladas. La simulación conserva
  parte de la asociación. No se midió fidelidad en un SIASUN físico.

Con tres semillas y un presupuesto elegido durante la exploración se trata
de resultados descriptivos. Mantener separadas la calibración de señales,
la validación de la política y la futura evaluación por operadores.
