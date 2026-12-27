from datetime import datetime
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app
import test_calendar_bridge as fx

for path in (app.PENDING_FILE, app.STATE_FILE):
    if os.path.exists(path):
        os.remove(path)

fixed = datetime(2026, 12, 27, 10, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed
service, assistant, other = fx.make_service()
app.CAL = service

class EmptyBirthdays:
    def upcoming(self, days=30, today=None, force=False):
        return []
    def status(self):
        return {"connected": True, "addressbooks_count": 1, "read_only": True}

app.BIRTHDAYS = EmptyBirthdays()
work = fx.add_resource(other, "Рабочее совещание", start="2026-12-28T14:30", end="2026-12-28T15:30", uid="work-calendar")


def fake_calendar_ai(messages, expect_json=False):
    prompt = messages[0]["content"]
    if "ОДНО событие" in prompt:
        return {"title": "Встреча с Петровым", "date": "2026-12-28", "start_time": "14:00",
                "end_time": None, "duration_minutes": 90, "all_day": False,
                "location": "Офис", "description": "Обсудить график", "reminder_minutes": 15}
    if "новую дату и время переноса" in prompt:
        return {"date": "2026-12-29", "time": "16:30"}
    raise AssertionError("Неожиданный запрос ИИ: " + prompt[:100])


app.kimi_chat = fake_calendar_ai


def callback(data, cid="cb"):
    app.handle_callback({"id": cid, "from": {"id": 111}, "data": data,
                         "message": {"message_id": 10, "chat": {"id": 111}}})


def last_button(prefix):
    for message in reversed(tg_sent + tg_edited):
        markup = message.get("reply_markup") or {}
        for row in markup.get("inline_keyboard") or []:
            for button in row:
                if button.get("callback_data", "").startswith(prefix):
                    return button["callback_data"]
    raise AssertionError("Кнопка не найдена: " + prefix)


assert "Календарь" in str(app.MENU_ROWS)
assert "5.4.0" in app.build_version_report()
assert "iCloud" in app.build_version_report()
assert app.handle_natural_calendar(111, "Завтра позвонить Степанову") is False

# Отмена создания: ни одного обращения на запись.
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Добавь встречу с Петровым завтра в 14:00"})
preview = tg_sent[-1]
assert "Встреча с Петровым" in preview["text"]
assert "14:00–15:30" in preview["text"], preview["text"]
assert "В это время уже есть" in preview["text"] and "Рабочее совещание" in preview["text"]
assert assistant.resources == []
callback(last_button("calno:"), "cancel-create")
assert assistant.resources == []
assert "не создано" in tg_edited[-1]["text"]

# Создание только после подтверждения; повторная кнопка не создаёт дубль.
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Добавь встречу с Петровым завтра в 14:00"})
create_callback = last_button("calok:")
assert assistant.resources == []
callback(create_callback, "create")
assert len(assistant.resources) == 1
created_uid = fx.component(assistant.resources[0])["UID"].to_ical().decode()
assert "Событие создано" in tg_edited[-1]["text"]
callback(create_callback, "create-double")
assert len(assistant.resources) == 1

# Просмотр показывает оба календаря, но кнопки изменения есть только у «Ассистента».
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/calendar завтра"})
agenda = tg_sent[-1]
assert "Встреча с Петровым" in agenda["text"] and "Рабочее совещание" in agenda["text"]
assert "только просмотр" in agenda["text"]
move_buttons = [b for row in agenda["reply_markup"]["inline_keyboard"] for b in row if b["text"].startswith("Перенести")]
delete_buttons = [b for row in agenda["reply_markup"]["inline_keyboard"] for b in row if b["text"].startswith("Удалить")]
assert len(move_buttons) == 1 and len(delete_buttons) == 1

# Перенос: сначала новый срок, затем отдельное подтверждение.
callback(move_buttons[0]["callback_data"], "move-ask")
assert assistant.resources[0].save_calls == 0
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "завтра в 16:30"})
move_preview = tg_sent[-1]
assert "Перенести событие?" in move_preview["text"] and "16:30–18:00" in move_preview["text"]
assert assistant.resources[0].save_calls == 0
move_confirm = last_button("calmoveok:")
callback(move_confirm, "move-confirm")
moved_component = fx.component(assistant.resources[0])
assert moved_component["DTSTART"].dt.hour == 9  # 16:30 UTC+7 -> 09:30 UTC
assert moved_component["DTEND"].dt.hour == 11
assert assistant.resources[0].save_calls == 1
callback(move_confirm, "move-double")
assert assistant.resources[0].save_calls == 1

# Удаление можно отменить; повторно — удалить только после подтверждения.
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/calendar 29.12.2026"})
delete_cb = last_button("caldel:")
callback(delete_cb, "delete-ask")
delete_confirm = last_button("caldelok:")
callback(last_button("caldelno:"), "delete-cancel")
assert len(assistant.resources) == 1
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/calendar 29.12.2026"})
callback(last_button("caldel:"), "delete-ask-2")
delete_confirm = last_button("caldelok:")
callback(delete_confirm, "delete-confirm")
assert len(assistant.resources) == 0 and len(other.resources) == 1
callback(delete_confirm, "delete-double")
assert len(other.resources) == 1

# Естественная просьба об удалении не удаляет текстом, а ведёт к безопасным кнопкам.
before = len(tg_sent)
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Удали рабочее совещание из календаря"})
assert len(other.resources) == 1 and "кнопки" in tg_sent[-1]["text"]

# HTTP API для Kimi: тот же запрет записи без подтверждения и проверка ключа.
try:
    app.calendar_events_api(start="2026-12-28", x_api_key="wrong")
    raise AssertionError("Чужой ключ принят")
except app.HTTPException as exc:
    assert exc.status_code == 401

api_create = app.CalendarCreateApiRequest(title="Событие Kimi", start="2026-12-30T10:00", confirmed=False, request_id="kimi-1")
try:
    app.calendar_create_event_api(api_create, x_api_key="secret-agent-key")
    raise AssertionError("API создал без подтверждения")
except app.calendar_bridge.CalendarConfirmationRequired:
    pass
assert assistant.resources == []
api_create.confirmed = True
api_created = app.calendar_create_event_api(api_create, x_api_key="secret-agent-key")
assert api_created["uid"] and len(assistant.resources) == 1
api_events = app.calendar_events_api(start="2026-12-30", x_api_key="secret-agent-key")
assert api_events["count"] == 1 and api_events["write_scope"] == "assistant_only"
try:
    app.calendar_move_event_api(api_created["uid"], app.CalendarMoveApiRequest(
        start="2026-12-30T12:00", confirmed=True, expected_start="2026-12-30T09:00"), x_api_key="secret-agent-key")
    raise AssertionError("API принял устаревший снимок")
except app.calendar_bridge.CalendarConflictError:
    pass
api_moved = app.calendar_move_event_api(api_created["uid"], app.CalendarMoveApiRequest(
    start="2026-12-30T12:00", confirmed=True, expected_start=api_created["start"]), x_api_key="secret-agent-key")
assert api_moved["end"] == "2026-12-30T13:00+07:00"
try:
    app.calendar_delete_event_api(api_created["uid"], app.CalendarDeleteApiRequest(confirmed=False), x_api_key="secret-agent-key")
    raise AssertionError("API удалил без подтверждения")
except app.calendar_bridge.CalendarConfirmationRequired:
    pass
assert len(assistant.resources) == 1

# Секреты Apple не появляются в безопасном тексте ошибок.
app.calendar_bridge.APPLE_APP_PASSWORD = "very-secret-apple-password"
assert "very-secret-apple-password" not in app.safe_runtime_error(RuntimeError("bad very-secret-apple-password"))

print("CALENDAR BOT + API TESTS PASSED")
