-- Migration 011: Persistent SARIMAX W4 & E10 EW1 State Ledger
-- Non-destructive, idempotent schema for surviving ephemeral container restarts (e.g. Render).
-- Versioned by (package_id, product_id, base_artifact_sha256) with deterministic chronological replay.

CREATE TABLE IF NOT EXISTS sarimax_state_ledger (
    id                      BIGINT AUTO_INCREMENT PRIMARY KEY,
    package_id              VARCHAR(128) NOT NULL,
    product_id              VARCHAR(64) NOT NULL,
    base_artifact_sha256    VARCHAR(64) NOT NULL,
    state_version           INT NOT NULL,
    event_key               VARCHAR(255) NOT NULL,
    effective_at_local      VARCHAR(64) NOT NULL,
    actual_price            DOUBLE NOT NULL,
    exog_values_json        TEXT NOT NULL,
    applied_at_utc          VARCHAR(64) NOT NULL,
    UNIQUE KEY uq_sarimax_state_event (package_id, product_id, base_artifact_sha256, event_key),
    INDEX idx_sarimax_state_lookup (package_id, product_id, base_artifact_sha256, state_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
