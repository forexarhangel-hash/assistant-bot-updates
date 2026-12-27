import json
import os
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TMP = tempfile.TemporaryDirectory(prefix="mail_features_bot_")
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


app.requests = types.SimpleNamespace(post=fake_post, get=lambda *a, **k: Resp({"ok": True, "result": []}),
                                     request=lambda *a, **k: (_ for _ in ()).throw(AssertionError("Unexpected request")))


def callback(data):
    app.handle_callback({"id": "cb" + data, "from": {"id": 111}, "data": data,
                         "message": {"message_id": 10, "chat": {"id": 111}}})


def add_message(mid, sender="sender@example.net", action=1):
    item = {
        "dedupe_key": "feature-key-" + str(mid), "message_id": "m" + str(mid),
        "thread_id": "feature-thread-" + str(mid), "references": "", "folder": "INBOX",
        "uid": mid, "uidvalidity": "1", "from_name": "Sender", "from_email": sender,
        "to_value": "owner@yandex.ru", "subject": "Рабочее письмо",
        "received_at": "2026-12-27T12:00:00+07:00", "body_text": "Нужно ответить",
        "snippet": "Нужно ответить", "bulk": 0,
    }
    db_id, created = app.MAIL.store.insert_message(item, [])
    analysis = {"category": "work", "importance": 4, "summary": "Нужно ответить",
                "action_required": bool(action), "reply_needed": False, "confidence": 0.9,
                "tasks": [{"content": "Ответить на письмо", "due_date": None, "due_time": None,
                           "priority_ui": 2, "project_name": "Inbox", "description": ""}],
                "events": [], "reply_draft": "", "follow_up_date": "2026-12-30",
                "mark_read": False, "ai_used": True}
    app.MAIL.store.save_analysis(db_id, analysis)
    app.MAIL.store.sync_followup(app.MAIL.store.get(db_id, include_body=False), analysis)
    return db_id


# Естественная команда создаёт правило, обзор и API показывают его.
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "всегда архивируй письма от news@example.com"})
assert app.MAIL.store.rule_for_sender("news@example.com")["mode"] == "archive"
callback("mailrules")
assert sent[-1][1]["text"].startswith("<b>Правила отправителей</b>")
rule = app.mail_rule_create_api(app.MailRuleApiRequest(match_value="example.org", mode="quiet", no_tasks=True),
                                x_api_key="test-agent-key-long")
assert rule["mode"] == "quiet" and rule["no_tasks"] == 1
assert len(app.mail_rules_api(x_api_key="test-agent-key-long")["items"]) == 2

# Карточка дополнительных действий и правило отправителя доступны владельцу.
mid = add_message(1)
callback("mailmore:" + str(mid))
assert "Дополнительные действия" in sent[-1][1]["text"]
callback("mailrulesender:" + str(mid))
assert "Правило для sender@example.net" in sent[-1][1]["text"]
callback("mailruleadd:" + str(mid) + ":important")
assert app.MAIL.store.rule_for_sender("sender@example.net")["mode"] == "important"

# Быстрый разбор: карточка открывается, действие завершает письмо и не создаёт дубль.
callback("mailreview")
assert "Письмо #" + str(mid) in sent[-1][1]["text"]
callback("mailreviewkeep:" + str(mid))
assert app.MAIL.store.get(mid, include_body=False)["reviewed_at"]
assert all(x["id"] != mid for x in app.MAIL.store.review_queue())

# Исправление задачи и категории сохраняется без удаления связанных объектов.
callback("mailnottask:" + str(mid))
assert json.loads(app.MAIL.store.get(mid, include_body=False)["analysis_json"])["tasks"] == []
callback("mailcatset:" + str(mid) + ":personal")
assert app.MAIL.store.rule_for_sender("sender@example.net")["category"] == "personal"

# API контроля сроков: список, перенос и завершение.
followups = app.mail_followups_api(x_api_key="test-agent-key-long")["items"]
assert len(followups) == 1
fid = followups[0]["id"]
assert app.mail_followup_snooze_api(fid, app.MailSnoozeApiRequest(days=1), x_api_key="test-agent-key-long")["due_date"] == "2026-12-31"
assert app.mail_followup_complete_api(fid, x_api_key="test-agent-key-long")["ok"] is True

# API очереди и дайджеста, health содержит новый релиз.
assert "count" in app.mail_review_api(x_api_key="test-agent-key-long")
assert "silent" in app.mail_digest_api(days=1000, x_api_key="test-agent-key-long")
assert app.health()["release"] == "5.4.0"

# Удаление правила — не удаление письма; неправильный ключ запрещён.
app.mail_rule_delete_api(rule["id"], x_api_key="test-agent-key-long")
try:
    app.mail_rules_api(x_api_key="wrong")
    raise AssertionError("Unauthorized rules accepted")
except Exception as exc:
    assert getattr(exc, "status_code", None) == 401

source = (ROOT / "agent" / "app.py").read_text(encoding="utf-8") + (ROOT / "agent" / "mail_assistant.py").read_text(encoding="utf-8")
assert "smtplib" not in source and ".expunge" not in source
assert "@app.post(\"/mail/send" not in source
print("MAIL FEATURES BOT/API TESTS PASSED")
TMP.cleanup()
