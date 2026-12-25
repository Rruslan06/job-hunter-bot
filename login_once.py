import asyncio
from playwright.async_api import async_playwright


AUTH_FILE = "auth_state.json"


async def main() -> None:
    async with async_playwright() as p:
        # Запускаем видимый браузер
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(locale="ru-RU")
        page = await context.new_page()

        await page.goto("https://hh.ru/account/login", wait_until="domcontentloaded")
        print("\n👉 1. Войди в свой аккаунт hh.ru в открывшемся окне браузера.")
        print("👉 2. (Опционально) Открой в новой вкладке career.habr.com и тоже войди.")
        await asyncio.to_thread(
            input,
            "👉 3. Когда убедишься, что вход выполнен, вернись в терминал и нажми ENTER... ",
        )

        await context.storage_state(path=AUTH_FILE)
        print(f"✅ Сессия сохранена в {AUTH_FILE}! Пароли нигде не сохранялись.")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main()) 