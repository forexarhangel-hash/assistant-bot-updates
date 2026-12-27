import os, sys, json, time, types

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ["DATA_DIR"] = os.environ.get("BOT_TEST_DATA_DIR", os.path.join(ROOT, ".test-data"))
os.environ["TELEGRAM_BOT_TOKEN"] = "test-bot-token"
os.environ["TELEGRAM_OWNER_ID"] = "111"
os.environ["TODOIST_API_TOKEN"] = "test-todoist"
os.environ["MOONSHOT_API_KEY"] = "test-moonshot"
os.environ["AGENT_KEY"] = "secret-agent-key"

sys.path.insert(0, os.path.join(ROOT, "agent"))
import app

# Fake HTTP layer
class Resp:
    def __init__(self, obj, code=200):
        self._obj = obj
        self.status_code = code
        self.content = json.dumps(obj).encode() if obj is not None else b""
        self.text = self.content.decode()
    def json(self):
        return self._obj

projects = [
    {"id": "INB", "name": "Inbox"},
    {"id": "3L", "name": "3 лица"},
    {"id": "CKR", "name": "ЦКР"},
    {"id": "LICH", "name": "Личное"},
    {"id": "MEET", "name": "Встречи и совещания"},
]
sections = [
    {"id": "S_DAN", "project_id": "3L", "name": "Данилова"},
    {"id": "S_NIK", "project_id": "3L", "name": "Никитин"},
    {"id": "S_STE", "project_id": "3L", "name": "Степанов"},
]
labels = [{"id": "L1", "name": "ждём_ответа"}, {"id": "L2", "name": "Березовский"}]
today = app.today_str()

tasks = {
    "T_OVER": {"id": "T_OVER", "content": "Просроченная задача по ЦКР", "project_id": "CKR", "priority": 4, "labels": [], "due": {"date": "2020-01-01"}, "section_id": None},
    "T_TOD": {"id": "T_TOD", "content": "Сегодняшняя задача", "project_id": "3L", "priority": 2, "labels": ["ждём_ответа"], "due": {"date": today}, "section_id": None},
    "T_IN1": {"id": "T_IN1", "content": "Позвонить по Грин Сити договор", "project_id": "INB", "priority": 1, "labels": [], "due": None, "section_id": None},
    "T_IN2": {"id": "T_IN2", "content": "Проверить оплату за интернет 28.12.2026", "project_id": "INB", "priority": 1, "labels": [], "due": None, "section_id": None},
    "T_IN3": {"id": "T_IN3", "content": "Ошибка КЭР по разрезу", "project_id": "INB", "priority": 1, "labels": [], "due": None, "section_id": None},
}
comments_db = {"T_OVER": [{"content": "Жду ответа от Роснедры, перезвонить после 15.01"}]}
next_id = [100]
tg_sent = []
tg_edited = []
kimi_mode = {"m": "create"}

def fake_post(url, json=None, headers=None, timeout=None, params=None):
    if "api.telegram.org" in url:
        if url.endswith("sendMessage"):
            tg_sent.append(json)
            return Resp({"ok": True, "result": {"message_id": len(tg_sent)}})
        if url.endswith("editMessageText"):
            tg_edited.append(json)
            return Resp({"ok": True, "result": True})
        if url.endswith("answerCallbackQuery"):
            return Resp({"ok": True, "result": True})
        return Resp({"ok": False})
    if "api.moonshot.ai" in url:
        if kimi_mode["m"] == "create":
            out = {"kind": "create_task", "reply": "", "task": {
                "content": "Позвонить Степанову по межеванию", "project_name": "3 лица",
                "section_name": "Степанов", "due_date": today, "due_time": "15:00",
                "priority_ui": 2, "labels": ["несуществующая_метка", "ждём_ответа"], "description": "тест"}}
        elif kimi_mode["m"] == "inbox":
            out = {"items": [
                # Намеренно вредный ответ ИИ: ставит P1 (priority_ui=1), выдумывает дату на задаче без даты, придумывает проект
                {"id": "T_IN1", "project_name": "3 лица", "section_name": "Данилова", "priority_ui": 1, "due_date": "2099-01-01", "labels": ["несуществующая"], "reason": "x"},
                {"id": "T_IN2", "project_name": "Несуществующий проект", "section_name": None, "priority_ui": 2, "due_date": None, "labels": [], "reason": "x"},
                {"id": "T_IN3", "project_name": "Личное", "section_name": None, "priority_ui": 3, "due_date": None, "labels": [], "reason": "КЭР тоже попробуем"},
            ]}
        else:
            return Resp({"choices": [{"message": {"content": "Обзор от ИИ: разобраться с просроченной задачей (в комментарии поручение перезвонить после 15.01)."}}]})
        return Resp({"choices": [{"message": {"content": json_dumps(out)}}]})
    raise RuntimeError("unexpected post " + url)

def json_dumps(o):
    return json.dumps(o, ensure_ascii=False)

def fake_get(url, params=None, timeout=None):
    if "api.telegram.org" in url:
        return Resp({"ok": True, "result": []})
    if url.endswith("/tasks"):
        all_t = list(tasks.values())
        return Resp({"results": all_t, "next_cursor": None})
    if url.endswith("/projects"):
        return Resp({"results": projects, "next_cursor": None})
    if url.endswith("/sections"):
        return Resp({"results": sections, "next_cursor": None})
    if url.endswith("/labels"):
        return Resp({"results": labels, "next_cursor": None})
    if url.endswith("/comments"):
        tid = params.get("task_id")
        return Resp({"results": comments_db.get(tid, []), "next_cursor": None})
    raise RuntimeError("unexpected get " + url)

def fake_request(method, url, headers=None, json=None, params=None, timeout=None):
    if method == "GET":
        return fake_get(url, params=params)
    assert method == "POST", f"Forbidden HTTP method used: {method} {url}"
    if url.endswith("/tasks"):
        nid = str(next_id[0]); next_id[0] += 1
        t = dict(json); t["id"] = nid
        tasks[nid] = t
        return Resp(t)
    assert not url.endswith("/close") and not url.endswith("/delete"), f"Forbidden action {url}"
    if "/move" in url:
        tid = url.split("/")[-2]
        tasks[tid]["project_id"] = json["project_id"]
        if json.get("section_id"):
            tasks[tid]["section_id"] = json["section_id"]
        return Resp({})
    tid = url.split("/")[-1]
    tasks[tid].update(json)
    return Resp(tasks[tid])

app.requests = types.SimpleNamespace(post=fake_post, get=fake_get, request=fake_request)

# 1. Owner check & help
app.handle_message({"from": {"id": 999}, "chat": {"id": 999}, "text": "/today"})
assert len(tg_sent) == 0, "Stranger got reply!"

app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/today"})
assert len(tg_sent) == 1 and "Просрочено (1)" in tg_sent[-1]["text"] and "На сегодня (1)" in tg_sent[-1]["text"], tg_sent[-1]["text"]

# 2. AI task creation flow
kimi_mode["m"] = "create"
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "Завтра позвонить Степанову по межеванию"})
msg = tg_sent[-1]
assert "3 лица" in msg["text"] and "Степанов" in msg["text"] and "P2" in msg["text"] and "ждём_ответа" in msg["text"]
assert "несуществующая_метка" not in msg["text"]
cb_data = msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
app.handle_callback({"id": "cb1", "from": {"id": 111}, "data": cb_data, "message": {"message_id": 1, "chat": {"id": 111}}})
new_t = [t for t in tasks.values() if t["content"] == "Позвонить Степанову по межеванию"][0]
assert new_t["priority"] == 3, new_t  # P2 UI -> API 3
assert new_t["section_id"] == "S_STE"
assert new_t["labels"] == ["ждём_ответа"]
assert new_t["due_datetime"] == today + "T15:00:00", new_t
# Second click -> no duplicate
before = len(tasks)
app.handle_callback({"id": "cb2", "from": {"id": 111}, "data": cb_data, "message": {"message_id": 1, "chat": {"id": 111}}})
assert len(tasks) == before, "Duplicate task created!"

# 3. Inbox sort safety
kimi_mode["m"] = "inbox"
app.handle_message({"from": {"id": 111}, "chat": {"id": 111}, "text": "/inbox_sort"})
msg = tg_sent[-1]
assert "T_IN1" not in msg["text"] or "Позвонить по Грин Сити" in msg["text"]
# T_IN1 had NO date in text -> due_date must NOT be changed; priority_ui 1 (P1) -> clamped to 2 UI? Wait: our code maps priority_ui !=4 -> P3 (api 2). Original T_IN1 had priority 1 (P4) -> becomes P3 allowed, date must stay None!
# T_IN3 КЭР excluded from plan -> T_IN3 not touched
print("INBOX PLAN MSG:\n", msg["text"])
cb_data = msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
app.handle_callback({"id": "cb3", "from": {"id": 111}, "data": cb_data, "message": {"message_id": 2, "chat": {"id": 111}}})
t1 = tasks["T_IN1"]
assert t1["project_id"] == "3L" and t1["section_id"] == "S_DAN"
assert t1["priority"] in (1, 2), t1  # Never P1/P2 (API 3/4)
assert t1.get("due") is None, f"Invented date set! {t1}"
t2 = tasks["T_IN2"]  # nonexistent project -> must stay in Inbox with original priority
assert t2["project_id"] == "INB" and t2["priority"] == 1, t2
t3 = tasks["T_IN3"]  # КЭР ignored
assert t3["project_id"] == "INB", t3

# 4. Weekly review with comments & AI
kimi_mode["m"] = "review"
rev = app.build_weekly_review()
print("REVIEW:\n", rev)
assert "Обзор от ИИ" in rev

# 5. Weekly review fallback when AI down
def broken_post(*a, **kw):
    raise RuntimeError("moonshot down")
app.requests.post = broken_post
# need tg send to still work: patch only moonshot by URL check in wrapper
orig_fake_post = fake_post
def selective_post(url, json=None, **kw):
    if "moonshot" in url:
        raise RuntimeError("moonshot down")
    return orig_fake_post(url, json=json, **kw)
app.requests.post = selective_post
rev2 = app.build_weekly_review()
assert "Просрочено (1)" in rev2 and "Роснедры" not in rev2  # comments fetched but only in fallback? fallback doesn't print comments, that's ok
print("ALL TESTS PASSED!")
