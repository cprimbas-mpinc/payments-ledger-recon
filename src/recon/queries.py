"""The matching logic, in plain SQL (DuckDB dialect).

Each statement builds one table so every intermediate step can be inspected and tested.
Tolerances come from the one-row `params` table rather than string formatting.
"""

SCHEMA = """
CREATE OR REPLACE TABLE proc_txn (
    txn_id VARCHAR, processor VARCHAR, batch_id VARCHAR, settle_date DATE,
    currency VARCHAR, gross_amount DECIMAL(18,2), fee_amount DECIMAL(18,2)
);
CREATE OR REPLACE TABLE gl_line (
    gl_id VARCHAR, processor VARCHAR, account VARCHAR, txn_ref VARCHAR,
    batch_ref VARCHAR, posting_date DATE, amount DECIMAL(18,2)
);
"""

# In-scope processor transactions for the period.
SRC = """
CREATE OR REPLACE TABLE src AS
SELECT p.*
FROM proc_txn p CROSS JOIN params k
WHERE p.settle_date BETWEEN k.period_start AND k.period_end
"""

# Clearing-account lines. rn > 1 marks a repeat posting of the same transaction reference,
# which is held out of matching and reported as a duplicate.
GL_CLEAR = """
CREATE OR REPLACE TABLE gl_clear AS
SELECT g.*,
       CASE WHEN g.txn_ref IS NULL THEN 1
            ELSE row_number() OVER (PARTITION BY g.txn_ref ORDER BY g.gl_id) END AS rn
FROM gl_line g
WHERE g.account = '1200-CLEARING'
"""

# Tier 1: exact join on transaction ID. The ID tie is trusted; the outcome says whether the
# amount and period also agree.
TIER1 = """
CREATE OR REPLACE TABLE t1 AS
SELECT s.txn_id,
       g.gl_id,
       g.amount - s.gross_amount AS variance,
       CASE WHEN g.posting_date > k.period_end THEN 'TIMING'
            WHEN g.amount = s.gross_amount THEN 'MATCHED'
            WHEN s.currency <> 'USD' AND abs(g.amount - s.gross_amount) <= k.fx_tol
                THEN 'FX_ROUNDING'
            ELSE 'AMOUNT_MISMATCH' END AS outcome
FROM src s
JOIN gl_clear g ON g.txn_ref = s.txn_id AND g.rn = 1
CROSS JOIN params k
"""

# Tier 2: what tier 1 left open, rolled up to batch/payout and compared with the ledger's
# batch-level posting within a total-amount tolerance.
TIER2 = """
CREATE OR REPLACE TABLE t2 AS
WITH open_batches AS (
    SELECT s.batch_id,
           s.processor,
           min(s.settle_date) AS settle_date,
           count(*) AS txn_count,
           sum(s.gross_amount) AS proc_total
    FROM src s
    WHERE s.txn_id NOT IN (SELECT txn_id FROM t1)
    GROUP BY s.batch_id, s.processor
)
SELECT b.*,
       g.gl_id,
       g.amount AS gl_total,
       g.amount - b.proc_total AS variance,
       CASE WHEN abs(g.amount - b.proc_total) <= k.batch_tol THEN 'MATCHED'
            ELSE 'AMOUNT_MISMATCH' END AS outcome
FROM open_batches b
JOIN gl_clear g ON g.batch_ref = b.batch_id AND g.txn_ref IS NULL
CROSS JOIN params k
"""

# Tier 3: fuzzy fallback for unreferenced ledger lines: same processor, same amount, dates
# within a window. Only mutual best candidates are accepted, so the match stays one-to-one.
TIER3 = """
CREATE OR REPLACE TABLE t3 AS
WITH candidates AS (
    SELECT s.txn_id,
           g.gl_id,
           abs(date_diff('day', s.settle_date, g.posting_date)) AS day_gap
    FROM src s
    JOIN gl_clear g
      ON g.processor = s.processor
     AND g.amount = s.gross_amount
     AND g.txn_ref IS NULL
     AND g.batch_ref IS NULL
    CROSS JOIN params k
    WHERE abs(date_diff('day', s.settle_date, g.posting_date)) <= k.fuzzy_days
      AND s.txn_id NOT IN (SELECT txn_id FROM t1)
      AND s.batch_id NOT IN (SELECT batch_id FROM t2)
),
ranked AS (
    SELECT *,
           row_number() OVER (PARTITION BY txn_id ORDER BY day_gap, gl_id) AS rank_for_txn,
           row_number() OVER (PARTITION BY gl_id ORDER BY day_gap, txn_id) AS rank_for_gl
    FROM candidates
)
SELECT txn_id, gl_id, day_gap
FROM ranked
WHERE rank_for_txn = 1 AND rank_for_gl = 1
"""

# One row per in-scope processor transaction with its final status. The completeness
# controls tie this table back to `src`.
DISPOSITION = """
CREATE OR REPLACE TABLE disposition AS
SELECT s.txn_id, s.processor, s.batch_id, s.settle_date, s.gross_amount,
       CASE WHEN t1.outcome = 'MATCHED' THEN 'MATCHED_EXACT'
            WHEN t1.outcome IS NOT NULL THEN t1.outcome
            WHEN t2.outcome = 'MATCHED' THEN 'MATCHED_BATCH'
            WHEN t2.outcome IS NOT NULL THEN 'AMOUNT_MISMATCH'
            WHEN t3.txn_id IS NOT NULL THEN 'MATCHED_FUZZY'
            ELSE 'MISSING_IN_LEDGER' END AS status,
       CASE WHEN t1.txn_id IS NOT NULL THEN 1
            WHEN t2.batch_id IS NOT NULL THEN 2
            WHEN t3.txn_id IS NOT NULL THEN 3 END AS tier
FROM src s
LEFT JOIN t1 ON t1.txn_id = s.txn_id
LEFT JOIN t2 ON t2.batch_id = s.batch_id AND t1.txn_id IS NULL
LEFT JOIN t3 ON t3.txn_id = s.txn_id
"""

# Every unmatched or disputed item, from either side, with a category and reason code.
BREAKS = """
CREATE OR REPLACE TABLE breaks AS
WITH b AS (
    SELECT 'PROCESSOR' AS side, d.txn_id AS item_id, d.processor, d.status AS category,
           CASE d.status WHEN 'TIMING' THEN 'R03_POSTED_AFTER_PERIOD_END'
                         WHEN 'FX_ROUNDING' THEN 'R07_FX_VARIANCE_WITHIN_TOLERANCE'
                         ELSE 'R04_TXN_AMOUNT_VARIANCE' END AS reason_code,
           CASE WHEN d.status = 'TIMING' THEN d.gross_amount ELSE abs(t1.variance) END AS amount,
           d.settle_date AS item_date
    FROM disposition d
    JOIN t1 ON t1.txn_id = d.txn_id
    WHERE t1.outcome <> 'MATCHED'
    UNION ALL
    SELECT 'PROCESSOR', d.txn_id, d.processor, 'MISSING_IN_LEDGER', 'R01_NO_LEDGER_POSTING',
           d.gross_amount, d.settle_date
    FROM disposition d
    WHERE d.status = 'MISSING_IN_LEDGER'
    UNION ALL
    SELECT 'PROCESSOR', t2.batch_id, t2.processor, 'AMOUNT_MISMATCH', 'R05_BATCH_TOTAL_VARIANCE',
           abs(t2.variance), t2.settle_date
    FROM t2
    WHERE t2.outcome <> 'MATCHED'
    UNION ALL
    SELECT 'LEDGER', g.gl_id, g.processor, 'DUPLICATE_IN_LEDGER', 'R06_REPEAT_POSTING_SAME_REF',
           g.amount, g.posting_date
    FROM gl_clear g
    WHERE g.rn > 1
    UNION ALL
    SELECT 'LEDGER', g.gl_id, g.processor, 'MISSING_AT_PROCESSOR', 'R02_NO_PROCESSOR_RECORD',
           g.amount, g.posting_date
    FROM gl_clear g CROSS JOIN params k
    WHERE g.rn = 1
      AND g.posting_date BETWEEN k.period_start AND k.period_end
      AND g.gl_id NOT IN (SELECT gl_id FROM t1)
      AND g.gl_id NOT IN (SELECT gl_id FROM t2)
      AND g.gl_id NOT IN (SELECT gl_id FROM t3)
    UNION ALL
    SELECT 'PROCESSOR', s.batch_id, s.processor, 'FEE_NOT_BOOKED', 'R08_NO_FEE_EXPENSE_POSTING',
           sum(s.fee_amount), min(s.settle_date)
    FROM src s
    WHERE s.batch_id NOT IN (
        SELECT batch_ref FROM gl_line WHERE account = '6100-FEES' AND batch_ref IS NOT NULL
    )
    GROUP BY s.batch_id, s.processor
    HAVING sum(s.fee_amount) > 0
)
SELECT b.*,
       date_diff('day', b.item_date, k.as_of) AS age_days,
       CASE WHEN date_diff('day', b.item_date, k.as_of) <= 7 THEN '0-7'
            WHEN date_diff('day', b.item_date, k.as_of) <= 15 THEN '8-15'
            WHEN date_diff('day', b.item_date, k.as_of) <= 30 THEN '16-30'
            ELSE '31+' END AS age_bucket
FROM b CROSS JOIN params k
ORDER BY b.category, b.item_id
"""

PIPELINE = (SRC, GL_CLEAR, TIER1, TIER2, TIER3, DISPOSITION, BREAKS)
