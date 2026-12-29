"""Version and isolate the paired, non-executing PPO intervention."""
import hashlib
from pathlib import Path

from .policy import OBSERVATIONS, vector
from .simulation import PROFILE_PATH, VERSION


def model_contract():
    return dict(version=VERSION, profile_sha256=hashlib.sha256(PROFILE_PATH.read_bytes()).hexdigest(),
                observations=list(OBSERVATIONS), actions=5)


def load_model(path: Path):
    from stable_baselines3 import PPO

    path = path if path.is_file() else path.with_suffix(".zip")
    model = PPO.load(path, device="cpu")
    if (getattr(model, "arc_contract", None) != model_contract()
            or model.observation_space.shape != (len(OBSERVATIONS),) or model.action_space.n != 5):
        raise ValueError("Incompatible PPO checkpoint. Train with the current arc.compare protocol.")
    model.checkpoint_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    return model


def assessment(row, human):
    """Copy only the intervention. Ignore any other logged fields as PPO inputs."""
    cycle = row["cycle"]
    score = human["human_urgency_score"]
    if (human["consent"] is not True or human["cycle"] != cycle or human["human_cycle"] != cycle
            or human["human_review_available"] is not True or human["human_decision_expired"] is not False
            or type(score) is not int or not 0 <= score <= 100):
        raise ValueError("Invalid or stale review")
    return dict(row, human_review_available=True, human_cycle=cycle,
                human_decision_expired=False, human_urgency_score=score)


def shadow(model, row, human):
    inputs = [vector(row), vector(assessment(row, human))]
    actions = [int(model.predict(obs, deterministic=True)[0]) for obs in inputs]
    if any(action not in range(5) for action in actions):
        raise ValueError("Unexpected PPO action")
    return dict(ppo_shadow=actions, ppo_inputs=[obs.tolist() for obs in inputs],
                ppo_checkpoint=model.checkpoint_sha256)
