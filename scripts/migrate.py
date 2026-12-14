#!/usr/bin/env python3
"""Database migration runner.

Usage:
    uv run python scripts/migrate.py

Reads NEON_DATABASE_URL from environment or .env file.
Applies all *.sql files in src/averon/db/migrations/ in sorted order.
"""
import asyncio
import os
import sys
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent.parent / "src" / "averon" / "db" / "migrations"


async def run_migrations(database_url: str) -> None:
    import psycopg  # type: ignore[import]

    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not sql_files:
        print("No migration files found in", MIGRATIONS_DIR)
        sys.exit(1)

    print(f"Found {len(sql_files)} migration file(s).\n")

    async with await psycopg.AsyncConnection.connect(database_url, autocommit=False) as conn:
        for f in sql_files:
            print(f"  → {f.name} ...", end=" ", flush=True)
            sql = f.read_text(encoding="utf-8")
            await conn.execute(sql)
            await conn.commit()
            print("✓")

    print("\n✓ All migrations applied successfully.")


def _load_env_file() -> str | None:
    """Fallback: parse .env file line by line (no python-dotenv dependency)."""
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.exists():
        return None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("NEON_DATABASE_URL=") and not line.startswith("#"):
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            return value or None
    return None


def main() -> None:
    url = os.environ.get("NEON_DATABASE_URL") or _load_env_file()
    if not url:
        print("Error: NEON_DATABASE_URL is not set.\n")
        print("Set it in your environment or in the .env file:")
        print("  NEON_DATABASE_URL=postgresql://user:pass@host/dbname?sslmode=require")
        sys.exit(1)

    # Show host and database only — never the username or password
    sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
    from averon.logging_config import safe_db_label

    print("Averon — Database Migration Runner")
    print(f"Target: {safe_db_label(url)}\n")

    # Windows: psycopg3 async requires SelectorEventLoop (not the default ProactorEventLoop)
    if sys.platform == "win32":
        import selectors
        loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
        asyncio.set_event_loop(loop)
        loop.run_until_complete(run_migrations(url))
        loop.close()
    else:
        asyncio.run(run_migrations(url))


if __name__ == "__main__":
    main()
