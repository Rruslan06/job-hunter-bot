import aiosqlite


DB_PATH = "vacancies.db"


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_vacancies (
                external_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                score INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        await db.commit()


async def is_vacancy_seen(external_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM seen_vacancies WHERE external_id = ?",
            (external_id,),
        ) as cursor:
            return await cursor.fetchone() is not None


async def mark_vacancy_seen(
    external_id: str,
    source: str,
    title: str,
    url: str,
    score: int | None = None,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO seen_vacancies (external_id, source, title, url, score)
            VALUES (?, ?, ?, ?, ?)
            """,
            (external_id, source, title, url, score),
        )
        await db.commit()