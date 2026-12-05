import asyncio
import html
import json
import random
import re
from typing import Any
from urllib.parse import quote, urljoin

import aiohttp
from bs4 import BeautifulSoup

from config import MAX_DELAY, MIN_DELAY, PROXY_URL, REQUEST_TIMEOUT

BASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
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

JUNK_NAMES = {
    "фото",
    "цены",
    "отзывы",
    "особенности",
    "новости",
    "на карте",
    "маршрут",
    "позвонить",
    "сайт",
    "поделиться",
    "ещё",
    "еще",
    "все",
}

CITY_SUBQUERIES: dict[str, list[str]] = {
    "пермь": [
        "Дзержинский район",
        "Индустриальный район",
        "Мотовилихинский район",
        "Свердловский район",
        "Кировский район",
        "Орджоникидзевский район",
        "Ленинский район",
    ],
    "москва": [
        "ЦАО",
        "САО",
        "СВАО",
        "ВАО",
        "ЮВАО",
        "ЮАО",
        "ЮЗАО",
        "ЗАО",
        "СЗАО",
    ],
    "санкт-петербург": [
        "Центральный район",
        "Адмиралтейский район",
        "Василеостровский район",
        "Выборгский район",
        "Калининский район",
        "Кировский район",
        "Московский район",
        "Невский район",
        "Приморский район",
        "Фрунзенский район",
    ],
}


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    return re.sub(r"\s+", " ", text).strip()


def _is_junk_name(name: str) -> bool:
    low = _clean_text(name).lower()
    if not low or len(low) < 2:
        return True
    if low in JUNK_NAMES:
        return True
    if low.startswith("рейтинг ") or "оценок" in low or "отзывов" in low or "отзыва" in low:
        return True
    if re.fullmatch(r"[\d\s.,+-]+", low):
        return True
    return False


def _extract_socials_and_messengers(links: list[str], text_blobs: list[str]) -> str:
    found: list[str] = []

    for link in links:
        low = link.lower()
        if any(dom in low for dom in SOCIAL_DOMAINS):
            clean_link = link.strip()
            if clean_link not in found:
                found.append(clean_link)

    joined = " ".join(text_blobs)
    for match in re.findall(
        r"(?:https?://)?(?:t\.me|telegram\.me|vk\.com|vk\.ru|wa\.me)/[A-Za-z0-9_./\-]+",
        joined,
        flags=re.I,
    ):
        full = match if match.startswith("http") else f"https://{match}"
        if full not in found:
            found.append(full)

    for handle in re.findall(r"@([A-Za-z0-9_]{4,32})", joined):
        tag = f"@{handle}"
        if tag not in found:
            found.append(tag)

    return ", ".join(found) if found else "—"


def _pick_website(links: list[str]) -> str:
    for link in links:
        low = link.lower()
        if (
            link.startswith(("http://", "https://"))
            and not any(dom in low for dom in SOCIAL_DOMAINS)
            and "yandex." not in low
            and "ya.ru" not in low
        ):
            return link
    return "—"


def _extract_phones(text: str) -> str:
    phones: list[str] = []
    for m in re.findall(r"(?:\+7|8)[\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}", text):
        cleaned = _clean_text(m)
        if cleaned and cleaned not in phones:
            phones.append(cleaned)
    return ", ".join(phones) if phones else "—"


def _walk_org_objects(data: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(data, dict):
        name = data.get("name") or data.get("title")
        has_org_fields = any(
            k in data for k in ("address", "phones", "categories", "workingTime", "rating", "oid", "urls")
        )
        if isinstance(name, str) and not _is_junk_name(name) and has_org_fields:
            found.append(data)
        for v in data.values():
            found.extend(_walk_org_objects(v))
    elif isinstance(data, list):
        for item in data:
            found.extend(_walk_org_objects(item))
    return found


def _parse_json_card(card: dict[str, Any], city: str) -> dict[str, str] | None:
    name = _clean_text(card.get("name") or card.get("title") or "")
    if _is_junk_name(name):
        return None

    addr_obj = card.get("addressDetails")
    addr_formatted = addr_obj.get("formatted", "") if isinstance(addr_obj, dict) else ""
    address = _clean_text(card.get("address") or addr_formatted or "") or "—"

    rating_raw = card.get("rating")
    if isinstance(rating_raw, dict):
        rating = _clean_text(rating_raw.get("score") or rating_raw.get("value") or "") or "—"
        reviews = _clean_text(rating_raw.get("reviews") or rating_raw.get("count") or "") or "—"
    else:
        rating = _clean_text(rating_raw) or "—"
        reviews = _clean_text(card.get("reviewsCount") or card.get("reviews") or "") or "—"

    links: list[str] = []
    for key in ("urls", "links", "url"):
        val = card.get(key)
        if isinstance(val, str) and val.startswith("http"):
            links.append(val)
        elif isinstance(val, list):
            for el in val:
                if isinstance(el, str) and el.startswith("http"):
                    links.append(el)
                elif isinstance(el, dict):
                    u = el.get("url") or el.get("href") or ""
                    if isinstance(u, str) and u.startswith("http"):
                        links.append(u)

    website = _pick_website(links)
    site_status = "Есть сайт" if website != "—" else "Нет сайта"

    blob = json.dumps(card, ensure_ascii=False)
    phones = _extract_phones(blob)
    socials = _extract_socials_and_messengers(links, [blob])

    oid = _clean_text(card.get("id") or card.get("oid") or "")
    card_url = f"https://yandex.ru/maps/org/{oid}/" if oid else "—"
    for l in links:
        if "yandex.ru/maps/org" in l or "yandex.com/maps/org" in l:
            card_url = l
            break

    return {
        "name": name,
        "city": city,
        "address": address,
        "rating": rating,
        "reviews": reviews,
        "website": website,
        "site_status": site_status,
        "phone": phones,
        "card_url": card_url,
        "socials": socials,
    }


def _parse_html_fallback(html_text: str, city: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html_text, "html.parser")
    rows: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        if "/maps/org/" not in href:
            continue
        full_url = urljoin("https://yandex.ru", href.split("?")[0])
        if full_url in seen_urls:
            continue

        raw_name = _clean_text(a_tag.get_text(" ", strip=True))
        name = raw_name

        if _is_junk_name(name):
            m = re.search(r"/maps/org/([^/]+)/\d+", full_url)
            if m:
                slug_name = _clean_text(m.group(1).replace("_", " ").replace("-", " "))
                if not _is_junk_name(slug_name):
                    name = slug_name
                else:
                    name = ""
            else:
                name = ""

        if not name:
            continue

        seen_urls.add(full_url)

        parent = a_tag.find_parent(["li", "div", "article"])
        parent_text = _clean_text(parent.get_text(" ", strip=True)) if parent else name

        rating_m = re.search(r"(?:Рейтинг\s*)?\b([1-5][.,][0-9])\b", parent_text, flags=re.I)
        rating = rating_m.group(1).replace(",", ".") if rating_m else "—"

        reviews_m = re.search(
            r"(\d[\d\s]*)\s*(?:отзыв|отзыва|отзывов|оцен|оценка|оценок)",
            parent_text,
            flags=re.I,
        )
        reviews = _clean_text(reviews_m.group(1).replace(" ", "")) if reviews_m else "—"

        phones = _extract_phones(parent_text)
        socials = _extract_socials_and_messengers([], [parent_text])

        rows.append(
            {
                "name": name,
                "city": city,
                "address": "—",
                "rating": rating,
                "reviews": reviews,
                "website": "—",
                "site_status": "Нет сайта",
                "phone": phones,
                "card_url": full_url,
                "socials": socials,
            }
        )

    return rows


class YandexMapsParser:
    def __init__(self, proxy: str | None = PROXY_URL):
        self.proxy = proxy

    async def _fetch_single_search(
        self, session: aiohttp.ClientSession, search_text: str, city: str
    ) -> list[dict[str, str]]:
        url = f"https://yandex.ru/maps/?text={quote(search_text)}&lang=ru"

        try:
            async with session.get(url, headers=BASE_HEADERS, proxy=self.proxy, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status in (403, 429, 999):
                    raise RuntimeError(f"CAPTCHA_OR_BLOCK_{resp.status}")
                if resp.status != 200:
                    return []
                body = await resp.text()
        except asyncio.TimeoutError:
            return []
        except RuntimeError:
            raise
        except Exception:
            return []

        low_head = body[:1500].lower()
        if "showcaptcha" in low_head or "вы не робот" in low_head or "captcha" in low_head:
            raise RuntimeError("CAPTCHA_DETECTED")

        rows: list[dict[str, str]] = []
        for m in re.finditer(r"\{[^{}]{80,}\}", body):
            chunk = m.group(0)
            if '"name"' not in chunk and '"title"' not in chunk:
                continue
            if not any(k in chunk for k in ('"address"', '"phones"', '"oid"', '"rating"')):
                continue
            try:
                parsed = json.loads(chunk)
                for obj in _walk_org_objects(parsed):
                    row = _parse_json_card(obj, city)
                    if row:
                        rows.append(row)
            except Exception:
                continue

        html_rows = _parse_html_fallback(body, city)
        for h_row in html_rows:
            exists = any(
                r["card_url"] != "—" and r["card_url"] == h_row["card_url"]
                for r in rows
            )
            if not exists:
                rows.append(h_row)

        return rows

    async def fetch_city_query(self, session: aiohttp.ClientSession, query: str, city: str) -> list[dict[str, str]]:
        base_search = f"{query} {city}".strip()
        combined: list[dict[str, str]] = await self._fetch_single_search(session, base_search, city)

        sub_parts = CITY_SUBQUERIES.get(city.strip().lower(), [])
        for part in sub_parts:
            await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            sub_rows = await self._fetch_single_search(session, f"{query} {city} {part}".strip(), city)
            combined.extend(sub_rows)

        return combined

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
            f"{r.get('name', '').lower()}|{r.get('card_url', '').lower()}|{r.get('phone', '').lower()}"
            for r in existing_rows
        }
        all_rows = list(existing_rows)
        error_reason: str | None = None
        last_idx = start_index

        jar = aiohttp.CookieJar(unsafe=True)
        async with aiohttp.ClientSession(cookie_jar=jar) as session:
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
                        f"{item['card_url'].lower()}|"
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
