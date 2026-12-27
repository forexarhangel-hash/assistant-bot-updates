import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
import mail_assistant as module


def message(mid, sender="news@example.com", thread=None, subject="Новости"):
    thread = thread or ("thread-" + str(mid))
    return {
        "dedupe_key": "key-" + str(mid), "message_id": "message-" + str(mid),
        "thread_id": thread, "references": "", "folder": "INBOX", "uid": mid,
        "uidvalidity": "1", "from_name": "Sender", "from_email": sender,
        "to_value": "owner@yandex.ru", "subject": subject,
        "received_at": "2026-12-27T12:00:00+07:00", "body_text": "Предоставьте документы до 30.12.2026.",
        "snippet": "Документы", "bulk": 0,
    }


class Analyzer:
    def __init__(self):
        self.ai_chat = None

    def analyze(self, item, attachments):
        return {
            "category": "work", "importance": 2, "summary": "Нужны документы",
            "action_required": True, "reply_needed": False, "confidence": 0.95,
            "tasks": [{"content": "Предоставить документы", "due_date": "2026-12-30", "due_time": None,
                       "priority_ui": 2, "project_name": "Inbox", "description": "Из письма"}],
            "events": [], "reply_draft": "", "follow_up_date": "2026-12-30",
            "mark_read": False, "ai_used": True,
        }


class FakeClient:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def mark_seen(self, uid, folder):
        self.calls.append(("read", uid, folder))

    def move(self, uid, source, destination):
        self.calls.append(("move", uid, source, destination))
        return {"destination_uid": uid + 1000}


with tempfile.TemporaryDirectory() as tmp:
    calls = []
    notices = []
    tasks = []
    assistant = module.MailAssistant(
        tmp, ai_chat=lambda *a, **k: {},
        task_creator=lambda task, item: tasks.append((item["id"], task["content"])) or {"id": "T" + str(item["id"])},
        notifier=lambda mid: notices.append(mid) or True,
    )
    assistant.analyzer = Analyzer()
    assistant.client = lambda: FakeClient(calls)

    # Точное правило отправителя сильнее доменного: автоархив, прочитано, без задач и уведомления.
    assistant.store.save_rule("example.com", mode="normal")
    assistant.store.save_rule("news@example.com", mode="archive")
    mid, created = assistant.store.insert_message(message(1), [])
    assert created
    result = assistant.process_id(mid)
    analysis = json.loads(result["analysis_json"])
    assert result["rule_mode"] == "archive" and result["moved_to"] == "Ассистент/Архив"
    assert analysis["tasks"] == [] and not result["action_required"]
    assert tasks == [] and notices == []
    assert ("read", 1, "INBOX") in calls
    assert any(x[0] == "move" and x[3] == "Ассистент/Архив" for x in calls)

    # UID после MOVE обновляется, отмена возвращает письмо в исходную папку.
    assert result["uid"] == 1001
    undone = assistant.undo_move(mid)
    assert undone["destination"] == "INBOX"
    restored = assistant.store.get(mid, include_body=False)
    assert restored["moved_to"] == "" and restored["uid"] == 2001
    assert calls[-1] == ("move", 1001, "Ассистент/Архив", "INBOX")

    # Тихий режим не уведомляет, но явное поручение может стать задачей.
    mid2, _ = assistant.store.insert_message(message(2, sender="quiet@example.net"), [])
    assistant.store.save_rule("quiet@example.net", mode="quiet")
    quiet = assistant.process_id(mid2)
    assert quiet["rule_mode"] == "quiet" and len(tasks) == 1 and notices == []
    assert quiet["action_required"] == 1

    # Важный отправитель получает уведомление даже при обычной исходной важности.
    mid3, _ = assistant.store.insert_message(message(3, sender="boss@example.net"), [])
    assistant.store.save_rule("boss@example.net", mode="important", no_tasks=True)
    important = assistant.process_id(mid3)
    assert important["importance"] >= 4 and important["action_required"] == 0
    assert notices == [mid3] and len(tasks) == 1

    # Повтор того же поручения в переписке не создаёт вторую задачу.
    mid4, _ = assistant.store.insert_message(message(4, sender="thread@example.org", thread="same-thread"), [])
    assistant.process_id(mid4)
    mid5, _ = assistant.store.insert_message(message(5, sender="thread@example.org", thread="same-thread"), [])
    assistant.process_id(mid5)
    assert len([x for x in tasks if x[1] == "Предоставить документы"]) == 2  # quiet + первое письмо цепочки

    # Очередь разбора, ручное создание без повторов и завершение.
    queue = assistant.store.review_queue(limit=20)
    assert any(x["id"] == mid5 for x in queue)
    pending = assistant.create_pending_tasks(mid5)
    assert pending["created"] == [] and pending["duplicates"] == 1
    assistant.store.mark_reviewed(mid5)
    assert all(x["id"] != mid5 for x in assistant.store.review_queue(limit=20))

    # Исправления не закрывают существующие объекты, категория запоминается правилом.
    corrected = assistant.correct_analysis(mid4, "not_task")
    assert corrected["action_required"] == 0 and corrected["todoist_ids"] == ["T" + str(mid4)]
    assistant.correct_analysis(mid4, "category", "personal")
    assert assistant.store.rule_for_sender("thread@example.org")["category"] == "personal"

    # Контрольный срок один на цепочку, перенос и завершение не трогают Todoist.
    followups = assistant.store.followups(status="open", limit=100)
    same = [x for x in followups if x["thread_id"] == "same-thread"]
    assert len(same) == 1 and same[0]["message_db_id"] == mid5
    assert assistant.store.snooze_followup(same[0]["id"], 1) == "2026-12-31"
    assistant.store.complete_followup(same[0]["id"])
    assistant.store.sync_followup(assistant.store.get(mid5, include_body=False), {"follow_up_date": "2026-12-30", "summary": "Повтор"})
    closed = assistant.store.get_followup(same[0]["id"])
    assert closed["status"] == "done" and closed["due_date"] == "2026-12-31"
    assert assistant.store.followups(status="open", limit=100)[0]["id"] != same[0]["id"]

    # Отмена обратной связи: два архивирования одного отправителя дают основание предложить правило.
    assistant.store.record_feedback(mid4, "archive")
    assistant.store.record_feedback(mid5, "archive")
    assert assistant.store.sender_feedback_count(mid5, "archive") == 2

    # Дайджест видит тихие письма и автоархив.
    digest = assistant.digest(days=10000)
    assert digest["total"] >= 5 and digest["silent"]

    # Естественный поиск: ИИ превращает месяц в даты, локальный поиск видит текст вложения.
    old = message(6, sender="office@rosnedra.example", subject="Список документов")
    old["received_at"] = "2026-11-15T12:00:00+07:00"
    mid6, _ = assistant.store.insert_message(old, [{
        "filename": "povestka.docx", "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "size": 100, "sha256": "abc", "path": "", "extracted_text": "Повестка ЦКР по проекту", "supported": 1,
    }])
    assistant.analyzer.ai_chat = lambda *a, **k: {
        "text": "повестка", "from": "rosnedra", "after": "2026-11-01", "before": "2026-12-01", "attachments_only": True,
    }
    found = assistant.smart_search("Найди письмо от Роснедр за ноябрь с повесткой")
    assert [x["id"] for x in found] == [mid6]

print("MAIL PERSONAL RULES/FOLLOWUPS TESTS PASSED")
