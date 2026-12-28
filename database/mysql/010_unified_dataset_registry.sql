-- Migration 010: PetroTwin V2 Unified Dataset Registry, Staging & Atomic Serving Tables (TiDB / MySQL 8+)
-- Preserves existing dataset_run / dataset_current_pointer for Champion model petrotwin-m4-v1.

CREATE TABLE IF NOT EXISTS unified_dataset_run (
    dataset_id             VARCHAR(64)  NOT NULL,
    dataset_version        VARCHAR(64)  NOT NULL,
    feature_schema_version VARCHAR(64)  NOT NULL,
    data_quality_status    VARCHAR(16)  NOT NULL,
    row_count              INT          NOT NULL,
    git_commit             VARCHAR(64)  NOT NULL,
    manifest_json          LONGTEXT     NOT NULL,
    created_at_utc         DATETIME(6)  NOT NULL,
    PRIMARY KEY (dataset_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS unified_dataset_pointer (
    singleton_id   TINYINT      NOT NULL,
    dataset_id     VARCHAR(64)  NOT NULL,
    updated_at_utc DATETIME(6)  NOT NULL,
    PRIMARY KEY (singleton_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS unified_gold_feature_staging (
    dataset_id                   VARCHAR(64)   NOT NULL,
    fuel_type                    VARCHAR(64)   NOT NULL,
    target_date                  VARCHAR(64)   NOT NULL,
    effective_date               DATE          NOT NULL,
    forecast_cutoff              VARCHAR(64)   NOT NULL,
    target_fuel_price            DECIMAL(12,2) NULL,
    historical_fuel_price        DECIMAL(12,2) NULL,
    brent_price                  DECIMAL(10,4) NULL,
    wti_price                    DECIMAL(10,4) NULL,
    brent_wti_spread             DECIMAL(10,4) NULL,
    usd_vnd                      DECIMAL(12,2) NULL,
    vat_rate                     DECIMAL(8,4)  NULL,
    vat_status                   VARCHAR(48)   NOT NULL,
    environmental_tax_amount     DECIMAL(12,2) NULL,
    special_consumption_tax_rate DECIMAL(8,4)  NULL,
    import_duty_mfn_rate         DECIMAL(8,4)  NULL,
    import_duty_weighted_rate    DECIMAL(8,4)  NULL,
    tax_verification_status      VARCHAR(32)   NOT NULL,
    feature_availability_status  VARCHAR(32)   NOT NULL,
    PRIMARY KEY (dataset_id, fuel_type, target_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS unified_gold_feature LIKE unified_gold_feature_staging;
