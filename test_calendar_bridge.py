from datetime import date, datetime, timedelta, timezone
import uuid

import calendar_bridge as cb
from icalendar import Calendar


class FakeEvent:
    def __init__(self, calendar, data):
        self.calendar = calendar
        self.data = data
        self._ical = Calendar.from_ical(data)
        self.url = "https://fake.local/" + uuid.uuid4().hex + ".ics"
        self.save_calls = 0
        self.delete_calls = 0

    @property
    def icalendar_instance(self):
        return self._ical

    def save(self):
        self.save_calls += 1
        self.data = self._ical.to_ical()

    def delete(self):
        self.delete_calls += 1
        self.calendar.resources.remove(self)


class FakeCalendar:
    def __init__(self, name):
        self.name = name
        self.resources = []
        self.save_calls = 0

    def get_display_name(self):
        return self.name

    def events(self):
        return list(self.resources)

    def save_event(self, ical):
        self.save_calls += 1
        resource = FakeEvent(self, ical)
        self.resources.append(resource)
        return resource

    def date_search(self, start, end, expand=True):
        found = []
        for resource in self.resources:
            component = cb._component_from_resource(resource)
            value = component["DTSTART"].dt
            if isinstance(value, datetime):
                value = cb._local_datetime(value)
                marker = value
            else:
                marker = datetime.combine(value, datetime.min.time(), tzinfo=cb.LOCAL_TZ)
            if start <= marker < end:
                found.append(resource)
        return found


class FakePrincipal:
    def __init__(self, calendars):
        self._calendars = calendars

    def calendars(self):
        return list(self._calendars)


class FakeClient:
    def __init__(self, calendars):
        self._calendars = calendars

    def principal(self):
        return FakePrincipal(self._calendars)


def make_service(with_other=True):
    assistant = FakeCalendar("Ассистент")
    other = FakeCalendar("Работа") if with_other else None
    calendars = [assistant] + ([other] if other else [])
    service = cb.CalendarService(client_factory=lambda: FakeClient(calendars))
    return service, assistant, other


def component(resource):
    return cb._component_from_resource(resource)


def add_resource(calendar, title="Событие", start="2026-12-28T14:00", end="2026-12-28T15:00", uid=None, all_day=False, rrule=False):
    norm = cb.normalize_new_event({"title": title, "start": start, "end": end, "all_day": all_day, "reminder_minutes": None})
    uid = uid or (uuid.uuid4().hex + "@fake")
    data = cb._build_icalendar(norm, uid)
    if rrule:
        parsed = Calendar.from_ical(data)
        for item in parsed.walk("VEVENT"):
            item.add("RRULE", {"FREQ": "DAILY"})
        data = parsed.to_ical()
    resource = FakeEvent(calendar, data)
    calendar.resources.append(resource)
    return resource


cb.APPLE_ID = "test@example.com"
cb.APPLE_APP_PASSWORD = "secret-app-password"

norm = cb.normalize_new_event({"title": "Встреча", "start": "2026-12-28T14:00"})
assert norm["end"] == "2026-12-28T15:00+07:00", norm
assert norm["reminder_minutes"] == 15
all_day = cb.normalize_new_event({"title": "День рождения", "start": "2026-12-28", "all_day": True})
assert all_day["end"] == "2026-12-29" and all_day["reminder_minutes"] is None
try:
    cb.normalize_new_event({"title": "Ошибка", "start": "2026-12-28T15:00", "end": "2026-12-28T14:00"})
    raise AssertionError("Неверное окончание принято")
except cb.CalendarValidationError:
    pass

service, assistant, other = make_service()
assert service.status()["write_scope"] == "assistant_only"
try:
    service.create_event({"title": "Не создавать", "start": "2026-12-28T14:00"}, confirmed=False)
    raise AssertionError("Создание без подтверждения")
except cb.CalendarConfirmationRequired:
    pass
assert assistant.resources == []

created = service.create_event({"title": "Встреча с Петровым", "start": "2026-12-28T14:00", "location": "Офис"},
                               confirmed=True, request_id="test-create-1")
assert created["start"] == "2026-12-28T14:00+07:00"
assert created["end"] == "2026-12-28T15:00+07:00"
assert len(assistant.resources) == 1 and other.resources == []
created_component = component(assistant.resources[0])
assert created_component["DTSTART"].dt.utcoffset() == timedelta(0)
assert created_component["DTSTART"].dt.hour == 7
assert created_component.get("RRULE") is None
assert any(item.name == "VALARM" for item in created_component.subcomponents)
assert created_component["UID"].to_ical().decode() == created["uid"]

# Повтор с тем же request_id — возвращает существующее, не создаёт дубль.
duplicate = service.create_event({"title": "Другой заголовок", "start": "2026-12-29T10:00"},
                                 confirmed=True, request_id="test-create-1")
assert duplicate["duplicate"] is True and len(assistant.resources) == 1

other_resource = add_resource(other, "Рабочая встреча", uid="work-1")
events = service.list_events("2026-12-28", "2026-12-29")
assert len(events) == 2
assert next(item for item in events if item["uid"] == created["uid"])["can_modify"] is True
assert next(item for item in events if item["uid"] == "work-1")["can_modify"] is False

# Перенос без подтверждения и при неактуальном снимке запрещён.
try:
    service.move_event(created["uid"], "2026-12-28T16:30", confirmed=False)
    raise AssertionError("Перенос без подтверждения")
except cb.CalendarConfirmationRequired:
    pass
try:
    service.move_event(created["uid"], "2026-12-28T16:30", confirmed=True, expected_start="2026-12-28T10:00")
    raise AssertionError("Перенос устаревшего снимка")
except cb.CalendarConflictError:
    pass
moved = service.move_event(created["uid"], "2026-12-28T16:30", confirmed=True, expected_start=created["start"])
assert moved["end"] == "2026-12-28T17:30+07:00", moved
assert component(assistant.resources[0])["DTSTART"].dt.hour == 9

# Другой календарь недоступен для записи даже по известному UID.
try:
    service.delete_event("work-1", confirmed=True)
    raise AssertionError("Удаление из чужого календаря")
except cb.CalendarNotFoundError:
    pass
assert other_resource.delete_calls == 0

recurring = add_resource(assistant, "Повтор", start="2026-12-30T10:00", end="2026-12-30T11:00", rrule=True)
recurring_view = next(item for item in service.list_events("2026-12-30", "2026-12-31") if item["title"] == "Повтор")
assert recurring_view["can_modify"] is False and recurring_view["recurring"] is True
try:
    service.move_event(recurring_view["uid"], "2026-12-30T12:00", confirmed=True)
    raise AssertionError("Перенос повторяющегося события")
except cb.CalendarSafetyError:
    pass
try:
    service.delete_event(recurring_view["uid"], confirmed=True)
    raise AssertionError("Удаление повторяющегося события")
except cb.CalendarSafetyError:
    pass

try:
    service.delete_event(created["uid"], confirmed=False)
    raise AssertionError("Удаление без подтверждения")
except cb.CalendarConfirmationRequired:
    pass
deleted = service.delete_event(created["uid"], confirmed=True, expected_start=moved["start"])
assert deleted["deleted"] is True
assert all(cb._event_uid(component(item)) != created["uid"] for item in assistant.resources)

# Одноимённые календари останавливают запись.
assistant2 = FakeCalendar("ассистент")
ambiguous = cb.CalendarService(client_factory=lambda: FakeClient([assistant, assistant2]))
try:
    ambiguous.status()
    raise AssertionError("Дубль названия не замечен")
except cb.CalendarSafetyError:
    pass

missing = cb.CalendarService(client_factory=lambda: FakeClient([other]))
try:
    missing.status()
    raise AssertionError("Отсутствие Ассистента не замечено")
except cb.CalendarNotFoundError:
    pass

# Текст ошибки и журнал не содержат пароль приложения.
class AuthFailure(Exception):
    def __init__(self):
        super().__init__("secret-app-password")
        self.response = type("Resp", (), {"status_code": 401})()

class BadClient:
    def principal(self):
        raise AuthFailure()

bad = cb.CalendarService(client_factory=lambda: BadClient())
try:
    bad.status()
    raise AssertionError("Ошибка авторизации не обработана")
except cb.CalendarAuthenticationError as exc:
    assert "secret-app-password" not in str(exc)

print("CALENDAR BRIDGE TESTS PASSED")
