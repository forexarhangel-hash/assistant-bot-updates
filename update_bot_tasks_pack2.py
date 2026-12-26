#!/usr/bin/env python3
"""Пакет 2 для @ForexarhangelBot: поиск, карточки, сроки, приоритеты и комментарии.

Требуется установленный BOT_UX_PACK1. Меняется только app.py; данные не затрагиваются.
"""

import argparse
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

MARKER = "# BOT_TASKS_PACK2_BEGIN"
PREREQUISITE = "# BOT_UX_PACK1_BEGIN"

PACK2_CODE = r'''# BOT_TASKS_PACK2_BEGIN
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


def task_details_html(t, comments=None, notice=""):
    names = project_names_map()
    lines = []
    if notice:
        lines.extend([notice, ""])
    lines.append(task_card_html(t, names))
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
    if kind == "search":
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
'''

PACK2_CALLBACKS = r'''    if data.startswith("tdet:"):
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

'''


def replace_exact(src, old, new, count=1, label=""):
    actual = src.count(old)
    if actual != count:
        raise RuntimeError(f"Блок {label or old[:50]!r}: ожидалось {count}, найдено {actual}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    if PREREQUISITE not in src:
        raise RuntimeError("Сначала установите пакет 1 BOT_UX_PACK1. Текущий файл не изменён.")

    src = replace_exact(src, "# BOT_UX_PACK1_END\n", "# BOT_UX_PACK1_END\n" + PACK2_CODE, label="модуль пакета 2")
    src = replace_exact(
        src,
        '''MENU_ROWS = [
    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Закрыть задачу", "menu:done"), ("Комментарии", "menu:comments")],
    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("Все возможности", "menu:help")],
]
''',
        '''MENU_ROWS = [
    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Найти задачу", "menu:find"), ("Закрыть задачу", "menu:done")],
    [("Комментарии", "menu:comments"), ("Свод", "menu:svod")],
    [("Память", "menu:memory"), ("Все возможности", "menu:help")],
]
''', label="кнопка поиска")
    src = replace_exact(
        src,
        '''def send_main_menu(chat_id, welcome=False):
    send_buttons(chat_id, main_menu_text(welcome), MENU_ROWS, parse_mode="HTML")
''',
        '''def send_main_menu(chat_id, welcome=False):
    clear_pending_input()
    send_buttons(chat_id, main_menu_text(welcome), MENU_ROWS, parse_mode="HTML")
''', label="очистка ввода в меню")
    src = replace_exact(
        src,
        '''def edit_main_menu(chat_id, message_id):
    edit_buttons(chat_id, message_id, main_menu_text(), MENU_ROWS, parse_mode="HTML")
''',
        '''def edit_main_menu(chat_id, message_id):
    clear_pending_input()
    edit_buttons(chat_id, message_id, main_menu_text(), MENU_ROWS, parse_mode="HTML")
''', label="возврат в меню")
    src = replace_exact(
        src,
        '        rows.append([(f"✅ Закрыть {index}", f"dask:{t[\'id\']}")])\n',
        '        rows.append([(f"✅ Закрыть {index}", f"dask:{t[\'id\']}"), (f"Подробнее {index}", f"tdet:{t[\'id\']}")])\n',
        label="подробности в списке",
    )
    src = replace_exact(
        src,
        '''def cancel_all_pending(chat_id):
    pend = load_json(PENDING_FILE, {})
    count = len(pend)
''',
        '''def cancel_all_pending(chat_id):
    input_cancelled = clear_pending_input()
    pend = load_json(PENDING_FILE, {})
    count = len(pend) + (1 if input_cancelled else 0)
''', label="/cancel для ввода")
    src = replace_exact(
        src,
        '        ("done", "Закрыть задачу"),\n',
        '        ("done", "Закрыть задачу"),\n        ("find", "Поиск по всем задачам"),\n',
        label="команда /find",
    )
    src = replace_exact(
        src,
        '''        elif cmd == "/cancel":
            cancel_all_pending(chat_id)
        elif cmd == "/done":
''',
        '''        elif cmd == "/cancel":
            cancel_all_pending(chat_id)
        elif cmd == "/find":
            clear_pending_input()
            parts = text.split(maxsplit=1)
            if len(parts) > 1:
                handle_task_search(chat_id, parts[1])
            else:
                ask_search_input(chat_id)
        elif cmd == "/done":
''', label="обработка /find")
    src = replace_exact(
        src,
        '''    # Быстрые русские команды без обращения к ИИ
    if _handle_natural_memory(chat_id, text):
''',
        '''    # Ожидаемый ввод для поиска, даты или комментария
    if handle_pending_task_input(chat_id, text):
        return

    # Быстрые русские команды без обращения к ИИ
    if _handle_natural_memory(chat_id, text):
''', label="ожидаемый ввод")
    src = replace_exact(
        src,
        '''    close_query = parse_close_request(text)
''',
        '''    search_match = re.match(r"^(?:найди|найти|поиск)\\s+(?:задачу|задачи)\\s+(.+)$", text, flags=re.I | re.S)
    if search_match:
        handle_task_search(chat_id, search_match.group(1))
        return

    close_query = parse_close_request(text)
''', label="естественный поиск")
    src = replace_exact(
        src,
        '''            elif action == "done":
                show_today_page(chat_id, done_mode=True, message_id=mid)
''',
        '''            elif action == "find":
                ask_search_input(chat_id, message_id=mid)
            elif action == "done":
                show_today_page(chat_id, done_mode=True, message_id=mid)
''', label="поиск из меню")
    src = replace_exact(src, '    if data.startswith("tdp:"):\n', PACK2_CALLBACKS + '    if data.startswith("tdp:"):\n', label="callback пакета 2")
    src = replace_exact(
        src,
        '    "• «Закрой задачу …» или «Выполнено: …» — поиск по всем проектам, затем выбор и подтверждение.\\n"\n',
        '    "• «Закрой задачу …» или «Выполнено: …» — поиск по всем проектам, затем выбор и подтверждение.\\n"\n'
        '    "• /find запрос или «Найди задачу …» — поиск по названиям, проектам, меткам, описаниям и комментариям. В карточке доступны перенос, приоритет и комментарий.\\n"\n',
        label="справка пакета 2",
    )
    compile(src, "app.py", "exec")
    return src, True


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=75):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as response:
                if response.status == 200 and b'"status":"ok"' in response.read().replace(b" ", b""):
                    return
        except Exception as exc:
            last_error = exc
        time.sleep(2)
    raise RuntimeError(f"Контейнер не прошёл проверку /health: {last_error}")


def main():
    parser = argparse.ArgumentParser(description="Пакет 2: работа с задачами Todoist")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}. Ничего не изменено.")
    if not args.no_deploy and not (agent_dir / "docker-compose.yml").is_file():
        raise RuntimeError("Не найден docker-compose.yml.")
    original = app_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original)
    if not changed:
        print("Пакет 2 уже установлен. Повторно код не менял.")
        return

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"app_before_tasks_pack2_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup_path)
    fd, tmp_name = tempfile.mkstemp(prefix="app_tasks_pack2_", suffix=".py", dir=agent_dir)
    pyc_name = tmp_name + ".pyc"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(patched)
        shutil.copymode(app_path, tmp_name)
        py_compile.compile(tmp_name, cfile=pyc_name, doraise=True)
        os.replace(tmp_name, app_path)
    finally:
        for path in (tmp_name, pyc_name):
            if os.path.exists(path):
                os.unlink(path)
    print(f"Код обновлён. Резервная копия: {backup_path}")
    if args.no_deploy:
        print("Синтаксис проверен. Docker не запускался (--no-deploy).")
        return
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        print("Возвращаю прежний app.py…", file=sys.stderr)
        shutil.copy2(backup_path, app_path)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    print("Готово: пакет 2 установлен, контейнер пересобран, /health отвечает.")
    print("Проверьте /find, кнопку «Подробнее», перенос срока, приоритет и комментарий.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
