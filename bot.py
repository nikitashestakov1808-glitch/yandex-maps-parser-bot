import asyncio
import json
import os
from typing import Any

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from cities import ALL_RUSSIA_CITIES, MILLION_CITIES, REGIONAL_CENTERS
from config import ADMIN_ID, BOT_TOKEN, STATE_FILE
from exporter import build_excel
from parser import YandexMapsParser


class ParseStates(StatesGroup):
    waiting_query = State()
    waiting_single_city = State()


class AppRuntime:
    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.stop_event: asyncio.Event = asyncio.Event()
        self.state: dict[str, Any] = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        return {
            "running": False,
            "query": "",
            "scope_label": "",
            "cities": [],
            "index": 0,
            "rows": [],
            "last_city": "",
            "status": "idle",
        }

    def save_state(self) -> None:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2)


runtime = AppRuntime()
parser_client = YandexMapsParser()


def is_admin(user_id: int | None) -> bool:
    return user_id == ADMIN_ID


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔍 Новый поиск", callback_data="new_search")],
            [
                InlineKeyboardButton(text="📊 Статус задачи", callback_data="task_status"),
                InlineKeyboardButton(text="⏹ Остановить", callback_data="stop_task"),
            ],
            [InlineKeyboardButton(text="📁 Выгрузить текущий .xlsx", callback_data="export_now")],
        ]
    )


def scope_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📍 1 город", callback_data="scope_single")],
            [InlineKeyboardButton(text="🏙 Миллионники (15)", callback_data="scope_million")],
            [InlineKeyboardButton(text="🗺 Региональные центры", callback_data="scope_regions")],
            [InlineKeyboardButton(text="🇷🇺 Все города России", callback_data="scope_all")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_menu")],
        ]
    )


async def _background_worker(bot: Bot, chat_id: int) -> None:
    runtime.stop_event.clear()
    runtime.state["running"] = True
    runtime.state["status"] = "running"
    runtime.save_state()

    query = runtime.state["query"]
    cities = runtime.state["cities"]
    start_idx = int(runtime.state.get("index", 0))
    existing_rows = runtime.state.get("rows", [])

    async def on_progress(done_count: int, total_count: int, city_name: str, total_found: int) -> None:
        runtime.state["index"] = done_count
        runtime.state["last_city"] = city_name
        runtime.save_state()
        if done_count % 5 == 0 or done_count == total_count:
            try:
                await bot.send_message(
                    chat_id,
                    f"⏳ Прогресс: {done_count}/{total_count} городов\n"
                    f"Последний город: {city_name}\n"
                    f"Уникальных карточек: {total_found}",
                )
            except Exception:
                pass

    rows, final_idx, err = await parser_client.run_cities(
        query=query,
        cities=cities,
        start_index=start_idx,
        existing_rows=existing_rows,
        on_progress=on_progress,
        stop_event=runtime.stop_event,
    )

    runtime.state["rows"] = rows
    runtime.state["index"] = final_idx
    runtime.state["running"] = False
    runtime.state["status"] = err or "completed"
    runtime.save_state()

    if err and "CAPTCHA" in err:
        await bot.send_message(
            chat_id,
            f"⚠️ Яндекс выдал капчу/ограничение ({err}) на шаге {final_idx}/{len(cities)}.\n"
            f"Собрано уникальных карточек: {len(rows)}.\n"
            f"Нажми «Выгрузить текущий .xlsx», чтобы забрать уже собранное.",
            reply_markup=main_menu_kb(),
        )
        return

    if not rows:
        await bot.send_message(
            chat_id,
            "Ничего не найдено или ответ карт изменился. Попробуй другой запрос или город.",
            reply_markup=main_menu_kb(),
        )
        return

    filepath = build_excel(
        query=query,
        scope_label=runtime.state.get("scope_label", "выборка"),
        rows=rows,
    )
    doc = FSInputFile(filepath)
    reason_text = "остановлено пользователем" if err == "STOPPED_BY_USER" else "сбор завершён"
    await bot.send_document(
        chat_id=chat_id,
        document=doc,
        caption=(
            f"✅ Готово ({reason_text})!\n"
            f"Запрос: {query}\n"
            f"Обработано городов: {final_idx}/{len(cities)}\n"
            f"Всего карточек в таблице: {len(rows)}"
        ),
        reply_markup=main_menu_kb(),
    )


async def start_parse_job(bot: Bot, chat_id: int, query: str, scope_label: str, cities: list[str]) -> None:
    if runtime.task and not runtime.task.done():
        await bot.send_message(chat_id, "⚠️ Задача уже запущена. Сначала останови её или дождитесь завершения.")
        return

    runtime.state = {
        "running": True,
        "query": query,
        "scope_label": scope_label,
        "cities": cities,
        "index": 0,
        "rows": [],
        "last_city": "",
        "status": "running",
    }
    runtime.save_state()

    await bot.send_message(
        chat_id,
        f"🚀 Запускаю сбор:\n"
        f"• Запрос: {query}\n"
        f"• Охват: {scope_label} ({len(cities)} шт.)",
    )
    runtime.task = asyncio.create_task(_background_worker(bot, chat_id))


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            return
        await state.clear()
        await message.answer(
            "Бот-парсер Яндекс Карт готов к работе.\n"
            "Выбери действие в меню ниже:",
            reply_markup=main_menu_kb(),
        )

    @dp.callback_query(F.data == "back_menu")
    async def cb_back_menu(callback: CallbackQuery, state: FSMContext) -> None:
        if not is_admin(callback.from_user.id):
            return
        await state.clear()
        await callback.message.edit_text("Главное меню:", reply_markup=main_menu_kb())
        await callback.answer()

    @dp.callback_query(F.data == "new_search")
    async def cb_new_search(callback: CallbackQuery, state: FSMContext) -> None:
        if not is_admin(callback.from_user.id):
            return
        await state.set_state(ParseStates.waiting_query)
        await callback.message.edit_text(
            "Напиши поисковый запрос (например: `доставка еды` или `шиномонтаж`):",
            parse_mode="Markdown",
        )
        await callback.answer()

    @dp.message(ParseStates.waiting_query)
    async def process_query(message: Message, state: FSMContext) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            return
        query = (message.text or "").strip()
        if not query:
            await message.answer("Пустой запрос. Напиши текстом, например: доставка еды")
            return
        await state.update_data(query=query)
        await state.set_state(None)
        await message.answer(
            f"Запрос: *{query}*\nВыбери охват городов:",
            parse_mode="Markdown",
            reply_markup=scope_kb(),
        )

    @dp.callback_query(F.data.startswith("scope_"))
    async def cb_scope(callback: CallbackQuery, state: FSMContext) -> None:
        if not is_admin(callback.from_user.id):
            return
        data = await state.get_data()
        query = data.get("query") or runtime.state.get("query") or ""
        if not query:
            await state.set_state(ParseStates.waiting_query)
            await callback.message.edit_text("Сначала введи поисковый запрос:")
            await callback.answer()
            return

        action = callback.data
        await callback.answer()

        if action == "scope_single":
            await state.set_state(ParseStates.waiting_single_city)
            await callback.message.edit_text(f"Запрос: *{query}*\nВведи название города (например: `Пермь`):", parse_mode="Markdown")
        elif action == "scope_million":
            await start_parse_job(callback.bot, callback.message.chat.id, query, "Миллионники", MILLION_CITIES)
        elif action == "scope_regions":
            await start_parse_job(callback.bot, callback.message.chat.id, query, "Региональные центры", REGIONAL_CENTERS)
        elif action == "scope_all":
            await start_parse_job(callback.bot, callback.message.chat.id, query, "Вся Россия", ALL_RUSSIA_CITIES)

    @dp.message(ParseStates.waiting_single_city)
    async def process_single_city(message: Message, state: FSMContext) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            return
        city = (message.text or "").strip()
        data = await state.get_data()
        query = data.get("query", "")
        await state.clear()
        if not city or not query:
            await message.answer("Не удалось прочитать город или запрос. Начни заново.", reply_markup=main_menu_kb())
            return
        await start_parse_job(message.bot, message.chat.id, query, city, [city])

    @dp.callback_query(F.data == "task_status")
    async def cb_status(callback: CallbackQuery) -> None:
        if not is_admin(callback.from_user.id):
            return
        st = runtime.state
        total_cities = len(st.get("cities", []))
        done_cities = int(st.get("index", 0))
        rows_cnt = len(st.get("rows", []))
        await callback.message.answer(
            f"📊 Статус: {st.get('status', 'idle')}\n"
            f"Запрос: {st.get('query') or '—'}\n"
            f"Охват: {st.get('scope_label') or '—'}\n"
            f"Города: {done_cities}/{total_cities}\n"
            f"Последний город: {st.get('last_city') or '—'}\n"
            f"Собрано карточек: {rows_cnt}",
            reply_markup=main_menu_kb(),
        )
        await callback.answer()

    @dp.callback_query(F.data == "stop_task")
    async def cb_stop(callback: CallbackQuery) -> None:
        if not is_admin(callback.from_user.id):
            return
        if runtime.task and not runtime.task.done():
            runtime.stop_event.set()
            await callback.answer("Останавливаю после текущего города...", show_alert=True)
        else:
            await callback.answer("Сейчас нет активной задачи.", show_alert=True)

    @dp.callback_query(F.data == "export_now")
    async def cb_export_now(callback: CallbackQuery) -> None:
        if not is_admin(callback.from_user.id):
            return
        rows = runtime.state.get("rows", [])
        if not rows:
            await callback.answer("Пока нет собранных данных для выгрузки.", show_alert=True)
            return
        await callback.answer("Формирую .xlsx...")
        filepath = build_excel(
            query=runtime.state.get("query", "запрос"),
            scope_label=runtime.state.get("scope_label", "выборка"),
            rows=rows,
        )
        await callback.message.answer_document(FSInputFile(filepath), caption=f"Текущая выгрузка ({len(rows)} карточек)")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
