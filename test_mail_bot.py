import json
import os
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TMP = tempfile.TemporaryDirectory(prefix="mail_bot_test_")
os.environ["DATA_DIR"] = TMP.name
os.environ["TELEGRAM_BOT_TOKEN"] = "test-token"
os.environ["TELEGRAM_OWNER_ID"] = "111"
os.environ["TODOIST_API_TOKEN"] = "test-todoist"
os.environ["MOONSHOT_API_KEY"] = "test-kimi"
os.environ["AGENT_KEY"] = "test-agent-key-long"
os.environ["YANDEX_EMAIL"] = "owner@yandex.ru"
os.environ["YANDEX_APP_PASSWORD"] = "test-app-password"
sys.path.insert(0, str(ROOT / "agent"))
import app

sent = []


class Resp:
    def __init__(self, obj):
        self._obj = obj
        self.status_code = 200
        self.content = json.dumps(obj).encode()
        self.text = self.content.decode()

    def json(self):
        return self._obj


def fake_post(url, json=None, **kwargs):
    if "api.telegram.org" in url:
        if url.endswith("sendMessage"):
            sent.append(json)
            return Resp({"ok": True, "result": {"message_id": len(sent)}})
        return Resp({"ok": True, "result": True})
    raise AssertionError("Unexpected HTTP POST: " + url)


def fake_get(url, **kwargs):
    if "api.telegram.org" in url:
        return Resp({"ok": True, "result": []})
    raise AssertionError("Unexpected HTTP GET: " + url)


app.requests = types.SimpleNamespace(post=fake_post, get=fake_get, request=lambda *a, **k: (_ for _ in ()).throw(AssertionError("Unexpected request")))

# Только владелец получает доступ к почтовому обзору.
app.handle_message({"from": {"id": 999}, "chat": {"id": 999}, "text": "/mail"})
assert sent == []
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/mail"})
assert sent and "Яндекс Почта" in sent[-1]["text"]
assert "Отправка отключена" in sent[-1]["text"]
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "почта"})
assert "Яндекс Почта" in sent[-1]["text"]

# Поиск через кнопку и естественный ввод.
search_calls = []
app.mail_run_search = lambda chat_id, query: search_calls.append((chat_id, query))
app.handle_callback({"id": "cb1", "from": {"id": 111}, "data": "mailsearch", "message": {"message_id": 1, "chat": {"id": 111}}})
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Роснедр"})
assert search_calls == [(111, "Роснедр")]

# Черновик по кнопке: только сохранение, sent=False, отправки нет.
draft_calls = []
app.MAIL.create_draft = lambda message_id, instructions="": draft_calls.append((message_id, instructions)) or {
    "folder": "Черновики", "to": "sender@example.com", "sent": False,
}
app.handle_callback({"id": "cb2", "from": {"id": 111}, "data": "maildraft:7", "message": {"message_id": 2, "chat": {"id": 111}}})
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "подготовь сам"})
assert draft_calls == [(7, "подготовь сам")]
assert "НЕ отправлено" in sent[-1]["text"]

# API: закрыт чужим ключом, в статусе явно отключены SMTP и удаление.
try:
    app.mail_status_api(x_api_key="wrong")
    raise AssertionError("Unauthorized mail status accepted")
except Exception as exc:
    assert getattr(exc, "status_code", None) == 401
status = app.mail_status_api(x_api_key="test-agent-key-long")
assert status["configured"] and status["send_enabled"] is False and status["permanent_delete_enabled"] is False
assert "test-app-password" not in json.dumps(status)

# API проверки почты вызывает только выбранный безопасный метод.
poll_calls = []
app.MAIL.poll = lambda force=False: poll_calls.append(("poll", force)) or {"processed": 0}
app.MAIL.ingest_recent = lambda recent: poll_calls.append(("recent", recent)) or {"processed": recent}
app.mail_check_api(app.MailCheckApiRequest(recent=0), x_api_key="test-agent-key-long")
app.mail_check_api(app.MailCheckApiRequest(recent=3), x_api_key="test-agent-key-long")
assert poll_calls == [("poll", True), ("recent", 3)]

# Почтовая задача сохраняет источник и корректно преобразует приоритет.
task_payloads = []
app.find_project_by_name = lambda name: {"id": "INB", "name": "Inbox"}
app.filter_known_labels = lambda labels: []
app.create_todoist_task = lambda norm: task_payloads.append(norm) or {"id": "T1"}
created = app.mail_create_task_callback(
    {"content": "Подготовить ответ", "project_name": "Inbox", "due_date": "2026-12-28", "due_time": "15:00", "priority_ui": 1, "description": "Контекст"},
    {"id": 7, "dedupe_key": "mail-key", "from_name": "Иван", "from_email": "ivan@example.com", "subject": "Проект"},
)
assert created["id"] == "T1" and task_payloads[0]["priority"] == 4
assert "письмо #7" in task_payloads[0]["description"] and "ivan@example.com" in task_payloads[0]["description"]

# Событие создаётся по разрешённой автономии с детерминированным request_id против дублей.
event_calls = []
app.CAL = types.SimpleNamespace(create_event=lambda payload, confirmed, request_id: event_calls.append((payload, confirmed, request_id)) or {"uid": "E1"})
message = {"id": 7, "dedupe_key": "mail-key", "from_email": "ivan@example.com", "subject": "Проект"}
app.mail_create_event_callback({"title": "Совещание", "start": "2026-12-29T10:00", "all_day": False, "description": ""}, message, 0)
app.mail_create_event_callback({"title": "Совещание", "start": "2026-12-29T10:00", "all_day": False, "description": ""}, message, 0)
assert event_calls[0][1] is True and event_calls[0][2] == event_calls[1][2]

# Тихие часы не дают фонового уведомления.
app.is_quiet_time = lambda now: True
assert app.mail_notify(7) is False

# В исходнике нет SMTP-клиента или команды EXPUNGE.
app_source = (ROOT / "agent" / "app.py").read_text(encoding="utf-8")
mail_source = (ROOT / "agent" / "mail_assistant.py").read_text(encoding="utf-8")
assert "smtplib" not in app_source + mail_source
assert ".expunge" not in mail_source
assert "@app.post(\"/mail/send" not in app_source

print("MAIL BOT/API TESTS PASSED")
TMP.cleanup()
