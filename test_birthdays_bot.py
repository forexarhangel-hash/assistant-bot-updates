from datetime import date, datetime
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app
import test_calendar_bridge as fx
import birthdays_bridge as bb

for path in (app.PENDING_FILE, app.STATE_FILE):
    if os.path.exists(path):
        os.remove(path)
app.now_nsk = lambda: datetime(2026, 12, 27, 10, 0, tzinfo=app.NSK)
service, assistant, other = fx.make_service()
app.CAL = service


class FakeBirthdays:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def upcoming(self, days=30, today=None, force=False):
        self.calls.append((days, today, force))
        if self.fail:
            raise bb.ContactsOperationError("Учебная недоступность контактов")
        today = today or date(2026, 12, 27)
        raw = [
            {"name": "Мария", "month": 12, "day": 27, "year": None},
            {"name": "Иван Петров", "month": 12, "day": 28, "year": 1985},
            {"name": "Поздний", "month": 7, "day": 20, "year": None},
        ]
        items = [bb.birthday_view(item, today) for item in raw]
        return [item for item in items if 0 <= item["days_left"] <= days]

    def status(self):
        if self.fail:
            raise bb.ContactsOperationError("Учебная недоступность контактов")
        return {"connected": True, "addressbooks_count": 2, "read_only": True}


fake = FakeBirthdays()
app.BIRTHDAYS = fake

assert "5.4.0" in app.build_version_report()
assert "menu:birthdays" in str(app.MORE_MENU_ROWS)

app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/birthdays"})
message = tg_sent[-1]
assert "Иван Петров" in message["text"] and "завтра" in message["text"] and "41" in message["text"]
assert "Мария" in message["text"] and "Только чтение" in message["text"]
assert "Поздний" not in message["text"]
assert "TEL" not in message["text"]

# Кнопки периода и главное меню.
app.handle_callback({"id": "bd0", "from": {"id": 111}, "data": "bdays:0", "message": {"message_id": 50, "chat": {"id": 111}}})
assert "Мария" in tg_edited[-1]["text"] and "Иван Петров" not in tg_edited[-1]["text"]
app.handle_callback({"id": "bdm", "from": {"id": 111}, "data": "menu:birthdays", "message": {"message_id": 50, "chat": {"id": 111}}})
assert "Дни рождения" in tg_edited[-1]["text"]

# Естественная команда без ИИ.
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Дни рождения"})
assert "Дни рождения" in tg_sent[-1]["text"] and "Иван Петров" in tg_sent[-1]["text"]

# День рождения включается в календарь как read-only событие на весь день.
fx.add_resource(other, "Обычное событие", start="2026-12-28T10:00", end="2026-12-28T11:00", uid="ordinary")
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/calendar завтра"})
agenda = tg_sent[-1]["text"]
assert "Обычное событие" in agenda and "День рождения — Иван Петров" in agenda
assert "Контакты iCloud" in agenda
buttons = [b for row in tg_sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
assert not any("День рождения" in b.get("text", "") for b in buttons)

# Сбой CardDAV не мешает читать обычные события.
app.BIRTHDAYS = FakeBirthdays(fail=True)
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/calendar завтра"})
assert "Обычное событие" in tg_sent[-1]["text"] and "не загружены" in tg_sent[-1]["text"]
app.BIRTHDAYS = fake

# API Kimi доступен только по ключу и только для чтения.
try:
    app.contacts_birthdays_api(days=30, x_api_key="wrong")
    raise AssertionError("Неверный ключ принят")
except app.HTTPException as exc:
    assert exc.status_code == 401
result = app.contacts_birthdays_api(days=30, x_api_key="secret-agent-key")
assert result["count"] == 2 and result["read_only"] is True
assert app.contacts_status_api(x_api_key="secret-agent-key")["addressbooks_count"] == 2
for route in app.app.routes:
    if getattr(route, "path", "").startswith("/contacts/"):
        assert route.methods == {"GET"}

# Неверный период не вызывает чтение контактов.
before = len(fake.calls)
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/birthdays 9999"})
assert len(fake.calls) == before and "0 до 366" in tg_sent[-1]["text"]

print("BIRTHDAYS BOT + API TESTS PASSED")
