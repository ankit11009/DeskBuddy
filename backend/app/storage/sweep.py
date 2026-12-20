import asyncio
from uuid import UUID

from app.core.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.documents.service import purge_unreferenced
from app.storage.local import LocalStorage


async def main() -> None:
    settings = get_settings()
    storage = LocalStorage(settings.document_storage_path)
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    removed = 0
    try:
        if storage.root.is_dir():
            for entry in storage.root.iterdir():
                try:
                    key = UUID(hex=entry.name)
                except ValueError:
                    continue
                if entry.name != key.hex or not entry.is_file():
                    continue
                async with sessions.begin() as db:
                    removed += await purge_unreferenced(db, storage, key)
    finally:
        await engine.dispose()
    print(f"Removed {removed} unreferenced files.")


if __name__ == "__main__":
    asyncio.run(main())
