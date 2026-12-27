import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
os.environ["YANDEX_EMAIL"] = "owner@yandex.ru"
os.environ["YANDEX_APP_PASSWORD"] = "secret"
import mail_assistant as ma


def fake_ai(messages, expect_json=False):
    return {
        "category": "personal", "importance": 4, "summary": "Уведомление.",
        "action_required": True, "reply_needed": True, "confidence": 0.99,
        "tasks": [{"content": "Проверить создание пароля приложения в Яндекс ID", "due_date": None, "priority_ui": 2, "project_name": "Inbox"}],
        "events": [{"title": "Событие", "start": "2026-12-28T10:00", "all_day": False}],
        "reply_draft": "Не нужен",
    }

message = {
    "from_email": "noreply@id.yandex.ru", "subject": "Вы создали пароль для приложения",
    "body_text": "Если это были не вы, проверьте данные и смените пароль. На это письмо не нужно отвечать.",
    "bulk": 0,
}
analyzer = ma.MailAnalyzer(fake_ai)
guarded = analyzer.analyze(message, [])
assert guarded["tasks"] == [] and guarded["reply_needed"] is False
assert guarded["action_required"] is True  # событие в тесте остаётся; задача и ответ удалены
assert guarded["reply_draft"] == "" and "Сервисное уведомление" in guarded["guard_note"]

# Настоящее требование из автоматического письма не блокируется по одному признаку no-reply.
work = dict(message, body_text="Просим предоставить отчёт до 28.12.2026.", subject="Требуется отчёт")
work_result = analyzer.analyze(work, [])
assert len(work_result["tasks"]) == 1

# Реклама не создаёт ни задачи, ни события, даже если ИИ ошибочно их предложил.
newsletter = dict(message, from_email="sales@example.com", body_text="Акция")
newsletter_result = analyzer.analyze(newsletter, [])
assert newsletter_result["category"] == "personal"  # категория от ИИ сама по себе не меняется guard'ом
newsletter_result["category"] = "newsletter"
guarded_news = analyzer.apply_action_guards(newsletter_result, newsletter)
assert guarded_news["tasks"] == [] and guarded_news["events"] == []
assert guarded_news["action_required"] is False and guarded_news["reply_needed"] is False

# Полный цикл: сервисное уведомление не создаёт задачу, но уведомление пользователю проходит.
with tempfile.TemporaryDirectory(prefix="mail_security_hotfix_") as tmp:
    created, notices = [], []
    service = ma.MailAssistant(tmp, ai_chat=fake_ai, task_creator=lambda *a: created.append(a), notifier=lambda mid: notices.append(mid) or True)
    mid, created_flag = service.store.insert_message({
        "dedupe_key": "security-1", "message_id": "security-1", "thread_id": "security-1", "references": "",
        "folder": "INBOX", "uid": 1, "uidvalidity": "1", "from_name": "Яндекс ID",
        "from_email": "noreply@id.yandex.ru", "to_value": "owner@yandex.ru",
        "subject": message["subject"], "received_at": "2026-12-27T16:00:00+07:00",
        "body_text": message["body_text"], "snippet": message["body_text"], "bulk": 0,
    }, [])
    assert created_flag
    service.process_id(mid)
    assert created == [] and notices == [mid]
    stored = service.store.get(mid)
    analysis = __import__("json").loads(stored["analysis_json"])
    assert analysis["tasks"] == [] and analysis["reply_needed"] is False

print("MAIL SECURITY HOTFIX TESTS PASSED")
