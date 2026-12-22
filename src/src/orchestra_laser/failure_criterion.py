"""Shared post-action failure criterion for ORCHESTRA scheduling environments."""

FAILURE_RISK_THRESHOLD = 0.82


def is_failure_candidate(risk_after_action: float) -> bool:
    """Classify residual risk independently of the maintenance action."""
    return bool(risk_after_action > FAILURE_RISK_THRESHOLD)
