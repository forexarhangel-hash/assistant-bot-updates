import json
import os
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
os.environ["YANDEX_EMAIL"] = "owner@yandex.ru"
os.environ["YANDEX_APP_PASSWORD"] = "secret-app-password"
os.environ["MAIL_AUTOMATION"] = "1"
os.environ["MAIL_AUTOMOVE"] = "1"
os.environ["MAIL_AUTODRAFT"] = "1"

import mail_assistant as ma


def raw_message(uid, subject="Обычное письмо", body="Здравствуйте!", sender="sender@example.com", bulk=False):
    msg = EmailMessage()
    msg["From"] = f"Отправитель <{sender}>"
    msg["To"] = "owner@yandex.ru"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<message-{uid}@example.com>"
    msg["Date"] = "Sun, 27 Dec 2026 08:00:00 +0000"
    if bulk:
        msg["List-Unsubscribe"] = "<https://example.com/unsubscribe>"
    msg.set_content(body)
    return msg.as_bytes()


class FakeClient:
    def __init__(self, messages=None, validity="100"):
        self.messages = dict(messages or {})
        self.validity = validity
        self.seen = set()
        self.moves = []
        self.drafts = []
        self.created_folders = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def list_folders(self):
        return [{"name": "INBOX", "flags": "\\Inbox"}, {"name": "Черновики", "flags": "\\Drafts"}] + [
            {"name": name, "flags": ""} for name in self.created_folders
        ]

    def select(self, folder="INBOX", readonly=True):
        return {"uidvalidity": self.validity, "exists": len(self.messages.get(folder, {}))}

    def max_uid(self, folder="INBOX"):
        return max(self.messages.get(folder, {}), default=0)

    def new_uids(self, last_uid, folder="INBOX", limit=20):
        return [uid for uid in sorted(self.messages.get(folder, {})) if uid > last_uid][:limit]

    def latest_uids(self, folder="INBOX", limit=5):
        return list(reversed(sorted(self.messages.get(folder, {}))))[:limit]

    def search_uids(self, query, folder="INBOX", limit=20):
        import email
        found = []
        for uid, raw in self.messages.get(folder, {}).items():
            msg = email.message_from_bytes(raw)
            haystack = ma.clean_header(msg.get("Subject")) + " " + msg.get_payload(decode=True).decode("utf-8", errors="ignore")
            if query.lower() in haystack.lower():
                found.append(uid)
        return list(reversed(sorted(found)))[:limit]

    def fetch(self, uid, folder="INBOX"):
        return ma.parse_message(self.messages[folder][uid], folder, uid, self.validity, service.store.attachments_dir)

    def mark_seen(self, uid, folder):
        self.seen.add((folder, uid))

    def ensure_folder(self, folder):
        if folder not in self.created_folders:
            self.created_folders.append(folder)

    def move(self, uid, source, destination):
        self.ensure_folder(destination)
        self.messages.setdefault(destination, {})[uid] = self.messages[source].pop(uid)
        self.moves.append((source, uid, destination))

    def drafts_folder(self):
        return "Черновики"

    def append_draft(self, original, body, instructions=""):
        item = {"folder": "Черновики", "to": original["from_email"], "subject": "Re: " + original["subject"], "body": body}
        self.drafts.append(item)
        return item


def ai_chat(messages, expect_json=False):
    if not expect_json:
        return "Здравствуйте! Ответ подготовлен ассистентом."
    content = messages[1]["content"]
    if "Поручение" in content:
        return {
            "category": "work", "importance": 5, "summary": "Нужно подготовить документы и ответить.",
            "action_required": True, "reply_needed": True, "confidence": 0.96,
            "tasks": [{"content": "Подготовить документы по проекту", "due_date": "2026-12-28", "due_time": "15:00", "priority_ui": 1, "project_name": "Inbox", "description": "Из письма"}],
            "events": [{"title": "Совещание по проекту", "start": "2026-12-29T10:00", "all_day": False, "description": "", "location": "Кемерово"}],
            "reply_draft": "Здравствуйте! Документы будут подготовлены.", "follow_up_date": "2026-12-28",
        }
    return {
        "category": "newsletter", "importance": 1, "summary": "Информационная рассылка.",
        "action_required": False, "reply_needed": False, "confidence": 0.95,
        "tasks": [], "events": [], "reply_draft": "", "follow_up_date": None,
    }


with tempfile.TemporaryDirectory(prefix="mail_assistant_test_") as tmp:
    created_tasks, created_events, notices = [], [], []

    def task_creator(task, message):
        created_tasks.append((task, message["id"]))
        return {"id": "TD" + str(len(created_tasks))}

    def event_creator(event, message, index):
        created_events.append((event, message["id"]))
        return {"uid": "CAL" + str(len(created_events))}

    service = ma.MailAssistant(
        tmp, ai_chat=ai_chat, task_creator=task_creator, event_creator=event_creator,
        notifier=lambda message_id: notices.append(message_id) or True,
    )
    fake = FakeClient({
        "INBOX": {
            1: raw_message(1, "Старое письмо"),
            2: raw_message(2, "Ещё одно старое"),
        }
    })
    service.client = lambda: fake

    # UTF-7 и кириллические папки.
    for value in ("Ассистент/Работа", "Черновики", "A&B"):
        assert ma.imap_utf7_decode(ma.imap_utf7_encode(value)) == value

    # Первый запуск — только базовая точка, архив не обрабатывается.
    first = service.poll(force=True)
    assert first["initialized"] and first["processed"] == 0 and first["baseline_uid"] == 2
    assert service.store.stats()["messages"] == 0

    # Поручение: задача, событие и черновик создаются один раз; важное письмо не перемещается.
    fake.messages["INBOX"][3] = raw_message(3, "Поручение по проекту", "Подготовьте документы до 28.12.2026. Совещание 29.12 в 10:00.")
    second = service.poll(force=True)
    assert second["processed"] == 1, second
    assert len(created_tasks) == 1 and len(created_events) == 1 and len(fake.drafts) == 1
    assert fake.moves == [] and fake.seen == set()
    stored = service.store.get(second["ids"][0])
    assert stored["reply_needed"] == 1 and stored["todoist_ids"] == ["TD1"] and stored["calendar_uids"] == ["CAL1"]
    assert stored["draft_info"]

    # Повторный разбор не создаёт дубли действий.
    service.process_id(second["ids"][0])
    assert len(created_tasks) == 1 and len(created_events) == 1 and len(fake.drafts) == 1
    duplicate_draft = service.create_draft(second["ids"][0], body="Здравствуйте! Документы будут подготовлены.")
    assert duplicate_draft.get("duplicate") and len(fake.drafts) == 1

    # Рассылка: прочитана и безопасно перемещена, задач нет.
    fake.messages["INBOX"][4] = raw_message(4, "Рассылка", "Новости", bulk=True)
    third = service.poll(force=True)
    assert third["processed"] == 1
    assert ("INBOX", 4) in fake.seen
    assert fake.moves[-1] == ("INBOX", 4, "Ассистент/Рассылки")
    assert len(created_tasks) == 1 and len(fake.drafts) == 1

    # Ручной разбор последних писем учитывает дедупликацию.
    recent = service.ingest_recent(2)
    assert recent["duplicates"] >= 1 and len(created_tasks) == 1

    # Смена UIDVALIDITY не запускает повторную обработку архива.
    fake.validity = "200"
    reset = service.poll(force=True)
    assert reset["uidvalidity_reset"] and reset["processed"] == 0
    assert len(created_tasks) == 1

    # Поиск по архиву сохраняет письмо, но не выполняет автоматических действий.
    fake.messages["INBOX"][8] = raw_message(8, "Уникальный архивный запрос", "Справка без поручений")
    found = service.archive_search("Уникальный", limit=10)
    assert any(x["subject"] == "Уникальный архивный запрос" for x in found)
    assert len(created_tasks) == 1 and len(fake.drafts) == 1

    # Нормализация ответа ИИ отсекает неверные даты и лишние задачи.
    fallback = ma.MailAnalyzer.fallback({"subject": "Тест", "body_text": "Текст", "bulk": 0})
    normalized = ma.MailAnalyzer.normalize({
        "category": "unknown", "importance": 99, "confidence": 4,
        "tasks": [{"content": "Задача", "due_date": "не дата", "due_time": "25:99"}],
        "events": [{"title": "Встреча без даты", "start": "завтра"}],
    }, fallback)
    assert normalized["importance"] == 5 and normalized["confidence"] == 1.0
    assert normalized["tasks"][0]["due_date"] is None and normalized["events"] == []

    # Журнал и статус не раскрывают секреты и подтверждают запрет отправки/удаления.
    status = service.status()
    assert status["send_enabled"] is False and status["smtp_configured"] is False
    assert status["permanent_delete_enabled"] is False
    assert "secret-app-password" not in json.dumps(status, ensure_ascii=False)
    assert service.store.actions(limit=100)
    assert not hasattr(ma.YandexClient, "send")
    assert not hasattr(ma.YandexClient, "expunge")
    assert not hasattr(ma.YandexClient, "delete")

print("MAIL ASSISTANT TESTS PASSED")
