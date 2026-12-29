"""Physical units, encoded states and cross-field invariants of arc-v2."""
from math import isclose, isfinite
from numbers import Integral, Real

ACTIVE = {"WELDING", "HIGH_LOAD"}
STATES = ACTIVE | {"IDLE", "READY", "MAINTENANCE", "INSPECTION", "PAUSED",
                   "RECOVERY", "ALARM", "COLLISION"}
# Label, unit, upper bound. All minima are zero.
FIELDS = {
    "current_a": ("Corriente", "A", 510),
    "voltage_v": ("Voltaje", "V", 51),
    "wire_m_min": ("Alambre", "m/min", 25.5),
    "arc_ok": ("Arco establecido", "bit", 1),
    "welding": ("Soldando", "bit", 1),
    "collision": ("Colisión", "bit", 1),
    "touch": ("Contacto", "bit", 1),
    "welder_ready": ("Fuente lista", "bit", 1),
    "welder_error": ("Error de fuente", "bit", 1),
    "alarm_code": ("Código de alarma", "code", 6502),
    "servo": ("Servo", "code", 2),
    "program": ("Programa", "code", 2),
    "tcp_x_mm": ("TCP X", "mm", None),
    "deviation_mm": ("Desviación", "mm", None),
    "power_w": ("Potencia aprox.", "W", 510 * 51),
    "pieces": ("Piezas", "count", None),
    "service_age": ("Ciclos sin servicio", "count", None),
}
SIGNALS = tuple(FIELDS)
LABELS = {k: label if unit in {"code", "count", "bit"} else f"{label} · {unit}"
          for k, (label, unit, _) in FIELDS.items()}


def validate_signals(s, state):
    if state not in STATES or s.keys() != FIELDS.keys():
        raise ValueError("Unknown state or signal contract")
    for key, (_, unit, limit) in FIELDS.items():
        value = s[key]
        kind = Integral if unit in {"bit", "code", "count"} else Real
        if (isinstance(value, bool) or not isinstance(value, kind) or not isfinite(value)
                or value < 0 or (limit is not None and value > limit)):
            raise ValueError(f"Invalid {key} ({unit})")
    active = state in ACTIVE
    ready = state == "READY"
    alarm = s["alarm_code"]
    if (alarm not in (0, 6500, 6501, 6502)
            or (state == "ALARM" and alarm not in (6501, 6502))
            or (state == "COLLISION" and alarm != 6500)
            or (alarm and state not in ("MAINTENANCE", "ALARM", "COLLISION"))):
        raise ValueError("Alarm/state mismatch")
    expected = dict(arc_ok=active, welding=active, collision=alarm == 6500, touch=ready,
                    welder_ready=active or ready, welder_error=alarm == 6501,
                    servo=2 if active or ready else int(state == "RECOVERY"),
                    program=2 if active else int(state in ("PAUSED", "READY")))
    if any(s[k] != v for k, v in expected.items()):
        raise ValueError("I/O state mismatch")
    if any((s[k] > 0) != active for k in ("current_a", "voltage_v", "wire_m_min", "power_w")):
        raise ValueError("Arc signal outside operating phase")
    if not isclose(s["power_w"], s["voltage_v"] * s["current_a"]):
        raise ValueError("Inconsistent electrical power")
    if (not (active or ready) and s["deviation_mm"] != 0) or not isclose(
            s["tcp_x_mm"], 10 * (s["pieces"] % 10) + s["deviation_mm"]):
        raise ValueError("Position/reference mismatch")
