"""Безопасное подключение iCloud Calendar через CalDAV.

Запись разрешена только в один календарь ассистента. Пароль приложения
не попадает в ответы API и сообщения об ошибках.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar, Event


LOCAL_TIMEZONE_NAME = os.environ.get("CALENDAR_TIMEZONE", "Asia/Novokuznetsk").strip() or "Asia/Novokuznetsk"
LOCAL_TZ = ZoneInfo(LOCAL_TIMEZONE_NAME)
ASSISTANT_CALENDAR_NAME = os.environ.get("CALENDAR_ASSISTANT_NAME", "Ассистент").strip() or "Ассистент"
ICLOUD_CALDAV_URL = os.environ.get("ICLOUD_CALDAV_URL", "https://caldav.icloud.com/").strip()
APPLE_ID = os.environ.get("APPLE_ID", "").strip()
APPLE_APP_PASSWORD = os.environ.get("APPLE_APP_PASSWORD", "").strip()
DEFAULT_DURATION_MINUTES = 60
DEFAULT_REMINDER_MINUTES = 15


class CalendarError(Exception):
    status = 502


class CalendarConfigurationError(CalendarError):
    status = 503


class CalendarAuthenticationError(CalendarError):
    status = 502


class CalendarValidationError(CalendarError):
    status = 400


class CalendarConfirmationRequired(CalendarValidationError):
    pass


class CalendarNotFoundError(CalendarError):
    status = 404


class CalendarConflictError(CalendarError):
    status = 409


class CalendarSafetyError(CalendarError):
    status = 403


class CalendarOperationError(CalendarError):
    status = 502


def credentials_configured() -> bool:
    return bool(APPLE_ID and APPLE_APP_PASSWORD)


def _safe_network_error(action: str, exc: Exception) -> CalendarError:
    """Не переносим текст исключения в ответ: там могут быть данные запроса."""
    response = getattr(exc, "response", None)
    http_status = getattr(response, "status_code", None)
    class_name = type(exc).__name__
    print(f"iCloud Calendar: {action}: {class_name}, HTTP {http_status or 'unknown'}", flush=True)
    if http_status in (401, 403) or "authoriz" in class_name.lower() or "authentic" in class_name.lower():
        return CalendarAuthenticationError(
            "iCloud отклонил доступ. Проверьте Apple ID и пароль приложения; основной пароль Apple не нужен."
        )
    return CalendarOperationError(f"{action}: iCloud временно недоступен или вернул ошибку ({class_name}).")


def _parse_date_or_datetime(value) -> date | datetime:
    if isinstance(value, (date, datetime)):
        return value
    raw = str(value or "").strip()
    if not raw:
        raise CalendarValidationError("Не указаны дата и время начала события.")
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return datetime.strptime(raw, "%Y-%m-%d").date()
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise CalendarValidationError("Дата должна быть в формате ГГГГ-ММ-ДД, а время — в формате ГГГГ-ММ-ДДTЧЧ:ММ.")


def _local_datetime(value) -> datetime:
    parsed = _parse_date_or_datetime(value)
    if not isinstance(parsed, datetime):
        return datetime.combine(parsed, dt_time.min, tzinfo=LOCAL_TZ)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.astimezone(LOCAL_TZ)


def _iso_local(value: datetime) -> str:
    return value.astimezone(LOCAL_TZ).isoformat(timespec="minutes")


def normalize_new_event(data: dict) -> dict:
    title = str(data.get("title") or "").strip()
    if not title:
        raise CalendarValidationError("У события должно быть название.")
    if len(title) > 300:
        raise CalendarValidationError("Название события слишком длинное (максимум 300 символов).")
    all_day = bool(data.get("all_day"))
    start_raw = data.get("start")
    end_raw = data.get("end")

    if all_day:
        start_value = _parse_date_or_datetime(start_raw)
        start_date = start_value.date() if isinstance(start_value, datetime) else start_value
        if end_raw:
            end_value = _parse_date_or_datetime(end_raw)
            end_date = end_value.date() if isinstance(end_value, datetime) else end_value
        else:
            end_date = start_date + timedelta(days=1)
        # Для удобства API одинаковые start/end означают однодневное событие.
        if end_date == start_date:
            end_date = start_date + timedelta(days=1)
        if end_date < start_date:
            raise CalendarValidationError("Дата окончания не может быть раньше даты начала.")
        if (end_date - start_date).days > 31:
            raise CalendarValidationError("В первой версии событие на весь день не может длиться больше 31 дня.")
        start_out, end_out = start_date.isoformat(), end_date.isoformat()
    else:
        start_dt = _local_datetime(start_raw)
        end_dt = _local_datetime(end_raw) if end_raw else start_dt + timedelta(minutes=DEFAULT_DURATION_MINUTES)
        if end_dt <= start_dt:
            raise CalendarValidationError("Окончание события должно быть позже начала.")
        if end_dt - start_dt > timedelta(days=7):
            raise CalendarValidationError("В первой версии событие со временем не может длиться больше 7 суток.")
        start_out, end_out = _iso_local(start_dt), _iso_local(end_dt)

    reminder = data.get("reminder_minutes", None if all_day else DEFAULT_REMINDER_MINUTES)
    if reminder in ("", "none", "None"):
        reminder = None
    if reminder is not None:
        try:
            reminder = int(reminder)
        except (TypeError, ValueError):
            raise CalendarValidationError("Напоминание должно быть указано в минутах.")
        if reminder < 0 or reminder > 40320:
            raise CalendarValidationError("Напоминание должно быть в диапазоне от 0 до 40320 минут.")

    return {
        "title": title,
        "start": start_out,
        "end": end_out,
        "all_day": all_day,
        "description": str(data.get("description") or "").strip()[:5000],
        "location": str(data.get("location") or "").strip()[:500],
        "reminder_minutes": reminder,
    }


def normalize_range(start, end=None, days: int = 1) -> tuple[datetime, datetime]:
    try:
        days = max(1, min(int(days), 31))
    except (TypeError, ValueError):
        raise CalendarValidationError("Число дней должно быть от 1 до 31.")
    start_dt = _local_datetime(start)
    if end is None:
        end_dt = start_dt + timedelta(days=days)
    else:
        end_dt = _local_datetime(end)
    if end_dt <= start_dt:
        raise CalendarValidationError("Конец периода должен быть позже начала.")
    if end_dt - start_dt > timedelta(days=366):
        raise CalendarValidationError("Период просмотра не может быть больше 366 дней.")
    return start_dt, end_dt


def _component_from_resource(resource):
    try:
        calendar_data = resource.icalendar_instance
    except Exception:
        try:
            calendar_data = Calendar.from_ical(resource.data)
        except Exception as exc:
            raise CalendarOperationError("iCloud вернул событие в неподдерживаемом формате.") from exc
    components = [item for item in calendar_data.walk() if item.name == "VEVENT"]
    if not components:
        raise CalendarOperationError("В ответе iCloud не найдено событие VEVENT.")
    return components[0]


def _event_uid(component) -> str:
    return str(component.get("UID") or "").strip()


def _event_to_dict(resource, calendar_name: str, is_assistant: bool) -> dict:
    component = _component_from_resource(resource)
    start_prop = component.get("DTSTART")
    if start_prop is None:
        raise CalendarOperationError("У события iCloud отсутствует дата начала.")
    start_value = start_prop.dt
    all_day = isinstance(start_value, date) and not isinstance(start_value, datetime)
    end_prop = component.get("DTEND")
    end_value = end_prop.dt if end_prop is not None else None
    recurring = any(key in component for key in ("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID"))

    if all_day:
        start_date = start_value
        end_date = end_value or start_date + timedelta(days=1)
        start_out, end_out = start_date.isoformat(), end_date.isoformat()
    else:
        start_dt = _local_datetime(start_value)
        end_dt = _local_datetime(end_value) if end_value else start_dt + timedelta(minutes=DEFAULT_DURATION_MINUTES)
        start_out, end_out = _iso_local(start_dt), _iso_local(end_dt)

    return {
        "uid": _event_uid(component),
        "title": str(component.get("SUMMARY") or "Без названия"),
        "start": start_out,
        "end": end_out,
        "all_day": all_day,
        "description": str(component.get("DESCRIPTION") or ""),
        "location": str(component.get("LOCATION") or ""),
        "calendar": calendar_name,
        "can_modify": bool(is_assistant and not recurring and _event_uid(component)),
        "recurring": recurring,
    }


def _start_key(value, all_day=False):
    if all_day:
        parsed = _parse_date_or_datetime(value)
        return parsed.date().isoformat() if isinstance(parsed, datetime) else parsed.isoformat()
    return _local_datetime(value).astimezone(timezone.utc).isoformat()


def _build_icalendar(norm: dict, uid: str) -> bytes:
    calendar_data = Calendar()
    calendar_data.add("PRODID", "-//ForexarhangelBot//Calendar Assistant 1.0//RU")
    calendar_data.add("VERSION", "2.0")
    calendar_data.add("CALSCALE", "GREGORIAN")
    event = Event()
    event.add("UID", uid)
    event.add("DTSTAMP", datetime.now(timezone.utc))
    event.add("SUMMARY", norm["title"])
    if norm["all_day"]:
        event.add("DTSTART", date.fromisoformat(norm["start"]))
        event.add("DTEND", date.fromisoformat(norm["end"]))
    else:
        event.add("DTSTART", _local_datetime(norm["start"]).astimezone(timezone.utc))
        event.add("DTEND", _local_datetime(norm["end"]).astimezone(timezone.utc))
    if norm["description"]:
        event.add("DESCRIPTION", norm["description"])
    if norm["location"]:
        event.add("LOCATION", norm["location"])
    if norm["reminder_minutes"] is not None:
        alarm = Alarm()
        alarm.add("ACTION", "DISPLAY")
        alarm.add("DESCRIPTION", norm["title"])
        alarm.add("TRIGGER", timedelta(minutes=-int(norm["reminder_minutes"])))
        event.add_component(alarm)
    calendar_data.add_component(event)
    return calendar_data.to_ical()


class CalendarService:
    def __init__(self, client_factory=None):
        self._client_factory = client_factory

    def _client(self):
        if not credentials_configured():
            raise CalendarConfigurationError(
                "Календарь пока не настроен: на VPS нужно указать APPLE_ID и APPLE_APP_PASSWORD."
            )
        try:
            if self._client_factory is not None:
                return self._client_factory()
            import caldav
            return caldav.DAVClient(
                url=ICLOUD_CALDAV_URL,
                username=APPLE_ID,
                password=APPLE_APP_PASSWORD,
                timeout=30,
            )
        except Exception as exc:
            raise _safe_network_error("Не удалось подготовить подключение", exc)

    def _calendars(self):
        try:
            return list(self._client().principal().calendars())
        except CalendarError:
            raise
        except Exception as exc:
            raise _safe_network_error("Не удалось получить список календарей", exc)

    @staticmethod
    def _calendar_name(calendar) -> str:
        try:
            return str(calendar.get_display_name() or "").strip()
        except Exception:
            return str(getattr(calendar, "name", "") or "").strip()

    def _assistant_calendar(self):
        matches = [cal for cal in self._calendars() if self._calendar_name(cal).casefold() == ASSISTANT_CALENDAR_NAME.casefold()]
        if not matches:
            raise CalendarNotFoundError(
                f"В iCloud не найден календарь «{ASSISTANT_CALENDAR_NAME}». Создайте его именно с этим названием."
            )
        if len(matches) > 1:
            raise CalendarSafetyError(
                f"В iCloud несколько календарей «{ASSISTANT_CALENDAR_NAME}». Переименуйте лишние, чтобы не записать не туда."
            )
        return matches[0]

    def status(self) -> dict:
        calendars = self._calendars()
        names = [self._calendar_name(cal) for cal in calendars]
        found = sum(name.casefold() == ASSISTANT_CALENDAR_NAME.casefold() for name in names)
        if not found:
            raise CalendarNotFoundError(f"Подключение работает, но календарь «{ASSISTANT_CALENDAR_NAME}» не найден.")
        if found > 1:
            raise CalendarSafetyError(f"Найдено несколько календарей «{ASSISTANT_CALENDAR_NAME}».")
        return {
            "configured": True,
            "connected": True,
            "assistant_calendar": ASSISTANT_CALENDAR_NAME,
            "calendars_count": len(names),
            "calendars": names,
            "timezone": LOCAL_TIMEZONE_NAME,
            "write_scope": "assistant_only",
        }

    def list_events(self, start, end=None, days: int = 1) -> list[dict]:
        start_dt, end_dt = normalize_range(start, end, days)
        calendars = self._calendars()
        result = []
        for calendar in calendars:
            name = self._calendar_name(calendar)
            is_assistant = name.casefold() == ASSISTANT_CALENDAR_NAME.casefold()
            try:
                resources = calendar.date_search(start_dt, end_dt, expand=True)
            except Exception as exc:
                raise _safe_network_error(f"Не удалось прочитать календарь «{name}»", exc)
            for resource in resources:
                result.append(_event_to_dict(resource, name, is_assistant))
        result.sort(key=lambda item: (item["start"], item["title"].casefold(), item["calendar"].casefold()))
        return result

    def _find_assistant_resource(self, uid: str):
        uid = str(uid or "").strip()
        if not uid or len(uid) > 300:
            raise CalendarValidationError("Некорректный идентификатор события.")
        calendar = self._assistant_calendar()
        try:
            resources = list(calendar.events())
        except Exception as exc:
            raise _safe_network_error("Не удалось найти событие", exc)
        matches = []
        for resource in resources:
            try:
                if _event_uid(_component_from_resource(resource)) == uid:
                    matches.append(resource)
            except CalendarError:
                continue
        if not matches:
            raise CalendarNotFoundError("Событие не найдено в календаре «Ассистент». Возможно, его уже изменили или удалили.")
        if len(matches) > 1:
            raise CalendarSafetyError("Найдено несколько событий с одинаковым UID — изменение остановлено.")
        return calendar, matches[0]

    def create_event(self, data: dict, confirmed: bool = False, request_id: str = "") -> dict:
        if not confirmed:
            raise CalendarConfirmationRequired("Создание события требует явного подтверждения пользователя.")
        norm = normalize_new_event(data)
        request_id = str(request_id or "").strip()
        if request_id and (len(request_id) > 100 or not re.fullmatch(r"[A-Za-z0-9_.:-]+", request_id)):
            raise CalendarValidationError("Некорректный request_id.")
        uid = (
            str(uuid.uuid5(uuid.NAMESPACE_URL, "assistant-calendar:" + request_id)) + "@assistant-vps"
            if request_id else str(uuid.uuid4()) + "@assistant-vps"
        )
        calendar = self._assistant_calendar()
        if request_id:
            try:
                _, existing = self._find_assistant_resource(uid)
                duplicate = _event_to_dict(existing, ASSISTANT_CALENDAR_NAME, True)
                duplicate["duplicate"] = True
                return duplicate
            except CalendarNotFoundError:
                pass
        try:
            calendar.save_event(ical=_build_icalendar(norm, uid))
        except Exception as exc:
            raise _safe_network_error("Не удалось создать событие", exc)
        return dict(norm, uid=uid, calendar=ASSISTANT_CALENDAR_NAME, can_modify=True, recurring=False, duplicate=False)

    @staticmethod
    def _check_expected_start(existing: dict, expected_start: str):
        if expected_start and _start_key(expected_start, existing["all_day"]) != _start_key(existing["start"], existing["all_day"]):
            raise CalendarConflictError("Событие уже изменилось в календаре. Обновите список и повторите действие.")

    def move_event(self, uid: str, start, end=None, confirmed: bool = False, expected_start: str = "") -> dict:
        if not confirmed:
            raise CalendarConfirmationRequired("Перенос события требует явного подтверждения пользователя.")
        _, resource = self._find_assistant_resource(uid)
        existing = _event_to_dict(resource, ASSISTANT_CALENDAR_NAME, True)
        if existing["recurring"]:
            raise CalendarSafetyError("Перенос повторяющихся событий пока отключён.")
        self._check_expected_start(existing, expected_start)

        if existing["all_day"]:
            new_start_date = _parse_date_or_datetime(start)
            new_start_date = new_start_date.date() if isinstance(new_start_date, datetime) else new_start_date
            old_days = (date.fromisoformat(existing["end"]) - date.fromisoformat(existing["start"])).days
            new_end = end or (new_start_date + timedelta(days=old_days)).isoformat()
        else:
            new_start_dt = _local_datetime(start)
            duration = _local_datetime(existing["end"]) - _local_datetime(existing["start"])
            new_end = end or _iso_local(new_start_dt + duration)
        norm = normalize_new_event(dict(existing, title=existing["title"], start=start, end=new_end, reminder_minutes=None))
        component = _component_from_resource(resource)
        if norm["all_day"]:
            component["DTSTART"].dt = date.fromisoformat(norm["start"])
            component["DTEND"].dt = date.fromisoformat(norm["end"])
        else:
            component["DTSTART"].dt = _local_datetime(norm["start"]).astimezone(timezone.utc)
            component["DTEND"].dt = _local_datetime(norm["end"]).astimezone(timezone.utc)
        try:
            resource.save()
        except Exception as exc:
            raise _safe_network_error("Не удалось перенести событие", exc)
        return dict(norm, uid=uid, calendar=ASSISTANT_CALENDAR_NAME, can_modify=True, recurring=False, duplicate=False)

    def delete_event(self, uid: str, confirmed: bool = False, expected_start: str = "") -> dict:
        if not confirmed:
            raise CalendarConfirmationRequired("Удаление события требует явного подтверждения пользователя.")
        _, resource = self._find_assistant_resource(uid)
        existing = _event_to_dict(resource, ASSISTANT_CALENDAR_NAME, True)
        if existing["recurring"]:
            raise CalendarSafetyError("Удаление повторяющихся событий пока отключено.")
        self._check_expected_start(existing, expected_start)
        try:
            resource.delete()
        except Exception as exc:
            raise _safe_network_error("Не удалось удалить событие", exc)
        return {"deleted": True, "uid": uid, "title": existing["title"], "start": existing["start"]}
