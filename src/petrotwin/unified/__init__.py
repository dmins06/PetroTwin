"""PetroTwin V2 Unified Data Pipeline (Modular Monolith)."""

from petrotwin.unified.alignment import AVAILABILITY_ASSUMPTIONS, build_aligned_feature_rows
from petrotwin.unified.dataset_builder import (
    FEATURE_SCHEMA_VERSION,
    GOLD_COLUMNS,
    INFERENCE_COLUMNS,
    UnifiedDatasetError,
    build_unified_dataset,
    rollback_unified_pointer,
)
from petrotwin.unified.loader import UnifiedLoadError, publish_unified_to_tidb
from petrotwin.unified.quality_gate import (
    evaluate_bronze_quality_gate,
    evaluate_gold_dataset_quality_gate,
)
from petrotwin.unified.registry import (
    CollectorRegistry,
    SourceRunOutcome,
    SourceSpec,
    build_default_registry,
    run_ingestion,
)

__all__ = [
    "AVAILABILITY_ASSUMPTIONS",
    "CollectorRegistry",
    "FEATURE_SCHEMA_VERSION",
    "GOLD_COLUMNS",
    "INFERENCE_COLUMNS",
    "SourceRunOutcome",
    "SourceSpec",
    "UnifiedDatasetError",
    "UnifiedLoadError",
    "build_aligned_feature_rows",
    "build_default_registry",
    "build_unified_dataset",
    "evaluate_bronze_quality_gate",
    "evaluate_gold_dataset_quality_gate",
    "publish_unified_to_tidb",
    "rollback_unified_pointer",
    "run_ingestion",
]
