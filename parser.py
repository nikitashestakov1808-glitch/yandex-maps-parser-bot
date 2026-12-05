import asyncio
import json
import random
import re
from typing import Any
from urllib.parse import quote

import aiohttp

from config import MAX_DELAY, MIN_DELAY, PROXY_URL, REQUEST_TIMEOUT

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/129.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://yandex.ru/maps/",
    "Origin": "https://yandex.ru",
}

SOCIAL_DOMAINS = (
    "vk.com",
    "vk.ru",
    "t.me",
    "telegram.me",
    "telegram.dog",
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "ok.ru",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "dzen.ru",
    "rutube.ru",
    "viber.com",
    "max.ru",
)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _extract_socials_and_messengers(links: list[str], extra_texts: list[str]) -> str:
    found: list[str] = []

    for link in links:
        low = link.lower()
        if any(dom in low for dom in SOCIAL_DOMAINS):
            if link not in found:
                found.append(link)

    joined_text = " ".join(extra_texts)
    # Ищем @username упоминания для Telegram / соцсетей
    for match in re.findall(r"@([A-Za-z0-9_]{4,32})", joined_text):
        handle = f"@{match}"
        if handle not in found:
            found.append(handle)

    return ", ".join(found) if found else "—"


def _pick_website(links: list[str]) -> str:
    for link in links:
        low = link.lower()
        if not any(dom in low for dom in SOCIAL_DOMAINS) and "yandex" not in low:
            return link
    return "—"


def _extract_phones(phones_raw: Any, fallback_text: str = "") -> str:
    phones: list[str] = []
    if isinstance(phones_raw, list):
        for item in phones_raw:
            if isinstance(item, dict):
                num = _clean_text(item.get("formatted") or item.get("number") or "")
            else:
                num = _clean_text(item)
            if num and num not in phones:
                phones.append(num)

    if not phones and fallback_text:
        for m in re.findall(r"(?:\+7|8)[\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}", fallback_text):
            cleaned = _clean_text(m)
            if cleaned not in phones:
                phones.append(cleaned)

    return ", ".join(phones) if phones else "—"


def _walk_items(data: Any) -> list[dict[str, Any]]:
    """Рекурсивно собирает словари, похожие на карточки организаций."""
    results: list[dict[str, Any]] = []

    if isinstance(data, dict):
        # Признаки карточки компании в выдаче карт
        has_name = any(k in data for k in ("name", "title"))
        has_company_hints = any(
            k in data for k in ("address", "phones", "url", "urls", "rating", "categories", "workingTime")
        )
        if has_name and has_company_hints:
            results.append(data)

        for v in data.values():
            results.extend(_walk_items(v))
    elif isinstance(data, list):
        for item in data:
            results.extend(_walk_items(item))

    return results


class YandexMapsParser:
    def __init__(self, proxy: str | None = PROXY_URL):
        self.proxy = proxy

    async def fetch_city_query(self, session: aiohttp.ClientSession, query: str, city: str) -> list[dict[str, str]]:
        search_text = f"{query} {city}".strip()
        encoded_q = quote(search_text)
        url = (
            f"https://yandex.ru/maps/api/search"
            f"?text={encoded_q}&type=biz&lang=ru_RU&results=50"
        )

        try:
            async with session.get(url, headers=HEADERS, proxy=self.proxy, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status in (403, 429, 999):
                    raise RuntimeError(f"CAPTCHA_OR_BLOCK_{resp.status}")
                if resp.status != 200:
                    return []
                raw_text = await resp.text()
        except asyncio.TimeoutError:
            return []
        except RuntimeError:
            raise
        except Exception:
            return []

        if "showcaptcha" in raw_text.lower() or "captcha" in raw_text[:500].lower():
            raise RuntimeError("CAPTCHA_DETECTED")

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            return []

        raw_cards = _walk_items(payload)
        rows: list[dict[str, str]] = []

        for card in raw_cards:
            name = _clean_text(card.get("name") or card.get("title") or "")
            if not name:
                continue

            address = _clean_text(
                card.get("address")
                or (card.get("addressDetails", {}) if isinstance(card.get("addressDetails"), dict) else {}).get("formatted", "")
                or ""
            )

            rating_val = card.get("rating")
            if isinstance(rating_val, dict):
                rating = _clean_text(rating_val.get("score") or rating_val.get("value") or "")
                reviews = _clean_text(rating_val.get("reviews") or rating_val.get("count") or "")
            else:
                rating = _clean_text(rating_val)
                reviews = _clean_text(card.get("reviewsCount") or card.get("reviews") or "")

            rating_out = rating if rating else "—"
            reviews_out = reviews if reviews else "—"

            links: list[str] = []
            for field in ("urls", "links", "url"):
                val = card.get(field)
                if isinstance(val, str) and val.startswith("http"):
                    links.append(val)
                elif isinstance(val, list):
                    for item in val:
                        if isinstance(item, str) and item.startswith("http"):
                            links.append(item)
                        elif isinstance(item, dict):
                            u = item.get("url") or item.get("href") or ""
                            if isinstance(u, str) and u.startswith("http"):
                                links.append(u)

            website = _pick_website(links)
            status_site = "Есть сайт" if website != "—" else "Нет сайта"

            phones_out = _extract_phones(card.get("phones"), fallback_text=json.dumps(card, ensure_ascii=False))
            socials_out = _extract_socials_and_messengers(
                links=links,
                extra_texts=[json.dumps(card, ensure_ascii=False)],
            )

            oid = _clean_text(card.get("id") or card.get("oid") or "")
            card_url = f"https://yandex.ru/maps/org/{oid}/" if oid else "—"
            for l in links:
                if "yandex.ru/maps/org" in l or "yandex.com/maps/org" in l:
                    card_url = l
                    break

            rows.append(
                {
                    "name": name,
                    "city": city,
                    "address": address if address else "—",
                    "rating": rating_out,
                    "reviews": reviews_out,
                    "website": website,
                    "site_status": status_site,
                    "phone": phones_out,
                    "card_url": card_url,
                    "socials": socials_out,
                }
            )

        return rows

    async def run_cities(
        self,
        query: str,
        cities: list[str],
        start_index: int,
        existing_rows: list[dict[str, str]],
        on_progress,
        stop_event: asyncio.Event,
    ) -> tuple[list[dict[str, str]], int, str | None]:
        seen_keys: set[str] = {
            f"{r.get('name', '').lower()}|{r.get('address', '').lower()}|{r.get('phone', '').lower()}"
            for r in existing_rows
        }
        all_rows = list(existing_rows)
        error_reason: str | None = None
        last_idx = start_index

        async with aiohttp.ClientSession() as session:
            for idx in range(start_index, len(cities)):
                if stop_event.is_set():
                    error_reason = "STOPPED_BY_USER"
                    break

                city = cities[idx]
                try:
                    found = await self.fetch_city_query(session, query, city)
                except RuntimeError as exc:
                    error_reason = str(exc)
                    break

                for item in found:
                    dedup_key = (
                        f"{item['name'].lower()}|"
                        f"{item['address'].lower()}|"
                        f"{item['phone'].lower()}"
                    )
                    if dedup_key not in seen_keys:
                        seen_keys.add(dedup_key)
                        all_rows.append(item)

                last_idx = idx + 1
                await on_progress(last_idx, len(cities), city, len(all_rows))

                if last_idx < len(cities):
                    await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

        return all_rows, last_idx, error_reason
