import os
import re
import json
import time
import uuid
import secrets
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from contextlib import asynccontextmanager

import requests
import svod_crc
import memory_store
import workspace_files
import zu_workspace
import zu_tg_upload
import app_dataset
import calendar_bridge
import birthdays_bridge
import mail_assistant
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

# Часовой пояс Новокузнецка (UTC+7, без перехода на летнее время)
NSK = timezone(timedelta(hours=7), name="Novokuznetsk")
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
os.makedirs(DATA_DIR, exist_ok=True)
PENDING_FILE = os.path.join(DATA_DIR, "pending.json")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
MEMORY_DB = os.environ.get("MEMORY_DB", os.path.join(DATA_DIR, "memory.sqlite3"))
MEMORY = memory_store.MemoryStore(MEMORY_DB)
SVOD_WS = workspace_files.SvodWorkspace(DATA_DIR)
CAL = calendar_bridge.CalendarService()
BIRTHDAYS = birthdays_bridge.BirthdayService()
ZU_WS = zu_workspace.ZuWorkspace(DATA_DIR)
MAIL = None  # Инициализируется после определения callback-функций интеграций.

TODOIST_BASE = "https://api.todoist.com/api/v1"
KIMI_URL = "https://api.moonshot.ai/v1/chat/completions"
KIMI_MODEL = os.environ.get("KIMI_MODEL", "kimi-k3.1-pro")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
OWNER_ID = int(os.environ.get("TELEGRAM_OWNER_ID", "0") or 0)
TODOIST_TOKEN = os.environ.get("TODOIST_API_TOKEN", "").strip()
MOONSHOT_KEY = os.environ.get("MOONSHOT_API_KEY", "").strip()
AGENT_KEY = os.environ.get("AGENT_KEY", "change-me")
SVOD_APP_KEY = os.environ.get("SVOD_APP_KEY", "").strip()

WEEKDAYS_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
_lock = threading.RLock()

# Известные ID проектов (запасные, если не нашлись по названию)
KNOWN_PROJECT_IDS = {
    "inbox": "6gwqmXpxj5jxRW6W",
    "3 лица": "6gwr684F6PRqhXHR",
    "комиссии роснедра (доска)": "6gx98ggGG7MR7xmH",
    "вимс": "6gx9832gmq86Mj3j",
    "цкр": "6gx9G5x2p4r3VjXm",
    "ггэ": "6gx9G6g7C93h95J9",
    "гээ": "6gx9G7mjP2F3hqHg",
    "встречи и совещания": "6j43f3P697WF5xrw",
    "личное": "6j4QPC3mJx2MRQjH",
}

_cache = {"projects": ([], 0.0), "sections": ([], 0.0), "labels": ([], 0.0)}


# -------------------- Работа с файлами состояния --------------------

def load_json(path, default):
    with _lock:
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            traceback.print_exc()
        return default


def save_json(path, data):
    with _lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


# -------------------- Telegram API --------------------

def tg_call(method, payload, timeout=40):
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        json=payload,
        timeout=timeout,
    )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram error {method}: {data}")
    return data["result"]


def send_msg(chat_id, text, buttons=None, parse_mode=None):
    text = str(text)
    chunks = []
    while len(text) > 3800:
        cut = text.rfind("\n", 0, 3800)
        if cut < 1000:
            cut = 3800
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    chunks.append(text)
    success = True
    for i, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if buttons is not None and i == len(chunks) - 1:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        try:
            tg_call("sendMessage", payload)
        except Exception:
            success = False
            traceback.print_exc()
    return success

def send_buttons(chat_id, text, rows, parse_mode=None):
    inline = [[telegram_inline_button(item) for item in row] for row in rows]
    return send_msg(chat_id, text, buttons=inline, parse_mode=parse_mode)


def edit_buttons(chat_id, message_id, text, rows, parse_mode=None):
    inline = [[telegram_inline_button(item) for item in row] for row in rows]
    payload = {
        "chat_id": chat_id, "message_id": message_id, "text": text[:3800],
        "reply_markup": {"inline_keyboard": inline},
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    try:
        tg_call("editMessageText", payload)
        return True
    except Exception as e:
        if "message is not modified" in str(e).lower():
            return True
        return send_buttons(chat_id, text, rows, parse_mode=parse_mode)


def edit_msg(chat_id, message_id, text):
    try:
        tg_call("editMessageText", {
            "chat_id": chat_id, "message_id": message_id,
            "text": text[:3800], "reply_markup": {"inline_keyboard": []},
        })
    except Exception:
        send_msg(chat_id, text)


# -------------------- Todoist API v1 --------------------

def td_headers():
    return {"Authorization": f"Bearer {TODOIST_TOKEN}"}


def td_req(method, path, **kw):
    if not TODOIST_TOKEN:
        raise RuntimeError("Не задан TODOIST_API_TOKEN в .env")
    r = requests.request(method, TODOIST_BASE + path, headers=td_headers(), timeout=30, **kw)
    if r.status_code == 429:
        time.sleep(3)
        r = requests.request(method, TODOIST_BASE + path, headers=td_headers(), timeout=30, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"Todoist ошибка {r.status_code} ({method} {path}): {r.text[:300]}")
    return r.json() if r.content else {}


def td_list(path, params=None):
    params = dict(params or {})
    params.setdefault("limit", 200)
    items, cursor = [], None
    while True:
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        data = td_req("GET", path, params=p)
        if isinstance(data, list):
            return data
        items.extend(data.get("results", []))
        cursor = data.get("next_cursor")
        if not cursor:
            break
    return items


def get_projects(force=False):
    items, ts = _cache["projects"]
    if not force and time.time() - ts < 600 and items:
        return items
    items = td_list("/projects")
    _cache["projects"] = (items, time.time())
    return items


def get_sections():
    items, ts = _cache["sections"]
    if not items or time.time() - ts > 600:
        items = td_list("/sections")
        _cache["sections"] = (items, time.time())
    return items


def get_labels():
    items, ts = _cache["labels"]
    if not items or time.time() - ts > 600:
        items = td_list("/labels")
        _cache["labels"] = (items, time.time())
    return items


def get_all_tasks():
    return td_list("/tasks")


def get_inbox_project_id():
    for p in get_projects():
        if p.get("name", "").strip().lower() == "inbox":
            return p["id"]
    return KNOWN_PROJECT_IDS["inbox"]


def get_comments(task_id):
    data = td_list("/comments", {"task_id": task_id})
    return data


def task_date_parts(t):
    due = t.get("due") or {}
    raw = due.get("date") or due.get("datetime") or ""
    if not raw:
        return None, None
    d = raw[:10]
    tm = raw[11:16] if len(raw) >= 16 and raw[10] in ("T", " ") else None
    return d, tm


def fmt_dmy(iso_str):
    if not iso_str:
        return ""
    try:
        return datetime.strptime(iso_str[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        return iso_str


def prio_ui(t):
    # Todoist API: 4 = P1 (срочный), 1 = P4 (низкий)
    return 5 - int(t.get("priority", 1))


def project_names_map():
    return {p["id"]: p.get("name", "?") for p in get_projects()}


def find_project_by_name(name):
    if not name:
        return None
    nl = name.strip().lower()
    for p in get_projects():
        if p.get("name", "").strip().lower() == nl:
            return p
    for key, pid in KNOWN_PROJECT_IDS.items():
        if key == nl:
            for p in get_projects():
                if p["id"] == pid:
                    return p
    return None


def find_section(project_id, name):
    if not name:
        return None
    nl = name.strip().lower()
    for s in get_sections():
        if s.get("project_id") == project_id and s.get("name", "").strip().lower() == nl:
            return s
    return None


def existing_label_names():
    names = []
    for l in get_labels():
        n = l.get("name")
        if n:
            names.append(n)
    return names


def filter_known_labels(labels):
    allowed = {x.lower(): x for x in existing_label_names()}
    out = []
    for lb in labels or []:
        key = str(lb).strip().lower()
        if key in allowed and allowed[key] not in out:
            out.append(allowed[key])
    return out


# -------------------- Чтение комментариев --------------------

COMMENT_STOPWORDS = {
    "покажи", "покажите", "прочитай", "прочитать", "читай", "комментарии", "комментариев",
    "комментариях", "комментария", "комментарию", "комменты", "комментарий", "задач", "задаче",
    "задачи", "задачам", "задачу", "по", "к", "что", "есть", "мои", "мне", "пожалуйста",
    "посмотри", "посмотреть", "напиши", "дай", "в", "на", "и", "ли", "какие", "какой",
}


def fmt_comment_time(iso_str):
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).astimezone(NSK)
        return dt.strftime("%d.%m %H:%M")
    except Exception:
        return str(iso_str)[:16]


def extract_comment_hint(text):
    words = re.findall(r"[а-яёa-z0-9]+", text.lower())
    return [w for w in words if w not in COMMENT_STOPWORDS and len(w) >= 2]


def task_matches_hint(t, proj_name, words):
    if not words:
        return False
    hay = (t.get("content", "") + " " + (t.get("description") or "") + " " + (proj_name or "")).lower()
    for w in words:
        stem = w[:max(4, len(w) - 3)] if len(w) >= 5 else w
        if stem in hay:
            return True
    return False


_comments_cache = {"items": [], "ts": 0.0}


def fetch_comments_many(tasks_list, workers=6):
    """Параллельно читает комментарии по списку задач. Возвращает список (task, comment)."""
    out = []
    def _one(t):
        try:
            return [(t, c) for c in get_comments(t["id"]) if not c.get("is_deleted")]
        except Exception:
            return []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_one, tasks_list):
            out.extend(res)
    return out


def get_all_open_comments(force=False):
    if not force and time.time() - _comments_cache["ts"] < 600 and _comments_cache["items"]:
        return _comments_cache["items"]
    tasks = get_all_tasks()
    pairs = fetch_comments_many(tasks, workers=6)
    _comments_cache["items"] = pairs
    _comments_cache["ts"] = time.time()
    return pairs


def build_comments_report(hint_text="", force=False):
    tasks = get_all_tasks()
    names = project_names_map()
    words = extract_comment_hint(hint_text or "")

    if words:
        matched = [t for t in tasks if task_matches_hint(t, names.get(t.get("project_id"), ""), words)]
        if matched:
            pairs = fetch_comments_many(matched[:25], workers=6)
            by_task = {}
            for t, c in pairs:
                by_task.setdefault(t["id"], (t, []))[1].append(c)
            if by_task:
                lines = [f"Комментарии по запросу «{hint_text.strip()}» (задач с комментариями: {len(by_task)}):"]
                shown = 0
                for tid, (t, cl) in by_task.items():
                    if shown >= 10:
                        break
                    cl.sort(key=lambda c: str(c.get("posted_at") or ""))
                    lines.append(f"\nЗадача: {t.get('content')} ({names.get(t.get('project_id'), '?')})")
                    for c in cl[-8:]:
                        lines.append(f"  — [{fmt_comment_time(c.get('posted_at'))}] {c.get('content', '')}")
                    shown += 1
                return "\n".join(lines)
            return f"По словам «{hint_text.strip()}» найдено задач: {len(matched[:25])}, но открытых комментариев в них нет."
        # если по подсказке задачи не нашлись — покажем общий список с пометкой
        note = f"Открытых задач по словам «{hint_text.strip()}» не нашёл. Показываю последние комментарии по всем задачам:\n\n"
    else:
        note = ""

    all_pairs = get_all_open_comments(force=force)
    all_pairs.sort(key=lambda x: str(x[1].get("posted_at") or ""), reverse=True)
    top = all_pairs[:25]
    if not top:
        return "По открытым задачам комментариев пока не найдено."
    lines = [note + f"Последние комментарии в ваших задачах — всего найдено {len(all_pairs)}, показываю {len(top)} (новые сверху):"]
    current_task = None
    for t, c in top:
        if t["id"] != current_task:
            lines.append(f"\nЗадача: {t.get('content')} ({names.get(t.get('project_id'), '?')})")
            current_task = t["id"]
        lines.append(f"  — [{fmt_comment_time(c.get('posted_at'))}] {c.get('content', '')}")
    return "\n".join(lines)


# -------------------- Разбор поручений из комментариев --------------------

FORBIDDEN_TOUCH_IDS = {"6j5Xc8FhVgf7g6cm", "6h2xxwf24x9fWjpF"}
FORBIDDEN_TOUCH_IDS_LOWER = {x.lower() for x in FORBIDDEN_TOUCH_IDS}


def get_state():
    return load_json(STATE_FILE, {})


def is_comment_processed(cid):
    st = get_state()
    return cid in (st.get("processed_cmt_ids") or [])


def mark_comments_processed(cids):
    if not cids:
        return
    st = get_state()
    lst = list(st.get("processed_cmt_ids") or [])
    for cid in cids:
        if cid not in lst:
            lst.append(cid)
    st["processed_cmt_ids"] = lst[-1500:]
    save_json(STATE_FILE, st)


def next_monday_str(base_dt):
    days = (7 - base_dt.weekday()) % 7
    if days == 0:
        days = 7
    return (base_dt + timedelta(days=days)).strftime("%Y-%m-%d")


def collect_recent_comments(days=7, include_processed=False):
    cutoff = now_nsk() - timedelta(days=days)
    all_pairs = get_all_open_comments(force=True)
    fresh = []
    for t, c in all_pairs:
        ps = str(c.get("posted_at") or "")
        try:
            dt = datetime.fromisoformat(ps.replace("Z", "+00:00")).astimezone(NSK)
        except Exception:
            continue
        if dt < cutoff:
            continue
        cid = str(c.get("id") or "")
        if not include_processed and cid in set(get_state().get("processed_cmt_ids") or []):
            continue
        fresh.append((dt, cid, t, c))
    fresh.sort(key=lambda x: x[0], reverse=True)
    return fresh[:30]


def format_cmt_proposal(pr):
    lines = [f"Предложение: {pr.get('explanation') or pr.get('action')}"]
    a = pr.get("action")
    if a == "set_due":
        lines.append(f"Действие: перенести срок задачи на {fmt_dmy(pr.get('due_date'))}")
    elif a == "add_subtask":
        lines.append(f"Действие: добавить подзадачу «{pr.get('subtask_content')}»")
        if pr.get("subtask_due"):
            lines.append(f"Срок подзадачи: {fmt_dmy(pr['subtask_due'])}")
    elif a == "close_task":
        lines.append("Действие: ЗАКРЫТЬ задачу (не удалить — останется в выполненных)")
    return "\n".join(lines) + "\n\nВыполнить?"


def prepare_comment_proposals(include_all=False, days=7):
    fresh = collect_recent_comments(days=days, include_processed=include_all)
    if not fresh:
        return "Новых комментариев за последние 7 дней не нашлось (уже показанные скрыты; показать заново все за 7 дней — /cmt_scan all).", []

    tasks = get_all_tasks()
    task_by_id = {t["id"]: t for t in tasks}
    names = project_names_map()

    if not MOONSHOT_KEY:
        mark_comments_processed([cid for _, cid, _, _ in fresh])
        lines = ["Свежие комментарии (ИИ не подключён, автопредложений нет):"]
        for _, cid, t, c in fresh[:15]:
            lines.append(f"\n• {t.get('content')}: {c.get('content')}")
        return "\n".join(lines), []

    items_for_ai = []
    task_ctx = {}
    for _, cid, t, c in fresh:
        tid = t["id"]
        d, tm = task_date_parts(t)
        parent_title = ""
        if t.get("parent_id") and t["parent_id"] in task_by_id:
            parent_title = task_by_id[t["parent_id"]].get("content", "")
        # Другие последние комментарии этой же задачи — для контекста фраз вроде «добавить это»
        try:
            other_cmts = [x.get("content", "") for x in get_comments(tid)[-5:]]
        except Exception:
            other_cmts = []
        task_ctx[tid] = t
        items_for_ai.append({
            "comment_id": cid, "task_id": tid, "задача": t.get("content"),
            "родитель": parent_title, "проект": names.get(t.get("project_id"), ""),
            "текущий_срок": d, "повторяющаяся": bool((t.get("due") or {}).get("is_recurring")),
            "есть_открытые_подзадачи": any(x.get("parent_id") == tid for x in tasks),
            "текст_комментария": c.get("content"), "дата_комментария": fmt_comment_time(c.get("posted_at")),
            "соседние_комментарии": other_cmts,
        })

    sys_prompt = (
        f"Ты помощник Михаила Миронова. Сейчас {fmt_dmy(today_str())} ({WEEKDAYS_RU[now_nsk().weekday()]}), "
        "пользователь пишет в комментариях Todoist поручения и заметки. "
        "Прочитай список комментариев и предложи действия ТОЛЬКО там, где пользователь явно просит что-то изменить, перенести, добавить или закрыть. "
        "Если это просто заметка/статус без явной просьбы — action ставь \"none\". "
        "Ответ — ТОЛЬКО JSON: {\"proposals\": [{\"comment_id\": \"...\", \"task_id\": \"...\", "
        "\"action\": \"set_due\" | \"add_subtask\" | \"close_task\" | \"none\", "
        "\"due_date\": \"YYYY-MM-DD или null\", \"subtask_content\": \"... или null\", "
        "\"subtask_due\": \"YYYY-MM-DD или null\", \"explanation\": \"короткая фраза по-русски, что предлагаем сделать\"}]}. "
        "Правила: "
        "1) set_due — только когда в комментарии явно просят перенести/поставить срок (для повторяющихся задач set_due не предлагай). "
        "Для «на понедельник» вычисли ближайший будущий понедельник. Срок переноса должен быть в формате YYYY-MM-DD. "
        "2) add_subtask — когда просят добавить что-то в подзадачу. subtask_content — короткое понятное название подзадачи по смыслу комментария. "
        "3) close_task — только при прямой просьбе убрать/закрыть/закончить задачу. Для КЭР/ГРОРО и родителей с открытыми подзадачами close_task НЕ предлагай (ставь none и поясни в explanation, что требует ручного решения). "
        "Учитывай соседние_комментарии для понимания фраз вроде «добавь это в подзадачу»."
    )
    try:
        ai = kimi_chat([
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(items_for_ai, ensure_ascii=False)},
        ], expect_json=True)
        raw_props = ai.get("proposals", []) if isinstance(ai, dict) else []
    except Exception as e:
        return f"Не удалось получить анализ от Kimi: {str(e)[:200]}", []

    mark_comments_processed([cid for _, cid, _, _ in fresh])
    header_lines = [f"Разобрал свежие комментарии (найдено записей: {len(fresh)})."]
    action_items = []
    notes_shown = 0
    for pr in raw_props:
        action = pr.get("action")
        tid = str(pr.get("task_id") or "")
        cid = str(pr.get("comment_id") or "")
        t = task_by_id.get(tid)
        orig_c = next((c for _, cc, tt, c in fresh if cc == cid and tt["id"] == tid), None)
        ctext = orig_c.get("content", "") if orig_c else ""
        if not t or action not in ("set_due", "add_subtask", "close_task"):
            if ctext and notes_shown < 8:
                header_lines.append(f"\nЗаметка (без изменений): {t.get('content') if t else ''} — «{ctext[:120]}»")
                notes_shown += 1
            continue

        explanation = str(pr.get("explanation") or "")
        # ЖЁСТКИЕ ПРОВЕРКИ В PYTHON (независимо от ИИ)
        if tid in FORBIDDEN_TOUCH_IDS:
            header_lines.append(f"\n⚠️ Защита: задача «{t.get('content')}» в списке исключений — не трогаю («{ctext[:60]}»).")
            continue
        is_rec = bool((t.get("due") or {}).get("is_recurring"))
        if is_kerr_grovor(t) and action in ("close_task", "set_due"):
            header_lines.append(f"\n⚠️ Пропущено (КЭР/ГРОРО — только вручную или в чате со мной отдельно): «{t.get('content')}» — {ctext[:80]}")
            continue
        if action == "close_task":
            if is_rec:
                header_lines.append(f"\n⚠️ Не закрываю повторяющуюся задачу по кнопке: «{t.get('content')}».")
                continue
            if any(x.get("parent_id") == tid for x in tasks):
                header_lines.append(f"\n⚠️ Не закрываю задачу с открытыми подзадачами: «{t.get('content')}».")
                continue
        if action == "set_due":
            if is_rec:
                header_lines.append(f"\n⚠️ Не переношу повторяющуюся задачу (чтобы не сбить повтор): «{t.get('content')}» — проверьте срок вручную.")
                continue
            try:
                d_str = datetime.strptime(str(pr.get("due_date") or ""), "%Y-%m-%d").strftime("%Y-%m-%d")
            except Exception:
                continue
            norm_item = {"kind": "cmt_action", "action": "set_due", "task_id": tid,
                         "due_date": d_str, "explanation": explanation}
        elif action == "add_subtask":
            sc = str(pr.get("subtask_content") or "").strip()
            if not sc:
                continue
            sd = None
            if pr.get("subtask_due"):
                try:
                    sd = datetime.strptime(str(pr["subtask_due"]), "%Y-%m-%d").strftime("%Y-%m-%d")
                except Exception:
                    sd = None
            norm_item = {"kind": "cmt_action", "action": "add_subtask", "task_id": tid,
                         "subtask_content": sc, "subtask_due": sd, "explanation": explanation}
        else:
            norm_item = {"kind": "cmt_action", "action": "close_task", "task_id": tid,
                         "explanation": explanation}

        action_items.append(norm_item)

    if len(action_items) > 10:
        header_lines.append(f"\nПоказываю первые 10 предложений из {len(action_items)} — остальные комментарии отмечены как просмотренные, разберите их отдельно при необходимости.")
    header_lines.append("\nНиже отдельные карточки с кнопками. Сам ничего не меняю — нажмите «✅ Выполнить» только под нужными.")
    return "\n".join(header_lines), action_items[:10]


def apply_cmt_action(item):
    tid = item["task_id"]
    if tid in FORBIDDEN_TOUCH_IDS:
        return "Задача в списке защищённых исключений — ничего не менял."
    # Проверяем свежее состояние задачи в Todoist
    t = td_req("GET", f"/tasks/{tid}")
    if t.get("checked") or t.get("is_deleted"):
        return "Задача уже закрыта — ничего не менял."
    all_tasks = get_all_tasks()
    if is_kerr_grovor(t) and item["action"] in ("close_task", "set_due"):
        return "Это задача КЭР/ГРОРО — автоматические изменения по кнопке для неё запрещены."

    if item["action"] == "set_due":
        if (t.get("due") or {}).get("is_recurring"):
            return "Задача повторяющаяся — срок не менял, чтобы не сбить повтор."
        d_str = datetime.strptime(item["due_date"], "%Y-%m-%d").strftime("%Y-%m-%d")
        td_req("POST", f"/tasks/{tid}", json={"due_string": d_str})
        return f"✅ Срок задачи «{t.get('content')}» изменён на {fmt_dmy(d_str)}."
    elif item["action"] == "add_subtask":
        payload = {"content": item["subtask_content"], "parent_id": tid,
                   "project_id": t.get("project_id"), "priority": 2}
        if item.get("subtask_due"):
            sd = datetime.strptime(item["subtask_due"], "%Y-%m-%d").strftime("%Y-%m-%d")
            payload["due_date"] = sd
        td_req("POST", "/tasks", json=payload)
        return f"✅ Добавлена подзадача «{item['subtask_content']}» к задаче «{t.get('content')}»" + (f" (срок {fmt_dmy(item['subtask_due'])})" if item.get("subtask_due") else "") + "."
    elif item["action"] == "close_task":
        if (t.get("due") or {}).get("is_recurring") or any(x.get("parent_id") == tid for x in all_tasks):
            return "Закрытие запрещено защитой (повторяющаяся задача или есть открытые подзадачи)."
        td_req("POST", f"/tasks/{tid}/close")
        return f"✅ Задача «{t.get('content')}» закрыта по вашему подтверждению."
    return "Неизвестное действие — ничего не сделано."


def send_comments_with_button(chat_id, text):
    send_buttons(chat_id, text,
                 [[("🔍 Разобрать поручения из комментариев", "cmtscan:new")]])


# -------------------- Kimi (Moonshot) API --------------------

def kimi_chat(messages, expect_json=False):
    if not MOONSHOT_KEY:
        raise RuntimeError("Ключ MOONSHOT_API_KEY не задан в .env")
    payload = {
        "model": KIMI_MODEL,
        "reasoning_effort": "low",
        "messages": messages,
    }
    r = requests.post(
        KIMI_URL,
        headers={"Authorization": f"Bearer {MOONSHOT_KEY}"},
        json=payload,
        timeout=90,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Kimi API ошибка {r.status_code}: {r.text[:300]}")
    content = r.json()["choices"][0]["message"]["content"] or ""
    if expect_json:
        m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", content, re.S)
        raw = m.group(1) if m else content.strip()
        if not (raw.startswith("{") or raw.startswith("[")):
            s, e = raw.find("{"), raw.rfind("}")
            sa, ea = raw.find("["), raw.rfind("]")
            if s != -1 and e > s:
                raw = raw[s:e + 1]
            elif sa != -1 and ea > sa:
                raw = raw[sa:ea + 1]
        return json.loads(raw)
    return content.strip()


def now_nsk():
    return datetime.now(NSK)


def today_str():
    return now_nsk().strftime("%Y-%m-%d")


def is_kerr_grovor(t):
    blob = (t.get("content", "") + " " + " ".join(t.get("labels") or [])).upper()
    return "КЭР" in blob or "ГРОРО" in blob


# -------------------- Отчёты по задачам --------------------

def format_task_line(t, names):
    p = prio_ui(t)
    d, tm = task_date_parts(t)
    due_txt = f"{fmt_dmy(d)}" + (f" {tm}" if tm else "") if d else "без срока"
    proj = names.get(t.get("project_id"), "Inbox")
    return f"• P{p} · {t.get('content', '')} — {due_txt} ({proj})"


def build_today_report(tasks=None):
    now = now_nsk()
    today = now.strftime("%Y-%m-%d")
    tasks = get_all_tasks() if tasks is None else tasks
    names = project_names_map()
    overdue, today_list = [], []
    for t in tasks:
        d, _ = task_date_parts(t)
        if not d:
            continue
        if d < today:
            overdue.append(t)
        elif d == today:
            today_list.append(t)
    overdue.sort(key=lambda t: (-int(t.get("priority", 1)), (task_date_parts(t)[0] or "")))
    today_list.sort(key=lambda t: (-int(t.get("priority", 1)), (task_date_parts(t)[1] or "99:99")))

    head = f"План на {fmt_dmy(today)} ({WEEKDAYS_RU[now.weekday()]})"
    lines = [head]
    if overdue:
        lines.append(f"\nПросрочено ({len(overdue)}):")
        lines.extend(format_task_line(t, names) for t in overdue[:25])
    if today_list:
        lines.append(f"\nНа сегодня ({len(today_list)}):")
        lines.extend(format_task_line(t, names) for t in today_list[:35])
    if not overdue and not today_list:
        lines.append("\nПросроченных и сегодняшних задач нет — день свободен.")
    return "\n".join(lines)



# TODOIST_CLOSE_V1_BEGIN
# Закрытие задач: выбор и подтверждение — всегда два отдельных действия.
CLOSE_CONFIRM_TTL = 1800
CLOSE_MAX_BUTTONS = 24


def parse_close_request(text):
    m = re.match(
        r"^\s*(?:(?:закрой(?:те)?|закрыть)\s+(?:задачу\s*)?|выполнено\s*(?::|—|–|-)?\s*)(.*?)\s*$",
        text or "", flags=re.I | re.S,
    )
    if not m:
        return None
    return m.group(1).strip(" \t\r\n:—–-")


def close_norm(text):
    text = (text or "").casefold().replace("ё", "е")
    return re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).strip()


def close_match_score(task, query):
    import difflib
    q = close_norm(query)
    content = close_norm(task.get("content") or "")
    if not q or not content:
        return 0
    if content == q:
        return 1000
    score = 0
    if q in content:
        score = max(score, 700 + min(100, int(100 * len(q) / max(len(content), 1))))
    q_words = q.split()
    c_words = content.split()
    if q_words and all(
        any(qw == cw or (len(qw) >= 4 and cw.startswith(qw)) for cw in c_words)
        for qw in q_words
    ):
        score = max(score, 550 + min(100, int(100 * len(q) / max(len(content), 1))))
    if not score and len(q) >= 4:
        ratios = [difflib.SequenceMatcher(None, q, content).ratio()]
        ratios.extend(difflib.SequenceMatcher(None, q, cw).ratio() for cw in c_words)
        ratio = max(ratios or [0])
        if ratio >= 0.72:
            score = 300 + int(100 * ratio)
    return score


def find_tasks_to_close(query):
    tasks = [t for t in get_all_tasks() if not t.get("checked") and not t.get("is_deleted")]
    ranked = []
    for t in tasks:
        score = close_match_score(t, query)
        if score:
            ranked.append((score, t))
    ranked.sort(key=lambda x: (-x[0], (x[1].get("content") or "").casefold()))
    exact = [t for score, t in ranked if score == 1000]
    if exact:
        return exact[:8]
    strong = [(score, t) for score, t in ranked if score >= 500]
    return [t for score, t in (strong or ranked)[:8]]


def close_task_details(t, names):
    return task_card_html(t, names)


def close_block_reason(t, all_tasks):
    tid = t.get("id")
    if tid in FORBIDDEN_TOUCH_IDS:
        return "Эта задача входит в список защищённых исключений."
    if is_kerr_grovor(t):
        return "Закрытие задач КЭР/ГРОРО через кнопку запрещено."
    if (t.get("due") or {}).get("is_recurring"):
        return "Повторяющуюся задачу через эту кнопку не закрываю, чтобы не сбить повтор."
    if any(x.get("parent_id") == tid for x in all_tasks):
        return "У задачи есть открытые подзадачи — родителя не закрываю."
    return ""


def send_close_confirmation(chat_id, task_id):
    # Свежее состояние нужно уже при выборе; перед самым закрытием оно проверяется повторно.
    t = td_req("GET", f"/tasks/{task_id}")
    if not t or t.get("checked") or t.get("is_deleted"):
        send_msg(chat_id, "Задача уже закрыта или не найдена — ничего не менял.")
        return
    all_tasks = get_all_tasks()
    reason = close_block_reason(t, all_tasks)
    names = project_names_map()
    if reason:
        send_msg(chat_id, reason + "\n\n" + close_task_details(t, names))
        return
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {
        "kind": "close_task_conf", "task_id": task_id, "ts": time.time(),
        "content": t.get("content", ""), "project": names.get(t.get("project_id"), "Inbox"),
    }
    save_json(PENDING_FILE, pend)
    send_buttons(
        chat_id,
        "Закрыть эту задачу?\n\n" + close_task_details(t, names) +
        "\n\nЗадача закроется только после нажатия «✅ Закрыть».",
        [[("✅ Закрыть", f"dok:{pid}"), ("❌ Отмена", f"dno:{pid}")]],
        parse_mode="HTML",
    )


def handle_close_request(chat_id, query):
    if not query:
        send_msg(chat_id, "После фразы напишите название или часть названия, например: «закрой задачу позвонить Никитину».")
        return
    matches = find_tasks_to_close(query)
    if not matches:
        send_msg(chat_id, f"Открытых задач по запросу «{query}» не нашёл. Поиск выполнялся по всем проектам.")
        return
    if len(matches) == 1:
        send_close_confirmation(chat_id, matches[0]["id"])
        return
    names = project_names_map()
    lines = [
        f"Нашёл несколько подходящих задач ({len(matches)}). Выберите нужную.",
        "После выбора появится отдельная кнопка подтверждения закрытия.",
    ]
    rows = []
    for i, t in enumerate(matches, 1):
        lines.append(f"\n{i}. " + close_task_details(t, names).replace("\n", " · "))
        rows.append([(f"{i}. Выбрать", f"dask:{t['id']}")])
    rows.append([("❌ Отмена", "dcancel")])
    send_buttons(chat_id, "\n".join(lines), rows, parse_mode="HTML")


def collect_today_close_tasks(tasks):
    today = today_str()
    overdue, today_list = [], []
    for t in tasks:
        if t.get("checked") or t.get("is_deleted"):
            continue
        d, _ = task_date_parts(t)
        if not d:
            continue
        if d < today:
            overdue.append(t)
        elif d == today:
            today_list.append(t)
    overdue.sort(key=lambda t: (-int(t.get("priority", 1)), task_date_parts(t)[0] or ""))
    today_list.sort(key=lambda t: (-int(t.get("priority", 1)), task_date_parts(t)[1] or "99:99"))
    return overdue + today_list


def send_today_report(chat_id, done_mode=False):
    return show_today_page(chat_id, done_mode=done_mode)

# TODOIST_CLOSE_V1_END


# BOT_UX_PACK1_BEGIN
UX_PAGE_SIZE = 6

MENU_ROWS = [
    [("Сегодня", "menu:today"), ("Добавить", "menu:add")],
    [("Почта", "menu:mail"), ("Календарь", "menu:calendar")],
    [("Задачи", "menu:tasks"), ("Ещё", "menu:more")],
]

TASKS_MENU_ROWS = [
    [("Главное на сегодня", "menu:focus"), ("Закрыть задачу", "menu:done")],
    [("Найти задачу", "menu:find"), ("Серия сообщений", "menu:batch")],
    [("Комментарии", "menu:comments")],
    [("Главное меню", "menu:home")],
]

MORE_MENU_ROWS = [
    [("Дни рождения", "menu:birthdays"), ("UFC-информер", "menu:ufc")],
    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("Настройки", "menu:settings"), ("Все возможности", "menu:help")],
    [("Главное меню", "menu:home")],
]


def ux_escape(value):
    import html
    return html.escape(str(value or ""), quote=False)


def task_card_html(t, names):
    d, tm = task_date_parts(t)
    due = (fmt_dmy(d) + (f" {tm}" if tm else "")) if d else "без срока"
    project = names.get(t.get("project_id"), "Inbox")
    return (
        f"<b>{ux_escape(t.get('content', ''))}</b>\n"
        f"{ux_escape(project)} · {ux_escape(due)} · P{prio_ui(t)}"
    )


def format_task_preview_html(norm):
    p_ui = 5 - int(norm["priority"])
    due = "без срока"
    if norm.get("due_date"):
        due = fmt_dmy(norm["due_date"]) + (f" в {norm['due_time']}" if norm.get("due_time") else "")
    lines = [
        "<b>Создать задачу?</b>", "",
        f"<b>{ux_escape(norm['content'])}</b>",
        f"{ux_escape(norm['project_name'])} · {ux_escape(due)} · P{p_ui}",
    ]
    if norm.get("section_name"):
        lines.append("Раздел: " + ux_escape(norm["section_name"]))
    if norm.get("labels"):
        lines.append("Метки: " + ux_escape(", ".join(norm["labels"])))
    if norm.get("description"):
        lines.append("Описание: " + ux_escape(norm["description"]))
    return "\n".join(lines)


def main_menu_text(welcome=False):
    if welcome:
        return "<b>Ваш личный ассистент</b>\n\nЗадачи, календарь, документы и память. Выберите действие или просто напишите сообщение."
    return "<b>Главное меню</b>\n\nВыберите действие или просто напишите задачу сообщением."


def send_main_menu(chat_id, welcome=False):
    clear_pending_input()
    send_buttons(chat_id, main_menu_text(welcome), MENU_ROWS, parse_mode="HTML")


def edit_main_menu(chat_id, message_id):
    clear_pending_input()
    edit_buttons(chat_id, message_id, main_menu_text(), MENU_ROWS, parse_mode="HTML")


def today_page_html(tasks, page=0, done_mode=False):
    close_tasks = collect_today_close_tasks(tasks)
    today = today_str()
    overdue_count = sum(1 for t in tasks if (task_date_parts(t)[0] or "9999") < today)
    today_count = sum(1 for t in tasks if task_date_parts(t)[0] == today)
    names = project_names_map()
    title = "Закрытие сегодняшних и просроченных задач" if done_mode else f"План на {fmt_dmy(today)}"
    lines = [f"<b>{title}</b>", f"Просрочено ({overdue_count}) · На сегодня ({today_count})"]
    if not close_tasks:
        lines.extend(["", "Просроченных и сегодняшних задач нет — день свободен."])
        return "\n".join(lines), [[("Главное меню", "menu:home")]], 0, 0

    pages = (len(close_tasks) + UX_PAGE_SIZE - 1) // UX_PAGE_SIZE
    page = max(0, min(int(page), pages - 1))
    start = page * UX_PAGE_SIZE
    visible = close_tasks[start:start + UX_PAGE_SIZE]
    lines.append(f"Страница {page + 1}/{pages}")
    rows = []
    for index, t in enumerate(visible, start + 1):
        lines.extend(["", f"<b>{index}. {ux_escape(t.get('content', ''))}</b>"])
        d, tm = task_date_parts(t)
        due = (fmt_dmy(d) + (f" {tm}" if tm else "")) if d else "без срока"
        lines.append(f"{ux_escape(names.get(t.get('project_id'), 'Inbox'))} · {ux_escape(due)} · P{prio_ui(t)}")
        if done_mode:
            rows.append([(f"✅ Закрыть {index}", f"dask:{t['id']}")])
        else:
            rows.append([(f"Подробнее {index}", f"tdet:{t['id']}")])
    if done_mode:
        lines.extend(["", "Быстрое закрытие: кнопка откроет отдельное подтверждение — сразу задача не закроется."])
    else:
        lines.extend(["", "Обзор дня: откройте задачу через «Подробнее». Закрытие, перенос и комментарии доступны внутри карточки."])

    mode = "d" if done_mode else "t"
    navigation = []
    if page > 0:
        navigation.append(("← Назад", f"tdp:{mode}:{page - 1}"))
    if page + 1 < pages:
        navigation.append(("Вперёд →", f"tdp:{mode}:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([("Главное меню", "menu:home")])
    return "\n".join(lines), rows, page, pages


def show_today_page(chat_id, done_mode=False, page=0, message_id=None):
    text, rows, _, _ = today_page_html(get_all_tasks(), page=page, done_mode=done_mode)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def cancel_all_pending(chat_id):
    input_cancelled = clear_pending_input()
    batch_cancelled = clear_batch_capture()
    pend = load_json(PENDING_FILE, {})
    count = len(pend) + (1 if input_cancelled else 0) + (1 if batch_cancelled else 0)
    data_root = os.path.realpath(DATA_DIR)
    for item in pend.values():
        path = item.get("path") if isinstance(item, dict) else None
        if path:
            try:
                real = os.path.realpath(path)
                if os.path.commonpath([data_root, real]) == data_root and os.path.isfile(real):
                    os.remove(real)
            except Exception:
                traceback.print_exc()
    if count:
        save_json(PENDING_FILE, {})
    if count:
        send_msg(chat_id, f"Отменено незавершённых действий: {count}. Задачи в Todoist и сохранённые файлы не изменены.")
    else:
        send_msg(chat_id, "Нет незавершённых действий — отменять нечего.")


def setup_bot_commands():
    if not BOT_TOKEN:
        return
    commands = [
        ("menu", "Главное меню"),
        ("today", "Задачи на сегодня и просроченные"),
        ("focus", "Главное на сегодня — три задачи"),
        ("calendar", "Календарь iCloud — события"),
        ("birthdays", "Дни рождения контактов iCloud"),
        ("mail", "Яндекс Почта — обзор и разбор"),
        ("mail_check", "Проверить новые письма"),
        ("mail_find", "Поиск писем в архиве"),
        ("mail_review", "Быстрый разбор важных писем"),
        ("mail_rules", "Правила для отправителей"),
        ("mail_followups", "Контроль ответов и сроков"),
        ("ufc", "Ближайшие турниры UFC"),
        ("done", "Закрыть задачу"),
        ("find", "Поиск по всем задачам"),
        ("batch", "Собрать серию сообщений"),
        ("settings", "Уведомления и копии"),
        ("status", "Состояние бота"),
        ("backup", "Резервная копия в Telegram"),
        ("inbox", "Входящие Todoist"),
        ("comments", "Комментарии к задачам"),
        ("svod", "Статус свода и документов"),
        ("mem", "Память ассистента"),
        ("cancel", "Отменить незавершённые действия"),
        ("help", "Все возможности"),
    ]
    tg_call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands]})

# BOT_UX_PACK1_END
# BOT_TASKS_PACK2_BEGIN
TASK_ACTION_TTL = 1800
SEARCH_PAGE_SIZE = 6


def clear_pending_input():
    state = load_json(STATE_FILE, {})
    existed = bool(state.pop("pending_input", None))
    if existed:
        save_json(STATE_FILE, state)
    return existed


def cancel_task_confirmations(task_id):
    pend = load_json(PENDING_FILE, {})
    remove = [
        pid for pid, item in pend.items()
        if isinstance(item, dict) and item.get("task_id") == task_id
        and item.get("kind") in ("task_due_conf", "task_comment_conf")
    ]
    for pid in remove:
        pend.pop(pid, None)
    if remove:
        save_json(PENDING_FILE, pend)


def set_pending_input(kind, **data):
    state = load_json(STATE_FILE, {})
    state["pending_input"] = dict(data, kind=kind, ts=time.time())
    save_json(STATE_FILE, state)


def get_pending_input():
    state = load_json(STATE_FILE, {})
    item = state.get("pending_input")
    if not isinstance(item, dict):
        return None
    if time.time() - item.get("ts", 0) > TASK_ACTION_TTL:
        clear_pending_input()
        return None
    return item


def parse_custom_due_date(text):
    raw = (text or "").strip().lower().replace("ё", "е")
    today = now_nsk().date()
    if raw == "сегодня":
        return today.strftime("%Y-%m-%d")
    if raw == "завтра":
        return (today + timedelta(days=1)).strftime("%Y-%m-%d")
    if raw == "послезавтра":
        return (today + timedelta(days=2)).strftime("%Y-%m-%d")
    for pattern in (r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", r"^(\d{4})-(\d{1,2})-(\d{1,2})$"):
        m = re.match(pattern, raw)
        if m:
            try:
                if pattern.startswith("^(\\d{4}"):
                    year, month, day = map(int, m.groups())
                else:
                    day, month, year = map(int, m.groups())
                return datetime(year, month, day).strftime("%Y-%m-%d")
            except ValueError:
                return None
    weekdays = {
        "понедельник": 0, "вторник": 1, "среда": 2, "среду": 2, "четверг": 3,
        "пятница": 4, "пятницу": 4, "суббота": 5, "субботу": 5, "воскресенье": 6,
    }
    key = re.sub(r"^(?:во?|на)\s+", "", raw).strip()
    if key in weekdays:
        delta = (weekdays[key] - today.weekday()) % 7 or 7
        return (today + timedelta(days=delta)).strftime("%Y-%m-%d")
    return None


def due_change_block_reason(t):
    if t.get("id") in FORBIDDEN_TOUCH_IDS:
        return "Эта задача входит в список защищённых исключений."
    if is_kerr_grovor(t):
        return "Перенос задач КЭР/ГРОРО через кнопку запрещён."
    if (t.get("due") or {}).get("is_recurring"):
        return "У повторяющейся задачи срок через кнопку не меняю, чтобы не сбить повтор."
    return ""


def fresh_open_task(task_id):
    t = td_req("GET", f"/tasks/{task_id}")
    if not t or t.get("checked") or t.get("is_deleted"):
        raise RuntimeError("Задача уже закрыта или не найдена.")
    return t


# BOT_FOCUS_REMINDERS_PACK6_V1
REMINDER_OFFSETS = (15, 60, 120, 1440)
REMINDER_LABELS = {15: "за 15 минут", 30: "за 30 минут (стандартно)", 60: "за 1 час", 120: "за 2 часа", 1440: "за 1 день"}


def reminder_offset_for_task(state, task_id):
    try:
        value = int((state.get("reminder_offsets") or {}).get(task_id, 30))
    except (TypeError, ValueError):
        return 30
    return value if value in REMINDER_LABELS else 30


def reminder_offset_text(task_id):
    state = load_json(STATE_FILE, {})
    return REMINDER_LABELS[reminder_offset_for_task(state, task_id)]


def show_reminder_menu(chat_id, task_id, message_id):
    clear_pending_input()
    t = fresh_open_task(task_id)
    state = load_json(STATE_FILE, {})
    current = reminder_offset_for_task(state, task_id)
    rows = []
    for left, right in ((15, 60), (120, 1440)):
        rows.append([
            (("• " if current == minutes else "") + "За " + ("15 минут" if minutes == 15 else "1 час" if minutes == 60 else "2 часа" if minutes == 120 else "1 день"), f"tremset:{task_id}:{minutes}")
            for minutes in (left, right)
        ])
    rows.append([("• Стандартно: 30 минут" if current == 30 else "Стандартно: 30 минут", f"tremset:{task_id}:30")])
    rows.append([("Назад к задаче", f"tcard:{task_id}")])
    timing = "Срок со временем уже задан." if task_due_datetime(t) else "Пока задана только дата или срок отсутствует: настройка начнёт действовать, когда у задачи появится точное время."
    text = (
        "<b>Индивидуальное напоминание</b>\n\n" + task_card_html(t, project_names_map()) +
        f"\n\nСейчас: <b>{REMINDER_LABELS[current]}</b>.\n{timing}\nСрок задачи не изменяется."
    )
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def set_task_reminder_offset(task_id, minutes):
    if minutes not in REMINDER_LABELS:
        raise RuntimeError("Недопустимый интервал напоминания. Ничего не изменено.")
    t = fresh_open_task(task_id)
    with _lock:
        state = load_json(STATE_FILE, {})
        offsets = state.setdefault("reminder_offsets", {})
        if minutes == 30:
            offsets.pop(task_id, None)
        else:
            offsets[task_id] = minutes
        if not offsets:
            state.pop("reminder_offsets", None)
        save_json(STATE_FILE, state)
    return f"Напоминание: {REMINDER_LABELS[minutes]}. Срок задачи «{t.get('content', '')}» не изменён."


def select_focus_tasks(tasks, today=None):
    today = today or today_str()
    candidates = []
    for task in tasks:
        if task.get("checked") or task.get("is_deleted"):
            continue
        date, tm = task_date_parts(task)
        if not date or date > today:
            continue
        candidates.append((task, date, tm))
    candidates.sort(key=lambda item: (
        -int(item[0].get("priority", 1)),
        0 if item[1] < today else 1,
        item[1], item[2] or "99:99",
        item[0].get("content", "").lower(),
    ))
    return [item[0] for item in candidates[:3]]


def focus_report_data(tasks):
    today = today_str()
    selected = select_focus_tasks(tasks, today)
    names = project_names_map()
    lines = [f"<b>Главное на {fmt_dmy(today)}</b>"]
    if not selected:
        lines.extend(["", "Просроченных и сегодняшних задач нет."])
        return "\n".join(lines), [[("Главное меню", "menu:home")]]
    lines.append("До трёх задач: по приоритету, затем просроченные и по времени.")
    rows = []
    for index, task in enumerate(selected, 1):
        date, tm = task_date_parts(task)
        when = "просрочено" if date < today else (tm or "сегодня")
        lines.extend([
            "",
            f"<b>{index}. {ux_escape(task.get('content', ''))}</b>",
            f"{ux_escape(names.get(task.get('project_id'), 'Inbox'))} · {ux_escape(when)} · P{prio_ui(task)}",
        ])
        rows.append([(f"Подробнее {index}", f"tdet:{task['id']}")])
    rows.append([("Весь обзор дня", "menu:today"), ("Главное меню", "menu:home")])
    return "\n".join(lines), rows


def send_focus_report(chat_id, message_id=None):
    text, rows = focus_report_data(get_all_tasks())
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")

def task_details_html(t, comments=None, notice=""):
    names = project_names_map()
    lines = []
    if notice:
        lines.extend([notice, ""])
    lines.append(task_card_html(t, names))
    if task_due_datetime(t):
        lines.append("Напоминание: " + ux_escape(reminder_offset_text(t["id"])))
    section = next((s.get("name") for s in get_sections() if s.get("id") == t.get("section_id")), None)
    if section:
        lines.append("Раздел: " + ux_escape(section))
    if t.get("labels"):
        lines.append("Метки: " + ux_escape(", ".join(t["labels"])))
    if t.get("description"):
        description = t["description"].strip()
        if len(description) > 700:
            description = description[:699] + "…"
        lines.extend(["", "<b>Описание</b>", ux_escape(description)])
    comments = [c for c in (comments or []) if not c.get("is_deleted")]
    if comments:
        comments.sort(key=lambda c: str(c.get("posted_at") or ""))
        lines.extend(["", "<b>Последние комментарии</b>"])
        for c in comments[-3:]:
            content = (c.get("content") or "").strip()
            if len(content) > 350:
                content = content[:349] + "…"
            stamp = fmt_comment_time(c.get("posted_at"))
            lines.append(f"• {ux_escape(stamp)} — {ux_escape(content)}")
    return "\n".join(lines)


def task_action_rows(task_id):
    return [
        [("✅ Закрыть", f"dask:{task_id}"), ("Перенести", f"tdue:{task_id}")],
        [("Приоритет", f"tprio:{task_id}"), ("Комментарий", f"tcmt:{task_id}")],
        [("Напоминание", f"trem:{task_id}"), ("Открыть в Todoist", f"https://app.todoist.com/app/task/{task_id}", "url")],
        [("Главное меню", "menu:home")],
    ]


def send_task_details(chat_id, task_id, message_id=None, notice=""):
    t = fresh_open_task(task_id)
    comments = get_comments(task_id)
    text = task_details_html(t, comments, notice=notice)
    if message_id is None:
        send_buttons(chat_id, text, task_action_rows(task_id), parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, task_action_rows(task_id), parse_mode="HTML")


def show_due_menu(chat_id, task_id, message_id):
    clear_pending_input()
    t = fresh_open_task(task_id)
    reason = due_change_block_reason(t)
    if reason:
        send_task_details(chat_id, task_id, message_id=message_id, notice=ux_escape(reason))
        return
    text = "<b>Перенос срока</b>\n\n" + task_card_html(t, project_names_map()) + "\n\nВыберите новую дату. Изменение будет показано ещё раз перед применением."
    rows = [
        [("Сегодня", f"tpre:{task_id}:today"), ("Завтра", f"tpre:{task_id}:tomorrow")],
        [("В понедельник", f"tpre:{task_id}:monday"), ("Другая дата", f"tpre:{task_id}:custom")],
        [("Назад к задаче", f"tcard:{task_id}")],
    ]
    edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def prepare_due_confirmation(chat_id, task_id, due_date, message_id=None):
    t = fresh_open_task(task_id)
    reason = due_change_block_reason(t)
    if reason:
        send_msg(chat_id, reason)
        return
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "task_due_conf", "task_id": task_id, "due_date": due_date, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    text = (
        "<b>Перенести задачу?</b>\n\n" + task_card_html(t, project_names_map()) +
        f"\n\nНовый срок: <b>{fmt_dmy(due_date)}</b>"
    )
    rows = [[("Перенести", f"tapply:{pid}"), ("Отмена", f"tcard:{task_id}")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def apply_task_due(task_id, due_date):
    t = fresh_open_task(task_id)
    reason = due_change_block_reason(t)
    if reason:
        return reason
    _, existing_time = task_date_parts(t)
    payload = {"due_datetime": f"{due_date}T{existing_time}:00"} if existing_time else {"due_string": due_date}
    td_req("POST", f"/tasks/{task_id}", json=payload)
    suffix = f" {existing_time}" if existing_time else ""
    return f"✅ Новый срок: {fmt_dmy(due_date)}{suffix}"


def show_priority_menu(chat_id, task_id, message_id):
    clear_pending_input()
    t = fresh_open_task(task_id)
    if task_id in FORBIDDEN_TOUCH_IDS or is_kerr_grovor(t):
        send_task_details(chat_id, task_id, message_id=message_id, notice="Изменение приоритета для этой задачи через кнопку запрещено.")
        return
    current = prio_ui(t)
    rows = [[(f"• P{p}" if p == current else f"P{p}", f"tprset:{task_id}:{p}") for p in (1, 2, 3, 4)]]
    rows.append([("Назад к задаче", f"tcard:{task_id}")])
    text = "<b>Изменение приоритета</b>\n\n" + task_card_html(t, project_names_map()) + "\n\nВыберите P1–P4. Изменится только приоритет."
    edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def apply_task_priority(task_id, priority_ui):
    t = fresh_open_task(task_id)
    if task_id in FORBIDDEN_TOUCH_IDS or is_kerr_grovor(t):
        return "Изменение приоритета для этой задачи запрещено."
    if priority_ui not in (1, 2, 3, 4):
        return "Некорректный приоритет — ничего не изменено."
    td_req("POST", f"/tasks/{task_id}", json={"priority": 5 - priority_ui})
    return f"✅ Установлен приоритет P{priority_ui}"


def ask_comment_input(chat_id, task_id, message_id):
    t = fresh_open_task(task_id)
    if task_id in FORBIDDEN_TOUCH_IDS:
        send_task_details(chat_id, task_id, message_id=message_id, notice="Добавление комментария к этой задаче через бота запрещено.")
        return
    set_pending_input("comment", task_id=task_id)
    text = "<b>Новый комментарий</b>\n\n" + task_card_html(t, project_names_map()) + "\n\nНапишите текст следующим сообщением. Перед добавлением покажу его для подтверждения."
    edit_buttons(chat_id, message_id, text, [[("Отмена", f"tcard:{task_id}")]], parse_mode="HTML")


def prepare_comment_confirmation(chat_id, task_id, content):
    t = fresh_open_task(task_id)
    if task_id in FORBIDDEN_TOUCH_IDS:
        send_msg(chat_id, "Добавление комментария к этой задаче запрещено.")
        return
    content = (content or "").strip()
    if not content:
        send_msg(chat_id, "Пустой комментарий не добавляю.")
        return
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "task_comment_conf", "task_id": task_id, "content": content[:2400], "ts": time.time()}
    save_json(PENDING_FILE, pend)
    text = "<b>Добавить комментарий?</b>\n\n" + task_card_html(t, project_names_map()) + "\n\n" + ux_escape(content[:2400])
    send_buttons(chat_id, text, [[("Добавить", f"tapply:{pid}"), ("Отмена", f"tcard:{task_id}")]], parse_mode="HTML")


def apply_task_comment(task_id, content):
    t = fresh_open_task(task_id)
    if task_id in FORBIDDEN_TOUCH_IDS:
        return "Добавление комментария к этой задаче запрещено."
    td_req("POST", "/comments", json={"task_id": task_id, "content": content})
    _comments_cache["ts"] = 0.0
    return "✅ Комментарий добавлен"


def handle_pending_task_input(chat_id, text):
    item = get_pending_input()
    if not item:
        return False
    clear_pending_input()
    kind = item.get("kind")
    if kind == "voice_edit":
        show_voice_preview(chat_id, text)
    elif kind == "search":
        handle_task_search(chat_id, text)
    elif kind == "comment":
        prepare_comment_confirmation(chat_id, item["task_id"], text)
    elif kind == "due_custom":
        due_date = parse_custom_due_date(text)
        if not due_date:
            set_pending_input("due_custom", task_id=item["task_id"])
            send_buttons(
                chat_id,
                "Не понял дату. Напишите, например: «28.12.2026», «завтра» или «в понедельник».",
                [[("Отмена", f"tcard:{item['task_id']}")]],
            )
        else:
            prepare_due_confirmation(chat_id, item["task_id"], due_date)
    elif kind == "calendar_move":
        handle_calendar_move_input(chat_id, item, text)
    elif kind == "mail_search":
        try:
            mail_run_search(chat_id, text)
        except Exception as exc:
            send_msg(chat_id, "Поиск почты: " + safe_runtime_error(exc))
    elif kind == "mail_draft":
        try:
            info = MAIL.create_draft(int(item["message_db_id"]), instructions=text)
            send_msg(chat_id, f"Черновик сохранён в папке «{info.get('folder', 'Черновики')}». Письмо НЕ отправлено. Получатель: {info.get('to')}")
        except Exception as exc:
            send_msg(chat_id, "Черновик: " + safe_runtime_error(exc))
    else:
        send_msg(chat_id, "Прежний ввод устарел. Выберите действие заново через /menu.")
    return True


def search_task_score(t, query, names):
    q = close_norm(query)
    if not q:
        return 0, ""
    score = close_match_score(t, query)
    match = "название" if score else ""
    fields = [
        (t.get("description") or "", 590, "описание"),
        (names.get(t.get("project_id"), ""), 620, "проект"),
        (" ".join(t.get("labels") or []), 610, "метка"),
    ]
    q_words = q.split()
    for value, field_score, label in fields:
        normalized = close_norm(value)
        if normalized and (q in normalized or all(word in normalized for word in q_words)):
            if field_score > score:
                score, match = field_score, label
    return score, match


def search_tasks_everywhere(query):
    tasks = [t for t in get_all_tasks() if not t.get("checked") and not t.get("is_deleted")]
    names = project_names_map()
    found = {}
    for t in tasks:
        score, match = search_task_score(t, query, names)
        if score:
            found[t["id"]] = {"task": t, "score": score, "match": match}
    q = close_norm(query)
    q_words = q.split()
    if q:
        for t, comment in get_all_open_comments():
            normalized = close_norm(comment.get("content") or "")
            if normalized and (q in normalized or all(word in normalized for word in q_words)):
                item = found.setdefault(t["id"], {"task": t, "score": 0, "match": ""})
                if item["score"] < 450:
                    item["score"] = 450
                    item["match"] = "комментарий: " + (comment.get("content") or "")[:140]
    return sorted(found.values(), key=lambda x: (-x["score"], (x["task"].get("content") or "").casefold()))[:30]


def show_search_page(chat_id, search_id, page=0, message_id=None):
    pend = load_json(PENDING_FILE, {})
    item = pend.get(search_id)
    if not item or item.get("kind") != "task_search" or time.time() - item.get("ts", 0) > 86400:
        if message_id is not None:
            edit_msg(chat_id, message_id, "Результаты поиска устарели. Выполните /find ещё раз.")
        return
    task_map = {t["id"]: t for t in get_all_tasks() if not t.get("checked") and not t.get("is_deleted")}
    results = [(tid, task_map[tid], item.get("notes", {}).get(tid, "")) for tid in item.get("task_ids", []) if tid in task_map]
    if not results:
        text = "По этому запросу открытых задач больше нет."
        rows = [[("Главное меню", "menu:home")]]
    else:
        pages = (len(results) + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE
        page = max(0, min(int(page), pages - 1))
        visible = results[page * SEARCH_PAGE_SIZE:(page + 1) * SEARCH_PAGE_SIZE]
        names = project_names_map()
        lines = [f"<b>Найдено задач: {len(results)}</b>", ux_escape(item.get("query", "")), f"Страница {page + 1}/{pages}"]
        rows = []
        for index, (tid, t, note) in enumerate(visible, page * SEARCH_PAGE_SIZE + 1):
            lines.extend(["", f"<b>{index}. {ux_escape(t.get('content', ''))}</b>"])
            lines.append(task_card_html(t, names).split("\n", 1)[1] + (f"\nСовпадение: {ux_escape(note)}" if note else ""))
            rows.append([(f"Подробнее {index}", f"tdet:{tid}")])
        navigation = []
        if page > 0:
            navigation.append(("← Назад", f"findp:{search_id}:{page - 1}"))
        if page + 1 < pages:
            navigation.append(("Вперёд →", f"findp:{search_id}:{page + 1}"))
        if navigation:
            rows.append(navigation)
        rows.append([("Главное меню", "menu:home")])
        text = "\n".join(lines)
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def handle_task_search(chat_id, query):
    query = (query or "").strip()
    if not query:
        ask_search_input(chat_id)
        return
    send_msg(chat_id, f"Ищу «{query}» по названиям, проектам, меткам, описаниям и комментариям…")
    results = search_tasks_everywhere(query)
    if not results:
        send_msg(chat_id, "Открытых задач не найдено. Попробуйте сократить запрос или написать его иначе.")
        return
    if len(results) == 1:
        send_task_details(chat_id, results[0]["task"]["id"])
        return
    search_id = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[search_id] = {
        "kind": "task_search", "query": query, "ts": time.time(),
        "task_ids": [r["task"]["id"] for r in results],
        "notes": {r["task"]["id"]: r.get("match", "") for r in results},
    }
    save_json(PENDING_FILE, pend)
    show_search_page(chat_id, search_id)


def ask_search_input(chat_id, message_id=None):
    set_pending_input("search")
    text = "<b>Поиск задач</b>\n\nНапишите название, проект, метку или любые слова из описания и комментариев."
    rows = [[("Главное меню", "menu:home")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")

# BOT_TASKS_PACK2_END
# BOT_INPUT_PACK3_BEGIN
VOICE_PREVIEW_TTL = 1800
BATCH_TTL = 3600
BATCH_MAX_MESSAGES = 12
_voice_model = None


def download_telegram_media(file_id, destination):
    info = tg_call("getFile", {"file_id": file_id})
    file_path = info.get("file_path")
    if not file_path:
        raise RuntimeError("Telegram не вернул путь к аудиофайлу.")
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    with requests.get(url, stream=True, timeout=60) as response:
        if response.status_code >= 400:
            raise RuntimeError(f"Не удалось скачать аудио: HTTP {response.status_code}")
        with open(destination, "wb") as handle:
            for chunk in response.iter_content(65536):
                if chunk:
                    handle.write(chunk)


def transcribe_audio_file(path):
    global _voice_model
    if _voice_model is None:
        from faster_whisper import WhisperModel
        model_dir = os.path.join(DATA_DIR, "models")
        os.makedirs(model_dir, exist_ok=True)
        _voice_model = WhisperModel(
            os.environ.get("WHISPER_MODEL", "base"), device="cpu",
            compute_type="int8", download_root=model_dir, cpu_threads=2,
        )
    segments, _ = _voice_model.transcribe(path, language="ru", beam_size=1, vad_filter=True)
    return " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()


def show_voice_preview(chat_id, text, message_id=None):
    text = (text or "").strip()
    if not text:
        send_msg(chat_id, "Речь не распозналась. Попробуйте записать короче и чётче или напишите текстом.")
        return
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "voice_text", "text": text[:3500], "ts": time.time()}
    save_json(PENDING_FILE, pend)
    preview = "<b>Распознанный текст</b>\n\n" + ux_escape(text[:3500]) + "\n\nПосле «Выполнить» текст пройдёт обычную проверку действия."
    rows = [[("Выполнить", f"voiceok:{pid}"), ("Изменить", f"voiceedit:{pid}")], [("Отмена", f"voiceno:{pid}")]]
    if message_id is None:
        send_buttons(chat_id, preview, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, preview, rows, parse_mode="HTML")


def handle_voice_input(chat_id, media):
    duration = int(media.get("duration") or 0)
    size = int(media.get("file_size") or 0)
    if duration > 120:
        send_msg(chat_id, "Пока принимаю голосовые до 2 минут. Для длинной мысли разбейте её на несколько сообщений.")
        return
    if size > 10 * 1024 * 1024:
        send_msg(chat_id, "Аудиофайл слишком большой. Отправьте голосовое до 10 МБ.")
        return
    send_msg(chat_id, "Распознаю речь на сервере. При первом использовании потребуется загрузить модель — это может занять несколько минут…")
    workdir = os.path.join(DATA_DIR, "tmp", "voice")
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, uuid.uuid4().hex + ".audio")
    try:
        download_telegram_media(media["file_id"], path)
        text = transcribe_audio_file(path)
        show_voice_preview(chat_id, text)
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Не удалось распознать аудио: {str(e)[:220]}\nНичего не выполнял. Можно написать текстом.")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def get_batch_capture():
    state = load_json(STATE_FILE, {})
    batch = state.get("batch_capture")
    if not isinstance(batch, dict):
        return None
    if time.time() - batch.get("ts", 0) > BATCH_TTL:
        clear_batch_capture()
        return None
    return batch


def clear_batch_capture():
    state = load_json(STATE_FILE, {})
    existed = bool(state.pop("batch_capture", None))
    if existed:
        save_json(STATE_FILE, state)
    return existed


def start_batch_capture(chat_id, message_id=None):
    clear_pending_input()
    state = load_json(STATE_FILE, {})
    batch = state.get("batch_capture")
    if not isinstance(batch, dict):
        batch = {"messages": [], "ts": time.time()}
        state["batch_capture"] = batch
        save_json(STATE_FILE, state)
    text = (
        f"<b>Серия сообщений</b>\n\nСобрано: {len(batch.get('messages', []))} из {BATCH_MAX_MESSAGES}."
        "\n\nОтправляйте сообщения по одному — я буду только сохранять их, без создания задач."
        " Когда закончите, нажмите «Разобрать серию» или введите /batch_done."
    )
    rows = [[("Разобрать серию", "batchfinish")], [("Отмена", "batchcancel")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def add_batch_message(chat_id, text, message_id=None):
    batch = get_batch_capture()
    if batch is None:
        return False
    messages = batch.get("messages", [])
    if len(messages) >= BATCH_MAX_MESSAGES:
        send_msg(chat_id, f"В серии уже {BATCH_MAX_MESSAGES} сообщений. Нажмите «Разобрать серию» или введите /batch_done.")
        return True
    messages.append((text or "").strip()[:3500])
    state = load_json(STATE_FILE, {})
    state["batch_capture"] = dict(batch, messages=messages, ts=time.time())
    save_json(STATE_FILE, state)
    reacted = False
    if message_id is not None:
        try:
            tg_call("setMessageReaction", {
                "chat_id": chat_id, "message_id": message_id,
                "reaction": [{"type": "emoji", "emoji": "👍"}],
            })
            reacted = True
        except Exception:
            pass
    if not reacted:
        send_msg(chat_id, f"Сохранено в серию: {len(messages)}. Задачи пока не создаю.")
    return True


def show_batch_choices(chat_id, message_id=None):
    batch = get_batch_capture()
    count = len(batch.get("messages", [])) if batch else 0
    if not count:
        send_msg(chat_id, "Серия пуста. Сначала отправьте одно или несколько сообщений после /batch.")
        return
    text = f"<b>Собрано сообщений: {count}</b>\n\nВыберите, что подготовить. До итогового подтверждения задачи не создаются."
    rows = [[("Одна общая задача", "batchone"), ("Отдельные задачи", "batchmany")], [("Отмена", "batchcancel")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def show_create_task_confirmation(chat_id, norm):
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "create_task", "task": norm, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    send_buttons(
        chat_id, format_task_preview_html(norm),
        [[("✅ Создать задачу", f"ok:{pid}"), ("❌ Отмена", f"no:{pid}")]],
        parse_mode="HTML",
    )


def fallback_batch_tasks(messages):
    inbox_id = get_inbox_project_id()
    return [{
        "content": text[:240], "project_id": inbox_id, "project_name": "Inbox",
        "section_id": None, "section_name": None, "due_date": None, "due_time": None,
        "priority": 1, "labels": [], "description": "",
    } for text in messages if text.strip()]


def normalize_batch_ai_tasks(items):
    normalized = []
    for item in items[:BATCH_MAX_MESSAGES]:
        if not isinstance(item, dict) or not item.get("content"):
            continue
        project = find_project_by_name(item.get("project_name"))
        if not project:
            inbox_id = get_inbox_project_id()
            project = next((p for p in get_projects() if p["id"] == inbox_id), {"id": inbox_id, "name": "Inbox"})
        section = find_section(project["id"], item.get("section_name"))
        try:
            p_ui = int(item.get("priority_ui") or 3)
        except Exception:
            p_ui = 3
        if p_ui not in (1, 2, 3, 4):
            p_ui = 3
        due_date = None
        if item.get("due_date"):
            try:
                due_date = datetime.strptime(str(item["due_date"]), "%Y-%m-%d").strftime("%Y-%m-%d")
            except ValueError:
                pass
        due_time = item.get("due_time") if re.match(r"^\d{2}:\d{2}$", str(item.get("due_time") or "")) else None
        normalized.append({
            "content": str(item["content"]).strip()[:300], "project_id": project["id"],
            "project_name": project.get("name", "Inbox"),
            "section_id": section["id"] if section else None, "section_name": section.get("name") if section else None,
            "due_date": due_date, "due_time": due_time, "priority": 5 - p_ui,
            "labels": filter_known_labels(item.get("labels")), "description": str(item.get("description") or "")[:1500],
        })
    return normalized


def build_batch_many_tasks(messages):
    if not MOONSHOT_KEY:
        return fallback_batch_tasks(messages)
    projects = ", ".join(p.get("name", "") for p in get_projects() if p.get("name"))
    labels = ", ".join(existing_label_names()[:60])
    prompt = (
        f"Разбери каждую заметку в отдельную задачу. Сегодня {today_str()}, часовой пояс UTC+7. "
        "Не выдумывай даты. Верни только JSON {\"tasks\":[{\"content\":\"...\",\"project_name\":\"...\","
        "\"section_name\":null,\"due_date\":null,\"due_time\":null,\"priority_ui\":3,\"labels\":[],\"description\":\"\"}]}. "
        f"Существующие проекты: {projects}. Метки только из: {labels}. Приоритет 1–4, по умолчанию 3.\n\n"
        + "\n\n".join(f"Заметка {i}:\n{text}" for i, text in enumerate(messages, 1))
    )
    result = kimi_chat([{"role": "user", "content": prompt}], expect_json=True)
    tasks = normalize_batch_ai_tasks(result.get("tasks", []))
    if not tasks:
        raise RuntimeError("Kimi не вернул задачи из серии сообщений.")
    return tasks


def prepare_batch_many_confirmation(chat_id, tasks):
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "batch_create", "tasks": tasks, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    lines = [f"<b>Создать задачи: {len(tasks)}</b>"]
    for i, t in enumerate(tasks, 1):
        due = fmt_dmy(t["due_date"]) + (f" {t['due_time']}" if t.get("due_time") else "") if t.get("due_date") else "без срока"
        lines.extend(["", f"<b>{i}. {ux_escape(t['content'][:110])}</b>", f"{ux_escape(t['project_name'])} · {ux_escape(due)} · P{5 - t['priority']}"])
    send_buttons(chat_id, "\n".join(lines), [[(f"✅ Создать {len(tasks)} задач", f"batchok:{pid}"), ("❌ Отмена", f"batchno:{pid}")]], parse_mode="HTML")


def process_batch_one(chat_id, messages):
    combined = "\n\n".join(f"— {text}" for text in messages)
    if not MOONSHOT_KEY:
        norm = fallback_batch_tasks(messages[:1])[0]
        norm["description"] = "\n".join(messages[1:])[:1500]
        show_create_task_confirmation(chat_id, norm)
        return
    norm, info = build_task_preview("Сформируй одну общую задачу из этих связанных заметок. Не выдумывай дату.\n\n" + combined)
    if not isinstance(norm, dict) or not norm.get("content"):
        raise RuntimeError(info or "Не удалось сформировать общую задачу.")
    show_create_task_confirmation(chat_id, norm)

# BOT_INPUT_PACK3_END
# BOT_OPS_PACK4_BEGIN
# BOT_RELIABILITY_PACK5_V1
BOT_RELEASE = "5.4.0"
# BOT_MAIL_PERSONAL_RULES_V1
# BOT_MAIL_REVIEW_FOLLOWUPS_V1
# BOT_MAIL_SECURITY_HOTFIX_V1
# BOT_MAIL_PACK11_V1
# BOT_CALENDAR_PACK9_V1
# BOT_BIRTHDAYS_PACK10_V1
# BOT_UFC_MAIN_EVENT_FIX_V1
BOT_SETTINGS_FILE = os.path.join(DATA_DIR, "bot_settings.json")
RUNTIME_STATUS_FILE = os.path.join(DATA_DIR, "runtime_status.json")
PROCESS_STARTED_AT = time.time()
TELEGRAM_STALE_AFTER = 150
SCHEDULER_STALE_AFTER = 120
REMINDER_CATCHUP = timedelta(hours=12)


def safe_runtime_error(error):
    text = str(error or "")[:300]
    for secret in (BOT_TOKEN, TODOIST_TOKEN, MOONSHOT_KEY, AGENT_KEY, SVOD_APP_KEY,
                   calendar_bridge.APPLE_ID, calendar_bridge.APPLE_APP_PASSWORD,
                   os.environ.get("YANDEX_EMAIL", ""), os.environ.get("YANDEX_APP_PASSWORD", "")):
        if secret:
            text = text.replace(secret, "***")
    return text


def record_runtime(component, error=None):
    with _lock:
        status = load_json(RUNTIME_STATUS_FILE, {})
        entry = status.setdefault(component, {})
        now = time.time()
        entry["last_beat"] = now
        if error is None:
            entry["last_ok"] = now
        else:
            entry["last_error"] = safe_runtime_error(error)
            entry["last_error_at"] = now
        save_json(RUNTIME_STATUS_FILE, status)


def runtime_component(component, stale_after, now=None):
    now = now or time.time()
    entry = load_json(RUNTIME_STATUS_FILE, {}).get(component, {})
    last_ok = entry.get("last_ok")
    age = max(0, int(now - float(last_ok))) if last_ok else None
    starting = now - PROCESS_STARTED_AT < 180
    ok = age is not None and age <= stale_after
    return {"ok": ok, "age": age, "starting": starting, "entry": entry}


def mail_stale_after():
    mail = globals().get("MAIL")
    poll_seconds = int(getattr(mail, "poll_seconds", 300))
    return max(180, poll_seconds + 120)


def mail_runtime_component(now=None):
    info = runtime_component("mail", mail_stale_after(), now)
    entry = info["entry"]
    last_ok = float(entry.get("last_ok") or 0)
    last_error_at = float(entry.get("last_error_at") or 0)
    if last_error_at > last_ok:
        info["ok"] = False
    return info


def runtime_health(now=None):
    telegram = runtime_component("telegram", TELEGRAM_STALE_AFTER, now)
    scheduler = runtime_component("scheduler", SCHEDULER_STALE_AFTER, now)
    mail_configured = mail_assistant.configured()
    mail = mail_runtime_component(now) if mail_configured else {"ok": True, "age": None, "starting": False, "entry": {}}
    starting = telegram["starting"] or scheduler["starting"] or mail["starting"]
    enabled = bool(BOT_TOKEN and OWNER_ID)
    cycles_ok = telegram["ok"] and scheduler["ok"] and (not mail_configured or mail["ok"])
    return {
        "ok": enabled and (starting or cycles_ok),
        "starting": starting,
        "telegram_ok": telegram["ok"],
        "scheduler_ok": scheduler["ok"],
        "mail_configured": mail_configured,
        "mail_ok": mail["ok"],
        "telegram_age": telegram["age"],
        "scheduler_age": scheduler["age"],
        "mail_age": mail["age"],
        "mail_stale_after": mail_stale_after() if mail_configured else None,
        "mail_last_error": mail["entry"].get("last_error", "") if mail_configured else "",
    }


def runtime_status_lines():
    lines = []
    for component, title, limit in (
        ("telegram", "Фон Telegram", TELEGRAM_STALE_AFTER),
        ("scheduler", "Планировщик", SCHEDULER_STALE_AFTER),
    ):
        info = runtime_component(component, limit)
        age = info["age"]
        if info["ok"]:
            lines.append(f"{title}: ✅ успешный цикл {age} с назад")
        elif info["starting"] and age is None:
            lines.append(f"{title}: ⏳ запускается")
        else:
            age_text = "ещё не было" if age is None else f"{age // 60} мин назад"
            error = info["entry"].get("last_error", "")
            lines.append(f"{title}: ❌ последний успех — {age_text}" + (f"; {ux_escape(error[:100])}" if error else ""))
    if mail_assistant.configured():
        info = mail_runtime_component()
        if info["ok"]:
            lines.append(f"Фон почты: ✅ успешный цикл {info['age']} с назад")
        else:
            error = info["entry"].get("last_error", "")
            lines.append("Фон почты: ❌ " + (ux_escape(error[:120]) if error else "успешных циклов ещё не было"))
    return lines


def run_scheduled_operation(state, key, target, now, action):
    retries = state.setdefault("scheduled_retries", {})
    info = retries.get(key, {})
    if info.get("target") != target:
        info = {"target": target, "attempts": 0, "next_attempt": 0}
    if now.timestamp() < float(info.get("next_attempt", 0)):
        return False
    try:
        result = action()
        if result is False:
            raise RuntimeError("Telegram не подтвердил отправку")
    except Exception as exc:
        attempts = int(info.get("attempts", 0)) + 1
        delay = min(900, 60 * (2 ** min(attempts - 1, 3)))
        retries[key] = {
            "target": target, "attempts": attempts,
            "next_attempt": now.timestamp() + delay,
            "last_error": safe_runtime_error(exc),
        }
        save_json(STATE_FILE, state)
        record_runtime("scheduled_jobs", exc)
        return False
    state[key] = target
    retries.pop(key, None)
    save_json(STATE_FILE, state)
    record_runtime("scheduled_jobs")
    return True

DEFAULT_BOT_SETTINGS = {
    "reminders": True, "morning_digest": True, "evening_digest": False,
    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
    "ufc_notifications": True, "ufc_weekly_digest": True,
    "mail_digest_enabled": True, "mail_digest_time": "08:30",
    "mail_digest_weekdays": [0, 1, 2, 3, 4, 5, 6],
    "mail_digest_important_only": False, "mail_digest_skip_empty": True,
}


def bot_settings():
    saved = load_json(BOT_SETTINGS_FILE, {})
    return dict(DEFAULT_BOT_SETTINGS, **saved if isinstance(saved, dict) else {})


def save_bot_settings(settings):
    allowed = dict(DEFAULT_BOT_SETTINGS)
    clean = {key: settings.get(key, default) for key, default in allowed.items()}
    if not valid_hhmm(clean.get("mail_digest_time")):
        clean["mail_digest_time"] = DEFAULT_BOT_SETTINGS["mail_digest_time"]
    raw_days = clean.get("mail_digest_weekdays")
    if not isinstance(raw_days, list):
        raw_days = DEFAULT_BOT_SETTINGS["mail_digest_weekdays"]
    try:
        days = sorted({int(day) for day in raw_days if 0 <= int(day) <= 6})
    except (TypeError, ValueError):
        days = list(DEFAULT_BOT_SETTINGS["mail_digest_weekdays"])
    clean["mail_digest_weekdays"] = days or list(DEFAULT_BOT_SETTINGS["mail_digest_weekdays"])
    save_json(BOT_SETTINGS_FILE, clean)
    return clean


def valid_hhmm(value):
    try:
        datetime.strptime(value, "%H:%M")
        return True
    except Exception:
        return False


def is_quiet_time(now, settings=None):
    settings = settings or bot_settings()
    start, end = settings.get("quiet_start"), settings.get("quiet_end")
    if not valid_hhmm(start) or not valid_hhmm(end) or start == end:
        return False
    hm = now.strftime("%H:%M")
    if start < end:
        return start <= hm < end
    return hm >= start or hm < end


def settings_text():
    s = bot_settings()
    on = lambda key: "вкл" if s.get(key) else "выкл"
    return (
        "<b>Уведомления и резервные копии</b>\n\n"
        f"Напоминания за 30 минут: <b>{on('reminders')}</b>\n"
        f"Утренний план 08:30: <b>{on('morning_digest')}</b>\n"
        f"Вечерний итог 19:30: <b>{on('evening_digest')}</b>\n"
        f"Тихие часы: <b>{s['quiet_start']}–{s['quiet_end']}</b>\n"
        f"Еженедельная копия в Telegram, вс 20:00: <b>{on('weekly_backup')}</b>\n"
        f"UFC-информер: <b>{on('ufc_notifications')}</b>\n"
        f"UFC-дайджест по понедельникам: <b>{on('ufc_weekly_digest')}</b>\n\n"
        "Тихие часы не мешают ответам на ваши команды. Изменения задач автоматически не выполняются."
    )


def settings_rows():
    s = bot_settings()
    on = lambda key: "✅" if s.get(key) else "◻️"
    return [
        [(f"{on('reminders')} Напоминания", "settoggle:reminders")],
        [(f"{on('morning_digest')} Утренний план", "settoggle:morning_digest"), (f"{on('evening_digest')} Вечерний итог", "settoggle:evening_digest")],
        [("Изменить тихие часы", "setquiet")],
        [(f"{on('weekly_backup')} Еженедельная копия", "settoggle:weekly_backup")],
        [(f"{on('ufc_notifications')} UFC-информер", "settoggle:ufc_notifications")],
        [(f"{on('ufc_weekly_digest')} UFC-дайджест пн", "settoggle:ufc_weekly_digest")],
        [("Создать копию сейчас", "backupnow"), ("Главное меню", "menu:home")],
    ]


def show_bot_settings(chat_id, message_id=None):
    if message_id is None:
        send_buttons(chat_id, settings_text(), settings_rows(), parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, settings_text(), settings_rows(), parse_mode="HTML")


def set_quiet_hours(chat_id, start, end, message_id=None):
    if not valid_hhmm(start) or not valid_hhmm(end):
        send_msg(chat_id, "Используйте время ЧЧ:ММ, например: /quiet 22:30 07:30")
        return
    s = bot_settings()
    s.update({"quiet_start": start, "quiet_end": end})
    save_bot_settings(s)
    if message_id is None:
        send_msg(chat_id, f"Тихие часы установлены: {start}–{end}.")
    else:
        show_bot_settings(chat_id, message_id=message_id)


def cycle_quiet_hours(chat_id, message_id):
    s = bot_settings()
    current = (s["quiet_start"], s["quiet_end"])
    presets = [("22:00", "07:00"), ("23:00", "07:00"), ("21:00", "08:00")]
    try:
        start, end = presets[(presets.index(current) + 1) % len(presets)]
    except ValueError:
        start, end = presets[0]
    set_quiet_hours(chat_id, start, end, message_id=message_id)


def task_due_datetime(t):
    due = t.get("due") or {}
    raw = due.get("datetime") or due.get("date") or ""
    if len(raw) < 16 or "T" not in raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=NSK)
        return dt.astimezone(NSK)
    except ValueError:
        return None


def reminder_key(t):
    due = t.get("due") or {}
    return t.get("id", "") + "|" + (due.get("datetime") or due.get("date") or "")


def send_due_reminder(t):
    due_dt = task_due_datetime(t)
    text = "<b>Напоминание</b>\n\n" + task_card_html(t, project_names_map()) + f"\n\nСрок: {due_dt.strftime('%d.%m.%Y %H:%M')}"
    rows = [
        [("✅ Закрыть", f"dask:{t['id']}"), ("Подробнее", f"tdet:{t['id']}")],
        [("Напомнить через час", f"remsnooze:{t['id']}")],
    ]
    return send_buttons(OWNER_ID, text, rows, parse_mode="HTML")


def check_due_reminders(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if not settings.get("reminders"):
        return 0
    quiet = is_quiet_time(now, settings)
    state = load_json(STATE_FILE, {})
    reminded = state.setdefault("reminded_tasks", {})
    snoozes = state.setdefault("reminder_snoozes", {})
    changed = False
    sent = 0
    for t in get_all_tasks():
        due_dt = task_due_datetime(t)
        if not due_dt:
            continue
        key = reminder_key(t)
        if key in reminded:
            continue
        offset_minutes = reminder_offset_for_task(state, t["id"])
        notify_at = due_dt - timedelta(minutes=offset_minutes)
        snooze_until = float(snoozes.get(key, 0))
        if snooze_until:
            if now.timestamp() < snooze_until:
                continue
            # После snooze разрешена отложенная доставка, но не старше 12 часов.
            if now.timestamp() - snooze_until > REMINDER_CATCHUP.total_seconds():
                continue
        elif not (notify_at <= now <= notify_at + REMINDER_CATCHUP):
            continue
        if quiet:
            continue
        if send_due_reminder(t) is False:
            continue
        reminded[key] = now.timestamp()
        changed = True
        sent += 1
    cutoff = now.timestamp() - 14 * 86400
    for name in ("reminded_tasks", "reminder_snoozes"):
        old = state.get(name, {})
        cleaned = {key: value for key, value in old.items() if float(value or 0) >= cutoff}
        if len(cleaned) != len(old):
            state[name] = cleaned
            changed = True
    if changed:
        save_json(STATE_FILE, state)
    return sent

def check_scheduled_operations(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if is_quiet_time(now, settings):
        return
    state = load_json(STATE_FILE, {})
    day = now.strftime("%Y-%m-%d")
    hm = now.strftime("%H:%M")
    if settings.get("morning_digest") and hm >= "08:30" and state.get("last_morning_digest") != day:
        def morning_action():
            if send_msg(OWNER_ID, "Доброе утро! План на сегодня:") is False:
                return False
            return send_today_report(OWNER_ID)
        run_scheduled_operation(state, "last_morning_digest", day, now, morning_action)
    state = load_json(STATE_FILE, {})
    if settings.get("evening_digest") and hm >= "19:30" and state.get("last_evening_digest") != day:
        def evening_action():
            if send_msg(OWNER_ID, "Вечерний итог — сегодняшние и просроченные задачи:") is False:
                return False
            return send_today_report(OWNER_ID)
        run_scheduled_operation(state, "last_evening_digest", day, now, evening_action)
    state = load_json(STATE_FILE, {})
    mail_days = settings.get("mail_digest_weekdays") or []
    if (settings.get("mail_digest_enabled") and mail_assistant.configured()
            and now.weekday() in mail_days and hm >= settings.get("mail_digest_time", "08:30")
            and state.get("last_mail_digest") != day):
        run_scheduled_operation(
            state, "last_mail_digest", day, now,
            lambda: send_mail_digest(OWNER_ID, days=1, automatic=True),
        )
    state = load_json(STATE_FILE, {})
    days_since_sunday = (now.weekday() + 1) % 7
    backup_day = now - timedelta(days=days_since_sunday)
    backup_at = backup_day.replace(hour=20, minute=0, second=0, microsecond=0)
    backup_target = backup_day.strftime("%Y-%m-%d")
    if settings.get("weekly_backup") and now >= backup_at and state.get("last_weekly_backup") != backup_target:
        run_scheduled_operation(
            state, "last_weekly_backup", backup_target, now,
            lambda: send_backup_archive(OWNER_ID, full=False, automatic=True),
        )

def build_status_report():
    lines = ["<b>Состояние бота</b>"]
    try:
        me = tg_call("getMe", {})
        lines.append(f"Telegram: ✅ @{me.get('username', 'подключён')}")
    except Exception as e:
        lines.append("Telegram: ❌ " + ux_escape(str(e)[:100]))
    try:
        projects = get_projects(force=True)
        lines.append(f"Todoist: ✅ проектов — {len(projects)}")
    except Exception as e:
        lines.append("Todoist: ❌ " + ux_escape(str(e)[:100]))
    if not calendar_bridge.credentials_configured():
        lines.append("Календарь: ⚠️ не настроены Apple ID и пароль приложения")
    else:
        try:
            cal_status = CAL.status()
            lines.append(f"Календарь: ✅ iCloud, запись только в «{cal_status['assistant_calendar']}»")
        except calendar_bridge.CalendarError as e:
            lines.append("Календарь: ❌ " + ux_escape(str(e)[:160]))
        try:
            contacts_status = BIRTHDAYS.status()
            lines.append(f"Дни рождения: ✅ iCloud Contacts, адресных книг — {contacts_status['addressbooks_count']}, только чтение")
        except calendar_bridge.CalendarError as e:
            lines.append("Дни рождения: ❌ " + ux_escape(str(e)[:160]))
    mail_status = MAIL.status()
    if mail_status["configured"]:
        lines.append(f"Яндекс Почта: ✅ {ux_escape(mail_status['mailbox'])} · писем в базе {mail_status['messages']} · отправка выключена")
    else:
        lines.append("Яндекс Почта: ⚠️ не настроена")
    if not MOONSHOT_KEY:
        lines.append("Kimi: ⚠️ ключ не задан")
    else:
        try:
            response = requests.get(KIMI_URL.rsplit("/chat/completions", 1)[0] + "/models", headers={"Authorization": f"Bearer {MOONSHOT_KEY}"}, timeout=15)
            lines.append("Kimi: ✅ API доступен" if response.status_code < 400 else f"Kimi: ❌ HTTP {response.status_code}")
        except Exception as e:
            lines.append("Kimi: ❌ " + ux_escape(str(e)[:100]))
    try:
        stats = MEMORY.stats()
        lines.append(f"Память: ✅ активных записей — {stats['total']}")
    except Exception as e:
        lines.append("Память: ❌ " + ux_escape(str(e)[:100]))
    try:
        info = SVOD_WS.info()
        lines.append("Свод: ✅ рабочая книга сохранена" if info.get("master") else "Свод: ⚠️ книга не загружена")
    except Exception as e:
        lines.append("Свод: ❌ " + ux_escape(str(e)[:100]))
    zu_dir = os.path.join(DATA_DIR, "zu")
    zu_count = sum(len(files) for _, _, files in os.walk(zu_dir)) if os.path.isdir(zu_dir) else 0
    lines.append(f"Файлы ЗУ: ✅ {zu_count}" if zu_count else "Файлы ЗУ: ⚠️ не найдены")
    model_dir = os.path.join(DATA_DIR, "models")
    lines.append("Распознавание речи: ✅ модель загружена" if os.path.isdir(model_dir) and os.listdir(model_dir) else "Распознавание речи: ⚠️ модель ещё не скачана")
    import shutil
    disk = shutil.disk_usage(DATA_DIR)
    lines.append(f"Диск: свободно {disk.free / 1024 ** 3:.1f} ГБ из {disk.total / 1024 ** 3:.1f} ГБ")
    ufc_info = runtime_component("ufc_informer", UFC_CHECK_INTERVAL * 2)
    if ufc_info["ok"]:
        lines.append(f"UFC-информер: ✅ проверка {ufc_info['age'] // 60} мин назад")
    elif ufc_info["age"] is None:
        lines.append("UFC-информер: ⏳ первая проверка ещё не выполнялась")
    else:
        lines.append(f"UFC-информер: ❌ последняя проверка {ufc_info['age'] // 3600} ч назад")
    lines.extend(runtime_status_lines())
    lines.append(f"Версия: {BOT_RELEASE}")
    return "\n".join(lines)


def build_version_report():
    import hashlib
    import importlib.metadata
    with open(__file__, "rb") as handle:
        app_sha = hashlib.sha256(handle.read()).hexdigest()[:16]
    def package_version(name):
        try:
            return importlib.metadata.version(name)
        except Exception:
            return "не установлен"
    return (
        f"<b>Версия бота: {BOT_RELEASE}</b>\n\n"
        "Пакеты: интерфейс · задачи · голос и серии · автоматизация · iCloud-календарь · дни рождения контактов · Яндекс Почта\n"
        f"caldav: {package_version('caldav')} · icalendar: {package_version('icalendar')} · pypdf: {package_version('pypdf')}\n"
        f"faster-whisper: {package_version('faster-whisper')}\n"
        f"PyAV: {package_version('av')}\n"
        f"Контрольная метка app.py: <code>{app_sha}</code>"
    )


def create_backup_archive(full=False):
    import io
    import sqlite3
    import zipfile
    output = io.BytesIO()
    tmp_dir = os.path.join(DATA_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    memory_copy = os.path.join(tmp_dir, "backup_memory.sqlite3")
    mail_copy = os.path.join(tmp_dir, "backup_mail.sqlite3")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if os.path.exists(MEMORY_DB):
            source = sqlite3.connect(MEMORY_DB)
            target = sqlite3.connect(memory_copy)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            archive.write(memory_copy, "memory.sqlite3")
        if os.path.exists(BOT_SETTINGS_FILE):
            archive.write(BOT_SETTINGS_FILE, "bot_settings.json")
        manifest = {
            "created": now_nsk().isoformat(), "release": BOT_RELEASE, "full": full,
            "contents": "память и настройки; без токенов и .env" + ("; рабочие файлы свода и ЗУ; почтовая база и вложения" if full else ""),
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if full:
            mail_db = os.path.join(DATA_DIR, "mail", "mail.sqlite3")
            if os.path.exists(mail_db):
                source = sqlite3.connect(mail_db)
                target = sqlite3.connect(mail_copy)
                try:
                    source.backup(target)
                finally:
                    target.close()
                    source.close()
                archive.write(mail_copy, "mail/mail.sqlite3")
            mail_attachments = os.path.join(DATA_DIR, "mail", "attachments")
            if os.path.isdir(mail_attachments):
                for root, dirs, files in os.walk(mail_attachments):
                    for filename in files:
                        path = os.path.join(root, filename)
                        archive.write(path, os.path.relpath(path, DATA_DIR))
            for path, name in ((SVOD_MASTER, "svod_master.xlsx"), (os.path.join(DATA_DIR, "reestr_latest.xlsx"), "reestr_latest.xlsx")):
                if os.path.isfile(path):
                    archive.write(path, name)
            zu_dir = os.path.join(DATA_DIR, "zu")
            if os.path.isdir(zu_dir):
                for root, dirs, files in os.walk(zu_dir):
                    dirs[:] = [d for d in dirs if d != "backups"]
                    for filename in files:
                        path = os.path.join(root, filename)
                        archive.write(path, os.path.relpath(path, DATA_DIR))
    for temporary_copy in (memory_copy, mail_copy):
        try:
            os.remove(temporary_copy)
        except OSError:
            pass
    return output.getvalue()


def verify_backup_archive(data):
    import io
    import json as json_module
    import sqlite3
    import tempfile
    import zipfile
    if not data:
        raise RuntimeError("Пустой архив резервной копии")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        bad_file = archive.testzip()
        if bad_file:
            raise RuntimeError(f"Повреждён файл в архиве: {bad_file}")
        names = set(archive.namelist())
        if "manifest.json" not in names:
            raise RuntimeError("В архиве нет manifest.json")
        manifest = json_module.loads(archive.read("manifest.json"))
        if "bot_settings.json" in names:
            settings = json_module.loads(archive.read("bot_settings.json"))
            if not isinstance(settings, dict):
                raise RuntimeError("Настройки в архиве имеют неверный формат")
        for database_name in ("memory.sqlite3", "mail/mail.sqlite3"):
            if database_name not in names:
                continue
            fd, path = tempfile.mkstemp(prefix="verify_backup_", suffix=".sqlite3")
            os.close(fd)
            try:
                with open(path, "wb") as handle:
                    handle.write(archive.read(database_name))
                connection = sqlite3.connect(path)
                try:
                    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                    if integrity != "ok":
                        raise RuntimeError(f"SQLite integrity_check ({database_name}): {integrity}")
                    connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
                finally:
                    connection.close()
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
    return {"files": len(names), "release": manifest.get("release", "?"), "verified": True}


def send_backup_archive(chat_id, full=False, automatic=False):
    data = create_backup_archive(full=full)
    verification = verify_backup_archive(data)
    if len(data) > 49 * 1024 * 1024:
        raise RuntimeError("Архив больше 49 МБ — отправка в Telegram невозможна.")
    kind = "полная" if full else "память и настройки"
    caption = ("Автоматическая резервная копия: " if automatic else "Резервная копия: ") + kind + ". Токены и .env не включены. Архив и SQLite проверены."
    send_generic_doc(chat_id, f"assistant_backup_{now_nsk().strftime('%Y%m%d_%H%M')}.zip", data, caption=caption, mime="application/zip")
    if not automatic:
        send_msg(chat_id, f"Резервная копия отправлена и проверена: файлов — {verification['files']}, SQLite читается. Копия хранится также за пределами VPS.")

# BOT_OPS_PACK4_END

# BOT_TODOIST_LINK_V1

def telegram_inline_button(item):
    if len(item) == 3 and item[2] == "url":
        return {"text": item[0], "url": item[1]}
    return {"text": item[0], "callback_data": item[1]}

# BOT_TODOIST_LINK_V1_END
# BOT_TODAY_DONE_SPLIT_V1




def build_weekly_review():
    today = today_str()
    tasks = get_all_tasks()
    names = project_names_map()
    overdue = [t for t in tasks if (task_date_parts(t)[0] or "9999") < today]
    no_date = [t for t in tasks if not task_date_parts(t)[0]]
    waiting = [t for t in tasks if any("ждём" in l.lower() for l in (t.get("labels") or []))]

    comments_map = {}
    seen_ids = {t["id"]: t for t in (overdue[:15] + waiting[:15])}
    for tid, t in seen_ids.items():
        try:
            cmts = get_comments(tid)
            if cmts:
                comments_map[t["content"][:60]] = [
                    {"content": c.get("content", "")[:200]} for c in cmts[-5:]
                ]
        except Exception:
            traceback.print_exc()

    fallback_lines = ["Недельный обзор (ничего не меняю автоматически):"]
    fallback_lines.append(f"\nПросрочено ({len(overdue)}):")
    fallback_lines.extend(format_task_line(t, names) for t in overdue[:20])
    fallback_lines.append(f"\nБез даты ({len(no_date)}):")
    fallback_lines.extend(format_task_line(t, names) for t in no_date[:15])
    fallback_lines.append(f"\nЖдём ответа ({len(waiting)}):")
    fallback_lines.extend(format_task_line(t, names) for t in waiting[:15])

    if not MOONSHOT_KEY:
        if comments_map:
            fallback_lines.append("\nИз комментариев к задачам:")
            for k, cl in list(comments_map.items())[:6]:
                for c in cl[-2:]:
                    fallback_lines.append(f"• {k}: {c['content']}")
        return "\n".join(fallback_lines)

    payload = {
        "дата": fmt_dmy(today) + " " + WEEKDAYS_RU[now_nsk().weekday()],
        "просрочено": [{"название": t["content"], "срок": task_date_parts(t)[0],
                        "приоритет": f"P{prio_ui(t)}", "проект": names.get(t.get("project_id"))}
                       for t in overdue[:30]],
        "без_даты": [{"название": t["content"], "проект": names.get(t.get("project_id"))}
                     for t in no_date[:40]],
        "ждём_ответа": [{"название": t["content"]} for t in waiting[:25]],
        "комментарии_к_важным": comments_map,
    }
    sys_prompt = (
        "Ты личный ассистент Михаила Миронова. Составь короткий, чёткий недельный обзор задач на русском "
        "по структуре: 1) Просрочено (что важнее разобрать в первую очередь), 2) Ждём ответа (кому стоит напомнить о себе), "
        "3) Задачи без даты (что стоит поставить в план, только предложения), 4) Заметки из комментариев "
        "(пользователь пишет в комментариях поручения — кратко перескажи их и предложи действия). "
        "Ничего не меняй и не обещай, что изменено — только предложения, изменения делаются после подтверждения пользователя. "
        "Не упоминай задачи КЭР/ГРОРО. Не используй Markdown-заголовки с #, пиши простым текстом с пунктами."
    )
    try:
        text = kimi_chat([
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ])
        return text + "\n\n(Обзор только предлагает — изменения вношу после вашего подтверждения.)"
    except Exception as e:
        return "\n".join(fallback_lines) + f"\n\n(ИИ-сводка временно недоступна: {str(e)[:120]})"


# -------------------- Разбор Inbox (по правилам) --------------------

DATE_HINT_RE = re.compile(r"(\d{1,2}[./]\d{1,2}(\.\d{2,4})?|20\d{2}-\d{2}-\d{2}|сегодня|завтра|послезавтра)", re.I)


def build_inbox_plan():
    inbox_id = get_inbox_project_id()
    inbox_tasks = [t for t in get_all_tasks() if t.get("project_id") == inbox_id]
    inbox_tasks = [t for t in inbox_tasks if not is_kerr_grovor(t)]
    if not inbox_tasks:
        return None, "Входящие (Inbox) пусты — разбирать нечего. Задачи КЭР/ГРОРО не трогаю."

    projects = get_projects()
    proj_names = [p.get("name", "") for p in projects if p.get("name")]
    sec_desc = {}
    for s in get_sections():
        pname = next((p.get("name") for p in projects if p["id"] == s.get("project_id")), None)
        if pname:
            sec_desc.setdefault(pname, []).append(s.get("name", ""))

    task_inputs = []
    for t in inbox_tasks[:40]:
        d, _ = task_date_parts(t)
        task_inputs.append({
            "id": t["id"],
            "текст": t.get("content", ""),
            "описание": (t.get("description") or "")[:200],
            "есть_явная_дата_в_тексте": bool(DATE_HINT_RE.search(t.get("content", "") + " " + (t.get("description") or ""))),
            "уже_есть_срок": d,
        })

    sys_prompt = (
        "Ты разбираешь Входящие (Inbox) в Todoist по строгим правилам Михаила Миронова. "
        "Ответ — ТОЛЬКО JSON-объект вида {\"items\": [...]}. Каждый элемент: "
        "{\"id\": \"...\", \"project_name\": \"имя существующего проекта\", \"section_name\": \"имя раздела или null\", "
        "\"priority_ui\": 3 или 4, \"due_date\": \"YYYY-MM-DD или null\", \"labels\": [...], \"reason\": \"кратко почему\"}. "
        "ЖЁСТКИЕ ПРАВИЛА: "
        "1) Никогда не ставь приоритет P1 или P2 — только P3 (priority_ui=3) или P4 (priority_ui=4). Без даты обычно P4. "
        "2) Меняй дату (due_date) ТОЛЬКО если в поле есть_явная_дата_в_тексте стоит true и в тексте явно указана дата; иначе due_date=null. "
        "Никогда не выдумывай даты. Если у задачи уже_есть_срок не пустой — ставь due_date=null (срок не трогаем). "
        "3) Не предлагай закрывать или удалять задачи. "
        "4) project_name выбирай ТОЛЬКО из списка существующих проектов. Если задача относится к личным платежам/здоровью/датам — в «Личное». "
        "Если не уверен в проекте — выбери проект Inbox (тогда задача останется на месте). "
        "Для проекта «3 лица»: ООО «Грин Сити» — раздел «Данилова», ИП Никитин — раздел «Никитин», ИП Степанов — раздел «Степанов». "
        "5) labels выбирай только из списка существующих меток (или пустой список). Новые метки, проекты и разделы создавать нельзя. "
        "Ожидание внешнего ответа — метка «ждём_ответа» и P4 (если такая метка есть в списке существующих)."
    )
    user_payload = {
        "существующие_проекты": proj_names,
        "разделы_проектов": sec_desc,
        "существующие_метки": existing_label_names(),
        "задачи_inbox": task_inputs,
    }

    if MOONSHOT_KEY:
        try:
            ai = kimi_chat([
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ], expect_json=True)
            raw_items = ai.get("items", []) if isinstance(ai, dict) else []
        except Exception as e:
            return None, f"Не удалось получить разбор от ИИ: {str(e)[:200]}\nПроверьте ключ MOONSHOT_API_KEY и баланс."
    else:
        # Без ИИ — простой перенос только тех, где явно совпадает проект из текста
        raw_items = []
        for ti in task_inputs:
            low = ti["текст"].lower()
            found = next((pn for pn in proj_names if len(pn) >= 3 and pn.lower() in low), "Inbox")
            raw_items.append({"id": ti["id"], "project_name": found, "section_name": None,
                              "priority_ui": 3 if ti["уже_есть_срок"] else 4, "due_date": None,
                              "labels": [], "reason": "совпадение названия (без ИИ)"})

    inbox_task_map = {t["id"]: t for t in inbox_tasks}
    by_id_input = {ti["id"]: ti for ti in task_inputs}
    valid_plan = []
    lines = ["Предлагаю разобрать Inbox (ничего не удаляю, даты уже стоящие и приоритеты P1/P2 не трогаю):"]
    idx = 0
    for it in raw_items:
        tid = str(it.get("id", ""))
        orig = inbox_task_map.get(tid)
        if not orig:
            continue
        target_proj = find_project_by_name(it.get("project_name"))
        if not target_proj:
            continue
        tp_id = target_proj["id"]
        proj_changed = tp_id != inbox_id
        sec = find_section(tp_id, it.get("section_name"))
        sec_changed = (sec is not None) and (sec["id"] != orig.get("section_id"))
        # Приоритет: жёстко только P3/P4
        p_ui = 4 if int(it.get("priority_ui") or 4) == 4 else 3
        api_prio = 1 if p_ui == 4 else 2  # 1 = P4, 2 = P3 в Todoist API
        prio_changed = orig.get("priority", 1) != api_prio
        # Дату меняем только при явно указанной дате и отсутствии текущей
        due_str = None
        cand_date = it.get("due_date")
        if cand_date and by_id_input[tid]["есть_явная_дата_в_тексте"] and not task_date_parts(orig)[0]:
            try:
                due_str = datetime.strptime(cand_date, "%Y-%m-%d").strftime("%Y-%m-%d")
            except Exception:
                due_str = None
        labels = filter_known_labels(it.get("labels"))
        labels_changed = bool(labels) and sorted(labels) != sorted(orig.get("labels") or [])
        if not (proj_changed or sec_changed or prio_changed or due_str or labels_changed):
            continue
        idx += 1
        item = {"task_id": tid, "project_id": tp_id, "project_name": target_proj.get("name")}
        if sec and (proj_changed or sec_changed):
            item["section_id"] = sec["id"]
            item["section_name"] = sec.get("name")
        if prio_changed:
            item["priority"] = api_prio
        if due_str:
            item["due_string"] = due_str
        if labels_changed:
            item["labels"] = labels
        valid_plan.append(item)
        lines.append(f"{idx}. {orig.get('content')}\n    → {item['project_name']}"
                     + (f" / {item.get('section_name')}" if item.get("section_name") else "")
                     + (f", P{p_ui}" if prio_changed else "")
                     + (f", срок {fmt_dmy(due_str)}" if due_str else "")
                     + (f", метки {', '.join(labels)}" if labels else ""))
    if not valid_plan:
        return None, "Во Входящих есть задачи, но переносить/менять ничего не требуется (или совпадений не нашлось)."

    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "inbox_plan", "plan": valid_plan, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    lines.append("\nПрименить этот разбор? (Если кнопку не нажать — ничего не изменится.)")
    return (lines, pid), None


def apply_inbox_plan(plan):
    done, failed = 0, 0
    for item in plan:
        tid = item["task_id"]
        try:
            move_payload = {"project_id": item["project_id"]}
            if item.get("section_id"):
                move_payload["section_id"] = item["section_id"]
            td_req("POST", f"/tasks/{tid}/move", json=move_payload)
            upd = {}
            if item.get("priority"):
                upd["priority"] = item["priority"]
            if item.get("due_string"):
                upd["due_string"] = item["due_string"]
            if item.get("labels") is not None and item.get("labels"):
                upd["labels"] = item["labels"]
            if upd:
                td_req("POST", f"/tasks/{tid}", json=upd)
            done += 1
            time.sleep(0.3)
        except Exception:
            failed += 1
            traceback.print_exc()
    return f"Готово: обновлено задач — {done}" + (f", ошибок — {failed} (проверьте логи)" if failed else "") + "."


# -------------------- Свод добычи: файлы и повестки в Telegram --------------------

SVOD_MASTER = os.path.join(DATA_DIR, "svod_master.xlsx")


def download_tg_file(file_id):
    info = tg_call("getFile", {"file_id": file_id})
    fpath = info["file_path"]
    r = requests.get(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{fpath}", timeout=120)
    r.raise_for_status()
    return r.content


def send_doc_file(chat_id, filename, data_bytes, caption=""):
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
        data={"chat_id": str(chat_id), "caption": caption[:1000]},
        files={"document": (filename, data_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        timeout=120,
    )
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"Ошибка отправки файла в Telegram: {j}")


def send_generic_doc(chat_id, filename, data_bytes, caption="", mime="application/octet-stream"):
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
        data={"chat_id": str(chat_id), "caption": caption[:1000]},
        files={"document": (filename, data_bytes, mime)},
        timeout=120,
    )
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"Ошибка отправки файла в Telegram: {j}")


def send_svod_files(chat_id):
    if not os.path.exists(SVOD_MASTER):
        send_msg(chat_id, "Рабочая книга на сервере ещё не сохранена.")
        return
    with open(SVOD_MASTER, "rb") as f:
        mbytes = f.read()
    send_doc_file(chat_id, "Svod_dobychi_2026_master.xlsx", mbytes,
                  caption="Текущая рабочая книга свода на VPS — без изменений")
    try:
        rbytes = SVOD_WS.reestr_bytes()
        send_doc_file(chat_id, "Reestr_proektov_CKR_2026_current.xlsx", rbytes,
                      caption="Реестр проектов ЦКР, пересобранный из текущей книги на VPS")
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Книга отправлена, но реестр пересобрать не удалось: {str(e)[:200]}")


def send_kimi_connection_file(chat_id):
    base_path = os.path.join(DATA_DIR, "public_base_url.txt")
    base_url = ""
    if os.path.exists(base_path):
        with open(base_path, "r", encoding="utf-8") as f:
            base_url = f.read().strip().rstrip("/")
    if not base_url.startswith("https://"):
        send_msg(chat_id, "HTTPS-адрес ещё не настроен. Сначала выполните setup_https_bridge.sh на сервере.")
        return
    payload = {
        "version": 2,
        "base_url": base_url,
        "api_key": AGENT_KEY,
        "description": "Приватный файл подключения Kimi к VPS. Не пересылать третьим лицам.",
    }
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    send_generic_doc(
        chat_id,
        "vps_memory_connection.txt",
        raw,
        caption="Приватный файл подключения. Загрузите его в Kimi один раз; ключ в сообщениях не публикуйте.",
        mime="application/json",
    )


def remember_svod_event(content, title):
    try:
        MEMORY.add(project="svod", content=content, title=title,
                   tags="авто,состояние,свод,бот", source="Бот VPS, автоматическая запись о фактическом изменении")
    except Exception:
        traceback.print_exc()


def svod_status_text():
    if os.path.exists(SVOD_MASTER):
        ok, msg_t, cnt = svod_crc.validate_book(SVOD_MASTER)
        ts = datetime.fromtimestamp(os.path.getmtime(SVOD_MASTER), NSK).strftime("%d.%m.%Y %H:%M")
        return f"На сервере хранится рабочая копия свода: {cnt} проектов на листе «Проекты ЦКР 2026» (сохранена {ts} по Новокузнецку).\n\nКак пользоваться:\n• Прислать свежую книгу .xlsx — если правили добычу/вскрышу вручную.\n• Переслать повестку (файл .docx или текстом) — я разберу и предложу изменения по кнопке."
    return "На сервере пока нет рабочей копии свода. Пришлите мне последнюю рабочую книгу «Свод добычи по компаниям 2026.xlsx» файлом в этот чат — я сохраню её на сервере."


def _send_svod_plan_preview(chat_id, plan, preview, source_desc):
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "svod_plan", "plan": plan, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    send_buttons(chat_id, preview,
                 [[("✅ Внести в свод", f"svdok:{pid}"), ("❌ Отмена", f"svdno:{pid}")]])


# BOT_UFC_INFORMER_PACK7_V1
UFC_API_URL = "https://site.api.espn.com/apis/site/v2/sports/mma/ufc/scoreboard"
UFC_CACHE_FILE = os.path.join(DATA_DIR, "ufc_cache.json")
UFC_CHECK_INTERVAL = 24 * 3600
# BOT_UFC_SUB_TIERS_V1
UFC_SUB_CHECK_INTERVAL = 3 * 3600
UFC_SUB_HOT_INTERVAL = 3600
UFC_SUB_HOT_BEFORE = timedelta(days=2)
UFC_SUB_DAILY_INTERVAL = 24 * 3600
UFC_SUB_FAR_BEFORE = timedelta(days=14)
UFC_SUB_DAILY_BEFORE = timedelta(days=7)
UFC_MAX_EVENTS = 10
UFC_REMIND_LABELS = {7: "через неделю", 1: "уже завтра", 0: "уже сегодня"}


def ufc_load_cache():
    data = load_json(UFC_CACHE_FILE, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("events", {})
    data.setdefault("notified", {})
    data.setdefault("subscriptions", {})
    return data


def ufc_save_cache(data):
    save_json(UFC_CACHE_FILE, data)


def ufc_event_local_dt(event):
    raw = (event or {}).get("date_utc") or ""
    try:
        dt = datetime.strptime(raw, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        return dt.astimezone(NSK)
    except (TypeError, ValueError):
        return None


def ufc_normalize_event(raw):
    comp = (raw.get("competitions") or [{}])[0]
    venue = comp.get("venue") or {}
    address = venue.get("address") or {}
    place = ", ".join(part for part in (address.get("city"), address.get("country")) if part)
    fighters = []
    # ESPN отдаёт кард от первого раннего боя к главному: главный бой — последняя запись.
    main_comp = (raw.get("competitions") or [{}])[-1]
    for competitor in main_comp.get("competitors") or []:
        name = ((competitor.get("athlete") or {}).get("displayName") or "").strip()
        if name:
            fighters.append(name)
    return {
        "id": str(raw.get("id") or ""),
        "name": (raw.get("name") or "").strip(),
        "date_utc": raw.get("date") or "",
        "venue": venue.get("fullName") or "",
        "place": place,
        "fighters": fighters,
        "status": ((raw.get("status") or {}).get("type") or {}).get("description") or "",
    }


def ufc_fetch_events():
    events = {}
    year = now_nsk().year
    for season_year in (year, year + 1):
        response = requests.get(UFC_API_URL, params={"seasontype": 2, "dates": season_year}, timeout=25)
        if response.status_code != 200:
            raise RuntimeError(f"ESPN HTTP {response.status_code}")
        payload = response.json()
        for raw in payload.get("events") or []:
            event = ufc_normalize_event(raw)
            if event["id"] and event["name"] and event["date_utc"]:
                events[event["id"]] = event
    return events


def ufc_date_text(event):
    dt = ufc_event_local_dt(event)
    return dt.strftime("%d.%m.%Y %H:%M") if dt else "дата уточняется"


def ufc_place_text(event):
    return event.get("place") or event.get("venue") or "место уточняется"


def ufc_format_event(event):
    return f"{ufc_date_text(event)} · {event.get('name', '')} · {ufc_place_text(event)}"


def ufc_future_items(events, now=None):
    now = now or now_nsk()
    items = []
    for event in (events or {}).values():
        dt = ufc_event_local_dt(event)
        if dt and dt >= now - timedelta(days=1):
            items.append((dt, event))
    items.sort(key=lambda item: (item[0], item[1].get("name", "")))
    return items


def ufc_diff_events(old, new):
    notes = []
    for event_id, event in new.items():
        previous = (old or {}).get(event_id)
        if previous is None:
            notes.append("🥊 Новый турнир: " + ux_escape(ufc_format_event(event)))
            continue
        if previous.get("date_utc") != event.get("date_utc"):
            notes.append(
                "📅 Перенесён турнир: " + ux_escape(event.get("name", "")) +
                f". Было {ux_escape(ufc_date_text(previous))}, стало {ux_escape(ufc_date_text(event))}"
            )
        elif previous.get("name") != event.get("name"):
            notes.append(
                "🔄 Обновлён турнир: " + ux_escape(previous.get("name", "")) +
                " → " + ux_escape(event.get("name", "")) + f" ({ux_escape(ufc_date_text(event))})"
            )
        else:
            # BOT_UFC_MAIN_EVENT_WATCH_V1: название и дата те же,
            # но хедлайнеры могли поменяться — сообщаем отдельно.
            old_fighters = set(previous.get("fighters") or [])
            new_fighters = set(event.get("fighters") or [])
            if old_fighters and new_fighters and old_fighters != new_fighters:
                notes.append(
                    "🥊 Сменился главный бой: " + ux_escape(event.get("name", "")) +
                    ". Было " + ux_escape(" vs ".join(previous.get("fighters") or [])) +
                    ", стало " + ux_escape(" vs ".join(event.get("fighters") or [])) +
                    f" ({ux_escape(ufc_date_text(event))})"
                )
    for event_id, previous in (old or {}).items():
        if event_id in new:
            continue
        dt = ufc_event_local_dt(previous)
        if dt and dt >= now_nsk() - timedelta(days=1):
            notes.append("❌ Турнир исчез из расписания: " + ux_escape(ufc_format_event(previous)) + " — возможно, отменён")
    return notes


def ufc_send_due_reminders(cache, now):
    notified = cache.setdefault("notified", {})
    changed = False
    today = now.date()
    subs = cache.get("subscriptions") or {}
    events = cache.get("events") or {}
    for event_id in list(subs.keys()):
        event = events.get(event_id)
        if not event:
            continue
        dt = ufc_event_local_dt(event)
        if not dt:
            continue
        days = (dt.date() - today).days
        marks = notified.setdefault(event_id, {})
        for days_left, label in UFC_REMIND_LABELS.items():
            tag = f"d{days_left}"
            if days != days_left or marks.get(tag):
                continue
            text = (
                f"<b>UFC — {label}!</b>\n\n" + ux_escape(ufc_format_event(event)) +
                "\n\nСборка таблицы турнира — как обычно, через навык «Контора UFC»."
            )
            if send_msg(OWNER_ID, text, parse_mode="HTML") is False:
                continue
            marks[tag] = True
            changed = True
    keep = set((cache.get("events") or {}).keys())
    cleaned = {key: value for key, value in notified.items() if key in keep}
    if len(cleaned) != len(notified):
        cache["notified"] = cleaned
        changed = True
    if changed:
        ufc_save_cache(cache)


# BOT_UFC_SUBSCRIPTIONS_PACK8_V1
# BOT_UFC_CARD_FETCH_FIX_V1
def ufc_fetch_event_card(event_id, date_utc=None):
    # ESPN игнорирует параметр event и отдаёт текущий турнир, поэтому кард
    # ищем по дате события и обязательно сверяем id: чужой кард не показываем.
    def find_in(payload):
        for item in payload.get("events") or []:
            if str(item.get("id") or "") == str(event_id):
                return item
        return None

    raw = None
    base_dt = None
    if date_utc:
        try:
            base_dt = datetime.strptime(date_utc, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        except ValueError:
            base_dt = None
    if base_dt is not None:
        for offset in (0, 1, -1):
            day = (base_dt + timedelta(days=offset)).strftime("%Y%m%d")
            response = requests.get(UFC_API_URL, params={"dates": day}, timeout=25)
            if response.status_code != 200:
                raise RuntimeError(f"ESPN HTTP {response.status_code}")
            raw = find_in(response.json())
            if raw is not None:
                break
    if raw is None:
        years = {now_nsk().year, now_nsk().year + 1}
        if base_dt is not None:
            years.add(base_dt.year)
        for season_year in sorted(years):
            response = requests.get(
                UFC_API_URL, params={"seasontype": 2, "dates": season_year}, timeout=25)
            if response.status_code != 200:
                raise RuntimeError(f"ESPN HTTP {response.status_code}")
            raw = find_in(response.json())
            if raw is not None:
                break
    if raw is None:
        raise RuntimeError("ESPN: кард этого турнира не найден")
    fights = []
    for comp in raw.get("competitions") or []:
        names = []
        for competitor in comp.get("competitors") or []:
            name = ((competitor.get("athlete") or {}).get("displayName") or "").strip()
            if name:
                names.append(name)
        if len(names) >= 2:
            fights.append(" vs ".join(names[:2]))
    return fights, ufc_normalize_event(raw)


# BOT_UFC_CARD_EXPAND_V1
def ufc_card_text(event, fights):
    lines = [f"<b>Кард: {ux_escape(event.get('name', ''))}</b>", ""]
    dt = ufc_event_local_dt(event)
    if dt:
        lines.append(ux_escape(dt.strftime("%d.%m.%Y %H:%M") + " · " + ufc_place_text(event)))
        lines.append("")
    if not fights:
        lines.append("Кард пока не опубликован источником — появится ближе к турниру.")
        return "\n".join(lines)
    shown = list(reversed(fights))
    for index, fight in enumerate(shown, 1):
        lines.append(f"{index}. {ux_escape(fight)}")
    lines.extend(["", f"Всего боёв: {len(fights)} · от главного к первому."])
    return "\n".join(lines)


def ufc_show_card(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        send_msg(chat_id, "Турнир уже ушёл из кэша. Обновите список через /ufc.")
        return
    sub = (cache.get("subscriptions") or {}).get(event_id)
    try:
        fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
        if fresh.get("date_utc"):
            event["date_utc"] = fresh["date_utc"]
        if sub is not None:
            sub["fights"] = fights
            sub["card_seeded"] = True
            sub["last_card_check"] = now_nsk().timestamp()
        ufc_save_cache(cache)
    except Exception as exc:
        if sub and sub.get("fights"):
            fights = sub["fights"]
        else:
            send_msg(chat_id, f"Не удалось получить кард: {safe_runtime_error(exc)[:200]}")
            return
    text = ufc_card_text(event, fights)
    if sub:
        rows = [[("👁 Не следить", f"ufcunsub:{event_id}")]]
    else:
        rows = [[("👁 Следить за турниром", f"ufcsub:{event_id}")]]
    rows.append([("К турниру", f"ufcdet:{event_id}"), ("К списку UFC", "ufc:back")])
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")

def ufc_subscribe(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        send_msg(chat_id, "Этого турнира нет в кэше — обновите список через /ufc.")
        return
    subs = cache.setdefault("subscriptions", {})
    if event_id in subs:
        send_ufc_details(chat_id, event_id, message_id=message_id, notice="Уже слежу за этим турниром.")
        return
    try:
        fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
    except Exception:
        traceback.print_exc()
        fights = []
    subs[event_id] = {"fights": fights, "card_seeded": True, "last_card_check": now_nsk().timestamp()}
    ufc_save_cache(cache)
    send_ufc_details(
        chat_id, event_id, message_id=message_id,
        notice=f"Слежу за турниром: в карде {len(fights)} боёв. Проверка: за 14–7 дней — раз в сутки, за 7–2 дня — каждые 3 часа, в последние 2 суток — каждый час; раньше — без лишних проверок. Сообщу об отменах и заменах боёв.",
    )


def ufc_unsubscribe(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    subs = cache.setdefault("subscriptions", {})
    subs.pop(event_id, None)
    ufc_save_cache(cache)
    send_ufc_details(chat_id, event_id, message_id=message_id, notice="Больше не слежу за турниром. Расписание продолжит обновляться в фоне раз в сутки.")


def send_ufc_details(chat_id, event_id, message_id=None, notice=None):
    text, rows = ufc_details_view(event_id)
    if notice:
        text = ux_escape(notice) + "\n\n" + text
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def ufc_check_subscriptions(cache, now):
    subs = cache.get("subscriptions") or {}
    if not subs:
        return
    changed = False
    for event_id, sub in list(subs.items()):
        event = (cache.get("events") or {}).get(event_id)
        if not event:
            continue
        dt = ufc_event_local_dt(event)
        interval = UFC_SUB_CHECK_INTERVAL
        if dt:
            left = dt - now
            if left > UFC_SUB_FAR_BEFORE:
                interval = None  # до турнира больше 14 дней — кард не проверяем
            elif left > UFC_SUB_DAILY_BEFORE:
                interval = UFC_SUB_DAILY_INTERVAL
            elif left <= UFC_SUB_HOT_BEFORE:
                interval = UFC_SUB_HOT_INTERVAL
        if interval is None:
            if sub.get("card_seeded"):
                continue
        elif sub.get("card_seeded"):
            last_card = float(sub.get("last_card_check") or 0)
            if now.timestamp() - last_card < interval:
                continue
        try:
            fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
        except Exception as exc:
            record_runtime("ufc_informer", exc)
            traceback.print_exc()
            continue
        notes = []
        old_fights = sub.get("fights") or []
        if sub.get("card_seeded"):
            for fight in old_fights:
                if fight not in fights:
                    notes.append("❌ Отменён бой: " + fight)
            for fight in fights:
                if fight not in old_fights:
                    notes.append("➕ Добавлен бой: " + fight)
        old_date = event.get("date_utc")
        if fresh.get("date_utc") and fresh["date_utc"] != old_date:
            notes.append(
                f"📅 Перенос турнира: было {ux_escape(ufc_date_text(event))}, стало {ux_escape(ufc_date_text(fresh))}"
            )
            event["date_utc"] = fresh["date_utc"]
        if fresh.get("name"):
            event["name"] = fresh["name"]
        sub["fights"] = fights
        sub["card_seeded"] = True
        sub["last_card_check"] = now.timestamp()
        changed = True
        record_runtime("ufc_informer")
        if notes:
            text = (
                "<b>UFC — изменения в отслеживаемом турнире</b>\n\n" +
                ux_escape(ufc_format_event(event)) + "\n\n" +
                "\n".join(ux_escape(note) for note in notes[:8])
            )
            send_msg(OWNER_ID, text, parse_mode="HTML")
    if changed:
        ufc_save_cache(cache)


def ufc_weekly_digest(cache, now, settings):
    if not settings.get("ufc_weekly_digest"):
        return
    if now.weekday() != 0 or now.strftime("%H:%M") < "09:00":
        return
    day = now.strftime("%Y-%m-%d")
    if cache.get("weekly_digest") == day:
        return
    horizon = now + timedelta(days=14)
    items = [(dt, e) for dt, e in ufc_future_items(cache.get("events") or {}, now) if dt <= horizon]
    if not items:
        return
    subs = cache.get("subscriptions") or {}
    lines = ["<b>UFC — турниры ближайших двух недель</b>"]
    rows = []
    for dt, event in items[:6]:
        mark = "👁 " if event["id"] in subs else ""
        lines.append("")
        lines.append(f"{mark}<b>{ux_escape(event.get('name', ''))}</b>")
        lines.append(ux_escape(f"{dt.strftime('%d.%m %H:%M')} · {ufc_place_text(event)}"))
        if event["id"] in subs:
            rows.append([(f"👁 Детали {dt.strftime('%d.%m')}", f"ufcdet:{event['id']}")])
        else:
            rows.append([(f"Следить {dt.strftime('%d.%m')}", f"ufcsub:{event['id']}")])
    result = send_buttons(OWNER_ID, "\n".join(lines), rows, parse_mode="HTML")
    if result is not False:
        cache["weekly_digest"] = day
        ufc_save_cache(cache)

def check_ufc_updates(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if not settings.get("ufc_notifications"):
        return
    if is_quiet_time(now, settings):
        return
    cache = ufc_load_cache()
    last_check = float(cache.get("last_check") or 0)
    if now.timestamp() - last_check >= UFC_CHECK_INTERVAL:
        try:
            fresh = ufc_fetch_events()
        except Exception as exc:
            record_runtime("ufc_informer", exc)
            traceback.print_exc()
            fresh = None
        if fresh is not None:
            seeded = bool(cache.get("seeded"))
            notes = ufc_diff_events(cache.get("events") or {}, fresh) if seeded else []
            kept = {
                eid: event for eid, event in fresh.items()
                if (ufc_event_local_dt(event) or now) >= now - timedelta(days=3)
            }
            subs = cache.setdefault("subscriptions", {})
            for gone in set(subs) - set(kept):
                subs.pop(gone, None)
            cache["events"] = kept
            cache["last_check"] = now.timestamp()
            cache["seeded"] = True
            ufc_save_cache(cache)
            record_runtime("ufc_informer")
            if notes:
                send_msg(OWNER_ID, "<b>UFC-информер</b>\n\n" + "\n".join(notes[:6]), parse_mode="HTML")
    cache = ufc_load_cache()
    ufc_check_subscriptions(cache, now)
    cache = ufc_load_cache()
    ufc_send_due_reminders(cache, now)
    ufc_weekly_digest(ufc_load_cache(), now, settings)


def ufc_list_view():
    cache = ufc_load_cache()
    subs = cache.get("subscriptions") or {}
    items = ufc_future_items(cache.get("events") or {})
    items.sort(key=lambda item: (item[1]["id"] not in subs, item[0]))
    lines = ["<b>UFC — ближайшие турниры</b>"]
    if subs:
        lines.append("👁 — вы следите за турниром")
    rows = []
    if not items:
        lines.extend(["", "Расписание пока пустое. Нажмите «Обновить», чтобы проверить источник."])
    else:
        for index, (dt, event) in enumerate(items[:UFC_MAX_EVENTS], 1):
            mark = "👁 " if event["id"] in subs else ""
            lines.extend([
                "",
                f"{mark}<b>{index}. {ux_escape(event.get('name', ''))}</b>",
                ux_escape(f"{dt.strftime('%d.%m.%Y %H:%M')} · {ufc_place_text(event)}"),
            ])
            rows.append([(f"Подробнее {index}", f"ufcdet:{event['id']}")])
    last = cache.get("last_check")
    if last:
        checked = datetime.fromtimestamp(float(last), NSK).strftime("%d.%m %H:%M")
        lines.extend(["", f"Проверено: {checked} · фон раз в сутки, подписки каждые 3 часа"])
    rows.append([("Обновить", "ufc:refresh"), ("Главное меню", "menu:home")])
    return "\n".join(lines), rows


def send_ufc_list(chat_id, message_id=None):
    text, rows = ufc_list_view()
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def ufc_refresh(chat_id, message_id=None):
    try:
        fresh = ufc_fetch_events()
    except Exception as exc:
        send_msg(chat_id, f"Не удалось получить расписание: {safe_runtime_error(exc)[:200]}")
        return
    cache = ufc_load_cache()
    now = now_nsk()
    cache["events"] = {
        eid: event for eid, event in fresh.items()
        if (ufc_event_local_dt(event) or now) >= now - timedelta(days=3)
    }
    cache["last_check"] = now.timestamp()
    cache["seeded"] = True
    ufc_save_cache(cache)
    record_runtime("ufc_informer")
    send_ufc_list(chat_id, message_id=message_id)


def ufc_details_view(event_id):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        return "Турнир уже ушёл из кэша. Обновите список.", [[("К списку UFC", "ufc:back")]]
    sub = (cache.get("subscriptions") or {}).get(event_id)
    dt = ufc_event_local_dt(event)
    lines = [f"<b>{ux_escape(event.get('name', ''))}</b>", ""]
    lines.append("Начало (Новокузнецк): " + (dt.strftime("%d.%m.%Y %H:%M") if dt else "уточняется"))
    if event.get("venue"):
        lines.append("Арена: " + ux_escape(event["venue"]))
    if event.get("place"):
        lines.append("Место: " + ux_escape(event["place"]))
    if event.get("status"):
        lines.append("Статус: " + ux_escape(event["status"]))
    if event.get("fighters"):
        lines.append("Главный бой: " + ux_escape(" vs ".join(event["fighters"])))
    if dt:
        days = (dt.date() - now_nsk().date()).days
        if days >= 0:
            lines.append(f"До турнира: {days} дн.")
    rows = []
    if sub:
        fights = sub.get("fights") or []
        lines.extend(["", f"👁 <b>Вы следите за турниром</b> — кард из {len(fights)} боёв, проверка каждые 3 часа, за 2 дня до начала — каждый час."])
        if fights:
            lines.append("")
            lines.append("<b>Кард (от главного боя):</b>")
            shown = list(reversed(fights))[:15]
            for index, fight in enumerate(shown, 1):
                lines.append(f"{index}. {ux_escape(fight)}")
            if len(fights) > 15:
                lines.append(f"… и ещё {len(fights) - 15}")
        rows.append([("Развернуть кард", f"ufccard:{event_id}"), ("👁 Не следить", f"ufcunsub:{event_id}")])
    else:
        lines.extend(["", "Подписка даст напоминания за 7 дней, за 1 день и в день турнира, а также отслеживание отмен и замен боёв."])
        rows.append([("Развернуть кард", f"ufccard:{event_id}"), ("👁 Следить", f"ufcsub:{event_id}")])
    rows.append([("К списку UFC", "ufc:back")])
    rows.append([("Главное меню", "menu:home")])
    return "\n".join(lines), rows

def handle_svod_document(chat_id, doc, caption):
    fname = doc.get("file_name") or "file"
    ext = fname.lower().rsplit(".", 1)[-1] if "." in fname else ""
    if ext not in ("xlsx", "docx"):
        send_msg(chat_id, "Для свода принимаю файлы .xlsx (рабочая книга свода) и .docx (повестка ЦКР).")
        return
    send_msg(chat_id, f"Скачиваю файл {fname} с серверов Telegram…")
    try:
        data = download_tg_file(doc["file_id"])
    except Exception as e:
        send_msg(chat_id, f"Не удалось скачать файл из Telegram: {str(e)[:200]}")
        return

    if ext == "xlsx":
        tmp_path = os.path.join(DATA_DIR, f"incoming_svod_{uuid.uuid4().hex[:6]}.xlsx")
        with open(tmp_path, "wb") as f:
            f.write(data)
        ok, msg_t, cnt = svod_crc.validate_book(tmp_path)
        if not ok:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            send_msg(chat_id, f"Файл не принят как книга свода. {msg_t}")
            return
        cur_cnt = 0
        if os.path.exists(SVOD_MASTER):
            _, _, cur_cnt = svod_crc.validate_book(SVOD_MASTER)
        if os.path.exists(SVOD_MASTER) and cnt < cur_cnt:
            pid = uuid.uuid4().hex[:8]
            pend = load_json(PENDING_FILE, {})
            pend[pid] = {"kind": "svod_base", "path": tmp_path, "cnt": cnt, "ts": time.time()}
            save_json(PENDING_FILE, pend)
            send_buttons(
                chat_id,
                f"⚠️ В присланной книге {cnt} проектов, а в сохранённой на сервере — {cur_cnt}. Похоже, файл старше рабочего. Заменить базу на присланную?",
                [[("✅ Да, заменить базу", f"svdbok:{pid}"), ("❌ Отмена", f"svdbno:{pid}")]],
            )
        else:
            import shutil
            if os.path.exists(SVOD_MASTER):
                bdir = os.path.join(DATA_DIR, "svod_backups")
                os.makedirs(bdir, exist_ok=True)
                shutil.copy2(SVOD_MASTER, os.path.join(bdir, f"master_before_replace_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"))
            os.replace(tmp_path, SVOD_MASTER)
            remember_svod_event(
                f"Рабочая книга на VPS заменена пользователем через Telegram: {cnt} проектов на листе «Проекты ЦКР 2026». Прежняя версия сохранена в резервных копиях.",
                f"Замена книги на VPS ({cnt} проектов)",
            )
            send_msg(chat_id, f"✅ Рабочая книга свода сохранена на сервере ({cnt} проектов на листе «Проекты ЦКР 2026»).\n\nТеперь можете пересылать мне повестки (.docx или текстом) — буду предлагать изменения по кнопке. Старая версия сохранена в резервных копиях.")
        return

    # Файл .docx — повестка
    if not os.path.exists(SVOD_MASTER):
        send_msg(chat_id, "Повестку разобрать могу, но вносить не во что: на сервере ещё нет последней рабочей книги свода. Сначала пришлите её файлом .xlsx — затем перешлите повестку ещё раз.")
        return
    try:
        date_iso, date_dmy, items = svod_crc.parse_docx_bytes(data)
    except Exception as e:
        send_msg(chat_id, f"Не удалось прочитать .docx файл: {str(e)[:200]}")
        return
    if not items:
        send_msg(chat_id, "В этом файле не нашлось пунктов по Кемеровской области (по правилу фильтра «недропользователь … Кемеровская область»). Проверьте, тот ли файл повестки.")
        return
    if not date_dmy:
        send_msg(chat_id, "Не удалось найти дату заседания в первых строках docx. Пришлите повестку пересланным текстовым сообщением, где есть дата (например «25.12.2026»).")
        return
    try:
        plan, preview = svod_crc.build_plan(SVOD_MASTER, date_iso, date_dmy, f"повестка docx «{fname}»", items)
        _send_svod_plan_preview(chat_id, plan, preview, f"повестка docx «{fname}»")
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Ошибка при подготовке плана внесения: {str(e)[:250]}")


def handle_svod_forwarded_text(chat_id, text):
    if not os.path.exists(SVOD_MASTER):
        send_msg(chat_id, "Сначала пришлите мне файлом последнюю рабочую книгу свода (.xlsx) — по регламенту я не обновляю старую или пустую копию. Затем перешлите повестку ещё раз.")
        return
    clean = re.sub(r'^повестка[:\s]+', '', text.strip(), flags=re.I)
    send_msg(chat_id, "Разбираю пересланный текст повестки через Kimi (только пункты по Кузбассу)…")
    try:
        date_iso, date_dmy, items = svod_crc.parse_text_via_kimi(clean, kimi_chat)
        if not date_dmy:
            m = re.search(r'\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b', clean)
            if m:
                date_iso = f"{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
                date_dmy = f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{int(m.group(3)):04d}"
        if not items:
            send_msg(chat_id, "В сообщении не нашлось пунктов проектов по Кузбассу. Если это текст с повесткой в другом формате — пришлите её файлом .docx.")
            return
        if not date_dmy:
            send_msg(chat_id, "Разобрал пункты, но не нашёл дату заседания. Напишите её вместе с повесткой, например: «повестка от 25.12.2026: …»")
            return
        src = "пересланное сообщение Telegram"
        plan, preview = svod_crc.build_plan(SVOD_MASTER, date_iso, date_dmy, src, items)
        _send_svod_plan_preview(chat_id, plan, preview, src)
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Не смог разобрать повестку: {str(e)[:250]}")


# -------------------- Общение с пользователем и создание задач --------------------

class Question(BaseModel):
    text: str


def build_task_preview(q_text):
    now = now_nsk()
    proj_names = [p.get("name", "") for p in get_projects() if p.get("name")]
    secs_by_proj = {}
    for s in get_sections():
        pn = next((p.get("name") for p in get_projects() if p["id"] == s.get("project_id")), None)
        if pn:
            secs_by_proj.setdefault(pn, []).append(s.get("name"))

    sys_prompt = (
        f"Ты личный ассистент Михаила Миронова. Сейчас {fmt_dmy(today_str())} {now.strftime('%H:%M')}, "
        f"{WEEKDAYS_RU[now.weekday()]} (часовой пояс Новокузнецка, UTC+7). "
        "Определи намерение пользователя. ВАЖНО: у бота в коде УЖЕ ЕСТЬ прямой доступ к Todoist пользователя по его токену — НИКОГДА не пиши, что ты не можешь войти в Todoist или нужно запрашивать доступ к проектам. Если просят комментарии — верни kind=\"read_comments\" (в поле reply положи ключевые слова задачи или пустую строку). Если спрашивают план/задачи на сегодня или просрочку — верни kind=\"today_plan\". "
        "Ответ — ТОЛЬКО JSON: {\"kind\": \"create_task\" или \"chat\", \"reply\": \"короткий ответ если chat\", "
        "\"task\": {\"content\": \"...\", \"project_name\": \"...\", \"section_name\": null или \"...\", "
        "\"due_date\": \"YYYY-MM-DD или null\", \"due_time\": \"HH:MM или null\", \"priority_ui\": 1-4, \"labels\": [], \"description\": \"\"}}. "
        "Правила: приоритет по умолчанию P3 (3) для рабочих задач с датой и P4 (4) без даты; P1 только при жёстком внешнем дедлайне, P2 — важное на 1–2 недели. "
        "Дату вычисляй аккуратно («завтра», «в пятницу» и т.д. от текущей даты). Если дата вообще не указана — due_date=null, дату не выдумывай. "
        "project_name строго из списка существующих проектов: " + ", ".join(proj_names) + ". "
        "Если подходящего проекта нет — ставь \"Inbox\". Личные платежи/здоровье/повторяющиеся личные дела — проект «Личное». "
        "Для «3 лица» разделы: ООО «Грин Сити» → «Данилова», Никитин → «Никитин», Степанов → «Степанов». "
        "Метки — только из существующих: " + ", ".join(existing_label_names()[:60]) + "."
    )
    if not MOONSHOT_KEY:
        # Режим без ИИ: простая задача во Входящие без выдумывания дат
        return {"content": q_text.strip(), "project_id": get_inbox_project_id(), "project_name": "Inbox",
                "due_date": None, "due_time": None, "priority": 2, "labels": [], "description": ""}, None

    res = kimi_chat([
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": q_text},
    ], expect_json=True)

    kind = res.get("kind")
    if kind == "read_comments":
        return {"action": "read_comments", "hint": res.get("reply") or ""}, None
    if kind == "today_plan":
        return {"action": "today_plan"}, None
    if kind != "create_task" or not res.get("task"):
        return None, (res.get("reply") or "Напишите задачу — например: «Завтра в 14:00 позвонить Никитину». Для комментариев напишите «комментарии» или /comments.")

    t = res["task"]
    proj = find_project_by_name(t.get("project_name")) or next(
        (p for p in get_projects() if p["id"] == get_inbox_project_id()), {"id": get_inbox_project_id(), "name": "Inbox"})
    sec = find_section(proj["id"], t.get("section_name"))
    p_ui = int(t.get("priority_ui") or 3)
    if p_ui not in (1, 2, 3, 4):
        p_ui = 3
    due_date = None
    if t.get("due_date"):
        try:
            due_date = datetime.strptime(t["due_date"], "%Y-%m-%d").strftime("%Y-%m-%d")
        except Exception:
            due_date = None
    due_time = t.get("due_time") if re.match(r"^\d{2}:\d{2}$", str(t.get("due_time") or "")) else None
    labels = filter_known_labels(t.get("labels"))
    norm = {
        "content": (t.get("content") or q_text).strip(),
        "project_id": proj["id"],
        "project_name": proj.get("name", "Inbox"),
        "section_id": sec["id"] if sec else None,
        "section_name": sec.get("name") if sec else None,
        "due_date": due_date,
        "due_time": due_time,
        "priority": 5 - p_ui,
        "labels": labels,
        "description": t.get("description") or "",
    }
    lines = ["Собираюсь создать задачу в Todoist:", f"Название: {norm['content']}", f"Проект: {norm['project_name']}"]
    if norm["section_name"]:
        lines.append(f"Раздел: {norm['section_name']}")
    if due_date:
        lines.append(f"Срок: {fmt_dmy(due_date)}" + (f" в {due_time}" if due_time else ""))
    else:
        lines.append("Срок: не указан (создам без даты)")
    lines.append(f"Приоритет: P{p_ui}" + (f"\nМетки: {', '.join(labels)}" if labels else ""))
    lines.append("\nПодтверждаете создание?")
    return norm, "\n".join(lines)


def format_task_preview(norm):
    p_ui = 5 - int(norm["priority"])
    lines = ["Собираюсь создать задачу в Todoist:", f"Название: {norm['content']}", f"Проект: {norm['project_name']}"]
    if norm.get("section_name"):
        lines.append(f"Раздел: {norm['section_name']}")
    if norm.get("due_date"):
        lines.append(f"Срок: {fmt_dmy(norm['due_date'])}" + (f" в {norm['due_time']}" if norm.get("due_time") else ""))
    else:
        lines.append("Срок: не указан (создам без даты)")
    lines.append(f"Приоритет: P{p_ui}" + (f"\nМетки: {', '.join(norm['labels'])}" if norm.get("labels") else ""))
    lines.append("\nПодтверждаете создание?")
    return "\n".join(lines)


def create_todoist_task(norm):
    payload = {
        "content": norm["content"],
        "project_id": norm["project_id"],
        "priority": int(norm["priority"]),
    }
    if norm.get("section_id"):
        payload["section_id"] = norm["section_id"]
    if norm.get("due_date") and norm.get("due_time"):
        payload["due_datetime"] = f"{norm['due_date']}T{norm['due_time']}:00"
    elif norm.get("due_date"):
        payload["due_date"] = norm["due_date"]
    if norm.get("labels"):
        payload["labels"] = norm["labels"]
    if norm.get("description"):
        payload["description"] = norm["description"]
    created = td_req("POST", "/tasks", json=payload)
    return created


# -------------------- Внешняя память на VPS --------------------

MEM_HELP_TEXT = (
    "Память на VPS (сохраняется между обновлениями бота):\n\n"
    "• Запомни для свода: текст — добавить запись в проект «Свод добычи и проекты ЦКР».\n"
    "• Запомни в общую память: текст — запись для всех проектов.\n"
    "• Память: вопрос — ответить с использованием подходящих записей.\n"
    "• /mem_find запрос — просто показать найденные записи без ответа ИИ.\n"
    "• /mem_list — последние записи проекта свода.\n"
    "• /mem_backup — получить текстовую выгрузку памяти .md.\n\n"
    "В начале работы загружается памятка свода и её снимок на 25.12.2026. Для общей памяти используйте «общую память», а не «свод»."
)


def _add_memory_from_text(raw, source="Telegram, ручная запись"):
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("После команды напишите текст, который нужно запомнить.")
    project = "svod"
    patterns = [
        (r"^(?:для\s+общей\s+памяти|в\s+общую\s+память|general)\s*:\s*(.+)$", "general"),
        (r"^(?:для\s+свода|в\s+свод|свод)\s*:\s*(.+)$", "svod"),
        (r"^(?:для\s+зу|по\s+зу|в\s+зу|для\s+пддс|по\s+пддс|зу)\s*:\s*(.+)$", "zu"),
    ]
    for pattern, key in patterns:
        m = re.match(pattern, raw, flags=re.I | re.S)
        if m:
            project, raw = key, m.group(1).strip()
            break
    return MEMORY.add(project=project, content=raw, source=source)


def _ask_memory_from_text(question):
    question = (question or "").strip()
    if not question:
        return "Напишите вопрос после слова «Память», например: Память: что решили по проекту №114?"
    try:
        answer, _ = MEMORY.answer(question, project="svod", kimi_chat=kimi_chat if MOONSHOT_KEY else None)
        return answer
    except Exception as e:
        traceback.print_exc()
        found = MEMORY.search(question, project="svod", limit=6)
        note = f"ИИ временно не ответил ({str(e)[:100]}), поэтому показываю записи без его ответа."
        return note + "\n\n" + memory_store.format_search_results(found)


def _handle_memory_command(chat_id, cmd, text):
    rest = text[len(cmd):].strip() if text.lower().startswith(cmd) else ""
    if cmd == "/mem":
        st = MEMORY.stats()
        send_msg(chat_id, f"Память работает. Активных записей: {st['total']}. По разделам: {st['by_project']}.\n\n" + MEM_HELP_TEXT)
    elif cmd == "/mem_add":
        try:
            item = _add_memory_from_text(rest)
            if item["duplicate"]:
                send_msg(chat_id, f"Такая запись уже есть: #{item['id']} «{item['title']}». Дубль не создавал.")
            else:
                send_msg(chat_id, f"✅ Запомнил запись #{item['id']} в разделе {item['project']}:\n{item['title']}")
        except ValueError as e:
            send_msg(chat_id, str(e))
    elif cmd == "/mem_find":
        send_msg(chat_id, memory_store.format_search_results(MEMORY.search(rest, project="svod", limit=8)))
    elif cmd == "/mem_list":
        send_msg(chat_id, memory_store.format_search_results(MEMORY.list_recent(project="svod", limit=15), heading="Последние записи"))
    elif cmd == "/mem_backup":
        data = MEMORY.export_markdown().encode("utf-8")
        send_doc_file(chat_id, f"memory_vps_{today_str()}.md", data, caption="Экспорт активной памяти VPS")


def _handle_natural_memory(chat_id, text):
    # Возвращает True, если сообщение обработано как команда памяти.
    if re.match(r"^запомни(?:\s|$)", text, flags=re.I):
        body = re.sub(r"^запомни\s*", "", text.strip(), flags=re.I)
        try:
            # «Запомни для свода: …» сначала нормализуем к формату раздела.
            body = re.sub(r"^для\s+свода\s*[:,]?\s*", "свод: ", body, flags=re.I)
            body = re.sub(r"^(?:для|по)\s+зу\s*[:,]?\s*", "зу: ", body, flags=re.I)
            body = re.sub(r"^для\s+пддс\s*[:,]?\s*", "зу: ", body, flags=re.I)
            body = re.sub(r"^в\s+общую\s+память\s*[:,]?\s*", "general: ", body, flags=re.I)
            body = re.sub(r"^для\s+общей\s+памяти\s*[:,]?\s*", "general: ", body, flags=re.I)
            item = _add_memory_from_text(body, source="Telegram, команда «Запомни»")
            if item["duplicate"]:
                send_msg(chat_id, f"Это уже записано: #{item['id']} «{item['title']}». Дубль не создавал.")
            else:
                send_msg(chat_id, f"✅ Запомнил #{item['id']} ({item['project']}):\n{item['content'][:900]}")
        except ValueError as e:
            send_msg(chat_id, str(e))
        return True
    mz = re.match(r"^память\s+(?:по\s+)?(?:зу|пддс)\s*:\s*(.+)$", text, flags=re.I | re.S)
    if mz:
        q = mz.group(1).strip()
        try:
            ans, _ = MEMORY.answer(q, project="zu", kimi_chat=kimi_chat if MOONSHOT_KEY else None)
            send_msg(chat_id, ans)
        except Exception:
            traceback.print_exc()
            send_msg(chat_id, memory_store.format_search_results(MEMORY.search(q, project="zu", limit=6)))
        return True
    m = re.match(r"^память(?:\s+свода)?\s*:\s*(.+)$", text, flags=re.I | re.S)
    if m:
        send_msg(chat_id, _ask_memory_from_text(m.group(1)))
        return True
    return False


# -------------------- iCloud Calendar: Telegram и подтверждения --------------------
CALENDAR_ACTION_TTL = 1800
CALENDAR_REF_TTL = 86400


def calendar_period_range(period="today", now=None):
    now = now or now_nsk()
    raw = (period or "today").strip().lower()
    if raw == "today":
        start_date, days, title = now.date(), 1, "сегодня"
    elif raw == "tomorrow":
        start_date, days, title = now.date() + timedelta(days=1), 1, "завтра"
    elif raw == "week":
        start_date, days, title = now.date(), 7, "ближайшие 7 дней"
    else:
        try:
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", raw):
                start_date = datetime.strptime(raw, "%d.%m.%Y").date()
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                start_date = datetime.strptime(raw, "%Y-%m-%d").date()
            else:
                raise ValueError
            days, title = 1, fmt_dmy(start_date.isoformat())
        except ValueError:
            raise calendar_bridge.CalendarValidationError("Период: today, tomorrow, week или дата 28.12.2026.")
    start = datetime.combine(start_date, datetime.min.time(), tzinfo=NSK)
    return start, start + timedelta(days=days), title


def calendar_event_time_text(event):
    start_raw, end_raw = event["start"], event["end"]
    if event.get("all_day"):
        start_date = date.fromisoformat(start_raw)
        end_date = date.fromisoformat(end_raw) - timedelta(days=1)
        text = fmt_dmy(start_date.isoformat()) + ", весь день"
        if end_date > start_date:
            text += " — " + fmt_dmy(end_date.isoformat())
        return text
    start_dt = datetime.fromisoformat(start_raw)
    end_dt = datetime.fromisoformat(end_raw)
    if start_dt.date() == end_dt.date():
        return f"{fmt_dmy(start_dt.date().isoformat())}, {start_dt:%H:%M}–{end_dt:%H:%M}"
    return f"{fmt_dmy(start_dt.date().isoformat())} {start_dt:%H:%M} — {fmt_dmy(end_dt.date().isoformat())} {end_dt:%H:%M}"


def calendar_store_ref(event):
    state = load_json(STATE_FILE, {})
    refs = state.get("calendar_refs") if isinstance(state.get("calendar_refs"), dict) else {}
    refs = {key: value for key, value in refs.items() if time.time() - value.get("ts", 0) <= CALENDAR_REF_TTL}
    ref = uuid.uuid4().hex[:10]
    refs[ref] = {"event": event, "ts": time.time()}
    state["calendar_refs"] = refs
    save_json(STATE_FILE, state)
    return ref


def calendar_get_ref(ref):
    state = load_json(STATE_FILE, {})
    item = (state.get("calendar_refs") or {}).get(ref)
    if not item or time.time() - item.get("ts", 0) > CALENDAR_REF_TTL:
        return None
    event = item.get("event") or {}
    return event if event.get("can_modify") else None


def calendar_view_rows(period):
    rows = [[("Сегодня", "calview:today"), ("Завтра", "calview:tomorrow"), ("7 дней", "calview:week")],
            [("➕ Добавить событие", "caladd")], [("Главное меню", "menu:home")]]
    return rows


def send_calendar_agenda(chat_id, period="today", message_id=None):
    start, end, title = calendar_period_range(period)
    events = CAL.list_events(start.isoformat(), end.isoformat())
    birthdays_warning = ""
    try:
        birthday_days = max(0, (end.date() - start.date()).days - 1)
        birthdays = BIRTHDAYS.upcoming(days=birthday_days, today=start.date())
        events.extend(birthday_as_event(item) for item in birthdays)
        events.sort(key=lambda item: (item["start"], item["title"].casefold(), item["calendar"].casefold()))
    except calendar_bridge.CalendarError as exc:
        birthdays_warning = "Дни рождения контактов не загружены: " + str(exc)
    lines = [f"<b>Календарь: {ux_escape(title)}</b>"]
    if birthdays_warning:
        lines.extend(["", "⚠️ " + ux_escape(birthdays_warning)])
    rows = []
    if not events:
        lines.extend(["", "Событий нет."])
    for index, event in enumerate(events, 1):
        lines.extend(["", f"<b>{index}. {ux_escape(event['title'])}</b>", ux_escape(calendar_event_time_text(event))])
        if event.get("location"):
            lines.append("Место: " + ux_escape(event["location"]))
        suffix = " · можно изменить" if event.get("can_modify") else (" · повторяющееся, только просмотр" if event.get("recurring") else " · только просмотр")
        lines.append("Календарь: " + ux_escape(event["calendar"]) + suffix)
        if event.get("can_modify"):
            ref = calendar_store_ref(event)
            rows.append([(f"Перенести {index}", f"calmove:{ref}"), (f"Удалить {index}", f"caldel:{ref}")])
    lines.extend(["", "Запись и изменения возможны только в календаре «Ассистент»."])
    rows.extend(calendar_view_rows(period))
    text = "\n".join(lines)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def calendar_simple_date_time(text, original=None):
    raw = (text or "").strip().lower().replace("ё", "е")
    now = now_nsk()
    original = original or {}
    original_start = original.get("start", "")
    try:
        base_date = datetime.fromisoformat(original_start).date() if "T" in original_start else date.fromisoformat(original_start)
    except Exception:
        base_date = now.date()
    found_date = None
    if "послезавтра" in raw:
        found_date = now.date() + timedelta(days=2)
    elif "завтра" in raw:
        found_date = now.date() + timedelta(days=1)
    elif "сегодня" in raw:
        found_date = now.date()
    else:
        match = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\b", raw)
        if match:
            day, month = int(match.group(1)), int(match.group(2))
            year = int(match.group(3) or now.year)
            found_date = date(year, month, day)
    found_date = found_date or base_date
    time_match = re.search(r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)", raw)
    if not time_match:
        time_match = re.search(r"(?:^|\s)(?:в\s+)?([01]?\d|2[0-3])\s*(?:час(?:а|ов)?|ч)(?:\s|$)", raw)
    found_time = None
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0) if time_match.lastindex and time_match.lastindex >= 2 else 0
        found_time = f"{hour:02d}:{minute:02d}"
    return found_date, found_time


def calendar_parse_new_with_ai(text):
    if not MOONSHOT_KEY:
        found_date, found_time = calendar_simple_date_time(text)
        if not found_time:
            raise calendar_bridge.CalendarValidationError("Укажите дату и время, например: «Добавь встречу завтра в 14:00 на час».")
        title = re.sub(r"^(?:добавь|создай|запиши|поставь|назначь|запланируй)\s+", "", text.strip(), flags=re.I)
        title = re.sub(r"\b(?:в\s+)?календарь\b", "", title, flags=re.I).strip(" ,—-")
        return calendar_bridge.normalize_new_event({"title": title or text, "start": found_date.isoformat() + "T" + found_time})
    now = now_nsk()
    prompt = (
        f"Разбери просьбу создать ОДНО событие в календаре. Сейчас {now:%Y-%m-%d %H:%M}, часовой пояс UTC+7. "
        "Ответь ТОЛЬКО JSON: {\"title\":\"...\",\"date\":\"YYYY-MM-DD\",\"start_time\":\"HH:MM или null\","
        "\"end_time\":\"HH:MM или null\",\"duration_minutes\":60,\"all_day\":false,\"location\":\"\","
        "\"description\":\"\",\"reminder_minutes\":15}. "
        "Не выдумывай место и описание. Если время не указано — all_day=true, start_time=null, reminder_minutes=null. "
        "Если указана длительность — используй её; по умолчанию 60 минут. День рождения без времени — событие на весь день, без повторения. "
        "Если дату понять нельзя — date=null. Заголовок должен быть коротким, без слов «добавь» и «в календарь»."
    )
    res = kimi_chat([{"role": "system", "content": prompt}, {"role": "user", "content": text}], expect_json=True)
    if not res.get("date"):
        raise calendar_bridge.CalendarValidationError("Не понял дату события. Например: «Добавь встречу с Петровым завтра в 14:00 на час».")
    all_day = bool(res.get("all_day") or not res.get("start_time"))
    start = str(res["date"]) + ("" if all_day else "T" + str(res["start_time"]))
    end = None
    if not all_day and res.get("end_time"):
        end = str(res["date"]) + "T" + str(res["end_time"])
    elif not all_day:
        try:
            duration = int(res.get("duration_minutes") or calendar_bridge.DEFAULT_DURATION_MINUTES)
        except (TypeError, ValueError):
            duration = calendar_bridge.DEFAULT_DURATION_MINUTES
        duration = max(5, min(duration, 10080))
        end = (datetime.fromisoformat(start).replace(tzinfo=NSK) + timedelta(minutes=duration)).isoformat()
    reminder = res.get("reminder_minutes")
    if all_day:
        reminder = None
    elif reminder is None:
        reminder = calendar_bridge.DEFAULT_REMINDER_MINUTES
    return calendar_bridge.normalize_new_event({
        "title": res.get("title"), "start": start, "end": end, "all_day": all_day,
        "description": res.get("description") or "", "location": res.get("location") or "",
        "reminder_minutes": reminder,
    })


def calendar_preview_html(norm, conflicts=None):
    lines = ["<b>Создать событие в iCloud?</b>", "", f"<b>{ux_escape(norm['title'])}</b>", ux_escape(calendar_event_time_text(norm))]
    if norm.get("location"):
        lines.append("Место: " + ux_escape(norm["location"]))
    if norm.get("description"):
        lines.append("Описание: " + ux_escape(norm["description"][:800]))
    lines.append("Календарь: Ассистент")
    if norm.get("reminder_minutes") is not None:
        minutes = norm["reminder_minutes"]
        lines.append("Напоминание: " + ("в момент начала" if minutes == 0 else f"за {minutes} мин"))
    else:
        lines.append("Напоминание: не задано")
    if conflicts:
        lines.extend(["", "⚠️ <b>В это время уже есть:</b>"])
        for event in conflicts[:3]:
            lines.append("• " + ux_escape(event["title"]) + " — " + ux_escape(calendar_event_time_text(event)))
    return "\n".join(lines)


def calendar_conflicts(norm):
    if norm.get("all_day"):
        return []
    start = datetime.fromisoformat(norm["start"])
    end = datetime.fromisoformat(norm["end"])
    events = CAL.list_events(norm["start"], norm["end"])
    result = []
    for event in events:
        if event.get("all_day"):
            continue
        other_start, other_end = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        if other_start < end and other_end > start:
            result.append(event)
    return result


def show_calendar_create_confirmation(chat_id, norm, conflicts=None):
    pid = uuid.uuid4().hex[:10]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "calendar_create", "event": norm, "request_id": "tg-" + pid, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    send_buttons(chat_id, calendar_preview_html(norm, conflicts),
                 [[("✅ Создать событие", f"calok:{pid}"), ("❌ Отмена", f"calno:{pid}")]], parse_mode="HTML")


def calendar_move_parse(item, text):
    event = item["event"]
    if MOONSHOT_KEY:
        now = now_nsk()
        prompt = (
            f"Разбери новую дату и время переноса события. Сейчас {now:%Y-%m-%d %H:%M}, UTC+7. "
            f"Прежнее начало: {event['start']}. Ответь ТОЛЬКО JSON: {{\"date\":\"YYYY-MM-DD или null\",\"time\":\"HH:MM или null\"}}. "
            "Если дата не указана — date=null (останется прежняя). Для события на весь день время не нужно."
        )
        res = kimi_chat([{"role": "system", "content": prompt}, {"role": "user", "content": text}], expect_json=True)
        date_raw, time_raw = res.get("date"), res.get("time")
    else:
        found_date, found_time = calendar_simple_date_time(text, event)
        date_raw, time_raw = found_date.isoformat(), found_time
    if not date_raw:
        date_raw = event["start"][:10]
    if event.get("all_day"):
        new_start = str(date_raw)
    else:
        if not time_raw:
            raise calendar_bridge.CalendarValidationError("Укажите новое время, например: «завтра в 16:30».")
        new_start = str(date_raw) + "T" + str(time_raw)
    old_start = event["start"]
    if event.get("all_day"):
        duration = date.fromisoformat(event["end"]) - date.fromisoformat(event["start"])
        new_end = (date.fromisoformat(new_start) + duration).isoformat()
    else:
        duration = datetime.fromisoformat(event["end"]) - datetime.fromisoformat(old_start)
        new_end = (datetime.fromisoformat(new_start).replace(tzinfo=NSK) + duration).isoformat()
    return new_start, new_end


def handle_calendar_move_input(chat_id, item, text):
    try:
        new_start, new_end = calendar_move_parse(item, text)
    except (calendar_bridge.CalendarError, ValueError) as exc:
        set_pending_input("calendar_move", event=item["event"])
        send_msg(chat_id, "Не понял новую дату или время. Например: «завтра в 16:30». " + str(exc)[:150])
        return
    pid = uuid.uuid4().hex[:10]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "calendar_move_conf", "event": item["event"], "new_start": new_start, "new_end": new_end, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    event = item["event"]
    moved = dict(event, start=new_start, end=new_end)
    text_out = (f"<b>Перенести событие?</b>\n\n<b>{ux_escape(event['title'])}</b>\n"
                f"Было: {ux_escape(calendar_event_time_text(event))}\nСтанет: {ux_escape(calendar_event_time_text(moved))}")
    send_buttons(chat_id, text_out, [[("✅ Перенести", f"calmoveok:{pid}"), ("❌ Отмена", f"calmoveno:{pid}")]], parse_mode="HTML")


def handle_natural_calendar(chat_id, text):
    low = text.lower().replace("ё", "е")
    if low.strip(" !?") in ("дни рождения", "покажи дни рождения", "ближайшие дни рождения", "дни рождения контактов"):
        send_birthdays(chat_id, 30)
        return True
    has_calendar_word = bool(re.search(r"календар|встреч|событ|совещан|созвон|день\s+рожден", low))
    if not has_calendar_word:
        return False
    if re.search(r"перенес|измени|удали|отмени", low):
        send_buttons(chat_id, "Для безопасности перенос и удаление выполняются через кнопки рядом с событием. Сначала откройте расписание.",
                     [[("Открыть календарь", "calview:week")]], parse_mode="HTML")
        return True
    if re.search(r"добав|созда|запиш|поставь|назнач|запланир", low):
        send_msg(chat_id, "Проверяю дату, время и занятость…")
        norm = calendar_parse_new_with_ai(text)
        show_calendar_create_confirmation(chat_id, norm, calendar_conflicts(norm))
        return True
    if "календар" in low or "расписан" in low:
        period = "week" if "недел" in low else ("tomorrow" if "завтра" in low else "today")
        date_match = re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", text)
        if date_match:
            period = date_match.group(0)
        send_calendar_agenda(chat_id, period)
        return True
    return False


def calendar_pop_confirmation(pid, expected_kind):
    pend = load_json(PENDING_FILE, {})
    item = pend.pop(pid, None)
    if item:
        save_json(PENDING_FILE, pend)
    if not item or item.get("kind") != expected_kind or time.time() - item.get("ts", 0) > CALENDAR_ACTION_TTL:
        return None
    return item


# -------------------- Дни рождения iCloud Contacts (только чтение) --------------------

def birthday_as_event(item):
    next_date = date.fromisoformat(item["next_date"])
    return {
        "uid": "birthday:" + item["name"], "title": "День рождения — " + item["name"],
        "start": item["next_date"], "end": (next_date + timedelta(days=1)).isoformat(),
        "all_day": True, "description": "", "location": "",
        "calendar": "Контакты iCloud", "can_modify": False, "recurring": False,
    }


def birthday_when_text(item):
    days = int(item["days_left"])
    if days == 0:
        return "сегодня"
    if days == 1:
        return "завтра"
    mod10, mod100 = days % 10, days % 100
    word = "день" if mod10 == 1 and mod100 != 11 else ("дня" if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14 else "дней")
    return f"через {days} {word}"


def send_birthdays(chat_id, days=30, message_id=None):
    items = BIRTHDAYS.upcoming(days=days)
    title = "сегодня" if days == 0 else f"ближайшие {days} дней"
    lines = [f"<b>Дни рождения: {title}</b>", ""]
    if not items:
        lines.append("В этом периоде дней рождения нет.")
    for item in items:
        line = f"• <b>{ux_escape(item['name'])}</b> — {fmt_dmy(item['next_date'])}, {birthday_when_text(item)}"
        if item.get("turning_age") is not None:
            line += f"; исполнится {item['turning_age']}"
        lines.append(line)
    lines.extend(["", "Источник: iCloud Contacts. Только чтение, контакты не изменяются."])
    rows = [[("Сегодня", "bdays:0"), ("7 дней", "bdays:7"), ("30 дней", "bdays:30"), ("90 дней", "bdays:90")],
            [("Главное меню", "menu:home")]]
    if message_id is None:
        return send_buttons(chat_id, "\n".join(lines), rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, "\n".join(lines), rows, parse_mode="HTML")


# BOT_MAIL_PACK11_BEGIN

def mail_create_task_callback(task, message):
    project = find_project_by_name(task.get("project_name")) or find_project_by_name("Inbox")
    project_id = project["id"] if project else get_inbox_project_id()
    project_name = project.get("name", "Inbox") if project else "Inbox"
    source = (
        f"Источник: письмо #{message['id']} от {message.get('from_name') or message.get('from_email')} "
        f"<{message.get('from_email')}>, тема «{message.get('subject')}»."
    )
    description = (task.get("description") or "").strip()
    description = (description + "\n\n" if description else "") + source
    norm = {
        "content": task["content"], "project_id": project_id, "project_name": project_name,
        "section_id": None, "section_name": None,
        "due_date": task.get("due_date"), "due_time": task.get("due_time"),
        "priority": 5 - int(task.get("priority_ui") or 3),
        "labels": filter_known_labels(["почта"]), "description": description,
    }
    return create_todoist_task(norm)


def mail_create_event_callback(event, message, index):
    import hashlib
    request_id = "mail-%s-%s-%s" % (message["id"], index, hashlib.sha256(message["dedupe_key"].encode("utf-8")).hexdigest()[:16])
    description = (event.get("description") or "").strip()
    source = f"Источник: письмо #{message['id']} «{message.get('subject')}» от {message.get('from_email')}."
    payload = {
        "title": event["title"], "start": event["start"], "all_day": event.get("all_day", False),
        "description": (description + "\n\n" if description else "") + source,
        "location": event.get("location") or "",
    }
    return CAL.create_event(payload, confirmed=True, request_id=request_id)


def mail_date_text(value):
    try:
        return datetime.fromisoformat(value).astimezone(NSK).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return str(value or "")


def mail_short_line(item):
    flags = []
    if item.get("reply_needed"):
        flags.append("нужен ответ")
    if item.get("action_required"):
        flags.append("есть действие")
    suffix = " · " + ", ".join(flags) if flags else ""
    return f"#{item['id']} · {ux_escape(item.get('subject'))}\n{ux_escape(item.get('from_name') or item.get('from_email'))} · {mail_date_text(item.get('received_at'))}{ux_escape(suffix)}"


def send_mail_overview(chat_id, message_id=None, items=None, title="Яндекс Почта"):
    status = MAIL.status()
    if not status["configured"]:
        text = "<b>Почта ещё не подключена</b>\n\nУкажите адрес Яндекс Почты и пароль приложения в настройках VPS. Основной пароль не нужен."
        rows = [[("Главное меню", "menu:home")]]
    else:
        items = MAIL.list_messages(limit=8) if items is None else items
        lines = [
            f"<b>{ux_escape(title)}</b>",
            f"Ящик: {ux_escape(status['mailbox'])} · проверка каждые {status['poll_seconds'] // 60} мин",
            f"В базе: {status['messages']} · сегодня: {status['received_today']} · требуют ответа: {status['reply_needed']}",
            f"На разбор: {status.get('review_pending', 0)} · правила: {status.get('rules', 0)} · контроль сроков: {status.get('followups_open', 0)}",
            "Отправка отключена: бот может только сохранять черновики.",
        ]
        if status.get("last_poll"):
            lines.append("Последняя проверка: " + mail_date_text(status["last_poll"]))
        if status.get("last_error"):
            lines.append("⚠️ " + ux_escape(status["last_error"]))
        if items:
            lines.append("\n<b>Последние письма</b>")
            for item in items[:8]:
                lines.extend(["", mail_short_line(item)])
        else:
            lines.extend(["", "Обработанных писем пока нет. Новые появятся после следующей проверки. Для проверки на существующих письмах используйте /mail_check 3."])
        rows = [
            [("Быстрый разбор", "mailreview"), ("Нужен ответ", "mailreplies")],
            [("Проверить", "mailcheck"), ("Поиск по архиву", "mailsearch")],
            [("Правила", "mailrules"), ("Контроль сроков", "mailfollowups")],
            [("Дайджест", "maildigest"), ("Последние 3", "mailrecent")],
            [("Настройки дайджеста", "maildigestsettings")],
            [("Главное меню", "menu:home")],
        ]
    text = "\n".join(lines) if status["configured"] else text
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def send_mail_list(chat_id, items, title="Найденные письма", message_id=None):
    if not items:
        text = "<b>" + ux_escape(title) + "</b>\n\nНичего не найдено."
        rows = [[("Почта", "menu:mail"), ("Главное меню", "menu:home")]]
    else:
        lines = ["<b>" + ux_escape(title) + "</b>"]
        rows = []
        for item in items[:10]:
            lines.extend(["", mail_short_line(item)])
            if item.get("summary"):
                lines.append(ux_escape(item["summary"][:350]))
            rows.append([(f"Открыть #{item['id']}", f"mailview:{item['id']}")])
        rows.append([("Почта", "menu:mail"), ("Главное меню", "menu:home")])
        text = "\n".join(lines)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def mail_card_text(item):
    analysis = json.loads(item.get("analysis_json") or "{}")
    lines = [
        f"<b>Письмо #{item['id']}</b>",
        f"<b>{ux_escape(item.get('subject'))}</b>",
        f"От: {ux_escape(item.get('from_name') or item.get('from_email'))} &lt;{ux_escape(item.get('from_email'))}&gt;",
        mail_date_text(item.get("received_at")),
        f"Категория: {ux_escape(mail_assistant.CATEGORY_RU.get(item.get('category'), 'Прочее'))} · важность {item.get('importance')}/5",
    ]
    if item.get("summary"):
        lines.extend(["", "<b>Суть</b>", ux_escape(item["summary"])])
    if item.get("todoist_ids"):
        lines.append("Задачи Todoist: " + ux_escape(", ".join(item["todoist_ids"])))
    if item.get("calendar_uids"):
        lines.append("События в календаре: " + str(len(item["calendar_uids"])))
    if item.get("reply_needed"):
        lines.append("Требуется ответ. Бот может сохранить проект в «Черновиках», но не отправит его.")
    if item.get("draft_info"):
        lines.append("Черновик уже сохранён в Яндекс Почте.")
    if item.get("moved_to"):
        lines.append("Папка: " + ux_escape(item["moved_to"]))
    if item.get("attachments"):
        lines.append("Вложения: " + ux_escape(", ".join(x["filename"] for x in item["attachments"])))
    if item.get("thread_id"):
        thread_items = MAIL.store.thread_messages(item["thread_id"], limit=50)
        if len(thread_items) > 1:
            lines.append(f"Переписка: {len(thread_items)} писем · повторные задачи объединяются")
    if analysis.get("follow_up_date"):
        lines.append("Контрольная дата: " + ux_escape(analysis["follow_up_date"]))
    if item.get("rule_mode") and item.get("rule_mode") != "normal":
        labels = {"important": "важный отправитель", "quiet": "тихий режим", "archive": "автоархив"}
        lines.append("Правило: " + ux_escape(labels.get(item["rule_mode"], item["rule_mode"])))
    if analysis.get("rule_note"):
        lines.append(ux_escape(analysis["rule_note"]))
    if analysis.get("security_note"):
        lines.append("⚠️ " + ux_escape(analysis["security_note"]))
    if analysis.get("correction_note"):
        lines.append(ux_escape(analysis["correction_note"]))
    return "\n".join(lines)


def send_mail_card(chat_id, message_db_id, message_id=None, review=False):
    item = MAIL.store.get(message_db_id)
    if review:
        rows = [
            [("Оставить", f"mailreviewkeep:{message_db_id}"), ("Следующее", f"mailreviewnext:{message_db_id}")],
            [("В архив", f"mailreviewarchive:{message_db_id}"), ("Прочитано", f"mailreviewread:{message_db_id}")],
            [("Создать задачу", f"mailreviewtask:{message_db_id}")],
            [("Открыть", f"mailview:{message_db_id}"), ("Завершить разбор", "menu:mail")],
        ]
    else:
        rows = [
            [("Открыть", f"mailview:{message_db_id}"), ("Подготовить ответ", f"maildraft:{message_db_id}")],
            [("Отметить прочитанным", f"mailread:{message_db_id}")],
            [("В архив", f"mailarchive:{message_db_id}"), ("Ещё", f"mailmore:{message_db_id}")],
        ]
        if item.get("moved_to"):
            rows.append([("Отменить перемещение", f"mailundo:{message_db_id}")])
        rows.append([("Почта", "menu:mail")])
    if message_id is None:
        return send_buttons(chat_id, mail_card_text(item), rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, mail_card_text(item), rows, parse_mode="HTML")


def send_mail_message(chat_id, message_db_id, message_id=None):
    item = MAIL.store.get(message_db_id)
    text = mail_card_text(item)
    if item.get("body_text"):
        text += "\n\n<b>Текст письма</b>\n" + ux_escape(item["body_text"][:2200])
    rows = []
    for attachment in item.get("attachments") or []:
        if attachment.get("supported"):
            rows.append([("Вложение: " + attachment["filename"][:45], f"mailatt:{message_db_id}:{attachment['id']}")])
        if attachment.get("extracted_text"):
            text += "\n\n<b>Из вложения " + ux_escape(attachment["filename"]) + "</b>\n" + ux_escape(attachment["extracted_text"][:900])
    rows.extend([
        [("Подготовить ответ", f"maildraft:{message_db_id}"), ("Карточка", f"mailcard:{message_db_id}")],
        [("Почта", "menu:mail")],
    ])
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def send_mail_rules_overview(chat_id, message_id=None):
    rules = MAIL.store.list_rules()
    labels = {"important": "важный", "normal": "обычный", "quiet": "тихий", "archive": "автоархив"}
    lines = ["<b>Правила отправителей</b>"]
    rows = []
    if not rules:
        lines.append("\nПравил пока нет. Их можно задать из карточки письма: «Ещё» → «Правило отправителя».")
    for rule in rules[:20]:
        extra = " · без задач" if rule.get("no_tasks") else ""
        category = " · " + rule["category"] if rule.get("category") else ""
        lines.append(f"\n#{rule['id']} · {ux_escape(rule['match_value'])}\n{ux_escape(labels.get(rule['mode'], rule['mode']))}{ux_escape(extra + category)}")
        rows.append([(f"Удалить #{rule['id']}", f"mailruledel:{rule['id']}")])
    rows.append([("Почта", "menu:mail")])
    text = "\n".join(lines)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def send_mail_sender_rule(chat_id, message_db_id, message_id=None):
    item = MAIL.store.get(message_db_id, include_body=False)
    sender = item.get("from_email")
    rule = MAIL.store.rule_for_sender(sender)
    text = (f"<b>Правило для {ux_escape(sender)}</b>\n\n"
            "Важный — всегда уведомлять. Тихий — обрабатывать без уведомлений. "
            "Автоархив — сразу отмечать прочитанным и архивировать. «Без задач» работает отдельно от режима.")
    rows = [
        [("Важный", f"mailruleadd:{message_db_id}:important"), ("Обычный", f"mailruleadd:{message_db_id}:normal")],
        [("Тихий", f"mailruleadd:{message_db_id}:quiet"), ("Автоархив", f"mailruleadd:{message_db_id}:archive")],
        [("Отключить задачи" if not rule.get("no_tasks") else "Разрешить задачи",
          f"mailruletasks:{message_db_id}:{0 if rule.get('no_tasks') else 1}")],
        [("Назад", f"mailmore:{message_db_id}")],
    ]
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def send_mail_more(chat_id, message_db_id, message_id=None):
    item = MAIL.store.get(message_db_id, include_body=False)
    text = mail_card_text(item) + "\n\n<b>Дополнительные действия</b>"
    rows = [
        [("Правило отправителя", f"mailrulesender:{message_db_id}")],
        [("Это не задача", f"mailnottask:{message_db_id}"), ("Это не событие", f"mailnotevent:{message_db_id}")],
        [("Исправить категорию", f"mailcategory:{message_db_id}")],
        [("Архив все от отправителя", f"mailbulksender:{message_db_id}")],
        [("Короткий ответ", f"maildraftshort:{message_db_id}"), ("Подробный ответ", f"maildraftfull:{message_db_id}")],
        [("Назад", f"mailcard:{message_db_id}")],
    ]
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def send_mail_review(chat_id, message_id=None, current_id=None, advance=False):
    queue = MAIL.store.review_queue(limit=100)
    selected = None
    if current_id is not None:
        ids = [int(x["id"]) for x in queue]
        if advance and int(current_id) in ids:
            position = ids.index(int(current_id))
            remaining = queue[position + 1:]
        else:
            remaining = [x for x in queue if int(x["id"]) != int(current_id)] if advance else queue
        if advance:
            selected = remaining[0] if remaining else None
        else:
            selected = next((x for x in queue if int(x["id"]) == int(current_id)), None)
    elif queue:
        selected = queue[0]
    if selected is None:
        text = "<b>Быстрый разбор завершён</b>\n\nПисем, требующих решения, не осталось."
        rows = [[("Почта", "menu:mail")]]
        if message_id is None:
            return send_buttons(chat_id, text, rows, parse_mode="HTML")
        return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")
    return send_mail_card(chat_id, selected["id"], message_id=message_id, review=True)


def mail_archive_with_feedback(chat_id, message_id, message_db_id):
    result = MAIL.move_to(message_db_id, "Ассистент/Архив")
    MAIL.store.mark_reviewed(message_db_id)
    MAIL.store.record_feedback(message_db_id, "archive")
    count = MAIL.store.sender_feedback_count(message_db_id, "archive")
    edit_msg(chat_id, message_id, f"Письмо #{message_db_id} перемещено в «Ассистент/Архив». Это не окончательное удаление.")
    item = MAIL.store.get(message_db_id, include_body=False)
    rule = MAIL.store.rule_for_sender(item.get("from_email"))
    dismissed = MAIL.store.sender_feedback_count(message_db_id, "rule_dismissed")
    if count >= 2 and rule.get("id") is None and not dismissed:
        send_buttons(chat_id,
                     f"Вы уже {count} раза архивировали письма от {ux_escape(item.get('from_email'))}. Всегда делать это автоматически?",
                     [[("Да, всегда в архив", f"mailruleadd:{message_db_id}:archive")],
                      [("Не предлагать", f"mailruleofferdismiss:{message_db_id}")]], parse_mode="HTML")
    return result


def send_mail_followups(chat_id, message_id=None):
    items = MAIL.store.followups(status="open", limit=30)
    lines = ["<b>Контроль переписок и сроков</b>"]
    rows = []
    if not items:
        lines.append("\nОткрытых контрольных сроков нет.")
    today = now_nsk().date().isoformat()
    for item in items:
        marker = "просрочено" if item["due_date"] < today else ("сегодня" if item["due_date"] == today else item["due_date"])
        lines.append(f"\n#{item['id']} · {ux_escape(item.get('subject'))}\n{ux_escape(item.get('from_email'))} · {ux_escape(marker)}")
        rows.append([(f"Открыть письмо #{item['message_db_id']}", f"mailcard:{item['message_db_id']}")])
        rows.append([(f"Выполнено #{item['id']}", f"mailfollowdone:{item['id']}"),
                     (f"+1 день #{item['id']}", f"mailfollowsnooze:{item['id']}")])
    rows.append([("Почта", "menu:mail")])
    text = "\n".join(lines)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def mail_digest_settings_text():
    settings = bot_settings()
    names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    days = ", ".join(names[day] for day in settings.get("mail_digest_weekdays", []))
    return (
        "<b>Настройки почтового дайджеста</b>\n\n"
        f"Статус: <b>{'включён' if settings.get('mail_digest_enabled') else 'выключен'}</b>\n"
        f"Время: <b>{ux_escape(settings.get('mail_digest_time'))}</b> · дни: <b>{ux_escape(days)}</b>\n"
        f"Содержимое: <b>{'только важное, действия и ответы' if settings.get('mail_digest_important_only') else 'все новые письма'}</b>\n"
        f"Пустой дайджест: <b>{'не отправлять' if settings.get('mail_digest_skip_empty') else 'отправлять'}</b>\n\n"
        "Расписание не зависит от утреннего плана. Тихие часы действуют и на почтовый дайджест."
    )


def mail_digest_settings_rows():
    settings = bot_settings()
    on = lambda key: "✅" if settings.get(key) else "◻️"
    rows = [
        [(f"{on('mail_digest_enabled')} Дайджест", "settoggle:mail_digest_enabled")],
        [("Время: " + settings.get("mail_digest_time", "08:30"), "maildigesttime")],
        [("Только важное" if not settings.get("mail_digest_important_only") else "Все письма",
          "settoggle:mail_digest_important_only"),
         (f"{on('mail_digest_skip_empty')} Пропуск пустого", "settoggle:mail_digest_skip_empty")],
    ]
    names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    selected = set(settings.get("mail_digest_weekdays") or [])
    rows.append([((("✅ " if day in selected else "") + names[day]), f"maildigestday:{day}") for day in range(4)])
    rows.append([((("✅ " if day in selected else "") + names[day]), f"maildigestday:{day}") for day in range(4, 7)])
    rows.append([("Почта", "menu:mail")])
    return rows


def show_mail_digest_settings(chat_id, message_id=None):
    if message_id is None:
        return send_buttons(chat_id, mail_digest_settings_text(), mail_digest_settings_rows(), parse_mode="HTML")
    return edit_buttons(chat_id, message_id, mail_digest_settings_text(), mail_digest_settings_rows(), parse_mode="HTML")


def cycle_mail_digest_time(chat_id, message_id):
    settings = bot_settings()
    presets = ["07:30", "08:30", "12:00", "18:00", "20:00"]
    current = settings.get("mail_digest_time")
    try:
        value = presets[(presets.index(current) + 1) % len(presets)]
    except ValueError:
        value = presets[0]
    settings["mail_digest_time"] = value
    save_bot_settings(settings)
    show_mail_digest_settings(chat_id, message_id=message_id)


def send_mail_digest(chat_id, days=1, automatic=False):
    settings = bot_settings()
    important_only = bool(settings.get("mail_digest_important_only")) if automatic else False
    data = MAIL.digest(days=days, important_only=important_only)
    if automatic and settings.get("mail_digest_skip_empty") and not data["total"]:
        return None
    lines = ["<b>Почтовый дайджест</b>"]
    if important_only:
        lines.append("Режим: только важное, действия и ответы")
    lines.extend([
             f"Писем: {data['total']} · важные: {len(data['important'])} · действия: {len(data['actions'])} · ответы: {len(data['replies'])}",
             f"Тихо отсортировано: {len(data['silent'])} · в архиве: {len(data['auto_archived'])}"]
    )
    if data["quiet_items"]:
        lines.append("\n<b>Без отдельных уведомлений</b>")
        for item in data["quiet_items"][:10]:
            lines.append(f"#{item['id']} · {ux_escape(item.get('subject'))} — {ux_escape(item.get('from_email'))}")
    elif not data["total"]:
        lines.append("\nНовых писем для дайджеста нет.")
    rows = [[("Быстрый разбор", "mailreview"), ("Почта", "menu:mail")]]
    result = send_buttons(chat_id, "\n".join(lines), rows, parse_mode="HTML")
    if result is not False:
        ids = [x["id"] for x in data["items"]] + [x["id"] for x in data["quiet_items"]]
        MAIL.store.mark_digest(ids)
    return result


def send_due_mail_followups():
    if is_quiet_time(now_nsk()):
        return 0
    sent = 0
    today = now_nsk().date().isoformat()
    for item in MAIL.store.followups(status="open", due_only=True, limit=10):
        if str(item.get("reminded_at") or "").startswith(today):
            continue
        text = (f"<b>Контроль письма #{item['message_db_id']}</b>\n"
                f"{ux_escape(item.get('subject'))}\nОт: {ux_escape(item.get('from_email'))}\n"
                f"Контрольная дата: {ux_escape(item['due_date'])}\n\n{ux_escape(item.get('note'))}")
        result = send_buttons(OWNER_ID, text,
                              [[("Открыть", f"mailcard:{item['message_db_id']}")],
                               [("Выполнено", f"mailfollowdone:{item['id']}"), ("+1 день", f"mailfollowsnooze:{item['id']}")]],
                              parse_mode="HTML")
        if result is not False:
            MAIL.store.mark_followup_reminded(item["id"])
            sent += 1
    return sent


def mail_notify(message_db_id):
    if is_quiet_time(now_nsk()):
        return False
    return send_mail_card(OWNER_ID, message_db_id)


def mail_run_check(chat_id, recent=0):
    send_msg(chat_id, "Проверяю Яндекс Почту. Разбор может занять некоторое время…")
    result = MAIL.ingest_recent(recent) if recent else MAIL.poll(force=True)
    if result.get("initialized"):
        text = f"Подключение проверено. Текущая точка входящих зафиксирована: UID {result.get('baseline_uid')}. Старые письма автоматически не обрабатывались. Для проверки последних писем используйте /mail_check 3."
    else:
        text = f"Готово. Обработано: {result.get('processed', 0)}; уже было в базе: {result.get('duplicates', 0)}; ошибок: {result.get('errors', 0)}."
    send_msg(chat_id, text)
    send_mail_overview(chat_id)


def mail_run_search(chat_id, query):
    if len((query or "").strip()) < 2:
        send_msg(chat_id, "Укажите запрос, например: /mail_find Роснедр")
        return
    send_msg(chat_id, "Ищу в обработанных письмах и по архиву Яндекс Почты…")
    items = MAIL.smart_search(query, limit=20)
    send_mail_list(chat_id, items, title="Поиск: " + query)


MAIL = mail_assistant.MailAssistant(
    DATA_DIR,
    ai_chat=kimi_chat if MOONSHOT_KEY else None,
    task_creator=mail_create_task_callback,
    event_creator=mail_create_event_callback,
    notifier=mail_notify,
)


def mail_health_alert(error=None, recovered=False):
    state = load_json(STATE_FILE, {})
    alert = state.get("mail_health_alert") or {}
    if is_quiet_time(now_nsk()):
        return False
    if recovered:
        if not alert.get("active"):
            return False
        result = send_msg(OWNER_ID, "✅ Яндекс Почта восстановилась. Фоновая проверка новых писем снова работает.")
        if result is False:
            return False
        state.pop("mail_health_alert", None)
        save_json(STATE_FILE, state)
        return True
    if alert.get("active"):
        return False
    text = ("⚠️ Яндекс Почта: фоновая проверка несколько раз завершилась ошибкой. "
            "Новые письма временно могут не обрабатываться. Повторять это предупреждение при каждом сбое не буду.\n\n"
            + safe_runtime_error(error))
    result = send_msg(OWNER_ID, text)
    if result is False:
        return False
    state["mail_health_alert"] = {"active": True, "at": now_nsk().isoformat()}
    save_json(STATE_FILE, state)
    return True


def mail_loop():
    print("Mail assistant loop started", flush=True)
    failures = 0
    previous_cycle_failed = False
    while True:
        try:
            if mail_assistant.configured():
                result = MAIL.poll()
                if result.get("errors"):
                    raise mail_assistant.MailError(f"Проверка завершена с ошибками писем: {result['errors']}")
                if result.get("skipped") and previous_cycle_failed:
                    raise mail_assistant.MailError("Прежняя ошибка почты ещё не устранена; жду следующей проверки.")
                send_due_mail_followups()
                if not result.get("skipped"):
                    record_runtime("mail")
                    failures = 0
                    previous_cycle_failed = False
                    mail_health_alert(recovered=True)
        except Exception as exc:
            failures += 1
            previous_cycle_failed = True
            record_runtime("mail", exc)
            traceback.print_exc()
            if failures >= 3:
                try:
                    mail_health_alert(error=exc)
                except Exception as alert_exc:
                    record_runtime("mail_health_alert", alert_exc)
        time.sleep(30)


def handle_natural_mail(chat_id, text):
    low = text.lower().strip()
    if low in ("почта", "моя почта", "новые письма", "что в почте", "что нового в почте"):
        send_mail_overview(chat_id)
        return True
    if low in ("проверь почту", "проверить почту", "разбери почту"):
        mail_run_check(chat_id)
        return True
    if low in ("какие письма требуют ответа", "письма требующие ответа", "нужно ответить на письма"):
        send_mail_list(chat_id, MAIL.list_messages(limit=20, reply_only=True), "Письма, требующие ответа")
        return True
    if low in ("разбор почты", "быстрый разбор почты", "разбери важные письма"):
        send_mail_review(chat_id)
        return True
    if low in ("правила почты", "правила отправителей", "правила для писем"):
        send_mail_rules_overview(chat_id)
        return True
    if low in ("контроль переписок", "контроль сроков писем", "ожидаемые ответы"):
        send_mail_followups(chat_id)
        return True
    rule_match = re.search(r"(всегда\s+архивир\w*|не\s+показывай|не\s+создавай\s+задачи|считай\s+важн\w*)(?:\s+(?:письма|из\s+писем))?\s+от\s+([^\s,]+)", text, flags=re.I)
    if rule_match:
        action = rule_match.group(1).lower()
        target = rule_match.group(2).strip("<>()\"'")
        mode = "archive" if "архив" in action else ("quiet" if "не показывай" in action else ("important" if "важн" in action else "normal"))
        no_tasks = "не создавай задачи" in action
        rule = MAIL.store.save_rule(target, mode=mode, no_tasks=no_tasks)
        send_msg(chat_id, f"Правило сохранено для {rule['match_value']}: режим {rule['mode']}" + (", без автоматических задач" if no_tasks else "") + ".")
        return True
    match = re.match(r"^(?:найди|найти|поиск)\s+(?:письмо|письма|почту)\s+(.+)$", text, flags=re.I | re.S)
    if match:
        mail_run_search(chat_id, match.group(1))
        return True
    return False

# BOT_MAIL_PACK11_END


HELP_TEXT = (
    "Я ваш личный ассистент на сервере (связан с вашим Todoist).\n"
    "Главное меню: /menu. Отмена всех незавершённых действий: /cancel.\n\n"
    "Можно просто писать по-человечески:\n"
    "• «Завтра в 15:00 позвонить Степанову по межеванию» — покажу, что собираюсь создать, и сделаю после нажатия кнопки «Создать».\n"
    "• «План» или /today — обзор просроченных и сегодняшних задач с кнопками «Подробнее».\n"
    "• /focus — три главные задачи на сегодня без обращения к ИИ.\n"
    "• /calendar — календарь iCloud на сегодня; кнопки — завтра и 7 дней. «Добавь встречу завтра в 14:00 на час» — событие в «Ассистент» после подтверждения; перенос и удаление — кнопками рядом с событием.\n"
    "• /birthdays — дни рождения контактов iCloud на 30 дней; можно /birthdays 7 или /birthdays 90. Только чтение контактов.\n"
    "• /mail — Яндекс Почта; /mail_review — быстрый разбор важного; /mail_rules — правила отправителей; /mail_followups — контроль ответов и сроков; /mail_check — новые; /mail_find запрос — архив и вложения. Бот готовит черновики, но никогда не отправляет письма.\n"
    "• /done — список сегодняшних и просроченных задач для закрытия.\n"
    "• «Закрой задачу …» или «Выполнено: …» — поиск по всем проектам, затем выбор и подтверждение.\n"
    "• /find запрос или «Найди задачу …» — поиск по названиям, проектам, меткам, описаниям и комментариям. В карточке доступны перенос, приоритет и комментарий.\n"
    "• Голосовое сообщение — распознаю на VPS, покажу текст и выполню только после кнопки.\n"
    "• /batch — собрать серию сообщений, затем подготовить одну общую или отдельные задачи; /batch_done — закончить ввод.\n"
    "• В карточке задачи кнопка «Напоминание» задаёт отдельный интервал: 15 минут, 1 час, 2 часа или 1 день; срок задачи не меняется.\n"
    "• /ufc — ближайшие турниры UFC; кнопка «Следить» в турнире включает напоминания и отслеживание отмен боёв, остальное фоном раз в сутки.\n"
    "• /settings — напоминания, общие дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы. Расписание почтового дайджеста настраивается отдельно: /mail → «Настройки дайджеста».\n"
    "• /status — проверка связей и сервера; /version — версии; /backup — память и настройки в Telegram; /backup full — также рабочие файлы.\n"
    "• /inbox — что сейчас лежит во Входящих.\n"
    "• /inbox_sort — предложить разбор Входящих по вашим правилам.\n"
    "• /review — недельный обзор прямо сейчас (просрочено, без дат, ждём ответа, с комментариями).\n"
    "• /comments или фраза «комментарии» — читает комментарии из Todoist, кнопкой под ними можно разобрать поручения.\n"
    "• /cmt_scan (или /cmt_scan all) — разобрать поручения из комментариев за 7 дней.\n"
    "• Свод добычи: /svod — статус базы; пришлите рабочую книгу .xlsx, а потом просто пересылайте повестки ЦКР (.docx или текстом).\n"
    "• Память на VPS: «Запомни для свода: …», «Память: вопрос», /mem — подробности.\n"
    "• /svod_files — скачать текущую книгу и реестр с сервера; /connect_kimi — приватный файл подключения для Kimi.\n"
    "• Свод по ЗУ: /zu: статус файлов и финплана на сервере, /zu_files: скачать финплан, «Запомни для ЗУ: …» и «Память ЗУ: вопрос» для отдельной памяти ЗУ.\n\n"
    "Автоматически по времени Новокузнецка:\n"
    "• Каждый день в 19:00 — предложу разбор Inbox (применяется только после кнопки «Применить»).\n"
    "• По понедельникам в 08:43 — пришлю недельный обзор (только предложения, без самовольных изменений).\n\n"
    "Я никогда не удаляю и не закрываю ваши задачи самостоятельно и отвечаю только вам."
)


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    from_id = (msg.get("from") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if from_id != OWNER_ID:
        if from_id:
            print(f"Ignored message from non-owner ID {from_id}", flush=True)
        return
    if msg.get("voice") or msg.get("audio"):
        try:
            handle_voice_input(chat_id, msg.get("voice") or msg.get("audio"))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка обработки голосового: {str(e)[:200]}")
        return
    if msg.get("document"):
        try:
            cap_doc = msg.get("caption") or ""
            # ZU_TG_UPLOAD_V1: файлы с подписью «ЗУ …» идут в контур ЗУ, остальные как раньше в свод добычи.
            if zu_tg_upload.is_zu_caption(cap_doc):
                handle_zu_document_tg(chat_id, msg["document"], cap_doc)
            else:
                handle_svod_document(chat_id, msg["document"], cap_doc)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка обработки файла: {str(e)[:200]}")
        return
    if not text:
        return
    if text.startswith("/"):
        cmd = text.split()[0].split("@")[0].lower()
        if cmd in ("/mem", "/mem_add", "/mem_find", "/mem_list", "/mem_backup"):
            _handle_memory_command(chat_id, cmd, text)
            return
        if cmd == "/svod":
            send_msg(chat_id, svod_status_text())
            return
        if cmd == "/start":
            send_main_menu(chat_id, welcome=True)
        elif cmd == "/menu":
            send_main_menu(chat_id)
        elif cmd == "/help":
            send_msg(chat_id, HELP_TEXT)
        elif cmd == "/cancel":
            cancel_all_pending(chat_id)
        elif cmd == "/batch":
            start_batch_capture(chat_id)
        elif cmd == "/batch_done":
            show_batch_choices(chat_id)
        elif cmd in ("/settings", "/notify"):
            show_bot_settings(chat_id)
        elif cmd == "/quiet":
            parts = text.split()
            if len(parts) == 3:
                set_quiet_hours(chat_id, parts[1], parts[2])
            else:
                send_msg(chat_id, "Укажите начало и конец, например: /quiet 22:30 07:30")
        elif cmd == "/status":
            send_msg(chat_id, "Проверяю связи и состояние сервера…")
            send_msg(chat_id, build_status_report(), buttons=None, parse_mode="HTML")
        elif cmd == "/version":
            send_msg(chat_id, build_version_report(), parse_mode="HTML")
        elif cmd == "/backup":
            parts = [part.lower() for part in text.split()[1:]]
            full = "full" in parts
            check_only = "check" in parts or "test" in parts
            try:
                if check_only:
                    checked = verify_backup_archive(create_backup_archive(full=full))
                    send_msg(chat_id, f"Проверка копии пройдена: файлов — {checked['files']}, архив цел, SQLite и настройки читаются. Ничего не восстанавливалось и не изменялось.")
                else:
                    send_backup_archive(chat_id, full=full)
            except Exception as e:
                traceback.print_exc()
                send_msg(chat_id, f"Не удалось создать или проверить копию: {safe_runtime_error(e)[:200]}")
        elif cmd == "/find":
            clear_pending_input()
            parts = text.split(maxsplit=1)
            if len(parts) > 1:
                handle_task_search(chat_id, parts[1])
            else:
                ask_search_input(chat_id)
        elif cmd == "/focus" or text.lower() == "главное на сегодня":
            send_focus_report(chat_id)
        elif cmd == "/done":
            send_today_report(chat_id, done_mode=True)
        elif cmd in ("/today", "/plan") or text.lower() in ("план", "сегодня", "задачи на сегодня"):
            send_today_report(chat_id)
        elif cmd == "/birthdays":
            try:
                parts = text.split(maxsplit=1)
                raw_days = parts[1].strip().lower() if len(parts) > 1 else "30"
                days = 366 if raw_days in ("all", "все", "год") else int(raw_days)
                if not 0 <= days <= 366:
                    raise ValueError
                send_birthdays(chat_id, days)
            except ValueError:
                send_msg(chat_id, "Укажите период от 0 до 366 дней, например: /birthdays 30")
            except calendar_bridge.CalendarError as e:
                send_msg(chat_id, "Дни рождения: " + str(e))
        elif cmd == "/calendar":
            try:
                parts = text.split(maxsplit=1)
                period = (parts[1].strip().lower() if len(parts) > 1 else "today")
                period = {"сегодня": "today", "завтра": "tomorrow", "неделя": "week"}.get(period, period)
                send_calendar_agenda(chat_id, period)
            except calendar_bridge.CalendarError as e:
                send_msg(chat_id, "Календарь: " + str(e))
        elif cmd == "/mail":
            send_mail_overview(chat_id)
        elif cmd == "/mail_review":
            send_mail_review(chat_id)
        elif cmd == "/mail_rules":
            send_mail_rules_overview(chat_id)
        elif cmd == "/mail_followups":
            send_mail_followups(chat_id)
        elif cmd == "/mail_digest":
            send_mail_digest(chat_id)
        elif cmd == "/mail_undo":
            try:
                message_db_id = int(text.split(maxsplit=1)[1])
                result = MAIL.undo_move(message_db_id)
                send_msg(chat_id, f"Письмо возвращено в папку «{result['destination']}».")
            except (IndexError, ValueError):
                send_msg(chat_id, "Используйте: /mail_undo ID_письма")
            except Exception as exc:
                send_msg(chat_id, "Отмена перемещения: " + safe_runtime_error(exc))
        elif cmd == "/mail_check":
            parts = text.split(maxsplit=1)
            try:
                recent = int(parts[1]) if len(parts) > 1 else 0
                if recent < 0 or recent > 10:
                    raise ValueError
                mail_run_check(chat_id, recent=recent)
            except ValueError:
                send_msg(chat_id, "Используйте /mail_check для новых писем или /mail_check N, где N — от 1 до 10 последних писем.")
            except Exception as exc:
                send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        elif cmd == "/mail_find":
            try:
                mail_run_search(chat_id, text.split(maxsplit=1)[1] if len(text.split(maxsplit=1)) > 1 else "")
            except Exception as exc:
                send_msg(chat_id, "Поиск почты: " + safe_runtime_error(exc))
        elif cmd == "/mail_reply":
            try:
                parts = text.split(maxsplit=2)
                if len(parts) < 2:
                    raise ValueError
                info = MAIL.create_draft(int(parts[1]), instructions=parts[2] if len(parts) > 2 else "")
                send_msg(chat_id, f"Черновик сохранён в папке «{info.get('folder', 'Черновики')}». Письмо НЕ отправлено. Получатель: {info.get('to')}")
            except ValueError:
                send_msg(chat_id, "Используйте: /mail_reply ID_письма пожелания к ответу")
            except Exception as exc:
                send_msg(chat_id, "Черновик: " + safe_runtime_error(exc))
        elif cmd == "/mail_log":
            actions = MAIL.store.actions(limit=20)
            lines = ["Последние действия почтового ассистента:"]
            for action in actions:
                lines.append(f"#{action['id']} · письмо {action['message_db_id']} · {action['action']} · {action['status']}\n{action['detail'][:180]}")
            send_msg(chat_id, "\n\n".join(lines) if len(lines) > 1 else "Журнал почтовых действий пока пуст.")
        elif cmd == "/ufc":
            send_ufc_list(chat_id)
        elif cmd == "/inbox":
            inbox_id = get_inbox_project_id()
            items = [t for t in get_all_tasks() if t.get("project_id") == inbox_id]
            names = project_names_map()
            if not items:
                send_msg(chat_id, "Inbox пуст — порядок!")
            else:
                lines = [f"Во Входящих задач: {len(items)}"]
                lines.extend(format_task_line(t, names) for t in items[:40])
                send_msg(chat_id, "\n".join(lines))
        elif cmd == "/comments":
            send_comments_with_button(chat_id, build_comments_report(""))
        elif cmd == "/cmt_scan":
            include_all = len(text.split()) > 1 and text.split()[1].lower() in ("all", "все")
            send_msg(chat_id, "Читаю свежие комментарии и готовлю предложения…")
            head, props = prepare_comment_proposals(include_all=include_all)
            send_msg(chat_id, head)
            for pr in props:
                pid = uuid.uuid4().hex[:8]
                pend = load_json(PENDING_FILE, {})
                pend[pid] = {"kind": "cmt_action", "item": pr, "ts": time.time()}
                save_json(PENDING_FILE, pend)
                send_buttons(chat_id, format_cmt_proposal(pr),
                             [[("✅ Выполнить", f"cok:{pid}"), ("❌ Пропустить", f"cno:{pid}")]])
        elif cmd == "/inbox_sort":
            res, err = build_inbox_plan()
            if err:
                send_msg(chat_id, err)
            else:
                lines, pid = res
                send_buttons(chat_id, "\n".join(lines),
                             [[("✅ Применить разбор", f"apply:{pid}"), ("❌ Отмена", f"no:{pid}")]])
        elif cmd == "/review":
            send_msg(chat_id, "Собираю обзор и читаю комментарии — пришлю через минуту…")
            send_msg(chat_id, build_weekly_review())
        elif cmd == "/zu":
            send_msg(chat_id, ZU_WS.status_text())
            return
        elif cmd == "/zu_files":
            send_zu_files(chat_id, send_all=(text.split(maxsplit=1)[1].strip().lower() == "all" if len(text.split(maxsplit=1)) > 1 else False))
            return
        elif cmd == "/svod_files":
            send_svod_files(chat_id)
        elif cmd == "/connect_kimi":
            send_kimi_connection_file(chat_id)
        elif cmd == "/svod_app_key":
            if SVOD_APP_KEY:
                send_msg(chat_id, "Ключ только для чтения книги приложением (не ключ памяти и не AGENT_KEY):\n\n" + SVOD_APP_KEY + "\n\nВведите его в настройках автообновления приложения. Никому не пересылайте.")
            else:
                send_msg(chat_id, "Ключ приложения ещё не настроен на сервере.")
        else:
            send_msg(chat_id, HELP_TEXT)
        return

    # Ожидаемый ввод для поиска, даты или комментария
    if handle_pending_task_input(chat_id, text):
        return

    if add_batch_message(chat_id, text, msg.get("message_id")):
        return

    # Быстрые русские команды без обращения к ИИ
    if _handle_natural_memory(chat_id, text):
        return
    low = text.lower()
    if low == "главное на сегодня":
        send_focus_report(chat_id)
        return
    if low in ("план", "сегодня", "на сегодня", "задачи на сегодня"):
        send_today_report(chat_id)
        return
    if low in ("обзор", "недельный обзор"):
        send_msg(chat_id, build_weekly_review())
        return
    is_fwd = bool(msg.get("forward_origin") or msg.get("forward_from") or msg.get("forward_from_chat"))
    if low.startswith("повестка") or (is_fwd and ("недропользователь" in low or "повестк" in low)):
        handle_svod_forwarded_text(chat_id, text)
        return
    if low in ("комментарии", "комменты", "что в комментариях", "последние комментарии"):
        send_comments_with_button(chat_id, build_comments_report(""))
        return
    if "комментар" in low or "комменты" in low:
        send_comments_with_button(chat_id, build_comments_report(text))
        return

    search_match = re.match(r"^(?:найди|найти|поиск)\s+(?:задачу|задачи)\s+(.+)$", text, flags=re.I | re.S)
    if search_match:
        handle_task_search(chat_id, search_match.group(1))
        return

    close_query = parse_close_request(text)
    if close_query is not None:
        handle_close_request(chat_id, close_query)
        return

    if handle_natural_mail(chat_id, text):
        return

    try:
        if handle_natural_calendar(chat_id, text):
            return
    except calendar_bridge.CalendarError as e:
        send_msg(chat_id, "Календарь: " + str(e))
        return

    try:
        norm, info = build_task_preview(text)
        if isinstance(norm, dict) and norm.get("action") == "read_comments":
            send_comments_with_button(chat_id, build_comments_report(norm.get("hint", "")))
            return
        if isinstance(norm, dict) and norm.get("action") == "today_plan":
            send_today_report(chat_id)
            return
        if norm is not None:
            show_create_task_confirmation(chat_id, norm)
        else:
            send_msg(chat_id, info or "Понял вас.")
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Не смог обработать запрос: {str(e)[:250]}\n\nПопробуйте команду /today или /inbox_sort.")


def handle_callback(cb):
    cb_id = cb.get("id")
    from_id = (cb.get("from") or {}).get("id")
    try:
        tg_call("answerCallbackQuery", {"callback_query_id": cb_id})
    except Exception:
        pass
    if from_id != OWNER_ID:
        return
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    mid = msg.get("message_id")

    # BOT_MAIL_PACK11_CALLBACKS
    if data == "mailcheck":
        try:
            mail_run_check(chat_id)
        except Exception as exc:
            send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        return
    if data == "mailrecent":
        try:
            mail_run_check(chat_id, recent=3)
        except Exception as exc:
            send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        return
    if data == "mailreplies":
        send_mail_list(chat_id, MAIL.list_messages(limit=20, reply_only=True), "Письма, требующие ответа", message_id=mid)
        return
    if data == "mailsearch":
        set_pending_input("mail_search")
        edit_buttons(chat_id, mid, "<b>Поиск по почте</b>\n\nНапишите фамилию, адрес, тему или фразу из письма. Поиск выполню и в локальной базе, и в архиве Яндекс Почты.", [[("Почта", "menu:mail")]], parse_mode="HTML")
        return
    if data.startswith("mailview:") or data.startswith("mailcard:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            if data.startswith("mailview:"):
                send_mail_message(chat_id, message_db_id, message_id=mid)
            else:
                send_mail_card(chat_id, message_db_id, message_id=mid)
        except Exception as exc:
            send_msg(chat_id, "Письмо: " + safe_runtime_error(exc))
        return
    if data.startswith("mailread:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            MAIL.mark_read(message_db_id)
            MAIL.store.mark_reviewed(message_db_id)
            edit_msg(chat_id, mid, f"Письмо #{message_db_id} отмечено прочитанным. Окончательное удаление и отправка не выполнялись.")
        except Exception as exc:
            send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        return
    if data.startswith("mailarchive:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            mail_archive_with_feedback(chat_id, mid, message_db_id)
        except Exception as exc:
            send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        return
    if data.startswith("maildraft:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            set_pending_input("mail_draft", message_db_id=message_db_id)
            edit_buttons(chat_id, mid, f"<b>Черновик ответа на письмо #{message_db_id}</b>\n\nНапишите пожелания к ответу или «подготовь сам». Бот сохранит проект в «Черновиках» Яндекс Почты, но не отправит его.", [[("Отмена", f"mailcard:{message_db_id}")]], parse_mode="HTML")
        except Exception as exc:
            send_msg(chat_id, "Черновик: " + safe_runtime_error(exc))
        return
    if data.startswith("mailatt:"):
        try:
            _, message_raw, attachment_raw = data.split(":", 2)
            attachment = MAIL.store.attachment(int(message_raw), int(attachment_raw))
            real = os.path.realpath(attachment.get("path") or "")
            root = os.path.realpath(str(MAIL.store.attachments_dir))
            if not real or os.path.commonpath([root, real]) != root or not os.path.isfile(real):
                raise mail_assistant.MailNotFoundError("Файл вложения не сохранён на сервере.")
            with open(real, "rb") as handle:
                send_doc_file(chat_id, attachment["filename"], handle.read(), caption=f"Вложение из письма #{message_raw}")
        except Exception as exc:
            send_msg(chat_id, "Вложение: " + safe_runtime_error(exc))
        return

    # BOT_MAIL_PERSONAL_RULES_CALLBACKS
    if data == "mailrules":
        send_mail_rules_overview(chat_id, message_id=mid)
        return
    if data == "mailfollowups":
        send_mail_followups(chat_id, message_id=mid)
        return
    if data == "maildigest":
        send_mail_digest(chat_id)
        return
    if data == "maildigestsettings":
        show_mail_digest_settings(chat_id, message_id=mid)
        return
    if data == "maildigesttime":
        cycle_mail_digest_time(chat_id, mid)
        return
    if data.startswith("maildigestday:"):
        settings = bot_settings()
        day = int(data.split(":", 1)[1])
        if 0 <= day <= 6:
            days = set(settings.get("mail_digest_weekdays") or [])
            if day in days and len(days) > 1:
                days.remove(day)
            else:
                days.add(day)
            settings["mail_digest_weekdays"] = sorted(days)
            save_bot_settings(settings)
        show_mail_digest_settings(chat_id, message_id=mid)
        return
    if data == "mailreview":
        send_mail_review(chat_id, message_id=mid)
        return
    if data.startswith("mailmore:") or data.startswith("mailrulesender:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            if data.startswith("mailmore:"):
                send_mail_more(chat_id, message_db_id, message_id=mid)
            else:
                send_mail_sender_rule(chat_id, message_db_id, message_id=mid)
        except Exception as exc:
            send_msg(chat_id, "Почта: " + safe_runtime_error(exc))
        return
    if data.startswith("mailruleadd:") or data.startswith("mailruletasks:"):
        try:
            _, raw_id, raw_value = data.split(":", 2)
            message_db_id = int(raw_id)
            item = MAIL.store.get(message_db_id, include_body=False)
            current = MAIL.store.rule_for_sender(item.get("from_email"))
            if data.startswith("mailruleadd:"):
                mode = raw_value
                no_tasks = bool(current.get("no_tasks"))
            else:
                mode = current.get("mode") or "normal"
                no_tasks = bool(int(raw_value))
            rule = MAIL.store.save_rule(item.get("from_email"), mode=mode, no_tasks=no_tasks,
                                        category=current.get("category") or "")
            edit_buttons(chat_id, mid,
                         f"<b>Правило сохранено</b>\n{ux_escape(rule['match_value'])} · {ux_escape(rule['mode'])}" +
                         (" · без автоматических задач" if rule.get("no_tasks") else ""),
                         [[("Правила", "mailrules"), ("Письмо", f"mailcard:{message_db_id}")]], parse_mode="HTML")
        except Exception as exc:
            send_msg(chat_id, "Правило: " + safe_runtime_error(exc))
        return
    if data.startswith("mailruleofferdismiss:"):
        message_db_id = int(data.split(":", 1)[1])
        MAIL.store.record_feedback(message_db_id, "rule_dismissed")
        edit_msg(chat_id, mid, "Предложение отклонено. Постоянное правило не создано.")
        return
    if data.startswith("mailruledel:"):
        try:
            MAIL.store.delete_rule(int(data.split(":", 1)[1]))
            send_mail_rules_overview(chat_id, message_id=mid)
        except Exception as exc:
            send_msg(chat_id, "Правило: " + safe_runtime_error(exc))
        return
    if data.startswith("mailundo:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            result = MAIL.undo_move(message_db_id)
            edit_buttons(chat_id, mid, f"Письмо #{message_db_id} возвращено в папку «{ux_escape(result['destination'])}».",
                         [[("Письмо", f"mailcard:{message_db_id}"), ("Почта", "menu:mail")]], parse_mode="HTML")
        except Exception as exc:
            send_msg(chat_id, "Отмена перемещения: " + safe_runtime_error(exc))
        return
    if data.startswith("mailnottask:") or data.startswith("mailnotevent:"):
        try:
            kind = "not_task" if data.startswith("mailnottask:") else "not_event"
            message_db_id = int(data.split(":", 1)[1])
            item = MAIL.correct_analysis(message_db_id, kind)
            warning = ""
            refs = item.get("todoist_ids") if kind == "not_task" else item.get("calendar_uids")
            if refs:
                warning = "\nУже созданные объекты не удалялись и не закрывались автоматически."
            edit_buttons(chat_id, mid, "Исправление сохранено. Повторный разбор учтёт его." + warning,
                         [[("Письмо", f"mailcard:{message_db_id}"), ("Правило отправителя", f"mailrulesender:{message_db_id}")]])
        except Exception as exc:
            send_msg(chat_id, "Исправление: " + safe_runtime_error(exc))
        return
    if data.startswith("mailcategory:"):
        message_db_id = int(data.split(":", 1)[1])
        edit_buttons(chat_id, mid, "<b>Выберите правильную категорию</b>\nОна будет запомнена для этого отправителя.",
                     [[("Работа", f"mailcatset:{message_db_id}:work"), ("Личное", f"mailcatset:{message_db_id}:personal")],
                      [("Финансы", f"mailcatset:{message_db_id}:finance"), ("Рассылка", f"mailcatset:{message_db_id}:newsletter")],
                      [("Прочее", f"mailcatset:{message_db_id}:other")], [("Назад", f"mailmore:{message_db_id}")]], parse_mode="HTML")
        return
    if data.startswith("mailcatset:"):
        try:
            _, raw_id, category = data.split(":", 2)
            MAIL.correct_analysis(int(raw_id), "category", category)
            edit_buttons(chat_id, mid, "Категория исправлена и сохранена в правиле отправителя.",
                         [[("Письмо", f"mailcard:{raw_id}"), ("Правила", "mailrules")]])
        except Exception as exc:
            send_msg(chat_id, "Категория: " + safe_runtime_error(exc))
        return
    if data.startswith("mailbulksender:"):
        message_db_id = int(data.split(":", 1)[1])
        item = MAIL.store.get(message_db_id, include_body=False)
        edit_buttons(chat_id, mid,
                     f"Переместить до 20 последних писем от {ux_escape(item.get('from_email'))} в «Ассистент/Архив»? Удаления не будет.",
                     [[("Да, архивировать", f"mailbulkconfirm:{message_db_id}")], [("Отмена", f"mailmore:{message_db_id}")]], parse_mode="HTML")
        return
    if data.startswith("mailbulkconfirm:"):
        try:
            message_db_id = int(data.split(":", 1)[1])
            result = MAIL.archive_sender(message_db_id)
            edit_msg(chat_id, mid, f"Архивировано писем: {len(result['moved'])}. Ошибок: {len(result['errors'])}.")
        except Exception as exc:
            send_msg(chat_id, "Групповой архив: " + safe_runtime_error(exc))
        return
    if data.startswith("maildraftshort:") or data.startswith("maildraftfull:"):
        try:
            short = data.startswith("maildraftshort:")
            message_db_id = int(data.split(":", 1)[1])
            instructions = ("Подготовь очень короткий деловой ответ, только суть и следующий шаг." if short else
                            "Подготовь подробный деловой ответ, последовательно ответь на все вопросы письма.")
            info = MAIL.create_draft(message_db_id, instructions=instructions)
            edit_msg(chat_id, mid, f"Черновик сохранён в «{info.get('folder', 'Черновики')}». Письмо НЕ отправлено.")
        except Exception as exc:
            send_msg(chat_id, "Черновик: " + safe_runtime_error(exc))
        return
    if data.startswith("mailreviewkeep:") or data.startswith("mailreviewnext:") or data.startswith("mailreviewread:") or data.startswith("mailreviewarchive:") or data.startswith("mailreviewtask:"):
        try:
            action, raw_id = data.split(":", 1)
            message_db_id = int(raw_id)
            if action == "mailreviewkeep":
                MAIL.store.mark_reviewed(message_db_id)
            elif action == "mailreviewread":
                MAIL.mark_read(message_db_id)
                MAIL.store.mark_reviewed(message_db_id)
            elif action == "mailreviewarchive":
                MAIL.move_to(message_db_id, "Ассистент/Архив")
                MAIL.store.record_feedback(message_db_id, "archive")
                MAIL.store.mark_reviewed(message_db_id)
            elif action == "mailreviewtask":
                result = MAIL.create_pending_tasks(message_db_id)
                MAIL.store.mark_reviewed(message_db_id)
                send_msg(chat_id, f"Создано задач: {len(result['created'])}; уже существовали: {result['duplicates']}.")
            send_mail_review(chat_id, message_id=mid, current_id=message_db_id, advance=True)
        except Exception as exc:
            send_msg(chat_id, "Быстрый разбор: " + safe_runtime_error(exc))
        return
    if data.startswith("mailfollowdone:") or data.startswith("mailfollowsnooze:"):
        try:
            action, raw_id = data.split(":", 1)
            followup_id = int(raw_id)
            if action == "mailfollowdone":
                item = MAIL.store.get_followup(followup_id)
                MAIL.store.complete_followup(followup_id)
                extra = "\nСвязанные задачи Todoist не закрывались автоматически." if item.get("todoist_ids") else ""
                edit_msg(chat_id, mid, "Контроль переписки завершён." + extra)
            else:
                new_date = MAIL.store.snooze_followup(followup_id, days=1)
                edit_msg(chat_id, mid, "Контроль перенесён на " + new_date + ".")
        except Exception as exc:
            send_msg(chat_id, "Контроль срока: " + safe_runtime_error(exc))
        return

    # BOT_CALENDAR_PACK9_CALLBACKS
    if data.startswith("bdays:"):
        try:
            days = int(data.split(":", 1)[1])
            if days not in (0, 7, 30, 90):
                raise ValueError
            send_birthdays(chat_id, days, message_id=mid)
        except (ValueError, calendar_bridge.CalendarError) as e:
            edit_msg(chat_id, mid, "Дни рождения: " + str(e))
        return

    if data.startswith("calview:"):
        try:
            send_calendar_agenda(chat_id, data.split(":", 1)[1], message_id=mid)
        except calendar_bridge.CalendarError as e:
            edit_msg(chat_id, mid, "Календарь: " + str(e))
        return

    if data == "caladd":
        clear_pending_input()
        edit_buttons(chat_id, mid,
                     "<b>Новое событие</b>\n\nНапишите, например:\n«Добавь встречу с Петровым завтра в 14:00 на час».\n\nСначала покажу карточку; запись в iCloud — только после подтверждения.",
                     [[("Главное меню", "menu:home")]], parse_mode="HTML")
        return

    if data.startswith("calmove:"):
        event = calendar_get_ref(data.split(":", 1)[1])
        if not event:
            edit_msg(chat_id, mid, "Ссылка на событие устарела. Обновите календарь; ничего не изменено.")
            return
        set_pending_input("calendar_move", event=event)
        edit_buttons(chat_id, mid,
                     f"<b>Перенос: {ux_escape(event['title'])}</b>\n\nСейчас: {ux_escape(calendar_event_time_text(event))}\n\nНапишите новые дату и время, например: «завтра в 16:30».",
                     [[("Отмена", "calview:week")]], parse_mode="HTML")
        return

    if data.startswith("caldel:") and not data.startswith("caldelok:"):
        event = calendar_get_ref(data.split(":", 1)[1])
        if not event:
            edit_msg(chat_id, mid, "Ссылка на событие устарела. Обновите календарь; ничего не удалено.")
            return
        pid = uuid.uuid4().hex[:10]
        pend = load_json(PENDING_FILE, {})
        pend[pid] = {"kind": "calendar_delete", "event": event, "ts": time.time()}
        save_json(PENDING_FILE, pend)
        edit_buttons(chat_id, mid,
                     f"<b>Удалить событие из «Ассистента»?</b>\n\n<b>{ux_escape(event['title'])}</b>\n{ux_escape(calendar_event_time_text(event))}\n\nЭто действие нельзя отменить.",
                     [[("🗑 Удалить", f"caldelok:{pid}"), ("❌ Отмена", f"caldelno:{pid}")]], parse_mode="HTML")
        return

    if data.startswith("calok:") or data.startswith("calno:"):
        action, pid = data.split(":", 1)
        item = calendar_pop_confirmation(pid, "calendar_create")
        if not item:
            edit_msg(chat_id, mid, "Подтверждение устарело или уже обработано. Событие не создано повторно.")
            return
        if action == "calno":
            edit_msg(chat_id, mid, "Отменено — событие в iCloud не создано.")
            return
        try:
            created = CAL.create_event(item["event"], confirmed=True, request_id=item["request_id"])
            prefix = "ℹ️ Такое событие уже было создано" if created.get("duplicate") else "✅ Событие создано в iCloud"
            edit_msg(chat_id, mid, f"{prefix}:\n{created['title']}\n{calendar_event_time_text(created)}\nКалендарь: Ассистент")
        except calendar_bridge.CalendarError as e:
            send_msg(chat_id, "Не удалось создать событие: " + str(e))
        return

    if data.startswith("calmoveok:") or data.startswith("calmoveno:"):
        action, pid = data.split(":", 1)
        item = calendar_pop_confirmation(pid, "calendar_move_conf")
        if not item:
            edit_msg(chat_id, mid, "Подтверждение устарело или уже обработано. Событие не изменено.")
            return
        if action == "calmoveno":
            edit_msg(chat_id, mid, "Перенос отменён — событие осталось на прежнем времени.")
            return
        try:
            event = item["event"]
            moved = CAL.move_event(event["uid"], item["new_start"], item["new_end"], confirmed=True, expected_start=event["start"])
            edit_msg(chat_id, mid, f"✅ Событие перенесено:\n{moved['title']}\n{calendar_event_time_text(moved)}")
        except calendar_bridge.CalendarError as e:
            send_msg(chat_id, "Не удалось перенести событие: " + str(e))
        return

    if data.startswith("caldelok:") or data.startswith("caldelno:"):
        action, pid = data.split(":", 1)
        item = calendar_pop_confirmation(pid, "calendar_delete")
        if not item:
            edit_msg(chat_id, mid, "Подтверждение устарело или уже обработано. Событие не удалено.")
            return
        if action == "caldelno":
            edit_msg(chat_id, mid, "Удаление отменено — событие сохранено.")
            return
        try:
            event = item["event"]
            deleted = CAL.delete_event(event["uid"], confirmed=True, expected_start=event["start"])
            edit_msg(chat_id, mid, f"✅ Событие удалено из «Ассистента»:\n{deleted['title']}")
        except calendar_bridge.CalendarError as e:
            send_msg(chat_id, "Не удалось удалить событие: " + str(e))
        return

    if data.startswith("cmtscan:"):
        include_all = data.endswith(":all") or data == "cmtscan:all"
        edit_msg(chat_id, mid, "Ищу свежие комментарии и готовлю предложения (первый раз может занять до 20–30 секунд)…")
        try:
            head, props = prepare_comment_proposals(include_all=include_all)
            send_msg(chat_id, head)
            for pr in props:
                pid = uuid.uuid4().hex[:8]
                pend = load_json(PENDING_FILE, {})
                pend[pid] = {"kind": "cmt_action", "item": pr, "ts": time.time()}
                save_json(PENDING_FILE, pend)
                send_buttons(chat_id, format_cmt_proposal(pr),
                             [[("✅ Выполнить", f"cok:{pid}"), ("❌ Пропустить", f"cno:{pid}")]])
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка при разборе комментариев: {str(e)[:200]}")
        return

    if data.startswith("svdbok:") or data.startswith("svdbno:"):
        act_b, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item:
            edit_msg(chat_id, mid, "Запрос уже обработан или устарел.")
            return
        if act_b == "svdbno":
            try:
                os.remove(item["path"])
            except Exception:
                pass
            edit_msg(chat_id, mid, "Отменено — рабочая книга свода на сервере не изменена.")
            return
        import shutil
        bdir = os.path.join(DATA_DIR, "svod_backups")
        os.makedirs(bdir, exist_ok=True)
        if os.path.exists(SVOD_MASTER):
            shutil.copy2(SVOD_MASTER, os.path.join(bdir, f"master_before_replace_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"))
        shutil.move(item["path"], SVOD_MASTER)
        edit_msg(chat_id, mid, f"✅ База свода на сервере заменена на присланную книгу ({item['cnt']} проектов). Прежняя версия в резервной копии.")
        return

    if data.startswith("svdok:") or data.startswith("svdno:"):
        act_s, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or time.time() - item.get("ts", 0) > 86400:
            edit_msg(chat_id, mid, "Кнопка устарела или запрос уже обработан. Перешлите повестку ещё раз.")
            return
        if act_s == "svdno":
            edit_msg(chat_id, mid, "Отменено — в книгу свода ничего не записано.")
            return
        edit_msg(chat_id, mid, "Вношу повестку в рабочую книгу свода…")
        try:
            fbytes, rbytes, summary = svod_crc.apply_plan(SVOD_MASTER, item["plan"])
            if rbytes:
                SVOD_WS.save_reestr_bytes(rbytes)
            remember_svod_event(summary + " Реестр и рабочая книга на VPS обновлены одновременно.", f"Повестка внесена ботом ({item['plan']['date_dmy']})")
            dmy = item["plan"]["date_dmy"].replace(".", "_")
            out_name = f"Svod_dobychi_2026_povestka_{dmy}.xlsx"
            send_msg(chat_id, summary)
            send_doc_file(chat_id, out_name, fbytes, caption=f"Обновлённый свод после повестки от {item['plan']['date_dmy']}")
            if rbytes:
                rname = f"Reestr_proektov_CKR_2026_{dmy}.xlsx"
                send_doc_file(chat_id, rname, rbytes, caption="Реестр проектов ЦКР — пересобран автоматически из обновлённой книги")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка записи в книгу: {str(e)[:250]} (прежняя книга на сервере сохранена).")
        return

    if data.startswith("cok:") or data.startswith("cno:"):
        action_cb, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or time.time() - item.get("ts", 0) > 86400:
            edit_msg(chat_id, mid, "Эта кнопка уже неактивна.")
            return
        if action_cb == "cno":
            edit_msg(chat_id, mid, "Пропущено — задача не изменена.\n\n" + format_cmt_proposal(item["item"]).replace("\n\nВыполнить?", ""))
            return
        try:
            result = apply_cmt_action(item["item"])
            edit_msg(chat_id, mid, result + "\n\n(Было предложено: " + format_cmt_proposal(item["item"]).split("\n")[0] + ")")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка при выполнении предложения: {str(e)[:250]}")
        return
    if data.startswith("settoggle:"):
        key = data.split(":", 1)[1]
        if key in DEFAULT_BOT_SETTINGS and isinstance(DEFAULT_BOT_SETTINGS[key], bool):
            current = bot_settings()
            current[key] = not current.get(key)
            save_bot_settings(current)
        if key.startswith("mail_digest_"):
            show_mail_digest_settings(chat_id, message_id=mid)
        else:
            show_bot_settings(chat_id, message_id=mid)
        return

    if data == "setquiet":
        cycle_quiet_hours(chat_id, mid)
        return

    if data == "backupnow":
        try:
            send_backup_archive(chat_id, full=False)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось создать копию: {str(e)[:200]}")
        return

    if data.startswith("remsnooze:"):
        try:
            task = fresh_open_task(data.split(":", 1)[1])
            state = load_json(STATE_FILE, {})
            key = reminder_key(task)
            snoozes = state.setdefault("reminder_snoozes", {})
            snoozes[key] = now_nsk().timestamp() + 3600
            state.setdefault("reminded_tasks", {}).pop(key, None)
            save_json(STATE_FILE, state)
            edit_msg(chat_id, mid, "Напомню об этой задаче через час. Срок в Todoist не изменён.")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось отложить уведомление: {str(e)[:200]}")
        return

    if data.startswith("voiceok:") or data.startswith("voiceno:") or data.startswith("voiceedit:"):
        voice_action, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") != "voice_text" or time.time() - item.get("ts", 0) > VOICE_PREVIEW_TTL:
            edit_msg(chat_id, mid, "Распознанный текст устарел или уже обработан. Ничего не выполнено.")
            return
        if voice_action == "voiceno":
            edit_msg(chat_id, mid, "Голосовое сообщение отменено — ничего не выполнено.")
            return
        if voice_action == "voiceedit":
            set_pending_input("voice_edit")
            edit_buttons(chat_id, mid, "Напишите исправленный текст. Я снова покажу его перед выполнением.", [[("Главное меню", "menu:home")]])
            return
        edit_msg(chat_id, mid, "Текст подтверждён. Передаю его обычному обработчику команд…")
        handle_message({"from": {"id": OWNER_ID}, "chat": {"id": chat_id}, "text": item["text"]})
        return

    if data == "batchfinish":
        show_batch_choices(chat_id, message_id=mid)
        return

    if data == "batchcancel":
        clear_batch_capture()
        edit_msg(chat_id, mid, "Серия сообщений отменена — задачи не созданы.")
        return

    if data in ("batchone", "batchmany"):
        batch = get_batch_capture()
        messages = list(batch.get("messages", [])) if batch else []
        if not messages:
            edit_msg(chat_id, mid, "Серия пуста или устарела — задачи не созданы.")
            return
        clear_batch_capture()
        edit_msg(chat_id, mid, "Готовлю предварительный список задач…")
        try:
            if data == "batchone":
                process_batch_one(chat_id, messages)
            else:
                prepare_batch_many_confirmation(chat_id, build_batch_many_tasks(messages))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось разобрать серию: {str(e)[:250]}\nЗадачи не созданы. Можно повторить /batch.")
        return

    if data.startswith("batchok:") or data.startswith("batchno:"):
        batch_action, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") != "batch_create" or time.time() - item.get("ts", 0) > 86400:
            edit_msg(chat_id, mid, "Этот список задач уже обработан или устарел.")
            return
        if batch_action == "batchno":
            edit_msg(chat_id, mid, "Отменено — задачи из серии не созданы.")
            return
        created, failed = 0, 0
        for task in item.get("tasks", []):
            try:
                create_todoist_task(task)
                created += 1
            except Exception:
                failed += 1
                traceback.print_exc()
        edit_msg(chat_id, mid, f"✅ Создано задач: {created}" + (f", ошибок: {failed}. Проверьте список перед повтором." if failed else "") + ".")
        return

    if data.startswith("trem:"):
        try:
            show_reminder_menu(chat_id, data.split(":", 1)[1], mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть настройку напоминания: {str(e)[:200]}")
        return

    if data.startswith("tremset:"):
        try:
            _, task_id, minutes_raw = data.split(":", 2)
            notice = set_task_reminder_offset(task_id, int(minutes_raw))
            send_task_details(chat_id, task_id, message_id=mid, notice=ux_escape(notice))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось настроить напоминание: {str(e)[:200]}")
        return

    if data.startswith("tdet:"):
        try:
            send_task_details(chat_id, data.split(":", 1)[1])
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть задачу: {str(e)[:200]}")
        return

    if data.startswith("tcard:"):
        task_id = data.split(":", 1)[1]
        clear_pending_input()
        cancel_task_confirmations(task_id)
        try:
            send_task_details(chat_id, task_id, message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть задачу: {str(e)[:200]}")
        return

    if data.startswith("tdue:"):
        try:
            show_due_menu(chat_id, data.split(":", 1)[1], mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть перенос срока: {str(e)[:200]}")
        return

    if data.startswith("tpre:"):
        try:
            _, task_id, choice = data.split(":", 2)
            if choice == "custom":
                set_pending_input("due_custom", task_id=task_id)
                edit_buttons(
                    chat_id, mid,
                    "<b>Новая дата</b>\n\nНапишите: «28.12.2026», «завтра» или «в понедельник». Перед изменением будет подтверждение.",
                    [[("Отмена", f"tcard:{task_id}")]], parse_mode="HTML",
                )
            else:
                dates = {
                    "today": today_str(),
                    "tomorrow": (now_nsk() + timedelta(days=1)).strftime("%Y-%m-%d"),
                    "monday": next_monday_str(now_nsk()),
                }
                prepare_due_confirmation(chat_id, task_id, dates[choice], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось выбрать дату: {str(e)[:200]}")
        return

    if data.startswith("tprio:"):
        try:
            show_priority_menu(chat_id, data.split(":", 1)[1], mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть приоритеты: {str(e)[:200]}")
        return

    if data.startswith("tprset:"):
        try:
            _, task_id, priority_raw = data.split(":", 2)
            notice = apply_task_priority(task_id, int(priority_raw))
            send_task_details(chat_id, task_id, message_id=mid, notice=ux_escape(notice))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось изменить приоритет: {str(e)[:200]}")
        return

    if data.startswith("tcmt:"):
        try:
            ask_comment_input(chat_id, data.split(":", 1)[1], mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось начать комментарий: {str(e)[:200]}")
        return

    if data.startswith("findp:"):
        try:
            _, search_id, page_raw = data.split(":", 2)
            show_search_page(chat_id, search_id, page=int(page_raw), message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть страницу поиска: {str(e)[:200]}")
        return

    if data.startswith("tapply:"):
        pid = data.split(":", 1)[1]
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") not in ("task_due_conf", "task_comment_conf") or time.time() - item.get("ts", 0) > TASK_ACTION_TTL:
            edit_msg(chat_id, mid, "Это подтверждение уже неактивно или устарело. Задача не изменена.")
            return
        try:
            if item["kind"] == "task_due_conf":
                notice = apply_task_due(item["task_id"], item["due_date"])
            else:
                notice = apply_task_comment(item["task_id"], item["content"])
            send_task_details(chat_id, item["task_id"], message_id=mid, notice=ux_escape(notice))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось применить изменение: {str(e)[:250]}")
        return

    if data.startswith("tdp:"):
        try:
            _, mode, page_raw = data.split(":", 2)
            show_today_page(chat_id, done_mode=(mode == "d"), page=int(page_raw), message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть страницу: {str(e)[:200]}")
        return

    if data == "ufc:refresh":
        try:
            ufc_refresh(chat_id, message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось обновить расписание: {str(e)[:200]}")
        return

    if data == "ufc:back":
        send_ufc_list(chat_id, message_id=mid)
        return

    if data.startswith("ufcsub:"):
        try:
            ufc_subscribe(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось оформить подписку: {str(e)[:200]}")
        return

    if data.startswith("ufcunsub:"):
        try:
            ufc_unsubscribe(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось отменить подписку: {str(e)[:200]}")
        return

    if data.startswith("ufccard:"):
        try:
            ufc_show_card(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось развернуть кард: {str(e)[:200]}")
        return

    if data.startswith("ufcdet:"):
        try:
            send_ufc_details(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть турнир: {str(e)[:200]}")
        return

    if data.startswith("menu:"):
        action = data.split(":", 1)[1]
        try:
            if action == "home":
                edit_main_menu(chat_id, mid)
            elif action == "today":
                show_today_page(chat_id, message_id=mid)
            elif action == "tasks":
                edit_buttons(chat_id, mid, "<b>Задачи</b>\n\nВыберите раздел.", TASKS_MENU_ROWS, parse_mode="HTML")
            elif action == "more":
                edit_buttons(chat_id, mid, "<b>Дополнительные разделы</b>", MORE_MENU_ROWS, parse_mode="HTML")
            elif action == "focus":
                send_focus_report(chat_id, message_id=mid)
            elif action == "calendar":
                send_calendar_agenda(chat_id, "today", message_id=mid)
            elif action == "birthdays":
                send_birthdays(chat_id, 30, message_id=mid)
            elif action == "mail":
                send_mail_overview(chat_id, message_id=mid)
            elif action == "batch":
                start_batch_capture(chat_id, message_id=mid)
            elif action == "settings":
                show_bot_settings(chat_id, message_id=mid)
            elif action == "ufc":
                send_ufc_list(chat_id, message_id=mid)
            elif action == "find":
                ask_search_input(chat_id, message_id=mid)
            elif action == "done":
                show_today_page(chat_id, done_mode=True, message_id=mid)
            elif action == "add":
                edit_buttons(
                    chat_id, mid,
                    "<b>Новая задача</b>\n\nНапишите её обычным сообщением. Например:\n«Завтра в 14:00 позвонить Никитину по договору».\n\nДо кнопки подтверждения ничего не создам.",
                    [[("Главное меню", "menu:home")]], parse_mode="HTML",
                )
            elif action == "comments":
                send_comments_with_button(chat_id, build_comments_report(""))
            elif action == "svod":
                send_msg(chat_id, svod_status_text())
            elif action == "memory":
                _handle_memory_command(chat_id, "/mem", "/mem")
            elif action == "help":
                send_msg(chat_id, HELP_TEXT)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось выполнить действие меню: {str(e)[:200]}")
        return

    if data == "dcancel":
        edit_msg(chat_id, mid, "Отменено — ни одна задача не закрыта.")
        return

    if data.startswith("dask:"):
        task_id = data.split(":", 1)[1]
        try:
            send_close_confirmation(chat_id, task_id)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть подтверждение: {str(e)[:250]}")
        return

    if data.startswith("dok:") or data.startswith("dno:"):
        close_action, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") != "close_task_conf" or time.time() - item.get("ts", 0) > CLOSE_CONFIRM_TTL:
            edit_msg(chat_id, mid, "Это подтверждение уже неактивно или устарело. Задача не изменена.")
            return
        if close_action == "dno":
            edit_msg(chat_id, mid, f"Отменено — задача «{item.get('content', '')}» осталась открытой.")
            return
        try:
            # apply_cmt_action повторно получает задачу и применяет все защиты перед /close.
            result = apply_cmt_action({"action": "close_task", "task_id": item["task_id"]})
            edit_msg(chat_id, mid, result)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка закрытия: {str(e)[:250]}\nПроверьте задачу в Todoist перед повторной попыткой.")
        return

    parts = data.split(":", 1)
    if len(parts) != 2:
        return
    action, pid = parts

    pend = load_json(PENDING_FILE, {})
    item = pend.pop(pid, None)  # извлекаем сразу, чтобы повторный нажатие не выполнило дважды
    if item:
        save_json(PENDING_FILE, pend)

    if not item or time.time() - item.get("ts", 0) > 86400:
        edit_msg(chat_id, mid, "Эта кнопка уже неактивна (запрос выполнен, отменён или устарел).")
        return
    if action == "no":
        edit_msg(chat_id, mid, "Отменено — ничего не изменено.")
        return
    try:
        if item["kind"] == "create_task" and action == "ok":
            create_todoist_task(item["task"])
            edit_msg(chat_id, mid, f"✅ Задача создана в Todoist:\n{item['task']['content']} ({item['task']['project_name']})")
        elif item["kind"] == "inbox_plan" and action == "apply":
            edit_msg(chat_id, mid, "Применяю разбор Inbox…")
            send_msg(chat_id, apply_inbox_plan(item["plan"]))
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Ошибка при выполнении: {str(e)[:250]}")


# -------------------- Фоновые потоки: бот и расписание --------------------

def bot_loop():
    offset = 0
    print("Telegram bot polling started", flush=True)
    while True:
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                params={"offset": offset, "timeout": 25, "allowed_updates": json.dumps(["message", "callback_query"])},
                timeout=35,
            )
            data = r.json()
            if not data.get("ok"):
                print(f"getUpdates not ok: {data}", flush=True)
                record_runtime("telegram", data)
                time.sleep(5)
                continue
            record_runtime("telegram")
            for upd in data.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                try:
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                except Exception as exc:
                    record_runtime("telegram_handler", exc)
                    traceback.print_exc()
        except Exception as e:
            record_runtime("telegram", e)
            print(f"bot_loop error: {safe_runtime_error(e)}", flush=True)
            time.sleep(5)

def scheduler_loop():
    print("Scheduler started (MSK-NSK UTC+7)", flush=True)
    while True:
        try:
            now = now_nsk()
            state = load_json(STATE_FILE, {})
            stamp_day = now.strftime("%Y-%m-%d")
            hm = now.strftime("%H:%M")
            if hm >= "19:00" and hm <= "19:04" and state.get("last_inbox") != stamp_day:
                state["last_inbox"] = stamp_day
                save_json(STATE_FILE, state)
                res, err = build_inbox_plan()
                if err and not err.startswith("Входящие (Inbox) пусты"):
                    send_msg(OWNER_ID, err)
                elif res:
                    lines, pid = res
                    send_buttons(OWNER_ID, "⏰ 19:00 — плановый разбор Входящих:\n\n" + "\n".join(lines),
                                 [[("✅ Применить разбор", f"apply:{pid}"), ("❌ Отмена", f"no:{pid}")]])
            if now.weekday() == 0 and hm >= "08:43" and hm <= "08:47" and state.get("last_review") != stamp_day:
                state["last_review"] = stamp_day
                save_json(STATE_FILE, state)
                send_msg(OWNER_ID, "☀️ Понедельник 08:43 — недельный обзор:\n\n" + build_weekly_review())
            try:
                check_due_reminders(now)
            except Exception as exc:
                record_runtime("reminders", exc)
                traceback.print_exc()
            try:
                check_scheduled_operations(now)
            except Exception as exc:
                record_runtime("scheduled_jobs", exc)
                traceback.print_exc()
            try:
                check_ufc_updates(now)
            except Exception as exc:
                record_runtime("ufc_informer", exc)
                traceback.print_exc()
            record_runtime("scheduler")
        except Exception as exc:
            record_runtime("scheduler", exc)
            traceback.print_exc()
        time.sleep(30)

@asynccontextmanager
async def lifespan(app):
    seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed_svod.json")
    try:
        if os.path.exists(seed_path):
            with open(seed_path, "r", encoding="utf-8") as f:
                seed_items = json.load(f)
            added = MEMORY.seed_if_empty("svod", seed_items)
            if added:
                print(f"Memory seed: added {added} svod records", flush=True)
    except Exception:
        traceback.print_exc()
    # ZU_BRIDGE_V1_SEED
    try:
        seed_zu_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed_zu.json")
        if os.path.exists(seed_zu_path):
            with open(seed_zu_path, "r", encoding="utf-8") as f:
                seed_zu_items = json.load(f)
            added_zu = MEMORY.seed_if_empty("zu", seed_zu_items)
            if added_zu:
                print(f"Memory seed: added {added_zu} zu records", flush=True)
    except Exception:
        traceback.print_exc()
    if BOT_TOKEN and OWNER_ID:
        try:
            setup_bot_commands()
        except Exception:
            traceback.print_exc()
        threading.Thread(target=bot_loop, daemon=True).start()
        threading.Thread(target=scheduler_loop, daemon=True).start()
        threading.Thread(target=mail_loop, daemon=True).start()
    else:
        print("TELEGRAM_BOT_TOKEN or TELEGRAM_OWNER_ID missing — bot not started", flush=True)
    yield


app = FastAPI(lifespan=lifespan)


# BOT_MAIL_PACK11_API
class MailCheckApiRequest(BaseModel):
    recent: int = 0


class MailDraftApiRequest(BaseModel):
    instructions: str = ""
    body: str = ""


class MailMoveApiRequest(BaseModel):
    destination: str = "Ассистент/Архив"


class MailRuleApiRequest(BaseModel):
    match_value: str
    mode: str = "normal"
    no_tasks: bool = False
    category: str = ""


class MailCorrectionApiRequest(BaseModel):
    kind: str
    value: str = ""


class MailSnoozeApiRequest(BaseModel):
    days: int = 1


class MailBulkApiRequest(BaseModel):
    limit: int = 20


def mail_api_auth(value):
    if value != AGENT_KEY:
        raise HTTPException(status_code=401, detail="Bad API key")


def mail_api_item(item, full=False):
    result = dict(item)
    if not full:
        result.pop("body_text", None)
        result.pop("analysis_json", None)
    result.pop("refs", None)
    return result


@app.get("/mail/status")
def mail_status_api(x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    result = MAIL.status()
    if result.get("configured"):
        runtime = mail_runtime_component()
        result["runtime_ok"] = runtime["ok"]
        result["runtime_age"] = runtime["age"]
        result["runtime_stale_after"] = mail_stale_after()
    return result


@app.get("/mail/rules")
def mail_rules_api(x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return {"items": MAIL.store.list_rules()}


@app.post("/mail/rules")
def mail_rule_create_api(req: MailRuleApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.store.save_rule(req.match_value, mode=req.mode, no_tasks=req.no_tasks, category=req.category)


@app.delete("/mail/rules/{rule_id}")
def mail_rule_delete_api(rule_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    MAIL.store.delete_rule(rule_id)
    return {"ok": True}


@app.get("/mail/review")
def mail_review_api(x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    items = MAIL.store.review_queue(limit=100)
    return {"count": len(items), "items": [mail_api_item(x) for x in items]}


@app.get("/mail/followups")
def mail_followups_api(status: str = "open", due_only: bool = False, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return {"items": MAIL.store.followups(status=status, due_only=due_only, limit=100)}


@app.post("/mail/followups/{followup_id}/complete")
def mail_followup_complete_api(followup_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    MAIL.store.complete_followup(followup_id)
    return {"ok": True}


@app.post("/mail/followups/{followup_id}/snooze")
def mail_followup_snooze_api(followup_id: int, req: MailSnoozeApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return {"ok": True, "due_date": MAIL.store.snooze_followup(followup_id, days=req.days)}


@app.get("/mail/digest")
def mail_digest_api(days: int = 1, important_only: bool = False, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.digest(days=days, important_only=important_only)


@app.post("/mail/test")
def mail_test_api(x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.test_connection()


@app.post("/mail/check")
def mail_check_api(req: MailCheckApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    if req.recent < 0 or req.recent > 10:
        raise HTTPException(status_code=400, detail="recent должен быть от 0 до 10")
    return MAIL.ingest_recent(req.recent) if req.recent else MAIL.poll(force=True)


@app.get("/mail/search")
def mail_search_api(q: str, limit: int = 20, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    items = MAIL.smart_search(q, limit=limit)
    return {"query": q, "count": len(items), "items": [mail_api_item(x) for x in items]}


@app.get("/mail/messages")
def mail_messages_api(limit: int = 20, query: str = "", reply_only: bool = False, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    items = MAIL.list_messages(limit=limit, query=query, reply_only=reply_only)
    return {"count": len(items), "items": [mail_api_item(x) for x in items]}


@app.get("/mail/actions")
def mail_actions_api(limit: int = 50, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return {"items": MAIL.store.actions(limit=limit), "send_enabled": False}


@app.get("/mail/messages/{message_db_id}")
def mail_message_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return mail_api_item(MAIL.store.get(message_db_id), full=True)


@app.post("/mail/messages/{message_db_id}/reprocess")
def mail_reprocess_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return mail_api_item(MAIL.process_id(message_db_id), full=True)


@app.post("/mail/messages/{message_db_id}/review")
def mail_message_review_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    MAIL.store.mark_reviewed(message_db_id)
    return {"ok": True}


@app.post("/mail/messages/{message_db_id}/undo")
def mail_undo_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.undo_move(message_db_id)


@app.post("/mail/messages/{message_db_id}/correct")
def mail_correct_api(message_db_id: int, req: MailCorrectionApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return mail_api_item(MAIL.correct_analysis(message_db_id, req.kind, req.value), full=True)


@app.post("/mail/messages/{message_db_id}/tasks")
def mail_tasks_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.create_pending_tasks(message_db_id)


@app.post("/mail/messages/{message_db_id}/bulk-archive")
def mail_bulk_archive_api(message_db_id: int, req: MailBulkApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    return MAIL.archive_sender(message_db_id, limit=req.limit)


@app.post("/mail/messages/{message_db_id}/read")
def mail_read_api(message_db_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    result = MAIL.mark_read(message_db_id)
    MAIL.store.mark_reviewed(message_db_id)
    result["send_enabled"] = False
    return result


@app.post("/mail/messages/{message_db_id}/archive")
def mail_archive_api(message_db_id: int, req: MailMoveApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    result = MAIL.move_to(message_db_id, req.destination)
    MAIL.store.mark_reviewed(message_db_id)
    if req.destination == "Ассистент/Архив":
        MAIL.store.record_feedback(message_db_id, "archive")
    return result


@app.post("/mail/messages/{message_db_id}/draft")
def mail_draft_api(message_db_id: int, req: MailDraftApiRequest, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    result = MAIL.create_draft(message_db_id, instructions=req.instructions, body=req.body or None)
    if isinstance(result, dict):
        result["sent"] = False
    return result


@app.get("/mail/messages/{message_db_id}/attachments/{attachment_id}")
def mail_attachment_api(message_db_id: int, attachment_id: int, x_api_key: str = Header(default="")):
    mail_api_auth(x_api_key)
    item = MAIL.store.attachment(message_db_id, attachment_id)
    real = os.path.realpath(item.get("path") or "")
    root = os.path.realpath(str(MAIL.store.attachments_dir))
    if not real or os.path.commonpath([root, real]) != root or not os.path.isfile(real):
        raise HTTPException(status_code=404, detail="Файл вложения не сохранён")
    return FileResponse(real, filename=item["filename"], media_type=item.get("mime") or "application/octet-stream")


@app.exception_handler(mail_assistant.MailError)
async def mail_error_handler(request: Request, exc: mail_assistant.MailError):
    status = int(getattr(exc, "status", 502))
    return JSONResponse(status_code=status, content={"detail": safe_runtime_error(exc)})


@app.exception_handler(calendar_bridge.CalendarError)
async def calendar_error_handler(request: Request, exc: calendar_bridge.CalendarError):
    return JSONResponse(status_code=getattr(exc, "status", 502), content={"detail": str(exc)})


@app.get("/health")
def health(deep: bool = False):
    payload = {"status": "ok", "mode": "telegram-todoist", "bot_enabled": bool(BOT_TOKEN and OWNER_ID), "release": BOT_RELEASE}
    if deep:
        runtime = runtime_health()
        payload["runtime"] = runtime
        if not runtime["ok"]:
            payload["status"] = "degraded"
            raise HTTPException(status_code=503, detail=payload)
    return payload

@app.post("/agent")
def agent_endpoint(q: Question, x_api_key: str = Header(default="")):
    if x_api_key != AGENT_KEY:
        raise HTTPException(status_code=401, detail="Bad API key")
    try:
        norm, info = build_task_preview(q.text)
        if isinstance(norm, dict) and norm.get("action") == "read_comments":
            return {"answer": build_comments_report(norm.get("hint", ""))}
        if isinstance(norm, dict) and norm.get("action") == "today_plan":
            return {"answer": build_today_report()}
        if norm is not None:
            return {"answer": format_task_preview(norm) + "\n(Создание через бота в Telegram после кнопки подтверждения.)"}
        return {"answer": info or ""}
    except Exception as e:
        return {"answer": f"Ошибка: {str(e)[:200]}"}


# -------------------- HTTP API внешней памяти (для будущих агентов) --------------------

class MemoryCreateRequest(BaseModel):
    project: str = "svod"
    content: str
    title: str = ""
    tags: str = ""
    source: str = "HTTP API"
    pinned: bool = False


class MemoryUpdateRequest(BaseModel):
    content: str | None = None
    title: str | None = None
    tags: str | None = None
    pinned: bool | None = None


class MemoryAskRequest(BaseModel):
    question: str
    project: str = "svod"


def check_memory_key(x_api_key):
    # Отдельный ключ не вводим: используем уже имеющийся AGENT_KEY.
    if AGENT_KEY in ("", "change-me") or x_api_key != AGENT_KEY:
        raise HTTPException(status_code=401, detail="Bad API key")


@app.get("/memory/status")
def memory_status_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return MEMORY.stats()


@app.get("/memory/search")
def memory_search_api(q: str = "", project: str = "svod", limit: int = 10, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    items = MEMORY.search(q, project=project, limit=limit)
    return {"items": items, "count": len(items)}


@app.get("/memory/items/{item_id}")
def memory_get_api(item_id: int, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    item = MEMORY.get(item_id)
    if not item or not item["active"]:
        raise HTTPException(status_code=404, detail="Memory item not found")
    return item


@app.post("/memory/items")
def memory_create_api(req: MemoryCreateRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        return MEMORY.add(req.project, req.content, req.title, req.tags, req.source, req.pinned)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/memory/items/{item_id}")
def memory_update_api(item_id: int, req: MemoryUpdateRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        return MEMORY.update(item_id, content=req.content, title=req.title, tags=req.tags, pinned=req.pinned)
    except KeyError:
        raise HTTPException(status_code=404, detail="Memory item not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/memory/items/{item_id}/archive")
def memory_archive_api(item_id: int, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        MEMORY.archive(item_id)
        return {"ok": True, "archived": item_id}
    except KeyError:
        raise HTTPException(status_code=404, detail="Memory item not found")


@app.post("/memory/ask")
def memory_ask_api(req: MemoryAskRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        answer, used = MEMORY.answer(req.question, project=req.project, kimi_chat=kimi_chat if MOONSHOT_KEY else None)
        return {"answer": answer, "used_ids": used}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Memory answer failed: {str(e)[:300]}")


@app.get("/memory/export", response_class=PlainTextResponse)
def memory_export_api(project: str = "", x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return MEMORY.export_markdown(project=project or None)


# -------------------- HTTP API iCloud Calendar для Kimi --------------------

class CalendarCreateApiRequest(BaseModel):
    title: str
    start: str
    end: str | None = None
    all_day: bool = False
    description: str = ""
    location: str = ""
    reminder_minutes: int | None = None
    confirmed: bool = False
    request_id: str = ""


class CalendarMoveApiRequest(BaseModel):
    start: str
    end: str | None = None
    expected_start: str = ""
    confirmed: bool = False


class CalendarDeleteApiRequest(BaseModel):
    expected_start: str = ""
    confirmed: bool = False


@app.get("/calendar/status")
def calendar_status_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return CAL.status()


@app.get("/calendar/events")
def calendar_events_api(start: str = "", end: str = "", days: int = 1, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    start_value = start or today_str()
    events = CAL.list_events(start_value, end or None, days=days)
    return {
        "events": events,
        "count": len(events),
        "start": start_value,
        "end": end or None,
        "timezone": calendar_bridge.LOCAL_TIMEZONE_NAME,
        "write_scope": "assistant_only",
    }


@app.post("/calendar/events")
def calendar_create_event_api(req: CalendarCreateApiRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    payload = req.dict(exclude={"confirmed", "request_id"})
    # None в reminder_minutes означает «без напоминания» только при all_day;
    # для обычного события применяем безопасный стандарт — за 15 минут.
    if not req.all_day and req.reminder_minutes is None:
        payload["reminder_minutes"] = calendar_bridge.DEFAULT_REMINDER_MINUTES
    return CAL.create_event(payload, confirmed=req.confirmed, request_id=req.request_id)


@app.post("/calendar/events/{uid}/move")
def calendar_move_event_api(uid: str, req: CalendarMoveApiRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return CAL.move_event(uid, req.start, req.end, confirmed=req.confirmed, expected_start=req.expected_start)


@app.post("/calendar/events/{uid}/delete")
def calendar_delete_event_api(uid: str, req: CalendarDeleteApiRequest, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return CAL.delete_event(uid, confirmed=req.confirmed, expected_start=req.expected_start)


# -------------------- Дни рождения iCloud Contacts для Kimi: только GET --------------------
@app.get("/contacts/status")
def contacts_status_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return BIRTHDAYS.status()


@app.get("/contacts/birthdays")
def contacts_birthdays_api(days: int = 30, force: bool = False, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    items = BIRTHDAYS.upcoming(days=days, force=force)
    return {"items": items, "count": len(items), "days": days, "read_only": True, "source": "iCloud Contacts"}


# -------------------- HTTP API рабочей книги и реестра на VPS --------------------

@app.get("/workspace/svod")
def workspace_info_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return SVOD_WS.info()


@app.get("/workspace/svod/master")
def workspace_master_download_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        data = SVOD_WS.master_bytes()
    except workspace_files.WorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return Response(content=data, media_type=workspace_files.XLSX_MIME, headers={
        "Content-Disposition": 'attachment; filename="svod_master.xlsx"',
        "X-File-SHA256": workspace_files.sha256_bytes(data),
    })


@app.get("/workspace/svod/reestr")
def workspace_reestr_download_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        data = SVOD_WS.reestr_bytes()
    except workspace_files.WorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Не удалось собрать реестр: {str(e)[:300]}")
    return Response(content=data, media_type=workspace_files.XLSX_MIME, headers={
        "Content-Disposition": 'attachment; filename="reestr_latest.xlsx"',
        "X-File-SHA256": workspace_files.sha256_bytes(data),
    })


@app.put("/workspace/svod/master")
async def workspace_master_upload_api(
    request: Request,
    x_api_key: str = Header(default=""),
    x_expected_sha256: str = Header(default=""),
    x_allow_fewer: str = Header(default=""),
    note: str = "",
):
    check_memory_key(x_api_key)
    data = await request.body()
    try:
        return SVOD_WS.replace_master(
            data=data,
            expected_sha256=x_expected_sha256.strip(),
            allow_fewer=x_allow_fewer.lower() in ("1", "true", "yes"),
            note=note[:1500],
            memory_add=MEMORY.add,
        )
    except workspace_files.WorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Обновление книги не завершено, старая версия сохранена: {str(e)[:300]}")



# -------------------- Канал ТОЛЬКО для чтения книги приложением --------------------
# Отдельный SVOD_APP_KEY не подходит для /memory/* и /workspace/*.
# CORS без cookies; авторизация — заголовком x-svod-app-key на устройстве пользователя.

def check_svod_app_key(x_svod_app_key):
    import hmac
    if not SVOD_APP_KEY or not x_svod_app_key or not hmac.compare_digest(x_svod_app_key, SVOD_APP_KEY):
        raise HTTPException(status_code=401, detail="Bad app sync key")


def app_cors_headers(info):
    master = info.get("master") or {}
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Svod-App-Key, If-None-Match",
        "Access-Control-Expose-Headers": "ETag, X-Svod-SHA256, X-Svod-Modified, X-Svod-Projects",
        "Cache-Control": "no-store",
        "ETag": '"' + (master.get("sha256") or "") + '"',
        "X-Svod-SHA256": master.get("sha256") or "",
        "X-Svod-Modified": master.get("modified_iso") or "",
        "X-Svod-Projects": str(info.get("projects") or ""),
    }


@app.options("/app-sync/svod.xlsx")
@app.options("/app-sync/status")
def app_sync_preflight():
    return Response(status_code=204, headers=app_cors_headers({"master": {}}))


@app.get("/app-sync/status")
def app_sync_status(if_none_match: str = Header(default=""), x_svod_app_key: str = Header(default="")):
    check_svod_app_key(x_svod_app_key)
    info = SVOD_WS.info()
    if not info.get("master"):
        raise HTTPException(status_code=404, detail="Рабочая книга ещё не сохранена")
    sha = info["master"]["sha256"]
    headers = app_cors_headers(info)
    if if_none_match and if_none_match.strip('" ') == sha:
        return Response(status_code=304, headers=headers)
    payload = {
        "sha256": sha,
        "modified_iso": info["master"]["modified_iso"],
        "size": info["master"]["size"],
        "projects": info["projects"],
        "valid": info["valid"],
    }
    return Response(content=json.dumps(payload, ensure_ascii=False), media_type="application/json", headers=headers)


@app.get("/app-sync/svod.xlsx")
def app_sync_book(if_none_match: str = Header(default=""), x_svod_app_key: str = Header(default="")):
    check_svod_app_key(x_svod_app_key)
    try:
        data = SVOD_WS.master_bytes()
    except workspace_files.WorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    info = SVOD_WS.info()
    sha = workspace_files.sha256_bytes(data)
    info["master"]["sha256"] = sha
    headers = app_cors_headers(info)
    if if_none_match and if_none_match.strip('" ') == sha:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=workspace_files.XLSX_MIME, headers=headers)


# Готовый набор данных JSON для мобильного приложения (кэш по sha256 книги).
_APP_DATA_MEMORY = {"sha": "", "payload": None}


def get_app_dataset_payload():
    info = SVOD_WS.info()
    master = info.get("master")
    if not master:
        raise HTTPException(status_code=404, detail="Рабочая книга ещё не сохранена")
    sha = master["sha256"]
    if _APP_DATA_MEMORY["sha"] == sha and _APP_DATA_MEMORY["payload"] is not None:
        return _APP_DATA_MEMORY["payload"]
    cache_path = os.path.join(DATA_DIR, "app_dataset_cache.json")
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("version") == sha and isinstance(cached.get("data"), dict):
                _APP_DATA_MEMORY.update({"sha": sha, "payload": cached})
                return cached
        except Exception:
            pass
    data = app_dataset.build_dataset(SVOD_WS.master_path, sha)
    payload = {
        "version": sha,
        "built": data["meta"]["built"],
        "modified_iso": master.get("modified_iso"),
        "projects": info.get("projects"),
        "data": data,
    }
    tmp = cache_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, cache_path)
    _APP_DATA_MEMORY.update({"sha": sha, "payload": payload})
    return payload


@app.get("/app-sync/data")
def app_sync_dataset(if_none_match: str = Header(default=""), x_svod_app_key: str = Header(default="")):
    check_svod_app_key(x_svod_app_key)
    payload = get_app_dataset_payload()
    version = payload["version"]
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Svod-App-Key, If-None-Match",
        "Access-Control-Expose-Headers": "ETag, X-Svod-SHA256",
        "Cache-Control": "no-store",
        "ETag": '"' + version + '"',
        "X-Svod-SHA256": version,
    }
    if if_none_match and if_none_match.strip('" ') == version:
        return Response(status_code=304, headers=headers)
    return Response(content=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    media_type="application/json", headers=headers)


@app.options("/app-sync/data")
def app_sync_data_preflight():
    return Response(status_code=204, headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Svod-App-Key, If-None-Match",
    })


# CORS также для ошибок 4xx/5xx на канале приложения (иначе браузер скрывает код ошибки как Failed to fetch).
@app.middleware("http")
async def app_sync_cors_errors_middleware(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/app-sync/"):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Svod-App-Key, If-None-Match"
        response.headers["Access-Control-Expose-Headers"] = "ETag, X-Svod-SHA256, X-Svod-Modified, X-Svod-Projects"
        response.headers["Cache-Control"] = "no-store"
    return response
# ZU_BRIDGE_V1_API
# -------------------- Контур «Свод по ЗУ»: файлы на VPS (отдельно от свода добычи) --------------------
from urllib.parse import quote as _zu_urlquote


@app.get("/workspace/zu")
def zu_workspace_info_api(x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    return ZU_WS.info()


@app.get("/workspace/zu/files/{key}")
def zu_workspace_download_api(key: str, x_api_key: str = Header(default="")):
    check_memory_key(x_api_key)
    try:
        data, meta = ZU_WS.file_bytes(key)
    except zu_workspace.ZuWorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    quoted = _zu_urlquote(meta["download_name"])
    headers = {
        "X-Zu-SHA256": meta["sha256"],
        "X-Zu-Key": meta["key"],
        "Cache-Control": "no-store",
        "Content-Disposition": f"attachment; filename=\"{meta['key']}.{meta['ext']}\"; filename*=UTF-8''{quoted}",
    }
    return Response(content=data, media_type=meta["media_type"], headers=headers)


@app.put("/workspace/zu/files/{key}")
async def zu_workspace_upload_api(
    key: str,
    request: Request,
    x_api_key: str = Header(default=""),
    x_expected_sha256: str = Header(default=""),
    note: str = "",
    recalc: str = "",
):
    check_memory_key(x_api_key)
    data = await request.body()
    recalc_flag = None
    if recalc.lower() in ("1", "true", "yes"):
        recalc_flag = True
    elif recalc.lower() in ("0", "false", "no"):
        recalc_flag = False
    try:
        return ZU_WS.replace_file(
            key=key,
            data=data,
            expected_sha256=x_expected_sha256.strip(),
            note=note[:1000],
            recalc=recalc_flag,
            memory_add=MEMORY.add,
        )
    except zu_workspace.ZuWorkspaceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Обновление файла ЗУ не завершено, прежняя версия сохранена: {str(e)[:300]}")


@app.get("/workspace/zu/finplan")
def zu_finplan_download_api(x_api_key: str = Header(default="")):
    return zu_workspace_download_api("finplan", x_api_key=x_api_key)


@app.put("/workspace/zu/finplan")
async def zu_finplan_upload_api(request: Request, x_api_key: str = Header(default=""), x_expected_sha256: str = Header(default=""), note: str = ""):
    return await zu_workspace_upload_api("finplan", request, x_api_key=x_api_key, x_expected_sha256=x_expected_sha256, note=note)


# ZU_BRIDGE_V1_TG_HELPERS
def send_zu_files(chat_id, send_all=False):
    sent = []
    for key in (["finplan"] if not send_all else list(zu_workspace.SLOTS.keys())):
        try:
            data, meta = ZU_WS.file_bytes(key)
        except zu_workspace.ZuWorkspaceError:
            continue
        send_doc_file(chat_id, meta["download_name"], data, caption="Файл ЗУ с VPS: " + meta["download_name"])
        sent.append(meta["key"])
    if not sent:
        send_msg(chat_id, "На сервере пока нет файлов ЗУ. Их загружает Kimi через API или после первичной синхронизации.")
        return
    tail = ""
    if not send_all:
        info = ZU_WS.info()
        others = [k for k in info["files"] if k != "finplan"]
        if others:
            tail = "\nТакже уже на сервере: " + ", ".join(others) + ". Полный пакет: /zu_files all"
        else:
            tail = "\nПолный пакет всех загруженных документов: /zu_files all"
    send_msg(chat_id, f"Отправлено файлов ЗУ: {len(sent)}." + tail)
# ZU_TG_UPLOAD_V1_HANDLER
def handle_zu_document_tg(chat_id, doc, caption):
    zu_tg_upload.handle_telegram(chat_id, doc, caption, globals_mod())


def globals_mod():
    import sys
    return sys.modules[__name__]

