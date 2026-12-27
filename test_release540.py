import asyncio
import json
import os
import sys
import tempfile
import types
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TMP = tempfile.TemporaryDirectory(prefix="release540_")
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
        sent.append((url.rsplit("/", 1)[-1], json))
        return Resp({"ok": True, "result": {"message_id": len(sent)}})
    raise AssertionError("Unexpected HTTP POST: " + url)


app.requests = types.SimpleNamespace(post=fake_post, get=lambda *a, **k: Resp({"ok": True, "result": []}))

# Главное меню содержит шесть кнопок; все прежние разделы остаются в подменю.
assert len([button for row in app.MENU_ROWS for button in row]) == 6
assert {button[1] for row in app.MENU_ROWS for button in row} == {
    "menu:today", "menu:add", "menu:mail", "menu:calendar", "menu:tasks", "menu:more"
}
assert "menu:focus" in str(app.TASKS_MENU_ROWS)
assert "menu:birthdays" in str(app.MORE_MENU_ROWS)
assert "menu:ufc" in str(app.MORE_MENU_ROWS)

# Почта участвует в deep health; свежая ошибка сразу делает контур неисправным.
app.PROCESS_STARTED_AT = app.time.time() - 400
app.record_runtime("telegram")
app.record_runtime("scheduler")
app.record_runtime("mail")
assert app.runtime_health()["ok"]
assert app.runtime_health()["mail_ok"]
app.record_runtime("mail", RuntimeError("IMAP unavailable"))
runtime = app.runtime_health()
assert not runtime["ok"] and not runtime["mail_ok"]
assert "IMAP unavailable" in runtime["mail_last_error"]
try:
    app.health(deep=True)
except app.HTTPException as exc:
    assert exc.status_code == 503
else:
    raise AssertionError("Deep health ignored mail failure")
app.record_runtime("mail")
assert app.runtime_health()["ok"]
status = app.mail_status_api(x_api_key="test-agent-key-long")
assert status["runtime_ok"] and status["runtime_stale_after"] == app.mail_stale_after()

# Один сбой не шлёт поток сообщений: предупреждение одно, восстановление одно.
app.save_json(app.STATE_FILE, {})
app.send_msg = lambda chat_id, text, **kwargs: sent.append(("direct", {"text": text})) or True
app.is_quiet_time = lambda *a, **k: False
assert app.mail_health_alert(error=RuntimeError("third"))
assert not app.mail_health_alert(error=RuntimeError("repeat"))
assert len([x for x in sent if "фоновая проверка" in x[1]["text"]]) == 1
assert app.mail_health_alert(recovered=True)
assert not app.mail_health_alert(recovered=True)
assert len([x for x in sent if "восстановилась" in x[1]["text"]]) == 1

# Почтовый дайджест работает независимо от утреннего плана.
settings = app.bot_settings()
settings.update({
    "morning_digest": False, "evening_digest": False, "weekly_backup": False,
    "mail_digest_enabled": True, "mail_digest_time": "08:30",
    "mail_digest_weekdays": [0, 1, 2, 3, 4, 5, 6],
})
app.save_bot_settings(settings)
app.save_json(app.STATE_FILE, {})
digest_calls = []
real_send_mail_digest = app.send_mail_digest
app.send_mail_digest = lambda *a, **kw: digest_calls.append((a, kw)) or True
app.check_scheduled_operations(datetime(2026, 12, 28, 8, 30, tzinfo=app.NSK))
assert len(digest_calls) == 1 and digest_calls[0][1]["automatic"]
assert app.load_json(app.STATE_FILE, {})["last_mail_digest"] == "2026-12-28"
assert "last_morning_digest" not in app.load_json(app.STATE_FILE, {})
app.send_mail_digest = real_send_mail_digest

# Настройки времени, дней и содержимого валидируются.
settings = app.bot_settings()
settings["mail_digest_time"] = "wrong"
settings["mail_digest_weekdays"] = [0, 0, 6, 9]
clean = app.save_bot_settings(settings)
assert clean["mail_digest_time"] == "08:30"
assert clean["mail_digest_weekdays"] == [0, 6]
assert "Пн" in app.mail_digest_settings_text() and "Вс" in app.mail_digest_settings_text()

# Автоматический пустой дайджест не отправляется; важный фильтр сохраняет действия и ответы.
real_digest = app.MAIL.digest
real_send_buttons = app.send_buttons
button_calls = []
app.send_buttons = lambda *a, **kw: button_calls.append((a, kw)) or True
app.MAIL.digest = lambda **kw: {"total": 0, "important": [], "actions": [], "replies": [], "silent": [],
                                  "auto_archived": [], "items": [], "quiet_items": []}
settings = app.bot_settings()
settings["mail_digest_skip_empty"] = True
app.save_bot_settings(settings)
assert app.send_mail_digest(111, automatic=True) is None
assert not button_calls
app.MAIL.digest = real_digest
app.send_buttons = real_send_buttons

now = app.now_nsk().isoformat()
items = [
    {"id": 1, "received_at": now, "digest_at": "", "importance": 1, "action_required": False, "reply_needed": False},
    {"id": 2, "received_at": now, "digest_at": "", "importance": 4, "action_required": False, "reply_needed": False},
    {"id": 3, "received_at": now, "digest_at": "", "importance": 1, "action_required": True, "reply_needed": False},
    {"id": 4, "received_at": now, "digest_at": "", "importance": 1, "action_required": False, "reply_needed": True},
]
real_list = app.MAIL.store.list
app.MAIL.store.list = lambda limit=100: items
try:
    filtered = app.MAIL.digest(days=1, important_only=True)
    assert filtered["total"] == 3
    assert {x["id"] for x in filtered["items"]} == {2, 3, 4}
finally:
    app.MAIL.store.list = real_list

# Пользовательские ошибки — 400, отсутствующие объекты — 404, внешний IMAP — 502.
async def status_for(exc):
    response = await app.mail_error_handler(None, exc)
    return response.status_code


assert asyncio.run(status_for(app.mail_assistant.MailValidationError("bad input"))) == 400
assert asyncio.run(status_for(app.mail_assistant.MailNotFoundError("missing"))) == 404
assert asyncio.run(status_for(app.mail_assistant.MailError("imap failed"))) == 502
assert app.mail_assistant.MailConfigurationError("not configured").status == 400

# Прямые зависимости полностью закреплены, lock-файл существует и содержит их.
requirements = {}
for line in (ROOT / "agent" / "requirements.txt").read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#"):
        assert "==" in line and not any(x in line for x in (">=", "<", "~=")), line
        name, version = line.split("==", 1)
        requirements[name.lower().replace("_", "-")] = version
lock = {}
for line in (ROOT / "agent" / "requirements.lock").read_text().splitlines():
    if "==" in line and not line.startswith("#"):
        name, version = line.strip().split("==", 1)
        lock[name.lower().replace("_", "-")] = version
for name, version in requirements.items():
    assert lock[name] == version, (name, version, lock.get(name))

print("RELEASE 5.4.0 TESTS PASSED")
TMP.cleanup()
