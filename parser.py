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

USER_AGENTS = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/129.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:131.0) "
        "Gecko/20100101 Firefox/131.0"
    ),
]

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
    "подробнее",
    "открыть",
}

SUBSECTION_SUFFIXES = re.compile(
    r"/(?:reviews|gallery|prices|price|news|posts|articles|features|map|directions)/?$",
    flags=re.I,
)

CITY_DISTRICTS: dict[str, list[str]] = {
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
    "екатеринбург": [
        "Верх-Исетский район",
        "Железнодорожный район",
        "Кировский район",
        "Ленинский район",
        "Октябрьский район",
        "Орджоникидзевский район",
        "Чкаловский район",
    ],
    "новосибирск": [
        "Дзержинский район",
        "Железнодорожный район",
        "Заельцовский район",
        "Калининский район",
        "Кировский район",
        "Ленинский район",
        "Октябрьский район",
        "Первомайский район",
        "Советский район",
        "Центральный район",
    ],
    "казань": [
        "Авиастроительный район",
        "Вахитовский район",
        "Кировский район",
        "Московский район",
        "Ново-Савиновский район",
        "Приволжский район",
        "Советский район",
    ],
    "нижний новгород": [
        "Автозаводский район",
        "Канавинский район",
        "Ленинский район",
        "Московский район",
        "Нижегородский район",
        "Приокский район",
        "Советский район",
        "Сормовский район",
    ],
    "челябинск": [
        "Калининский район",
        "Курчатовский район",
        "Ленинский район",
        "Металлургический район",
        "Советский район",
        "Тракторозаводский район",
        "Центральный район",
    ],
    "самара": [
        "Железнодорожный район",
        "Кировский район",
        "Красноглинский район",
        "Куйбышевский район",
        "Ленинский район",
        "Октябрьский район",
        "Промышленный район",
        "Самарский район",
        "Советский район",
    ],
    "уфа": [
        "Дёмский район",
        "Калининский район",
        "Кировский район",
        "Ленинский район",
        "Октябрьский район",
        "Орджоникидзевский район",
        "Советский район",
    ],
    "ростов-на-дону": [
        "Ворошиловский район",
        "Железнодорожный район",
        "Кировский район",
        "Ленинский район",
        "Октябрьский район",
        "Первомайский район",
        "Пролетарский район",
        "Советский район",
    ],
    "краснодар": [
        "Западный округ",
        "Карасунский округ",
        "Прикубанский округ",
        "Центральный округ",
    ],
    "омск": [
        "Кировский округ",
        "Ленинский округ",
        "Октябрьский округ",
        "Советский округ",
        "Центральный округ",
    ],
    "воронеж": [
        "Железнодорожный район",
        "Коминтерновский район",
        "Левобережный район",
        "Ленинский район",
        "Советский район",
        "Центральный район",
    ],
    "волгоград": [
        "Ворошиловский район",
        "Дзержинский район",
        "Кировский район",
        "Красноармейский район",
        "Краснооктябрьский район",
        "Советский район",
        "Тракторозаводский район",
        "Центральный район",
    ],
}

# Лимит точечных заходов в карточки организаций на один город (чтобы беречь время и не ловить капчу)
MAX_CARD_ENRICH_PER_CITY: int = 15


def _build_headers() -> dict[str, str]:
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    return re.sub(r"\s+", " ", text).strip()


def _normalize_card_url(raw_url: str) -> tuple[str, str]:
    if not raw_url or raw_url == "—":
        return "—", ""
    clean = urljoin("https://yandex.ru", raw_url.split("?")[0].split("#")[0])
    clean = SUBSECTION_SUFFIXES.sub("/", clean)
    clean = re.sub(r"/+$", "/", clean)
    m = re.search(r"/maps/org/(?:[^/]+/)?(\d+)", clean)
    oid = m.group(1) if m else ""
    if oid:
        clean = f"https://yandex.ru/maps/org/{oid}/"
    return clean, oid


def _make_dedup_key(row: dict[str, str]) -> str:
    _, oid = _normalize_card_url(row.get("card_url", ""))
    if oid:
        return f"oid:{oid}"
    name = _clean_text(row.get("name", "")).lower()
    addr = _clean_text(row.get("address", "")).lower()
    phone = re.sub(r"\D+", "", row.get("phone", ""))
    return f"fallback:{name}|{addr}|{phone}"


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
    raw_card_url = f"https://yandex.ru/maps/org/{oid}/" if oid else "—"
    for l in links:
        if "yandex.ru/maps/org" in l or "yandex.com/maps/org" in l:
            raw_card_url = l
            break
    card_url, _ = _normalize_card_url(raw_card_url)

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
    seen_keys: set[str] = set()

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        if "/maps/org/" not in href:
            continue

        card_url, oid = _normalize_card_url(href)
        dedup_key = f"oid:{oid}" if oid else f"url:{card_url}"
        if dedup_key in seen_keys:
            continue

        raw_name = _clean_text(a_tag.get_text(" ", strip=True))
        name = raw_name

        if _is_junk_name(name):
            m = re.search(r"/maps/org/([^/]+)/\d+", urljoin("https://yandex.ru", href))
            if m:
                slug_name = _clean_text(m.group(1).replace("_", " ").replace("-", " "))
                name = slug_name if not _is_junk_name(slug_name) else ""
            else:
                name = ""

        if not name:
            continue

        seen_keys.add(dedup_key)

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
                "card_url": card_url,
                "socials": socials,
            }
        )

    return rows


class YandexMapsParser:
    def __init__(self, proxy: str | None = PROXY_URL):
        self.proxy = proxy

    async def _get_html(self, session: aiohttp.ClientSession, url: str) -> str | None:
        try:
            async with session.get(url, headers=_build_headers(), proxy=self.proxy, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status in (403, 429, 999):
                    raise RuntimeError(f"CAPTCHA_OR_BLOCK_{resp.status}")
                if resp.status != 200:
                    return None
                body = await resp.text()
        except asyncio.TimeoutError:
            return None
        except RuntimeError:
            raise
        except Exception:
            return None

        low_head = body[:1500].lower()
        if "showcaptcha" in low_head or "вы не робот" in low_head or "captcha" in low_head:
            raise RuntimeError("CAPTCHA_DETECTED")
        return body

    async def _enrich_card_row(self, session: aiohttp.ClientSession, row: dict[str, str]) -> dict[str, str]:
        card_url = row.get("card_url", "—")
        if not card_url or card_url == "—":
            return row

        # Заходим в карточку только если не хватает телефона/сайта/соцсетей/адреса
        needs_details = (
            row.get("phone") == "—"
            or row.get("website") == "—"
            or row.get("socials") == "—"
            or row.get("address") == "—"
        )
        if not needs_details:
            return row

        body = await self._get_html(session, card_url)
        if not body:
            return row

        soup = BeautifulSoup(body, "html.parser")
        all_links: list[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("http://", "https://")):
                all_links.append(href)

        text_blob = _clean_text(soup.get_text(" ", strip=True))

        if row.get("phone") == "—":
            phones = _extract_phones(text_blob)
            if phones != "—":
                row["phone"] = phones

        if row.get("website") == "—":
            site = _pick_website(all_links)
            if site != "—":
                row["website"] = site
                row["site_status"] = "Есть сайт"

        if row.get("socials") == "—":
            socials = _extract_socials_and_messengers(all_links, [text_blob])
            if socials != "—":
                row["socials"] = socials

        if row.get("address") == "—":
            addr_m = re.search(
                r"(?:ул\.|улица|пр-т|проспект|ш\.|шоссе|пер\.|переулок|бульвар|наб\.)[^,.;\n]{3,60}",
                text_blob,
                flags=re.I,
            )
            if addr_m:
                row["address"] = _clean_text(addr_m.group(0))

        return row

    async def _fetch_single_search(
        self, session: aiohttp.ClientSession, search_text: str, city: str
    ) -> list[dict[str, str]]:
        url = f"https://yandex.ru/maps/?text={quote(search_text)}&lang=ru"
        body = await self._get_html(session, url)
        if not body:
            return []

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
            h_key = _make_dedup_key(h_row)
            if not any(_make_dedup_key(r) == h_key for r in rows):
                rows.append(h_row)

        return rows

    async def fetch_city_query(
        self, session: aiohttp.ClientSession, query: str, city: str
    ) -> list[dict[str, str]]:
        city_rows: list[dict[str, str]] = []
        seen_local: set[str] = set()

        def add_items(items: list[dict[str, str]]) -> None:
            for item in items:
                k = _make_dedup_key(item)
                if k not in seen_local:
                    seen_local.add(k)
                    city_rows.append(item)

        # 1. Базовый поиск по городу
        add_items(await self._fetch_single_search(session, f"{query} {city}".strip(), city))

        # 2. Проход по районам/округам города (если заданы)
        districts = CITY_DISTRICTS.get(city.strip().lower(), [])
        for district in districts:
            await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            add_items(await self._fetch_single_search(session, f"{query} {city} {district}".strip(), city))

        # 3. Точечный добор деталей по карточкам с неполными данными
        enriched_count = 0
        for idx, r in enumerate(city_rows):
            if enriched_count >= MAX_CARD_ENRICH_PER_CITY:
                break
            if r.get("card_url", "—") != "—" and (
                r.get("phone") == "—" or r.get("website") == "—" or r.get("socials") == "—"
            ):
                await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                city_rows[idx] = await self._enrich_card_row(session, r)
                enriched_count += 1

        return city_rows

    async def run_cities(
        self,
        query: str,
        cities: list[str],
        start_index: int,
        existing_rows: list[dict[str, str]],
        on_progress,
        stop_event: asyncio.Event,
    ) -> tuple[list[dict[str, str]], int, str | None]:
        seen_keys: set[str] = {_make_dedup_key(r) for r in existing_rows}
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
                    dedup_key = _make_dedup_key(item)
                    if dedup_key not in seen_keys:
                        seen_keys.add(dedup_key)
                        all_rows.append(item)

                last_idx = idx + 1
                await on_progress(last_idx, len(cities), city, len(all_rows))

                if last_idx < len(cities):
                    await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

        return all_rows, last_idx, error_reason
