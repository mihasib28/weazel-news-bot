"""Create the Supabase PostgreSQL schema without starting the bot."""
import asyncio
import os

from dotenv import load_dotenv

from weazel.database import Database


async def main() -> None:
    load_dotenv()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is missing from .env")
    db = Database(database_url)
    await db.connect()
    await db.close()
    print("Supabase database schema is ready.")


if __name__ == "__main__":
    asyncio.run(main())
