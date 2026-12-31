import pytest

from datasentinel.sqlguard import MAX_ROWS, UnsafeSQL, validate_readonly


@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "select source_system, count(*) from orders group by 1;",
    "WITH a AS (SELECT 1 x) SELECT * FROM a",
    "SELECT 'drop table x' AS s",            # keywords inside string literals are fine
    "SELECT 1 -- ; drop table orders",       # ...and inside comments
])
def test_accepts_readonly(sql):
    out = validate_readonly(sql)
    assert out.startswith("SELECT * FROM (") and out.endswith(f"LIMIT {MAX_ROWS}")


@pytest.mark.parametrize("sql", [
    "", "   ",
    "DROP TABLE orders",
    "DELETE FROM orders",
    "INSERT INTO orders VALUES (1)",
    "SELECT 1; DROP TABLE orders",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_parquet('s3://bucket/x.parquet')",
    "COPY orders TO 'x.csv'",
    "ATTACH 'other.db'",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "WITH x AS (SELECT 1) DELETE FROM orders",
])
def test_rejects_unsafe(sql):
    with pytest.raises(UnsafeSQL):
        validate_readonly(sql)
