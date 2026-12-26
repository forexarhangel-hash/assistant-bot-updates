#!/usr/bin/env python3
"""Пакет 6: три главные задачи и индивидуальные напоминания."""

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

MARKER = "# BOT_FOCUS_REMINDERS_PACK6_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


FOCUS_CODE = '''# BOT_FOCUS_REMINDERS_PACK6_V1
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
        "<b>Индивидуальное напоминание</b>\\n\\n" + task_card_html(t, project_names_map()) +
        f"\\n\\nСейчас: <b>{REMINDER_LABELS[current]}</b>.\\n{timing}\\nСрок задачи не изменяется."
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
        return "\\n".join(lines), [[("Главное меню", "menu:home")]]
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
    return "\\n".join(lines), rows


def send_focus_report(chat_id, message_id=None):
    text, rows = focus_report_data(get_all_tasks())
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")

'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_RELIABILITY_PACK5_V1" not in src or 'BOT_RELEASE = "4.1.0"' not in src:
        raise RuntimeError("Сначала установите пакет 5 «Надёжность», версию 4.1.0. Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.1.0"', 'BOT_RELEASE = "4.2.0"', "версия")
    src = replace_exact(src, "def task_details_html(", FOCUS_CODE + "def task_details_html(", "новые функции")
    src = replace_exact(src, '''    lines.append(task_card_html(t, names))
    section = next(''', '''    lines.append(task_card_html(t, names))
    if task_due_datetime(t):
        lines.append("Напоминание: " + ux_escape(reminder_offset_text(t["id"])))
    section = next(''', "настройка в карточке")
    src = replace_exact(src, '''def task_action_rows(task_id):
    return [
        [("✅ Закрыть", f"dask:{task_id}"), ("Перенести", f"tdue:{task_id}")],
        [("Приоритет", f"tprio:{task_id}"), ("Комментарий", f"tcmt:{task_id}")],
        [("Открыть в Todoist", f"https://app.todoist.com/app/task/{task_id}", "url")],
        [("Главное меню", "menu:home")],
    ]
''', '''def task_action_rows(task_id):
    return [
        [("✅ Закрыть", f"dask:{task_id}"), ("Перенести", f"tdue:{task_id}")],
        [("Приоритет", f"tprio:{task_id}"), ("Комментарий", f"tcmt:{task_id}")],
        [("Напоминание", f"trem:{task_id}"), ("Открыть в Todoist", f"https://app.todoist.com/app/task/{task_id}", "url")],
        [("Главное меню", "menu:home")],
    ]
''', "кнопка напоминания")
    src = replace_exact(src, '''    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
''', '''    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Главное на сегодня", "menu:focus")],
''', "кнопка главного")
    src = replace_exact(src, '''        ("today", "Задачи на сегодня и просроченные"),
''', '''        ("today", "Задачи на сегодня и просроченные"),
        ("focus", "Главное на сегодня — три задачи"),
''', "команда focus")
    src = replace_exact(src, '''        notify_at = due_dt - timedelta(minutes=30)
''', '''        offset_minutes = reminder_offset_for_task(state, t["id"])
        notify_at = due_dt - timedelta(minutes=offset_minutes)
''', "индивидуальный интервал")
    src = replace_exact(src, '''    "• «План» или /today — просроченные и сегодняшние задачи, с кнопками закрытия.\\n"
    "• /done — список сегодняшних и просроченных задач для закрытия.\\n"
''', '''    "• «План» или /today — обзор просроченных и сегодняшних задач с кнопками «Подробнее».\\n"
    "• /focus — три главные задачи на сегодня без обращения к ИИ.\\n"
    "• /done — список сегодняшних и просроченных задач для закрытия.\\n"
''', "справка по обзору")
    src = replace_exact(src, '''    "• /settings — напоминания, дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы.\\n"
''', '''    "• В карточке задачи кнопка «Напоминание» задаёт отдельный интервал: 15 минут, 1 час, 2 часа или 1 день; срок задачи не меняется.\\n"
    "• /settings — напоминания, дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы.\\n"
''', "справка по напоминаниям")
    src = replace_exact(src, '''        elif cmd == "/done":
            send_today_report(chat_id, done_mode=True)
''', '''        elif cmd == "/focus" or text.lower() == "главное на сегодня":
            send_focus_report(chat_id)
        elif cmd == "/done":
            send_today_report(chat_id, done_mode=True)
''', "обработка focus")
    src = replace_exact(src, '''    if data.startswith("tdet:"):
''', '''    if data.startswith("trem:"):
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
''', "callback напоминаний")
    src = replace_exact(src, '''            elif action == "today":
                show_today_page(chat_id, message_id=mid)
''', '''            elif action == "today":
                show_today_page(chat_id, message_id=mid)
            elif action == "focus":
                send_focus_report(chat_id, message_id=mid)
''', "menu focus")
    src = replace_exact(src, '''    low = text.lower()
    if low in ("план", "сегодня", "на сегодня", "задачи на сегодня"):
''', '''    low = text.lower()
    if low == "главное на сегодня":
        send_focus_report(chat_id)
        return
    if low in ("план", "сегодня", "на сегодня", "задачи на сегодня"):
''', "обычная фраза focus")
    compile(src, "app.py", "exec")
    return src, True


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=120):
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
    raise RuntimeError(f"Контейнер не прошёл /health: {last_error}")


def main():
    parser = argparse.ArgumentParser(description="Пакет 6 — главное и напоминания")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}.")
    original = app_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original)
    if not changed:
        print("Пакет 6 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_focus_reminders_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_focus_", suffix=".py", dir=agent_dir)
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
    print(f"Код обновлён. Резервная копия: {backup}")
    if args.no_deploy:
        print("Синтаксис проверен. Docker не запускался.")
        return
    deploy_lock.touch()
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        shutil.copy2(backup, app_path)
        print("Прежний app.py восстановлен. Пересобираю прежнюю версию…", file=sys.stderr)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=60)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    finally:
        try:
            deploy_lock.unlink()
        except FileNotFoundError:
            pass
    print("Готово: /focus и индивидуальные напоминания установлены. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
