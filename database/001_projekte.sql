-- Additive Erweiterung IN der vorhandenen Datenbank stwsim_einfach.
-- Vor Ausführung Backup erstellen. Keine Bestandstabelle wird verändert.
USE stwsim_einfach;
CREATE TABLE IF NOT EXISTS stwsim_projekte (
    id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    dokument LONGTEXT NOT NULL,
    projektierung LONGTEXT NOT NULL,
    geaendert TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
