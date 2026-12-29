"""Point-in-time scheduling inputs shared by both simulators."""
import math


def resolve_urgency(row):
    """Human assessments apply only to their cycle. Zero is a valid assessment."""
    available = row.get("human_review_available", False)
    current = (available == True and row.get("human_decision_expired", False) == False
               and row.get("cycle") is not None and row.get("human_cycle") == row.get("cycle"))
    for field in ("human_urgency_score", "orchestra_urgency", "predicted_urgency"):
        if field == "human_urgency_score" and not current:
            continue
        # Offline budgeted routing ranks the entire episode, including future frames.
        if field == "orchestra_urgency" and row.get("review_mode") in ("uncertainty_triggered", "random_review"):
            continue
        value = row.get(field)
        if value is not None and math.isfinite(value) and 0 <= value <= 100:
            return float(value), field
    # Unscored simulator fixtures can still exercise dynamics; never use the target.
    return 50.0, "unscored"
