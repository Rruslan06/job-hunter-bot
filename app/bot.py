import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from app.config import settings
from app.database import (
    get_active_vacancies,
    get_applied_vacancies,
    get_stats,
    is_vacancy_seen,
    save_analyzed_vacancy,
    update_cover_letter,
    update_vacancy_status,
)
from app.llm_client import GigaChatAnalyzer
from app.models import StoredVacancy
from app.scrapers.habr import fetch_habr_vacancies
from app.scrapers.hh import (
    apply_to_hh_vacancy,
    fetch_hh_vacancies,
    fetch_my_hh_negotiations,
)


logger = logging.getLogger(__name__)
router = Router()

router.message.filter(F.from_user.id == settings.admin_chat_id)
router.callback_query.filter(F.from_user.id == settings.admin_chat_id)

MENU_BUTTONS = {
    "📋 Лента вакансий",
    "🔍 Сканировать сейчас",
    "✅ Мои отклики",
    "📊 Статистика",
}

MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📋 Лента вакансий"), KeyboardButton(text="🔍 Сканировать сейчас")],
        [KeyboardButton(text="✅ Мои отклики"), KeyboardButton(text="📊 Статистика")],
    ],
    resize_keyboard=True,
)


class EditLetterState(StatesGroup):
    waiting_for_text = State()


class VacCB(CallbackData, prefix="vac"):
    action: str  # "open" | "nav" | "view" | "status" | "regen" | "edit" | "apply_hh" | "sync_hh"
    index: int = 0
    mode: str = "card"


def _score_badge(score: int) -> str:
    if score >= 9:
        return f"🔥 <b>{score}/10</b> (Топ!)"
    if score >= 7:
        return f"⚡ <b>{score}/10</b>"
    return f"🟡 <b>{score}/10</b>"


def _render_vacancy(vac: StoredVacancy, index: int, total: int, mode: str) -> tuple[str, InlineKeyboardMarkup]:
    title = html.escape(vac.title)
    company = html.escape(vac.company)
    salary = html.escape(vac.salary)
    source = html.escape(vac.source)
    badge = _score_badge(vac.score)

    header = (
        f"{badge}  •  <b>{source}</b>  •  <code>{index + 1}/{total}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💼 <b>{title}</b>\n"
        f"🏢 {company}\n"
        f"💰 {salary}\n\n"
    )

    if mode == "desc":
        short_desc = vac.description[:2800] + ("..." if len(vac.description) > 2800 else "")
        body = f"📄 <b>Описание вакансии:</b>\n<blockquote expandable>{html.escape(short_desc)}</blockquote>"
        extra_rows = [
            [
                InlineKeyboardButton(text="🔙 Карточка", callback_data=VacCB(action="view", index=index, mode="card").pack()),
                InlineKeyboardButton(text="✉️ Письмо", callback_data=VacCB(action="view", index=index, mode="letter").pack()),
            ]
        ]
    elif mode == "letter":
        body = (
            f"✉️ <b>Письмо (тапни по тексту, чтобы скопировать):</b>\n"
            f"<pre>{html.escape(vac.cover_letter)}</pre>"
        )
        extra_rows = [
            [
                InlineKeyboardButton(text="🔙 Карточка", callback_data=VacCB(action="view", index=index, mode="card").pack()),
                InlineKeyboardButton(text="📄 Описание", callback_data=VacCB(action="view", index=index, mode="desc").pack()),
            ],
            [
                InlineKeyboardButton(text="🔄 Новое письмо", callback_data=VacCB(action="regen", index=index, mode="letter").pack()),
                InlineKeyboardButton(text="✏️ Редактировать", callback_data=VacCB(action="edit", index=index, mode="letter").pack()),
            ],
        ]
    else:
        body = f"🤖 <b>Вердикт ИИ:</b>\n<blockquote>{html.escape(vac.reason)}</blockquote>"
        extra_rows = [
            [
                InlineKeyboardButton(text="📄 Описание", callback_data=VacCB(action="view", index=index, mode="desc").pack()),
                InlineKeyboardButton(text="✉️ Письмо", callback_data=VacCB(action="view", index=index, mode="letter").pack()),
            ]
        ]

    prev_idx = (index - 1) % total
    next_idx = (index + 1) % total
    nav_row = [
        InlineKeyboardButton(text="⬅️", callback_data=VacCB(action="nav", index=prev_idx, mode="card").pack()),
        InlineKeyboardButton(text=f"{index + 1} / {total}", callback_data=VacCB(action="nav", index=index, mode=mode).pack()),
        InlineKeyboardButton(text="➡️", callback_data=VacCB(action="nav", index=next_idx, mode="card").pack()),
    ]

    # Разбиваем действия по 2 кнопки в ряд, чтобы на телефоне текст не обрезался
    site_row = [InlineKeyboardButton(text="🔗 Открыть на сайте", url=vac.url)]
    if vac.source == "hh.ru":
        site_row.append(
            InlineKeyboardButton(text="🚀 Откликнуться (hh)", callback_data=VacCB(action="apply_hh", index=index, mode=mode).pack())
        )

    mark_row = [
        InlineKeyboardButton(text="✅ Отметить отклик", callback_data=VacCB(action="status", index=index, mode="applied").pack()),
        InlineKeyboardButton(text="❌ Скрыть", callback_data=VacCB(action="status", index=index, mode="skipped").pack()),
    ]

    kb = InlineKeyboardMarkup(inline_keyboard=[nav_row, *extra_rows, site_row, mark_row])
    return header + body, kb


async def _safe_delete(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except TelegramBadRequest:
        pass


async def scan_and_notify(bot: Bot, analyzer: GigaChatAnalyzer, notify_empty: bool = False) -> None:
    logger.info("Начинаю сбор вакансий с Хабр Карьеры и hh.ru...")
    habr_list = await fetch_habr_vacancies()
    hh_list = await fetch_hh_vacancies()
    all_vacancies = habr_list + hh_list
    logger.info("Собрано кандидатов: Habr=%d, HH=%d", len(habr_list), len(hh_list))

    new_relevant = 0
    checked_count = 0

    for vac in all_vacancies:
        if await is_vacancy_seen(vac.external_id):
            continue

        checked_count += 1
        try:
            analysis = await analyzer.analyze_vacancy(vac)
        except Exception as e:
            logger.error("Ошибка LLM для %s: %s", vac.url, e)
            continue

        await save_analyzed_vacancy(vac, analysis)
        if analysis.is_relevant and analysis.score >= 6:
            new_relevant += 1

    active = await get_active_vacancies()

    if new_relevant > 0 or notify_empty:
        text = (
            f"✅ <b>Скан завершён!</b>\n"
            f"Новых проанализировано: <b>{checked_count}</b>\n"
            f"Новых подходящих: <b>{new_relevant}</b>\n"
            f"Всего в ленте: <b>{len(active)}</b>"
        )
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="📋 Открыть ленту", callback_data=VacCB(action="open").pack())]]
            )
            if active
            else None
        )
        await bot.send_message(chat_id=settings.admin_chat_id, text=text, reply_markup=kb)


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "👋 Привет, Руслан! Выбирай действие в меню ниже.",
        reply_markup=MAIN_KB,
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    await _safe_delete(bot, message.chat.id, data.get("prompt_msg_id"))
    ext_id = data.get("external_id")
    idx = data.get("index", 0)
    await state.clear()

    items = await get_active_vacancies()
    if items and ext_id:
        new_idx = next((i for i, v in enumerate(items) if v.external_id == ext_id), min(idx, len(items) - 1))
        text, kb = _render_vacancy(items[new_idx], new_idx, len(items), mode="letter")
        await message.answer("Отменено.\n\n" + text, reply_markup=kb, disable_web_page_preview=True)
    else:
        await message.answer("Отменено.", reply_markup=MAIN_KB)


@router.message(Command("scan"))
@router.message(F.text == "🔍 Сканировать сейчас")
async def cmd_scan(message: Message, state: FSMContext, bot: Bot, analyzer: GigaChatAnalyzer) -> None:
    await state.clear()
    await message.answer("⏳ Запускаю сбор свежих вакансий...")
    await scan_and_notify(bot, analyzer, notify_empty=True)


@router.message(Command("feed"))
@router.message(F.text == "📋 Лента вакансий")
async def cmd_feed(message: Message, state: FSMContext) -> None:
    await state.clear()
    items = await get_active_vacancies()
    if not items:
        await message.answer("📭 В ленте пока пусто. Нажми «🔍 Сканировать сейчас»!")
        return
    text, kb = _render_vacancy(items[0], 0, len(items), mode="card")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@router.message(Command("applied"))
@router.message(F.text == "✅ Мои отклики")
async def cmd_applied(message: Message, state: FSMContext) -> None:
    await state.clear()
    applied = await get_applied_vacancies()
    if not applied:
        text = "📭 Пока нет отмеченных откликов.\nМожешь подтянуть свои реальные отклики с hh.ru кнопкой ниже!"
    else:
        lines = [f"✅ <b>Мои отклики (показаны {min(len(applied), 20)} из {len(applied)}):</b>\n"]
        for i, vac in enumerate(applied[:20], 1):
            status_note = f" — <i>{html.escape(vac.reason)}</i>" if "Статус hh.ru:" in vac.reason else ""
            lines.append(f"{i}. <a href='{vac.url}'>{html.escape(vac.title)}</a> ({html.escape(vac.source)}){status_note}")
        text = "\n".join(lines)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔄 Подтянуть реальные отклики с hh.ru", callback_data=VacCB(action="sync_hh").pack())]]
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@router.message(Command("stats"))
@router.message(F.text == "📊 Статистика")
async def cmd_stats(message: Message, state: FSMContext) -> None:
    await state.clear()
    total, active, applied = await get_stats()
    await message.answer(
        f"📊 <b>Статистика базы:</b>\n"
        f"— Всего просмотрено: <b>{total}</b>\n"
        f"— В ленте (ждут решения): <b>{active}</b>\n"
        f"— Откликов (всего): <b>{applied}</b>"
    )


@router.message(EditLetterState.waiting_for_text, ~F.text.in_(MENU_BUTTONS))
async def process_new_letter(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text:
        await message.answer("Пришли текстовое сообщение или /cancel для отмены.")
        return

    data = await state.get_data()
    ext_id = data.get("external_id")
    idx = data.get("index", 0)
    await _safe_delete(bot, message.chat.id, data.get("prompt_msg_id"))

    await update_cover_letter(ext_id, message.text.strip())
    await state.clear()

    items = await get_active_vacancies()
    if not items:
        await message.answer("✅ Письмо сохранено!", reply_markup=MAIN_KB)
        return

    new_idx = next((i for i, v in enumerate(items) if v.external_id == ext_id), min(idx, len(items) - 1))
    text, kb = _render_vacancy(items[new_idx], new_idx, len(items), mode="letter")
    await message.answer("✏️ <b>Письмо обновлено!</b>\n\n" + text, reply_markup=kb, disable_web_page_preview=True)


@router.callback_query(VacCB.filter())
async def handle_vacancy_cb(
    callback: CallbackQuery,
    callback_data: VacCB,
    state: FSMContext,
    bot: Bot,
    analyzer: GigaChatAnalyzer,
) -> None:
    if callback_data.action == "sync_hh":
        await callback.answer("Загружаю отклики с hh.ru...")
        ok, items_hh = await fetch_my_hh_negotiations()
        if not ok:
            await callback.answer("❌ Сессия hh.ru не найдена или устарела — перезапусти login_once.py.", show_alert=True)
            return
        applied = await get_applied_vacancies()
        lines = [f"🔄 <b>Синхронизация с hh.ru завершена!</b> Подтянуто с сайта: <b>{len(items_hh)}</b>\n"]
        for i, vac in enumerate(applied[:20], 1):
            status_note = f" — <i>{html.escape(vac.reason)}</i>" if "Статус hh.ru:" in vac.reason else ""
            lines.append(f"{i}. <a href='{vac.url}'>{html.escape(vac.title)}</a> ({html.escape(vac.source)}){status_note}")
        try:
            await callback.message.edit_text("\n".join(lines), reply_markup=callback.message.reply_markup, disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
        return

    items = await get_active_vacancies()
    if not items:
        await callback.answer("Лента пуста")
        await callback.message.edit_text("📭 В ленте сейчас нет новых вакансий.")
        return

    idx = min(callback_data.index, len(items) - 1)
    target = items[idx]

    if callback_data.action == "edit":
        await callback.answer()
        # Удаляем старую карточку, чтобы после редактирования новая появилась в самом низу
        await _safe_delete(bot, callback.message.chat.id, callback.message.message_id)
        prompt_msg = await bot.send_message(
            chat_id=callback.message.chat.id,
            text=(
                f"✏️ <b>Редактирование письма для:</b> {html.escape(target.title)}\n\n"
                f"Тапни по текущему тексту ниже, чтобы скопировать его в 1 клик, поправь и отправь мне "
                f"(или /cancel для отмены):\n"
                f"<pre>{html.escape(target.cover_letter)}</pre>"
            ),
        )
        await state.set_state(EditLetterState.waiting_for_text)
        await state.update_data(
            external_id=target.external_id,
            index=idx,
            prompt_msg_id=prompt_msg.message_id,
        )
        return

    if callback_data.action == "regen":
        await callback.answer("⏳ Генерирую новое письмо...")
        try:
            new_letter = await analyzer.regenerate_cover_letter(target)
            await update_cover_letter(target.external_id, new_letter)
            target.cover_letter = new_letter
        except Exception as e:
            await callback.answer(f"❌ Ошибка: {str(e)[:170]}", show_alert=True)
            return
        text, kb = _render_vacancy(target, idx, len(items), mode="letter")

    elif callback_data.action == "apply_hh":
        await callback.answer("🚀 Отправляю отклик на hh.ru...")
        ok, msg = await apply_to_hh_vacancy(target.url, target.cover_letter)
        if not ok:
            # Показываем всплывающее окно, чтобы не сдвигать карточку вниз!
            await callback.answer(f"⚠️ {msg[:185]}", show_alert=True)
            return
        await update_vacancy_status(target.external_id, "applied")
        await callback.answer(f"✅ {msg[:185]}", show_alert=True)
        items = await get_active_vacancies()
        if not items:
            await callback.message.edit_text("🎉 Все подходящие вакансии в ленте разобраны!")
            return
        new_idx = min(idx, len(items) - 1)
        text, kb = _render_vacancy(items[new_idx], new_idx, len(items), mode="card")

    elif callback_data.action == "status":
        await update_vacancy_status(target.external_id, callback_data.mode)
        await callback.answer("Отмечено как отклик ✅" if callback_data.mode == "applied" else "Скрыто ❌")
        items = await get_active_vacancies()
        if not items:
            await callback.message.edit_text("🎉 Все подходящие вакансии в ленте разобраны!")
            return
        new_idx = min(idx, len(items) - 1)
        text, kb = _render_vacancy(items[new_idx], new_idx, len(items), mode="card")

    else:
        text, kb = _render_vacancy(target, idx, len(items), mode=callback_data.mode)
        await callback.answer()

    try:
        await callback.message.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
    except TelegramBadRequest:
        pass