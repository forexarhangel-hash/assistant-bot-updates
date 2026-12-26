#!/usr/bin/env python3
"""Разделяет /today (обзор) и /done (быстрое закрытие)."""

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

MARKER = "# BOT_TODAY_DONE_SPLIT_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_TODOIST_LINK_V1" not in src:
        raise RuntimeError("Сначала установите кнопку Todoist / пакет 4. Файл не изменён.")
    src = replace_exact(
        src,
        '        rows.append([(f"✅ Закрыть {index}", f"dask:{t[\'id\']}"), (f"Подробнее {index}", f"tdet:{t[\'id\']}")])\n    lines.extend(["", "Кнопка откроет отдельное подтверждение — сразу задача не закроется."])\n',
        '''        if done_mode:
            rows.append([(f"✅ Закрыть {index}", f"dask:{t['id']}")])
        else:
            rows.append([(f"Подробнее {index}", f"tdet:{t['id']}")])
    if done_mode:
        lines.extend(["", "Быстрое закрытие: кнопка откроет отдельное подтверждение — сразу задача не закроется."])
    else:
        lines.extend(["", "Обзор дня: откройте задачу через «Подробнее». Закрытие, перенос и комментарии доступны внутри карточки."])
''', "разные кнопки")
    src = replace_exact(src, 'BOT_RELEASE = "4.0.1"', 'BOT_RELEASE = "4.0.2"', "версия")
    src = src.replace("# BOT_TODOIST_LINK_V1_END\n", "# BOT_TODOIST_LINK_V1_END\n" + MARKER + "\n", 1)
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
    parser = argparse.ArgumentParser(description="Разделение /today и /done")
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
        print("Разделение /today и /done уже установлено. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_today_done_split_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    fd, tmp_name = tempfile.mkstemp(prefix="app_today_done_", suffix=".py", dir=agent_dir)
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
    print("Готово: /today — обзор, /done — быстрое закрытие. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
