import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = PROJECT_ROOT / "aledoc_v2.db"
BACKUP_DIR = PROJECT_ROOT / "local_backups"


def create_backup(source: Path, backup_dir: Path) -> Path:
    if not source.is_file():
        raise FileNotFoundError(f"Database not found: {source}")

    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"aledoc_backup_{timestamp}.db"

    if backup_path.exists():
        raise FileExistsError(f"Backup already exists: {backup_path}")

    source_uri = source.resolve().as_uri() + "?mode=rw"

    try:
        with sqlite3.connect(source_uri, uri=True) as source_db:
            with sqlite3.connect(backup_path) as backup_db:
                source_db.backup(backup_db)

        with sqlite3.connect(backup_path) as backup_db:
            result = backup_db.execute(
                "PRAGMA integrity_check;"
            ).fetchone()[0]

            if result != "ok":
                raise RuntimeError(
                    f"Backup integrity check failed: {result}"
                )

        if backup_path.stat().st_size == 0:
            raise RuntimeError("Backup file is empty.")

        return backup_path

    except Exception:
        if backup_path.exists():
            backup_path.unlink()
        raise


def main():
    parser = argparse.ArgumentParser(
        description="Create and verify an AleDoc SQLite backup."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help="SQLite database to back up.",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=BACKUP_DIR,
        help="Directory for backup files.",
    )
    args = parser.parse_args()

    backup_path = create_backup(args.source, args.backup_dir)

    print("Backup completed successfully.")
    print(f"Backup file: {backup_path}")
    print(f"Backup size: {backup_path.stat().st_size} bytes")
    print("Integrity check: ok")


if __name__ == "__main__":
    main()
