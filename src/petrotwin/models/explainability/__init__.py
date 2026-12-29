
"""Explainability components for PetroTwin (SARIMAX-only V2)."""

from .explanation_layer import (
    build_automated_explanation,
    compute_fold_rank_stability,
    generate_shap_charts,
)

__all__ = [
    "build_automated_explanation",
    "compute_fold_rank_stability",
    "generate_shap_charts",
]
