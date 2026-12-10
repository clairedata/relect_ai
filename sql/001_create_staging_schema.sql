-- Script DDL de création de la base tampon Askia_QC_Staging (Microsoft SQL Server)
-- Conforme à Architecture_Cleaner.md (Section 4)

IF DB_ID('Askia_QC_Staging') IS NULL
BEGIN
    CREATE DATABASE [Askia_QC_Staging];
END
GO

USE [Askia_QC_Staging];
GO

IF OBJECT_ID('dbo.qc_batches', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.qc_batches (
        batch_id     INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        survey_id    INT               NOT NULL,
        survey_name  NVARCHAR(255)     NOT NULL,
        created_by   NVARCHAR(128)     NOT NULL,
        created_at   DATETIME2(3)      NOT NULL CONSTRAINT DF_qc_batches_created_at DEFAULT SYSUTCDATETIME(),
        status       VARCHAR(32)       NOT NULL CONSTRAINT CK_qc_batches_status
            CHECK (status IN ('EXTRACTING', 'ANALYZING_AI', 'READY_FOR_REVIEW', 'COMPLETED'))
    );
    CREATE INDEX IX_qc_batches_survey ON dbo.qc_batches (survey_id, created_at DESC);
END
GO

IF OBJECT_ID('dbo.qc_items', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.qc_items (
        item_id           BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        batch_id          INT                  NOT NULL,
        survey_id         INT                  NOT NULL,
        target_table      NVARCHAR(256)        NOT NULL,
        interview_id      INT                  NOT NULL,
        loop_iteration    INT                  NULL,
        question_shortcut NVARCHAR(128)        NOT NULL,
        question_label    NVARCHAR(1000)       NOT NULL CONSTRAINT DF_qc_items_label DEFAULT N'',
        max_length        INT                  NOT NULL CONSTRAINT DF_qc_items_maxlen DEFAULT 0,
        raw_text          NVARCHAR(MAX)        NOT NULL,
        raw_hash          VARBINARY(32)        NOT NULL,
        ai_status         VARCHAR(32)          NOT NULL CONSTRAINT DF_qc_items_ai_status DEFAULT 'PENDING'
            CONSTRAINT CK_qc_items_ai_status CHECK (ai_status IN ('PENDING', 'CLEAN', 'ORTHO_FIX', 'SEMANTIC_ANOMALY', 'SKIPPED')),
        ai_proposed_text  NVARCHAR(MAX)        NULL,
        ai_reason         NVARCHAR(500)        NULL,
        ai_confidence     FLOAT                NULL,
        human_final_text  NVARCHAR(MAX)        NULL,
        review_status     VARCHAR(32)          NOT NULL CONSTRAINT DF_qc_items_review_status DEFAULT 'UNREVIEWED'
            CONSTRAINT CK_qc_items_review_status CHECK (review_status IN ('UNREVIEWED', 'APPROVED', 'REJECTED', 'PUSHED', 'CONFLICT')),
        locked_by         NVARCHAR(128)        NULL,
        locked_until      DATETIME2(3)         NULL,
        reviewed_by       NVARCHAR(128)        NULL,
        reviewed_at       DATETIME2(3)         NULL,
        CONSTRAINT FK_qc_items_batch FOREIGN KEY (batch_id) REFERENCES dbo.qc_batches(batch_id)
    );
    CREATE INDEX IX_qc_items_batch_review ON dbo.qc_items (batch_id, review_status, ai_status);
    CREATE INDEX IX_qc_items_lock ON dbo.qc_items (locked_by, locked_until);
    CREATE INDEX IX_qc_items_hash ON dbo.qc_items (raw_hash);
    CREATE INDEX IX_qc_items_cell ON dbo.qc_items (survey_id, target_table, interview_id, question_shortcut);
END
GO

IF OBJECT_ID('dbo.qc_version_history', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.qc_version_history (
        version_id        BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        push_group_id     UNIQUEIDENTIFIER     NOT NULL,
        item_id           BIGINT               NOT NULL,
        survey_id         INT                  NOT NULL,
        target_table      NVARCHAR(256)        NOT NULL,
        interview_id      INT                  NOT NULL,
        loop_iteration    INT                  NULL,
        question_shortcut NVARCHAR(128)        NOT NULL,
        version_number    INT                  NOT NULL,
        previous_text     NVARCHAR(MAX)        NOT NULL,
        applied_text      NVARCHAR(MAX)        NOT NULL,
        action_type       VARCHAR(32)          NOT NULL
            CONSTRAINT CK_qc_history_action CHECK (action_type IN ('PUSH_CORRECTION', 'ROLLBACK')),
        applied_by        NVARCHAR(128)        NOT NULL,
        applied_at        DATETIME2(3)         NOT NULL CONSTRAINT DF_qc_history_applied_at DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_qc_history_item FOREIGN KEY (item_id) REFERENCES dbo.qc_items(item_id)
    );
    CREATE INDEX IX_qc_history_push_group ON dbo.qc_version_history (push_group_id);
    CREATE INDEX IX_qc_history_interview ON dbo.qc_version_history (survey_id, interview_id, applied_at DESC);
    CREATE INDEX IX_qc_history_cell ON dbo.qc_version_history (target_table, interview_id, loop_iteration, question_shortcut, version_number DESC);
END
GO

IF OBJECT_ID('dbo.qc_interview_reviews', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.qc_interview_reviews (
        review_id     BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        batch_id      INT                  NOT NULL,
        survey_id     INT                  NOT NULL,
        interview_id  INT                  NOT NULL,
        global_status VARCHAR(32)          NOT NULL CONSTRAINT DF_qc_interview_status DEFAULT 'OK'
            CONSTRAINT CK_qc_interview_status CHECK (global_status IN ('OK', 'WARNING', 'INCOHERENT')),
        summary       NVARCHAR(1000)       NOT NULL CONSTRAINT DF_qc_interview_summary DEFAULT N'',
        confidence    FLOAT                NULL,
        checked_at    DATETIME2(3)         NOT NULL CONSTRAINT DF_qc_interview_checked DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_qc_interview_batch FOREIGN KEY (batch_id) REFERENCES dbo.qc_batches(batch_id)
    );
    CREATE UNIQUE INDEX IX_qc_interview_reviews_batch ON dbo.qc_interview_reviews (batch_id, interview_id);
END
GO
