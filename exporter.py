import os
import re
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from config import OUTPUT_DIR

HEADERS = [
    "Название",
    "Город",
    "Адрес",
    "Рейтинг",
    "Количество отзывов",
    "Ссылка на сайт",
    "Статус сайта",
    "Телефон",
    "Ссылка на карточку",
    "Соцсети и мессенджеры",
]


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^\w\-]+", "_", text.strip(), flags=re.UNICODE)
    return cleaned[:40] or "export"


def build_excel(query: str, scope_label: str, rows: list[dict[str, Any]]) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Организации"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)

    ws.append(HEADERS)
    for col_idx in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for r in rows:
        ws.append(
            [
                r.get("name", "—"),
                r.get("city", "—"),
                r.get("address", "—"),
                r.get("rating", "—"),
                r.get("reviews", "—"),
                r.get("website", "—"),
                r.get("site_status", "—"),
                r.get("phone", "—"),
                r.get("card_url", "—"),
                r.get("socials", "—"),
            ]
        )

    column_widths = {
        1: 32,
        2: 18,
        3: 36,
        4: 12,
        5: 20,
        6: 30,
        7: 16,
        8: 22,
        9: 34,
        10: 36,
    }
    for col_idx, width in column_widths.items():
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = width

    ws.freeze_panes = "A2"

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"ymaps_{_safe_filename(query)}_{_safe_filename(scope_label)}_{timestamp}.xlsx"
    filepath = os.path.join(OUTPUT_DIR, fname)
    wb.save(filepath)
    return filepath
