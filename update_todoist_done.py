#!/usr/bin/env python3
"""Обновление @ForexarhangelBot: безопасное закрытие задач Todoist через Telegram.

Запуск на VPS: python3 update_todoist_done.py
Скрипт меняет только /root/agent/app.py, создаёт резервную копию и пересобирает контейнер.
Файлы .env, data/, память, книги и настройки не изменяются.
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

MARKER = "# TODOIST_CLOSE_V1_BEGIN"

FEATURE_CODE = r'''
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
    d, tm = task_date_parts(t)
    due = (fmt_dmy(d) + (f" {tm}" if tm else "")) if d else "без срока"
    project = names.get(t.get("project_id"), "Inbox")
    return (
        f"Название: {t.get('content', '')}\n"
        f"Проект: {project}\n"
        f"Срок: {due}\n"
        f"Приоритет: P{prio_ui(t)}"
    )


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
    send_buttons(chat_id, "\n".join(lines), rows)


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
    tasks = get_all_tasks()
    report = build_today_report(tasks)
    close_tasks = collect_today_close_tasks(tasks)
    if not close_tasks:
        send_msg(chat_id, report)
        return
    rows = []
    for i, t in enumerate(close_tasks[:CLOSE_MAX_BUTTONS], 1):
        short = (t.get("content") or "").strip().replace("\n", " ")
        if len(short) > 30:
            short = short[:29] + "…"
        rows.append([(f"✅ {i}. {short}", f"dask:{t['id']}")])
    note = "\n\nКнопки ниже только выбирают задачу. Закрытие произойдёт после отдельного подтверждения."
    if len(close_tasks) > CLOSE_MAX_BUTTONS:
        note += f"\nПоказаны кнопки для первых {CLOSE_MAX_BUTTONS} из {len(close_tasks)}; остальные можно найти фразой «закрой задачу …»."
    if done_mode:
        report = "Закрытие сегодняшних и просроченных задач.\n\n" + report
    send_buttons(chat_id, report + note, rows)

# TODOIST_CLOSE_V1_END


'''

CALLBACK_CODE = r'''    if data == "dcancel":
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

'''

NATURAL_CODE = r'''    close_query = parse_close_request(text)
    if close_query is not None:
        handle_close_request(chat_id, close_query)
        return

'''


def replace_exact(src, old, new, count=1, label=""):
    actual = src.count(old)
    if actual != count:
        raise RuntimeError(f"Не удалось применить блок {label or old[:50]!r}: ожидалось вхождений {count}, найдено {actual}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    original = src

    src = replace_exact(src, "def build_today_report():\n", "def build_today_report(tasks=None):\n", label="сигнатура отчёта")
    src = replace_exact(
        src,
        '    tasks = get_all_tasks()\n    names = project_names_map()\n    overdue, today_list = [], []\n',
        '    tasks = get_all_tasks() if tasks is None else tasks\n    names = project_names_map()\n    overdue, today_list = [], []\n',
        label="данные отчёта /today",
    )
    src = replace_exact(src, "def build_weekly_review():\n", FEATURE_CODE + "def build_weekly_review():\n", label="модуль закрытия")

    old_today = 'send_msg(chat_id, build_today_report())'
    if src.count(old_today) < 3:
        raise RuntimeError("Найдено меньше трёх мест вывода /today; файл не изменён.")
    src = src.replace(old_today, 'send_today_report(chat_id)')

    src = replace_exact(
        src,
        '        elif cmd in ("/today", "/plan") or text.lower() in ("план", "сегодня", "задачи на сегодня"):\n',
        '        elif cmd == "/done":\n            send_today_report(chat_id, done_mode=True)\n        elif cmd in ("/today", "/plan") or text.lower() in ("план", "сегодня", "задачи на сегодня"):\n',
        label="команда /done",
    )
    src = replace_exact(
        src,
        '    try:\n        norm, info = build_task_preview(text)\n',
        NATURAL_CODE + '    try:\n        norm, info = build_task_preview(text)\n',
        label="естественные фразы закрытия",
    )
    src = replace_exact(src, '    parts = data.split(":", 1)\n', CALLBACK_CODE + '    parts = data.split(":", 1)\n', label="обработка кнопок")

    src = replace_exact(
        src,
        '    "• «План» или /today — просроченные задачи и задачи на сегодня.\\n"\n',
        '    "• «План» или /today — просроченные и сегодняшние задачи, с кнопками закрытия.\\n"\n'
        '    "• /done — список сегодняшних и просроченных задач для закрытия.\\n"\n'
        '    "• «Закрой задачу …» или «Выполнено: …» — поиск по всем проектам, затем выбор и подтверждение.\\n"\n',
        label="справка",
    )

    if src == original:
        raise RuntimeError("Исходник не изменился.")
    compile(src, "app.py", "exec")
    return src, True


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=75):
    url = "http://127.0.0.1:8000/health"
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                if response.status == 200 and b'"status":"ok"' in response.read().replace(b" ", b""):
                    return
        except Exception as exc:
            last_error = exc
        time.sleep(2)
    raise RuntimeError(f"Контейнер не прошёл проверку /health: {last_error}")


def main():
    parser = argparse.ArgumentParser(description="Добавляет безопасное закрытие Todoist-задач в Telegram-бота")
    parser.add_argument("--agent-dir", default="/root/agent", help="Папка текущего бота (по умолчанию /root/agent)")
    parser.add_argument("--no-deploy", action="store_true", help="Только установить патч, без Docker (для проверки)")
    args = parser.parse_args()

    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}. Установка остановлена, ничего не изменено.")
    if not args.no_deploy and not (agent_dir / "docker-compose.yml").is_file():
        raise RuntimeError(f"Не найден {agent_dir / 'docker-compose.yml'}.")

    original = app_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original)
    if not changed:
        print("Обновление закрытия задач уже установлено. Повторно код не менял.")
        return

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"app_before_todoist_done_{stamp}.py"
    shutil.copy2(app_path, backup_path)

    fd, tmp_name = tempfile.mkstemp(prefix="app_todoist_done_", suffix=".py", dir=agent_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(patched)
        shutil.copymode(app_path, tmp_name)
        pyc_name = tmp_name + ".pyc"
        py_compile.compile(tmp_name, cfile=pyc_name, doraise=True)
        os.replace(tmp_name, app_path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        if "pyc_name" in locals() and os.path.exists(pyc_name):
            os.unlink(pyc_name)

    print(f"Код обновлён. Резервная копия: {backup_path}")
    if args.no_deploy:
        print("Проверка синтаксиса пройдена. Docker не запускался (--no-deploy).")
        return

    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        print("Возвращаю прежний app.py и прежнюю сборку…", file=sys.stderr)
        shutil.copy2(backup_path, app_path)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Автоматический перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
            print(f"Прежний код сохранён и восстановлен в {app_path}.", file=sys.stderr)
        raise

    print("Готово: контейнер пересобран, /health отвечает нормально.")
    print("Проверьте в Telegram: /done, /today и фразу «закрой задачу …».")
    print("До нажатия финальной кнопки «✅ Закрыть» задачи не изменяются.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
