#!/usr/bin/env python3
"""Пакет 1 для @ForexarhangelBot: меню, компактные страницы, карточки и /cancel.

Требуется предварительно установленное обновление TODOIST_CLOSE_V1.
Меняется только app.py; .env, data/, память и рабочие файлы не затрагиваются.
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

MARKER = "# BOT_UX_PACK1_BEGIN"
PREREQUISITE = "# TODOIST_CLOSE_V1_BEGIN"

UX_CODE = r'''
# BOT_UX_PACK1_BEGIN
UX_PAGE_SIZE = 6

MENU_ROWS = [
    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Закрыть задачу", "menu:done"), ("Комментарии", "menu:comments")],
    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("Все возможности", "menu:help")],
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
        return "<b>Ваш личный ассистент</b>\n\nЗадачи, документы и память. Выберите действие или просто напишите задачу сообщением."
    return "<b>Главное меню</b>\n\nВыберите действие или просто напишите задачу сообщением."


def send_main_menu(chat_id, welcome=False):
    send_buttons(chat_id, main_menu_text(welcome), MENU_ROWS, parse_mode="HTML")


def edit_main_menu(chat_id, message_id):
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
        rows.append([(f"✅ Закрыть {index}", f"dask:{t['id']}")])
    lines.extend(["", "Кнопка откроет отдельное подтверждение — сразу задача не закроется."])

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
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def cancel_all_pending(chat_id):
    pend = load_json(PENDING_FILE, {})
    count = len(pend)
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
        ("done", "Закрыть задачу"),
        ("inbox", "Входящие Todoist"),
        ("comments", "Комментарии к задачам"),
        ("svod", "Статус свода и документов"),
        ("mem", "Память ассистента"),
        ("cancel", "Отменить незавершённые действия"),
        ("help", "Все возможности"),
    ]
    tg_call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands]})

# BOT_UX_PACK1_END


'''

MENU_CALLBACKS = r'''    if data.startswith("tdp:"):
        try:
            _, mode, page_raw = data.split(":", 2)
            show_today_page(chat_id, done_mode=(mode == "d"), page=int(page_raw), message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть страницу: {str(e)[:200]}")
        return

    if data.startswith("menu:"):
        action = data.split(":", 1)[1]
        try:
            if action == "home":
                edit_main_menu(chat_id, mid)
            elif action == "today":
                show_today_page(chat_id, message_id=mid)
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
        raise RuntimeError("Сначала установите обновление закрытия задач TODOIST_CLOSE_V1. Текущий файл не изменён.")

    src = replace_exact(src, "def send_msg(chat_id, text, buttons=None):\n", "def send_msg(chat_id, text, buttons=None, parse_mode=None):\n", label="send_msg")
    src = replace_exact(
        src,
        '        payload = {"chat_id": chat_id, "text": chunk}\n',
        '        payload = {"chat_id": chat_id, "text": chunk}\n        if parse_mode:\n            payload["parse_mode"] = parse_mode\n',
        label="parse_mode",
    )
    src = replace_exact(
        src,
        '''def send_buttons(chat_id, text, rows):
    inline = [[{"text": t, "callback_data": cb} for (t, cb) in row] for row in rows]
    return send_msg(chat_id, text, buttons=inline)
''',
        '''def send_buttons(chat_id, text, rows, parse_mode=None):
    inline = [[{"text": t, "callback_data": cb} for (t, cb) in row] for row in rows]
    return send_msg(chat_id, text, buttons=inline, parse_mode=parse_mode)


def edit_buttons(chat_id, message_id, text, rows, parse_mode=None):
    inline = [[{"text": t, "callback_data": cb} for (t, cb) in row] for row in rows]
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
''',
        label="кнопки и редактирование",
    )

    src = replace_exact(
        src,
        '''def close_task_details(t, names):
    d, tm = task_date_parts(t)
    due = (fmt_dmy(d) + (f" {tm}" if tm else "")) if d else "без срока"
    project = names.get(t.get("project_id"), "Inbox")
    return (
        f"Название: {t.get('content', '')}\\n"
        f"Проект: {project}\\n"
        f"Срок: {due}\\n"
        f"Приоритет: P{prio_ui(t)}"
    )
''',
        '''def close_task_details(t, names):
    return task_card_html(t, names)
''',
        label="единая карточка задачи",
    )
    src = replace_exact(
        src,
        '''        [[("✅ Закрыть", f"dok:{pid}"), ("❌ Отмена", f"dno:{pid}")]],
    )
''',
        '''        [[("✅ Закрыть", f"dok:{pid}"), ("❌ Отмена", f"dno:{pid}")]],
        parse_mode="HTML",
    )
''',
        label="HTML в подтверждении",
    )
    src = replace_exact(src, '    send_buttons(chat_id, "\\n".join(lines), rows)\n', '    send_buttons(chat_id, "\\n".join(lines), rows, parse_mode="HTML")\n', label="HTML в результатах поиска")

    old_send_today = '''def send_today_report(chat_id, done_mode=False):
    tasks = get_all_tasks()
    report = build_today_report(tasks)
    close_tasks = collect_today_close_tasks(tasks)
    if not close_tasks:
        send_msg(chat_id, report)
        return
    rows = []
    for i, t in enumerate(close_tasks[:CLOSE_MAX_BUTTONS], 1):
        short = (t.get("content") or "").strip().replace("\\n", " ")
        if len(short) > 30:
            short = short[:29] + "…"
        rows.append([(f"✅ {i}. {short}", f"dask:{t['id']}")])
    note = "\\n\\nКнопки ниже только выбирают задачу. Закрытие произойдёт после отдельного подтверждения."
    if len(close_tasks) > CLOSE_MAX_BUTTONS:
        note += f"\\nПоказаны кнопки для первых {CLOSE_MAX_BUTTONS} из {len(close_tasks)}; остальные можно найти фразой «закрой задачу …»."
    if done_mode:
        report = "Закрытие сегодняшних и просроченных задач.\\n\\n" + report
    send_buttons(chat_id, report + note, rows)
'''
    src = replace_exact(
        src, old_send_today,
        '''def send_today_report(chat_id, done_mode=False):
    show_today_page(chat_id, done_mode=done_mode)
''',
        label="постраничный /today",
    )
    src = replace_exact(src, "# TODOIST_CLOSE_V1_END\n", "# TODOIST_CLOSE_V1_END\n\n" + UX_CODE, label="модуль UX")

    src = replace_exact(
        src,
        '''            send_buttons(chat_id, format_task_preview(norm),
                         [[("✅ Создать задачу", f"ok:{pid}"), ("❌ Отмена", f"no:{pid}")]])
''',
        '''            send_buttons(chat_id, format_task_preview_html(norm),
                         [[("✅ Создать задачу", f"ok:{pid}"), ("❌ Отмена", f"no:{pid}")]],
                         parse_mode="HTML")
''',
        label="карточка создания задачи",
    )
    src = replace_exact(
        src,
        '''        if cmd in ("/start", "/help"):
            send_msg(chat_id, HELP_TEXT)
        elif cmd == "/done":
''',
        '''        if cmd == "/start":
            send_main_menu(chat_id, welcome=True)
        elif cmd == "/menu":
            send_main_menu(chat_id)
        elif cmd == "/help":
            send_msg(chat_id, HELP_TEXT)
        elif cmd == "/cancel":
            cancel_all_pending(chat_id)
        elif cmd == "/done":
''',
        label="команды меню и отмены",
    )
    src = replace_exact(src, '    if data == "dcancel":\n', MENU_CALLBACKS + '    if data == "dcancel":\n', label="callback меню и страниц")
    src = replace_exact(
        src,
        '    if BOT_TOKEN and OWNER_ID:\n        threading.Thread(target=bot_loop, daemon=True).start()\n',
        '    if BOT_TOKEN and OWNER_ID:\n        try:\n            setup_bot_commands()\n        except Exception:\n            traceback.print_exc()\n        threading.Thread(target=bot_loop, daemon=True).start()\n',
        label="список команд Telegram",
    )
    src = replace_exact(
        src,
        '    "Я ваш личный ассистент на сервере (связан с вашим Todoist).\\n\\n"\n',
        '    "Я ваш личный ассистент на сервере (связан с вашим Todoist).\\n"\n'
        '    "Главное меню: /menu. Отмена всех незавершённых действий: /cancel.\\n\\n"\n',
        label="справка",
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
    parser = argparse.ArgumentParser(description="Пакет 1: интерфейс Telegram-бота")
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
        print("Пакет 1 уже установлен. Повторно код не менял.")
        return

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"app_before_ux_pack1_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup_path)
    fd, tmp_name = tempfile.mkstemp(prefix="app_ux_pack1_", suffix=".py", dir=agent_dir)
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
    print("Готово: пакет 1 установлен, контейнер пересобран, /health отвечает.")
    print("Проверьте /start, /menu, /today, /done и /cancel.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
