-- Migration 008: PetroTwin V2 Historical Fuel Tax Policy Tables (TiDB / MySQL 8+)
-- Independent tax domain tables; does not alter existing price, market, or forecast tables.

CREATE TABLE IF NOT EXISTS tax_policy_source (
    document_number      VARCHAR(64)  NOT NULL,
    title                VARCHAR(512) NOT NULL,
    issuing_authority    VARCHAR(128) NOT NULL,
    tax_types_covered    VARCHAR(128) NOT NULL,
    issued_date          DATE         NULL,
    published_date       DATE         NULL,
    effective_from       DATE         NULL,
    effective_to         DATE         NULL,
    source_url           VARCHAR(512) NOT NULL,
    attachment_url       VARCHAR(512) NULL,
    verification_status  VARCHAR(32)  NOT NULL,
    retrieved_at_utc     DATETIME     NOT NULL,
    notes                TEXT         NULL,
    PRIMARY KEY (document_number)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tax_policy_history (
    policy_id            VARCHAR(128)  NOT NULL,
    fuel_type            VARCHAR(64)   NOT NULL,
    tax_type             VARCHAR(32)   NOT NULL,
    tax_rate             DECIMAL(8,4)  NULL,
    tax_amount           DECIMAL(12,2) NULL,
    tax_unit             VARCHAR(32)   NOT NULL,
    tax_status           VARCHAR(32)   NOT NULL,
    hs_code              VARCHAR(32)   NULL,
    import_tax_regime    VARCHAR(32)   NOT NULL DEFAULT 'N/A',
    country_of_origin    VARCHAR(64)   NULL,
    issued_date          DATE          NULL,
    published_date       DATE          NULL,
    effective_from       DATE          NOT NULL,
    effective_to         DATE          NULL,
    document_number      VARCHAR(64)   NULL,
    source_url           VARCHAR(512)  NULL,
    source_section       VARCHAR(256)  NULL,
    retrieved_at_utc     DATETIME      NOT NULL,
    verification_status  VARCHAR(32)   NOT NULL,
    notes                TEXT          NULL,
    PRIMARY KEY (policy_id),
    KEY idx_tax_lookup (fuel_type, tax_type, import_tax_regime, effective_from, effective_to),
    KEY idx_tax_doc (document_number)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS daily_tax_rate (
    observation_date     DATE          NOT NULL,
    fuel_type            VARCHAR(64)   NOT NULL,
    tax_type             VARCHAR(32)   NOT NULL,
    import_tax_regime    VARCHAR(32)   NOT NULL DEFAULT 'N/A',
    tax_rate             DECIMAL(8,4)  NULL,
    tax_amount           DECIMAL(12,2) NULL,
    tax_unit             VARCHAR(32)   NULL,
    tax_status           VARCHAR(32)   NOT NULL,
    policy_id            VARCHAR(128)  NULL,
    document_number      VARCHAR(64)   NULL,
    source_url           VARCHAR(512)  NULL,
    verification_status  VARCHAR(32)   NOT NULL,
    is_verified          TINYINT(1)    NOT NULL DEFAULT 0,
    PRIMARY KEY (observation_date, fuel_type, tax_type, import_tax_regime),
    KEY idx_daily_tax_policy (policy_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS fuel_cycle_tax_rate (
    effective_at_local   DATETIME      NOT NULL,
    effective_date       DATE          NOT NULL,
    fuel_type            VARCHAR(64)   NOT NULL,
    tax_type             VARCHAR(32)   NOT NULL,
    import_tax_regime    VARCHAR(32)   NOT NULL DEFAULT 'N/A',
    tax_rate             DECIMAL(8,4)  NULL,
    tax_amount           DECIMAL(12,2) NULL,
    tax_unit             VARCHAR(32)   NULL,
    tax_status           VARCHAR(32)   NOT NULL,
    policy_id            VARCHAR(128)  NULL,
    document_number      VARCHAR(64)   NULL,
    source_url           VARCHAR(512)  NULL,
    verification_status  VARCHAR(32)   NOT NULL,
    is_verified          TINYINT(1)    NOT NULL DEFAULT 0,
    PRIMARY KEY (effective_at_local, fuel_type, tax_type, import_tax_regime),
    KEY idx_cycle_tax_date (effective_date, fuel_type),
    KEY idx_cycle_tax_policy (policy_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
