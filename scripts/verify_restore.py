import argparse
import sqlite3
from pathlib import Path


def table_counts(connection):
    tables = connection.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
          AND name NOT LIKE 'sqlite_%'
        ORDER BY name
    """).fetchall()

    counts = {}

    for (table_name,) in tables:
        safe_name = table_name.replace('"', '""')
        count = connection.execute(
            f'SELECT COUNT(*) FROM "{safe_name}"'
        ).fetchone()[0]

        counts[table_name] = count

    return counts


def verify_restore(source: Path, target: Path):
    if not source.is_file():
        raise FileNotFoundError(f"Backup not found: {source}")

    if target.exists():
        raise FileExistsError(
            f"Restore target already exists: {target}. "
            "Choose a new target path."
        )

    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        source_uri = source.resolve().as_uri() + "?mode=ro"

        with sqlite3.connect(source_uri, uri=True) as source_db:
            with sqlite3.connect(target) as target_db:
                source_db.backup(target_db)

        with sqlite3.connect(source_uri, uri=True) as source_db:
            with sqlite3.connect(target) as restored_db:

                integrity = restored_db.execute(
                    "PRAGMA integrity_check;"
                ).fetchone()[0]

                if integrity != "ok":
                    raise RuntimeError(
                        f"Restored database integrity failed: {integrity}"
                    )

                foreign_key_errors = restored_db.execute(
                    "PRAGMA foreign_key_check;"
                ).fetchall()

                if foreign_key_errors:
                    raise RuntimeError(
                        f"Foreign key violations: {foreign_key_errors}"
                    )

                original_counts = table_counts(source_db)
                restored_counts = table_counts(restored_db)

                if original_counts != restored_counts:
                    raise RuntimeError(
                        "Restored table counts do not match the backup.\n"
                        f"Backup: {original_counts}\n"
                        f"Restored: {restored_counts}"
                    )

        print("RESTORE TEST PASSED")
        print(f"Restored database: {target}")
        print(f"Restored size: {target.stat().st_size} bytes")
        print("Integrity check: ok")
        print("Foreign key check: ok")
        print("Table names and record counts: matched")

        for table, count in original_counts.items():
            print(f"{table}: {count}")

    except Exception:
        if target.exists():
            target.unlink()
        raise


def main():
    parser = argparse.ArgumentParser(
        description="Restore a SQLite backup to a separate file and verify it."
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)

    args = parser.parse_args()

    verify_restore(args.source, args.target)


if __name__ == "__main__":
    main()
