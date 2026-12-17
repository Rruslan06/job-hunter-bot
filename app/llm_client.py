import json
import re

from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole

from app.config import settings
from app.models import AnalysisResult, Vacancy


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
Ты — карьерный IT-ассистент разработчика. Твоя задача — оценить, подходит ли вакансия кандидату, и написать короткое живое сопроводительное письмо.

Профиль кандидата:
{CANDIDATE_PROFILE}

Правила оценки:
- Ставь низкую оценку (1–4) и is_relevant=false, если требуется: Senior/Lead, опыт строго 3–5+ лет, другой основной язык (Java, C#, Go, PHP, 1С, Ruby, C++), или чистый DevOps/QA без разработки на Python.
- Ставь 7–10 и is_relevant=true, если это Junior / Junior+ / Middle- Python (Django, DRF, FastAPI, боты, автоматизация, парсинг, SQL, Docker).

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

    @staticmethod
    def _clean_json(raw_text: str) -> str:
        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        return cleaned.strip()

    async def analyze_vacancy(self, vacancy: Vacancy) -> AnalysisResult:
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

        response = await self._client.achat(payload)
        raw_content = response.choices[0].message.content
        data = json.loads(self._clean_json(raw_content))

        return AnalysisResult(
            score=int(data.get("score", 0)),
            is_relevant=bool(data.get("is_relevant", False)),
            reason=str(data.get("reason", "")),
            cover_letter=str(data.get("cover_letter", "")),
        )