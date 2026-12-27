-- Migration 009: PetroTwin V2 WTI Crude Oil Seed & Aligned Crude Oil Feature Tables (TiDB / MySQL 8+)
-- Non-breaking addition: preserves existing Brent DCOILBRENTEU series and Champion model serving.

INSERT INTO market_series (series_id, canonical_name, unit_code)
VALUES ('wti_cushing_usd_bbl', 'WTI Cushing OK crude oil spot price (EIA/FRED DCOILWTICO)', 'USD/bbl')
ON DUPLICATE KEY UPDATE
  canonical_name = VALUES(canonical_name),
  unit_code = VALUES(unit_code);

CREATE TABLE IF NOT EXISTS crude_oil_daily_feature (
    observation_date       DATE          NOT NULL,
    brent_price            DECIMAL(10,4) NULL,
    wti_price              DECIMAL(10,4) NULL,
    usd_vnd                DECIMAL(12,2) NULL,
    brent_wti_spread       DECIMAL(10,4) NULL,
    brent_return           DECIMAL(10,6) NULL,
    wti_return             DECIMAL(10,6) NULL,
    brent_volatility_7d    DECIMAL(10,6) NULL,
    wti_volatility_7d      DECIMAL(10,6) NULL,
    brent_observation_date DATE          NULL,
    brent_age_days         INT           NULL,
    wti_observation_date   DATE          NULL,
    wti_age_days           INT           NULL,
    fx_observation_date    DATE          NULL,
    fx_age_days            INT           NULL,
    brent_source           VARCHAR(64)   NOT NULL,
    wti_source             VARCHAR(64)   NOT NULL,
    PRIMARY KEY (observation_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS crude_oil_fuel_cycle_feature (
    effective_at_local     DATETIME      NOT NULL,
    effective_date         DATE          NOT NULL,
    product_id             VARCHAR(64)   NOT NULL,
    brent_price            DECIMAL(10,4) NULL,
    wti_price              DECIMAL(10,4) NULL,
    usd_vnd                DECIMAL(12,2) NULL,
    brent_wti_spread       DECIMAL(10,4) NULL,
    brent_return           DECIMAL(10,6) NULL,
    wti_return             DECIMAL(10,6) NULL,
    brent_volatility_7d    DECIMAL(10,6) NULL,
    wti_volatility_7d      DECIMAL(10,6) NULL,
    brent_observation_date DATE          NULL,
    brent_age_days         INT           NULL,
    wti_observation_date   DATE          NULL,
    wti_age_days           INT           NULL,
    fx_observation_date    DATE          NULL,
    fx_age_days            INT           NULL,
    PRIMARY KEY (effective_at_local, product_id),
    KEY idx_crude_cycle_date (effective_date, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
