#!/usr/bin/env python3
"""Добавляет HTTPS-ссылку на задачу Todoist в карточку бота."""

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

MARKER = "# BOT_TODOIST_LINK_V1"
PREREQUISITE = "# BOT_OPS_PACK4_BEGIN"

FEATURE_CODE = r'''
# BOT_TODOIST_LINK_V1

def telegram_inline_button(item):
    if len(item) == 3 and item[2] == "url":
        return {"text": item[0], "url": item[1]}
    return {"text": item[0], "callback_data": item[1]}

# BOT_TODOIST_LINK_V1_END
'''


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1 вхождение, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    if PREREQUISITE not in src:
        raise RuntimeError("Сначала установите пакет 4. Файл не изменён.")
    src = replace_exact(src, "# BOT_OPS_PACK4_END\n", "# BOT_OPS_PACK4_END\n" + FEATURE_CODE, "модуль ссылки")
    old_inline = 'inline = [[{"text": t, "callback_data": cb} for (t, cb) in row] for row in rows]'
    if src.count(old_inline) != 2:
        raise RuntimeError("Не удалось найти обе клавиатуры. Файл не изменён.")
    src = src.replace(old_inline, 'inline = [[telegram_inline_button(item) for item in row] for row in rows]')
    src = replace_exact(
        src,
        '''        [("Приоритет", f"tprio:{task_id}"), ("Комментарий", f"tcmt:{task_id}")],
        [("Главное меню", "menu:home")],
''',
        '''        [("Приоритет", f"tprio:{task_id}"), ("Комментарий", f"tcmt:{task_id}")],
        [("Открыть в Todoist", f"https://app.todoist.com/app/task/{task_id}", "url")],
        [("Главное меню", "menu:home")],
''', "кнопка Todoist")
    src = replace_exact(src, 'BOT_RELEASE = "4.0.0"', 'BOT_RELEASE = "4.0.1"', "версия")
    compile(src, "app.py", "exec")
    return src, True


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=90):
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
    parser = argparse.ArgumentParser(description="Кнопка «Открыть в Todoist»")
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
        print("Кнопка Todoist уже установлена. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_todoist_link_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    fd, tmp_name = tempfile.mkstemp(prefix="app_todoist_link_", suffix=".py", dir=agent_dir)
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
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        shutil.copy2(backup, app_path)
        print("Прежний app.py восстановлен. Пересобираю прежнюю версию…", file=sys.stderr)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    print("Готово: кнопка добавлена, /health отвечает. Откройте любую задачу через «Подробнее».")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
