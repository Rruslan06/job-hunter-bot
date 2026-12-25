import json
import logging
import re

from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole

from app.config import settings
from app.models import AnalysisResult, StoredVacancy, Vacancy

import asyncio

logger = logging.getLogger(__name__)

CANDIDATE_PROFILE = """
Имя: Руслан, 22 года. Студент 1 курса магистратуры ТвГУ («Системный анализ»).
Профиль: Python Backend-разработчик (Junior / Junior+).
Опыт:
1. Salt & Pepper (стажировка в команде по git-flow под руководством ментора):
   - Стек: Python 3.13, Django, Django REST Framework, PostgreSQL, Redis, Celery, Django Channels (WebSocket), Daphne.
   - Архитектура: тонкие APIView, Service Objects, django-fsm (машина состояний), Swagger/OpenAPI (drf-spectacular).
   - БД: оптимизация ORM-запросов, решение N+1 (select_related, annotate + distinct).
   - Авторизация и медиа: JWT (simplejwt), OAuth 2.0 Яндекс, Pillow + pillow-heif.
   - Безопасность и тесты: защита от Stored XSS и IDOR, 50+ интеграционных тестов (TestCase, factory-boy, mock).
   - Инфраструктура: Docker, Docker Compose (5 контейнеров), Nginx (HTTP/WS), SSL Let's Encrypt на Linux VPS.
2. Преподаватель программирования (Python, алгоритмы) в колледже.
Ссылка на GitHub: https://github.com/Rruslan06/snp-photocontest
Telegram: @rusik_jun
Формат: удалёнка или гибрид (Москва/Тверь). Ожидание по ЗП от 75 000 руб.
"""

SYSTEM_PROMPT = f"""
Ты — карьерный IT-ассистент разработчика. Оцени, подходит ли вакансия кандидату, и напиши короткое живое сопроводительное письмо.

Профиль кандидата:
{CANDIDATE_PROFILE}

Правила оценки (используй всю шкалу честно, не ставь всем 8!):
- 9–10 баллов (is_relevant=true): Junior / Junior+ Python Backend (Django, DRF, FastAPI), удалёнка или Москва/Тверь. Почти полное совпадение по стеку.
- 7–8 баллов (is_relevant=true): Python-разработка со смежным стеком (боты, парсинг, автоматизация, Data Engineering, Fullstack) ИЛИ Middle- без жёсткого требования 3+ лет опыта.
- 5–6 баллов (is_relevant=true, если 6): Есть Python, но просят 2–3+ года опыта, либо много незнакомых технологий (Go, Airflow, Spark, Vue/React).
- 1–4 балла (is_relevant=false): Senior/Lead, строго 3–6+ лет, либо основной язык другой (Java, C#, PHP, 1С, Go, C++), либо не-разработка.

Отвечай СТРОГО валидным JSON без лишнего текста вокруг:
{{
  "score": <целое число от 1 до 10>,
  "is_relevant": <true или false>,
  "reason": "<1-2 коротких предложения: почему подходит или что не совпадает>",
  "cover_letter": "<короткое живое сопроводительное письмо на 4-6 строк именно под требования этой вакансии, со ссылкой на GitHub https://github.com/Rruslan06/snp-photocontest и @rusik_jun. Если is_relevant=false, оставь пустую строку>"
}}
"""


class GigaChatAnalyzer:
    def __init__(self) -> None:
        self._client = GigaChat(
            credentials=settings.gigachat_credentials,
            scope=settings.gigachat_scope,
            model=settings.gigachat_model,
            verify_ssl_certs=settings.gigachat_verify_ssl,
        )
        self._lock = asyncio.Lock()

    @staticmethod
    def _clean_json(raw_text: str) -> str:
        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        return cleaned.strip()

    async def _chat_with_retry(self, payload: Chat, retries: int = 3) -> str:
        async with self._lock:
            for attempt in range(retries):
                try:
                    response = await self._client.achat(payload)
                    return response.choices[0].message.content
                except Exception as e:
                    if "429" in str(e) and attempt < retries - 1:
                        wait_sec = 2 * (attempt + 1)
                        logger.warning("GigaChat 429 (1 поток), жду %d сек...", wait_sec)
                        await asyncio.sleep(wait_sec)
                        continue
                    raise
        raise RuntimeError("Не удалось получить ответ от GigaChat")

    async def analyze_vacancy(self, vacancy: Vacancy) -> AnalysisResult:
        logger.info("Запрос в LLM (%s) для: %s", settings.gigachat_model, vacancy.title)
        user_prompt = (
            f"Вакансия: {vacancy.title}\n"
            f"Компания: {vacancy.company}\n"
            f"Зарплата: {vacancy.salary}\n"
            f"Описание:\n{vacancy.description[:3500]}"
        )
        payload = Chat(
            messages=[
                Messages(role=MessagesRole.SYSTEM, content=SYSTEM_PROMPT),
                Messages(role=MessagesRole.USER, content=user_prompt),
            ],
            temperature=0.2,
        )
        raw_content = await self._chat_with_retry(payload)
        data = json.loads(self._clean_json(raw_content))
        return AnalysisResult(
            score=int(data.get("score", 0)),
            is_relevant=bool(data.get("is_relevant", False)),
            reason=str(data.get("reason", "")),
            cover_letter=str(data.get("cover_letter", "")),
        )

    async def regenerate_cover_letter(self, vacancy: StoredVacancy) -> str:
        logger.info("Перегенерация письма в LLM (%s) для: %s", settings.gigachat_model, vacancy.title)
        prompt = (
            f"Профиль кандидата:\n{CANDIDATE_PROFILE}\n\n"
            f"Вакансия: {vacancy.title} ({vacancy.company})\n"
            f"Описание:\n{vacancy.description[:3000]}\n\n"
            "Напиши ДРУГОЙ вариант живого, уверенного и нешаблонного сопроводительного письма (4–6 строк) "
            "от первого лица. Обязательно укажи ссылку https://github.com/Rruslan06/snp-photocontest и @rusik_jun. "
            "Верни ТОЛЬКО текст самого письма без кавычек и лишних комментариев."
        )
        payload = Chat(
            messages=[Messages(role=MessagesRole.USER, content=prompt)],
            temperature=0.65,
        )
        return (await self._chat_with_retry(payload)).strip()