"""Grounding evaluation dataset: every point the LLM and the locator disagreed on.

The 2026-11-18 retrospective found silent point substitution: `LocateAnything`
replaced the model's coordinate and the click followed the locator (three measured
mis-locations, two on blank-area descriptions). This package turns every run into
evaluation data instead of anecdote.
"""

from artemis.grounding.dataset import (
    SAMPLE_SCHEMA_VERSION,
    GroundingSample,
    build_dataset,
    classify_description,
    distance_px,
    score_samples,
)

__all__ = [
    "SAMPLE_SCHEMA_VERSION",
    "GroundingSample",
    "build_dataset",
    "classify_description",
    "distance_px",
    "score_samples",
]
