import re
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from app.models import Vacancy


HABR_RSS_URLS = [
    "https://career.habr.com/vacancies/rss?q=python&type=all",
    "https://career.habr.com/vacancies/rss?q=django&type=all",
]

STOP_WORDS = (
    "senior",
    "lead",
    "тимлид",
    "руководитель",
    "ведущий",
    "principal",
    "staff",
    "architect",
    "архитектор",
    "c++",
    "java ",
    "golang",
    "1с",
    "1c",
    "php",
    "юрист",
    "менеджер",
    "аналитик",
    "маркетолог",
    "дизайнер",
    "рекрутер",
    "qa",
    "тестировщик",
    "seo",
    "bim",
    "эконометр",
    "ml ",
    "ml-",
)


def is_title_acceptable(title: str) -> bool:
    low = title.lower()
    return not any(word in low for word in STOP_WORDS)


def _clean_html(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html or "", "html.parser")
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


async def fetch_habr_vacancies(limit: int = 20) -> list[Vacancy]:
    vacancies: list[Vacancy] = []
    seen_urls: set[str] = set()

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        for rss_url in HABR_RSS_URLS:
            try:
                resp = await client.get(
                    rss_url,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; JobHunterBot/1.0)"},
                )
                resp.raise_for_status()
                root = ET.fromstring(resp.text)
            except Exception as e:
                print(f"[Habr] Ошибка загрузки {rss_url}: {e}")
                continue

            for item in root.findall("./channel/item")[:limit]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                raw_desc = item.findtext("description") or ""
                author = (item.findtext("author") or "Хабр Карьера").strip()

                if not title or not link or link in seen_urls:
                    continue
                if not is_title_acceptable(title):
                    continue

                seen_urls.add(link)
                vac_id = link.rstrip("/").split("/")[-1]
                vacancies.append(
                    Vacancy(
                        external_id=f"habr_{vac_id}",
                        source="Хабр Карьера",
                        title=title,
                        company=author,
                        salary="См. в описании",
                        url=link,
                        description=_clean_html(raw_desc),
                    )
                )

    return vacancies