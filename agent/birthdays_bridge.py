"""Чтение дней рождения из iCloud Contacts через CardDAV.

Разрешены только PROPFIND и REPORT. Никаких PUT, DELETE, MOVE или записи vCard.
Возвращаются только имя, BDAY и вычисленная ближайшая дата; остальные поля не сохраняются.
"""
from __future__ import annotations

import re
import time
from datetime import date, timedelta
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import requests
import calendar_bridge


CARDDAV_URL = "https://contacts.icloud.com/"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:carddav"}
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


class ContactsError(calendar_bridge.CalendarError):
    status = 502


class ContactsConfigurationError(ContactsError):
    status = 503


class ContactsAuthenticationError(ContactsError):
    status = 502


class ContactsNotFoundError(ContactsError):
    status = 404


class ContactsOperationError(ContactsError):
    status = 502


def _xml_request_body(kind):
    if kind == "principal":
        return '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>'
    if kind == "home":
        return '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav"><d:prop><c:addressbook-home-set/></d:prop></d:propfind>'
    if kind == "books":
        return '<d:propfind xmlns:d="DAV:"><d:prop><d:displayname/><d:resourcetype/></d:prop></d:propfind>'
    raise ValueError(kind)


def _query_birthdays(filtered=True):
    filter_xml = '<c:filter><c:prop-filter name="BDAY"/></c:filter>' if filtered else ""
    return (
        '<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        '<d:prop><c:address-data/></d:prop>' + filter_xml + '</c:addressbook-query>'
    )


def _unfold_vcard(text):
    lines = []
    for raw in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _vcard_value(lines, name):
    prefix = re.compile(r"^(?:[A-Za-z0-9-]+\.)?" + re.escape(name) + r"(?:;[^:]*)?:", flags=re.I)
    for line in lines:
        match = prefix.match(line)
        if match:
            return line[match.end():].strip()
    return ""


def _unescape_text(value):
    return str(value or "").replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def parse_vcard_birthday(text):
    """Возвращает только name/month/day/year либо None, если BDAY отсутствует."""
    lines = _unfold_vcard(text)
    bday = _vcard_value(lines, "BDAY")
    if not bday:
        return None
    name = _unescape_text(_vcard_value(lines, "FN"))
    if not name:
        n = _vcard_value(lines, "N").split(";")
        name = _unescape_text(" ".join(part for part in (n[1:2] + n[0:1]) if part)) or "Без имени"
    raw = bday.strip()
    date_part = raw.split("T", 1)[0]
    year = None
    month = day = None
    try:
        if re.fullmatch(r"\d{8}", date_part):
            year, month, day = int(date_part[:4]), int(date_part[4:6]), int(date_part[6:8])
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_part):
            year, month, day = map(int, date_part.split("-"))
        else:
            match = re.fullmatch(r"--(\d{2})-?(\d{2})", date_part)
            if match:
                month, day = int(match.group(1)), int(match.group(2))
        omit_year = _vcard_value(lines, "X-APPLE-OMIT-YEAR")
        if year == 1604 or (omit_year and year and omit_year == str(year)):
            year = None
        if month is None or day is None:
            return None
        # 2000 — високосный: позволяет корректно принять 29 февраля без года.
        date(year or 2000, month, day)
    except (TypeError, ValueError):
        return None
    return {"name": name[:300], "month": month, "day": day, "year": year}


def next_birthday(month, day, today=None):
    today = today or date.today()
    for year in (today.year, today.year + 1):
        actual_day = day
        if month == 2 and day == 29:
            try:
                date(year, 2, 29)
            except ValueError:
                actual_day = 28
        try:
            candidate = date(year, month, actual_day)
        except ValueError:
            continue
        if candidate >= today:
            return candidate
    raise ValueError("Некорректная дата рождения")


def birthday_view(contact, today=None):
    today = today or date.today()
    next_date = next_birthday(contact["month"], contact["day"], today)
    result = dict(contact)
    result["next_date"] = next_date.isoformat()
    result["days_left"] = (next_date - today).days
    result["turning_age"] = (next_date.year - contact["year"]) if contact.get("year") else None
    return result


class BirthdayService:
    def __init__(self, requester=None):
        self._requester = requester
        self._books_cache = {"ts": 0.0, "items": None}

    def _request(self, method, url, body, depth):
        if method not in ("PROPFIND", "REPORT"):
            raise ContactsOperationError("Модуль контактов запрещает любые операции записи.")
        if not calendar_bridge.credentials_configured():
            raise ContactsConfigurationError("Для чтения контактов нужны уже настроенные Apple ID и пароль приложения.")
        if not url.startswith("https://"):
            raise ContactsOperationError("CardDAV разрешён только по HTTPS.")
        requester = self._requester or requests.request
        current_url = url
        try:
            for _ in range(6):
                response = requester(
                    method, current_url,
                    auth=(calendar_bridge.APPLE_ID, calendar_bridge.APPLE_APP_PASSWORD),
                    data=body.encode("utf-8"),
                    headers={"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
                    timeout=35, allow_redirects=False,
                )
                if response.status_code in (301, 302, 307, 308) and response.headers.get("Location"):
                    current_url = urljoin(current_url, response.headers["Location"])
                    if not current_url.startswith("https://"):
                        raise ContactsOperationError("iCloud попытался перейти на небезопасный адрес.")
                    continue
                break
            else:
                raise ContactsOperationError("Слишком много перенаправлений CardDAV.")
        except ContactsError:
            raise
        except Exception as exc:
            print("iCloud Contacts network error: " + type(exc).__name__, flush=True)
            raise ContactsOperationError("Не удалось связаться с iCloud Contacts.")
        if len(response.content or b"") > MAX_RESPONSE_BYTES:
            raise ContactsOperationError("Ответ iCloud Contacts слишком большой; чтение остановлено.")
        if response.status_code in (401, 403):
            raise ContactsAuthenticationError("iCloud отклонил доступ к контактам. Проверьте пароль приложения.")
        if response.status_code >= 400:
            raise ContactsOperationError(f"iCloud Contacts вернул HTTP {response.status_code}.")
        try:
            return ET.fromstring(response.content), current_url
        except ET.ParseError:
            raise ContactsOperationError("iCloud Contacts вернул некорректный XML.")

    @staticmethod
    def _href(root, path):
        node = root.find(path, NS)
        return (node.text or "").strip() if node is not None else ""

    def _discover_books(self, force=False):
        if not force and self._books_cache["items"] is not None and time.time() - self._books_cache["ts"] < 3600:
            return list(self._books_cache["items"])
        root, base = self._request("PROPFIND", CARDDAV_URL, _xml_request_body("principal"), 0)
        principal = self._href(root, ".//d:current-user-principal/d:href")
        if not principal:
            root, base = self._request("PROPFIND", urljoin(CARDDAV_URL, "/.well-known/carddav"), _xml_request_body("principal"), 0)
            principal = self._href(root, ".//d:current-user-principal/d:href")
        if not principal:
            raise ContactsNotFoundError("Не найден профиль пользователя iCloud Contacts.")
        principal_url = urljoin(base, principal)
        root, principal_url = self._request("PROPFIND", principal_url, _xml_request_body("home"), 0)
        home = self._href(root, ".//c:addressbook-home-set/d:href")
        if not home:
            raise ContactsNotFoundError("Не найден набор адресных книг iCloud.")
        home_url = urljoin(principal_url, home)
        root, home_url = self._request("PROPFIND", home_url, _xml_request_body("books"), 1)
        books = []
        for response in root.findall(".//d:response", NS):
            resource_type = response.find("d:propstat/d:prop/d:resourcetype", NS)
            if resource_type is None or resource_type.find("c:addressbook", NS) is None:
                continue
            href = self._href(response, "d:href")
            if not href:
                continue
            name_node = response.find("d:propstat/d:prop/d:displayname", NS)
            books.append({"url": urljoin(home_url, href), "name": (name_node.text or "Контакты") if name_node is not None else "Контакты"})
        if not books:
            raise ContactsNotFoundError("В iCloud не найдены адресные книги.")
        self._books_cache = {"ts": time.time(), "items": books}
        return list(books)

    def status(self):
        books = self._discover_books()
        return {"connected": True, "addressbooks_count": len(books), "read_only": True, "source": "iCloud Contacts"}

    def birthdays(self, force=False):
        result = []
        for book in self._discover_books(force=force):
            try:
                root, _ = self._request("REPORT", book["url"], _query_birthdays(True), 1)
            except ContactsOperationError:
                # Некоторые CardDAV-серверы не поддерживают фильтр BDAY: читаем и сразу отбрасываем остальные поля.
                root, _ = self._request("REPORT", book["url"], _query_birthdays(False), 1)
            for node in root.findall(".//c:address-data", NS):
                contact = parse_vcard_birthday(node.text or "")
                if contact:
                    result.append(contact)
        unique = {}
        for contact in result:
            key = (contact["name"].casefold(), contact["month"], contact["day"], contact.get("year"))
            unique[key] = contact
        return list(unique.values())

    def upcoming(self, days=30, today=None, force=False):
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise ContactsError("Период дней рождения должен быть числом.")
        if days < 0 or days > 366:
            raise ContactsError("Период дней рождения: от 0 до 366 дней.")
        views = [birthday_view(contact, today) for contact in self.birthdays(force=force)]
        result = [item for item in views if 0 <= item["days_left"] <= days]
        result.sort(key=lambda item: (item["next_date"], item["name"].casefold()))
        return result
