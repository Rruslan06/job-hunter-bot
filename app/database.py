import aiosqlite

from app.models import AnalysisResult, StoredVacancy, Vacancy

from pathlib import Path
from app.config import settings


DB_PATH = str(Path(settings.data_dir) / "vacancies.db")


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_vacancies (
                external_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT NOT NULL DEFAULT '',
                salary TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                score INTEGER NOT NULL DEFAULT 0,
                reason TEXT NOT NULL DEFAULT '',
                cover_letter TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new',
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
    score: int = 0,
    status: str = "rejected",
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO seen_vacancies (external_id, source, title, url, score, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (external_id, source, title, url, score, status),
        )
        await db.commit()


async def save_analyzed_vacancy(vac: Vacancy, analysis: AnalysisResult) -> None:
    status = "new" if (analysis.is_relevant and analysis.score >= 6) else "rejected"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO seen_vacancies (
                external_id, source, title, company, salary, url,
                description, score, reason, cover_letter, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                vac.external_id,
                vac.source,
                vac.title,
                vac.company,
                vac.salary,
                vac.url,
                vac.description,
                analysis.score,
                analysis.reason,
                analysis.cover_letter,
                status,
            ),
        )
        await db.commit()


async def get_active_vacancies() -> list[StoredVacancy]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT external_id, source, title, company, salary, url,
                   description, score, reason, cover_letter, status
            FROM seen_vacancies
            WHERE status = 'new' AND score >= 6
            ORDER BY score DESC, created_at DESC
            """
        ) as cur:
            rows = await cur.fetchall()
            return [StoredVacancy(**dict(row)) for row in rows]


async def get_applied_vacancies() -> list[StoredVacancy]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT external_id, source, title, company, salary, url,
                   description, score, reason, cover_letter, status
            FROM seen_vacancies
            WHERE status = 'applied'
            ORDER BY created_at DESC
            """
        ) as cur:
            rows = await cur.fetchall()
            return [StoredVacancy(**dict(row)) for row in rows]


async def upsert_applied_from_hh(
    external_id: str,
    title: str,
    company: str,
    url: str,
    hh_status: str,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO seen_vacancies (
                external_id, source, title, company, salary, url,
                description, score, reason, cover_letter, status
            )
            VALUES (?, 'hh.ru', ?, ?, '', ?, '', 0, ?, '', 'applied')
            ON CONFLICT(external_id) DO UPDATE SET
                status = 'applied',
                reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE seen_vacancies.reason END
            """,
            (external_id, title, company, url, hh_status),
        )
        await db.commit()


async def update_vacancy_status(external_id: str, status: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE seen_vacancies SET status = ? WHERE external_id = ?",
            (status, external_id),
        )
        await db.commit()


async def update_cover_letter(external_id: str, cover_letter: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE seen_vacancies SET cover_letter = ? WHERE external_id = ?",
            (cover_letter, external_id),
        )
        await db.commit()


async def get_stats() -> tuple[int, int, int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM seen_vacancies") as cur:
            total = (await cur.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM seen_vacancies WHERE status = 'new' AND score >= 6") as cur:
            active = (await cur.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM seen_vacancies WHERE status = 'applied'") as cur:
            applied = (await cur.fetchone())[0]
    return total, active, applied