import asyncio
import logging
import re
from pathlib import Path

from playwright.async_api import Route, async_playwright

from app.database import is_vacancy_seen, mark_vacancy_seen, upsert_applied_from_hh
from app.models import Vacancy
from app.scrapers.habr import is_title_acceptable

from app.config import settings

AUTH_FILE = Path(settings.data_dir) / "auth_state.json"

logger = logging.getLogger(__name__)

HH_SEARCH_URLS = [
    # Удалёнка по РФ: Python / Django в названии вакансии
    "https://hh.ru/search/vacancy?text=Python+OR+Django&search_field=name&schedule=remote&search_period=1&order_by=publication_time",
    # Москва (area=1): Python / Django в названии вакансии
    "https://hh.ru/search/vacancy?text=Python+OR+Django&search_field=name&area=1&search_period=1&order_by=publication_time",
]

BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}


async def _abort_heavy_resources(route: Route) -> None:
    if route.request.resource_type in BLOCKED_RESOURCE_TYPES:
        await route.abort()
    else:
        await route.continue_()


async def fetch_hh_vacancies(max_new_per_run: int = 6) -> list[Vacancy]:
    vacancies: list[Vacancy] = []
    seen_ids_in_run: set[str] = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )

        context_kwargs: dict = {
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "locale": "ru-RU",
        }
        if AUTH_FILE.exists():
            context_kwargs["storage_state"] = str(AUTH_FILE)
            logger.info("[HH] Использую авторизованную сессию из %s", AUTH_FILE)

        context = await browser.new_context(**context_kwargs)
        await context.route("**/*", _abort_heavy_resources)
        page = await context.new_page()

        candidates: list[dict] = []

        for search_url in HH_SEARCH_URLS:
            try:
                logger.info("[HH] Загружаю поиск: %s", search_url)
                await page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
                await asyncio.sleep(1.5)

                cards = await page.query_selector_all('[data-qa="vacancy-serp__vacancy"]')
                logger.info("[HH] Найдено карточек в выдаче: %d", len(cards))

                for card in cards[:15]:
                    title_el = await card.query_selector('a[data-qa="serp-item__title"]')
                    if not title_el:
                        continue

                    title = (await title_el.inner_text()).strip()
                    href = await title_el.get_attribute("href") or ""
                    match = re.search(r"/vacancy/(\d+)", href)
                    if not match:
                        continue

                    vac_id = match.group(1)
                    ext_id = f"hh_{vac_id}"
                    clean_url = f"https://hh.ru/vacancy/{vac_id}"

                    if ext_id in seen_ids_in_run or await is_vacancy_seen(ext_id):
                        continue

                    seen_ids_in_run.add(ext_id)

                    if not is_title_acceptable(title):
                        await mark_vacancy_seen(ext_id, "hh.ru", title, clean_url, score=0)
                        continue

                    comp_el = await card.query_selector('[data-qa="vacancy-serp__vacancy-employer"]')
                    sal_el = await card.query_selector('[data-qa="vacancy-serp__vacancy-compensation"]')
                    company = (await comp_el.inner_text()).strip() if comp_el else "Компания не указана"
                    salary = (await sal_el.inner_text()).strip() if sal_el else "Не указана"

                    candidates.append(
                        {
                            "external_id": ext_id,
                            "title": title,
                            "company": re.sub(r"\s+", " ", company),
                            "salary": re.sub(r"\s+", " ", salary),
                            "url": clean_url,
                        }
                    )
            except Exception as e:
                logger.warning("[HH] Ошибка при обходе поиска: %s", e)

        logger.info("[HH] Новых подходящих по заголовку: %d (берём до %d)", len(candidates), max_new_per_run)

        for item in candidates[:max_new_per_run]:
            try:
                logger.info("[HH] Открываю: %s", item["url"])
                await page.goto(item["url"], wait_until="domcontentloaded", timeout=15000)
                await page.wait_for_selector('[data-qa="vacancy-description"]', timeout=8000)

                if AUTH_FILE.exists():
                    already_applied = await page.locator(
                        "text=/Вы откликнулись|Отклик отправлен/i"
                    ).count()
                    if already_applied > 0:
                        logger.info("[HH] Ты уже откликался на %s — пропускаю.", item["url"])
                        await mark_vacancy_seen(
                            item["external_id"],
                            "hh.ru",
                            item["title"],
                            item["url"],
                            score=8,
                            status="applied",
                        )
                        continue

                desc_el = await page.query_selector('[data-qa="vacancy-description"]')
                desc = (await desc_el.inner_text()).strip() if desc_el else ""
                if not desc:
                    continue

                vacancies.append(
                    Vacancy(
                        external_id=item["external_id"],
                        source="hh.ru",
                        title=item["title"],
                        company=item["company"],
                        salary=item["salary"],
                        url=item["url"],
                        description=re.sub(r"\s+", " ", desc),
                    )
                )
                await asyncio.sleep(1.0)
            except Exception as e:
                logger.warning("[HH] Не удалось открыть %s: %s", item["url"], e)

        await browser.close()

    return vacancies



async def fetch_my_hh_negotiations(limit: int = 20) -> tuple[bool, list[dict]]:
    """Читает реальные отклики из кабинета hh.ru/applicant/negotiations."""
    if not AUTH_FILE.exists():
        return False, []

    results: list[dict] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        context = await browser.new_context(
            storage_state=str(AUTH_FILE),
            locale="ru-RU",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        await context.route("**/*", _abort_heavy_resources)
        page = await context.new_page()

        try:
            await page.goto(
                "https://hh.ru/applicant/negotiations",
                wait_until="domcontentloaded",
                timeout=25000,
            )
            try:
                await page.wait_for_selector('a[href*="/vacancy/"]', timeout=10000)
            except Exception:
                pass

            logger.info("[HH Sync] URL=%s | Title=%s", page.url, await page.title())

            if "account/login" in page.url:
                return False, []

            items = await page.evaluate(
                """() => {
                    const links = document.querySelectorAll('a[href*="/vacancy/"]');
                    const seen = new Set();
                    const out = [];
                    for (const link of links) {
                        const href = link.getAttribute('href') || '';
                        const m = href.match(/\\/vacancy\\/(\\d+)/);
                        if (!m || seen.has(m[1])) continue;
                        const title = (link.innerText || '').trim();
                        if (!title) continue;
                        const card = link.closest('[data-qa*="negotiation"], [data-qa*="item"], tr, li') || link.parentElement?.parentElement;
                        if (!card) continue;
                        seen.add(m[1]);
                        const compEl = card.querySelector('[data-qa*="company"], [data-qa*="employer"]');
                        const statEl = card.querySelector('[data-qa*="status"]');
                        const company = compEl ? compEl.innerText.trim() : '';
                        let status = statEl ? statEl.innerText.trim() : '';
                        if (!status) {
                            const raw = (card.innerText || '');
                            const stMatch = raw.match(/(Приглашение|Отказ|Просмотрен|Не просмотрен|Резюме доставлено|Собеседование)/i);
                            if (stMatch) status = stMatch[1];
                        }
                        out.push({ id: m[1], title, company, status });
                    }
                    return out;
                }"""
            )
            logger.info("[HH Sync] Найдено откликов на странице: %d", len(items))

            for item in items[:limit]:
                clean_url = f"https://hh.ru/vacancy/{item['id']}"
                title = re.sub(r"\s+", " ", item["title"])
                company = re.sub(r"\s+", " ", item["company"])
                hh_status = re.sub(r"\s+", " ", item["status"]) or "Отправлено"

                await upsert_applied_from_hh(
                    external_id=f"hh_{item['id']}",
                    title=title,
                    company=company,
                    url=clean_url,
                    hh_status=f"Статус hh.ru: {hh_status}",
                )
                results.append(
                    {
                        "title": title,
                        "company": company,
                        "status": hh_status,
                        "url": clean_url,
                    }
                )
        except Exception as e:
            logger.error("[HH] Ошибка чтения откликов: %s", e)
        finally:
            await browser.close()

    return True, results


async def apply_to_hh_vacancy(url: str, cover_letter: str) -> tuple[bool, str]:
    """Отправляет реальный отклик на hh.ru через Playwright, если нет обязательной анкеты."""
    if not AUTH_FILE.exists():
        return False, "Не найден файл сессии auth_state.json. Запусти login_once.py."

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        context = await browser.new_context(
            storage_state=str(AUTH_FILE),
            locale="ru-RU",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        await context.route("**/*", _abort_heavy_resources)
        page = await context.new_page()

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(1.5)

            if "account/login" in page.url:
                return False, "Сессия hh.ru устарела. Перезапусти login_once.py."

            already = await page.locator("text=/Вы откликнулись|Отклик отправлен/i").count()
            if already > 0:
                return True, "Ты уже откликался на эту вакансию на hh.ru (помечено в базе)."

            resp_btn = page.locator('[data-qa="vacancy-response-link-top"]').first
            if await resp_btn.count() == 0:
                return False, "Кнопка «Откликнуться» не найдена — открой вакансию на сайте."

            await resp_btn.click()
            await asyncio.sleep(2)

            # Проверяем, не перекинуло ли на обязательный опросник / тест
            has_questions = await page.locator(
                '[data-qa="task-body"], [data-qa="vacancy-response-question"]'
            ).count()
            if has_questions > 0:
                return (
                    False,
                    "У вакансии есть обязательные вопросы/анкета от работодателя. Открой сайт и отправь отклик вручную!",
                )

            # Пробуем раскрыть поле сопроводительного письма, если оно скрыто под кнопкой
            letter_toggle = page.locator('[data-qa="vacancy-response-letter-toggle"]').first
            if await letter_toggle.count() > 0 and await letter_toggle.is_visible():
                await letter_toggle.click()
                await asyncio.sleep(0.5)

            letter_input = page.locator(
                '[data-qa="vacancy-response-popup-form-letter-input"], textarea[name="text"]'
            ).first
            if await letter_input.count() > 0 and cover_letter:
                await letter_input.fill(cover_letter)

            submit_btn = page.locator(
                '[data-qa="vacancy-response-submit-popup"], button[data-qa="vacancy-response-letter-submit"]'
            ).first
            if await submit_btn.count() == 0:
                return False, "Не удалось найти кнопку подтверждения отклика — отправь вручную по ссылке."

            await submit_btn.click()
            await asyncio.sleep(2.5)

            sent_ok = await page.locator("text=/Вы откликнулись|Отклик отправлен/i").count()
            if sent_ok > 0 or "negotiations" in page.url:
                return True, "🚀 Отклик с сопроводительным успешно отправлен на hh.ru!"

            return False, "Отклик не подтвердился (возможно, hh.ru запросил выбор резюме или тест) — проверь по ссылке."
        except Exception as e:
            logger.error("[HH] Ошибка при авто-отклике %s: %s", url, e)
            return False, f"Ошибка при отклике: {e}"
        finally:
            await browser.close()