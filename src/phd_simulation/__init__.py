"""Reproducible PhD-level simulation and evaluation package for ORCHESTRA.

The package is deliberately simulation-only.  It provides a transparent
latent-process simulator, uncertainty-aware review routing, a five-action
scheduling environment, and the experiment harness needed for E1-E9 in the
validation plan.
"""

import sys
from pathlib import Path

# The shared scheduling criterion lives in the inherited pipeline package.
_pipeline_source = str(Path(__file__).resolve().parents[1] / "src")
if _pipeline_source not in sys.path:
    sys.path.insert(0, _pipeline_source)

__version__ = "1.0.0"

from .schema import ACTION_NAMES, FEATURE_COLUMNS

__all__ = ["ACTION_NAMES", "FEATURE_COLUMNS", "__version__"]
