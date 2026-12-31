"""FTS5 index on transactions (payee, memo). Triggers must be re-created after any
migration that rebuilds the transactions table (SQLite batch mode drops them)."""

TRIGGERS = [
    "CREATE TRIGGER transactions_fts_ai AFTER INSERT ON transactions BEGIN INSERT INTO transactions_fts(rowid, payee, memo) VALUES (new.id, new.payee, coalesce(new.memo, '')); END",
    "CREATE TRIGGER transactions_fts_ad AFTER DELETE ON transactions BEGIN INSERT INTO transactions_fts(transactions_fts, rowid, payee, memo) VALUES ('delete', old.id, old.payee, coalesce(old.memo, '')); END",
    "CREATE TRIGGER transactions_fts_au AFTER UPDATE OF payee, memo ON transactions BEGIN INSERT INTO transactions_fts(transactions_fts, rowid, payee, memo) VALUES ('delete', old.id, old.payee, coalesce(old.memo, '')); INSERT INTO transactions_fts(rowid, payee, memo) VALUES (new.id, new.payee, coalesce(new.memo, '')); END",
]
DROP_TRIGGERS = [f"DROP TRIGGER IF EXISTS transactions_fts_{x}" for x in ("ai", "ad", "au")]


def restore(op) -> None:
    """Call at the end of any migration that touches the transactions table."""
    for sql in DROP_TRIGGERS + TRIGGERS:
        op.execute(sql)
    op.execute("INSERT INTO transactions_fts(transactions_fts) VALUES ('rebuild')")
