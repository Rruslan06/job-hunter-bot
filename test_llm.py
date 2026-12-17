import asyncio
from app.llm_client import GigaChatAnalyzer
from app.models import Vacancy


async def main():
    analyzer = GigaChatAnalyzer()
    test_vac = Vacancy(
        external_id="test_1",
        source="habr",
        title="Junior Python Backend Developer (Django)",
        company="TestCorp",
        salary="80 000 ₽",
        url="https://example.com",
        description="Ищем разработчика на Python, Django, DRF, PostgreSQL, Docker, Git. Удалённо.",
    )
    res = await analyzer.analyze_vacancy(test_vac)
    print(res)


if __name__ == "__main__":
    asyncio.run(main())