
    CREATE TABLE IF NOT EXISTS batches (
        batch_id TEXT PRIMARY KEY,
        input_rows INTEGER NOT NULL,
        accepted INTEGER NOT NULL,
        rejected INTEGER NOT NULL,
        errors TEXT NOT NULL
    )
    ;

    CREATE TABLE IF NOT EXISTS cases (
        case_id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL REFERENCES batches (batch_id),
        source_line INTEGER NOT NULL,
        case_ref TEXT NOT NULL,
        applicant_name TEXT NOT NULL,
        id_number TEXT NOT NULL,
        dob TEXT NOT NULL,
        issue_date TEXT NOT NULL,
        image_ref TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        ocr_fields TEXT,
        ocr_failure_reason TEXT,
        UNIQUE (batch_id, case_ref),
        UNIQUE (batch_id, source_line)
    )
    ;

    CREATE INDEX IF NOT EXISTS cases_batch_status_line
        ON cases (batch_id, status, source_line)
    ;
CREATE TABLE IF NOT EXISTS ocr_jobs (
        case_id TEXT PRIMARY KEY REFERENCES cases(case_id),
        state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT
    );
CREATE TABLE IF NOT EXISTS exports (
        export_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(batch_id),
        file_name TEXT NOT NULL, content BLOB NOT NULL, sha256 TEXT NOT NULL,
        idempotency_key TEXT NOT NULL UNIQUE, case_count INTEGER NOT NULL,
        delivery_status TEXT NOT NULL DEFAULT 'pending', receipt TEXT,
        failure_reason TEXT, attempts INTEGER NOT NULL DEFAULT 0
    );
CREATE TABLE IF NOT EXISTS export_cases (
        export_id TEXT NOT NULL REFERENCES exports(export_id),
        case_id TEXT NOT NULL UNIQUE REFERENCES cases(case_id),
        PRIMARY KEY(export_id,case_id)
    );
CREATE TABLE IF NOT EXISTS integration_attempts (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, entity_id TEXT NOT NULL,
        attempt INTEGER NOT NULL, outcome TEXT NOT NULL, detail TEXT,
        elapsed_ms REAL NOT NULL, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
