# python - <<'PY'
import sqlite3

database = "aledoc.db"

conn = sqlite3.connect(database)
cursor = conn.cursor()

print("\n=== DATABASE TABLES ===")

cursor.execute("""
    SELECT name
    FROM sqlite_master
    WHERE type = 'table'
    AND name NOT LIKE 'sqlite_%'
""")

tables = cursor.fetchall()

for (table,) in tables:
    print(f"\nTable: {table}")

    cursor.execute(f'PRAGMA table_info("{table}")')
    columns = cursor.fetchall()

    for column in columns:
        print(f"  Column: {column[1]} | Type: {column[2]} | Required: {bool(column[3])} | Primary key: {bool(column[5])}")

    cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
    print(f"  Number of rows: {cursor.fetchone()[0]}")

conn.close()

print("\n=== DATABASE INSPECTION COMPLETE ===")
# PY
