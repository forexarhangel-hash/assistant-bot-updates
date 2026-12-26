#!/usr/bin/env python3
"""Релиз 4.4.5: контроль смены главного боя в фоновой проверке UFC.

Фоновая суточная проверка расписания теперь следит и за хедлайнерами:
если главный бой турнира изменился, а название и дата — нет,
приходит уведомление «было → стало».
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

MARKER = "# BOT_UFC_MAIN_EVENT_WATCH_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


OLD_DIFF = '''        elif previous.get("name") != event.get("name"):
            notes.append(
                "🔄 Обновлён турнир: " + ux_escape(previous.get("name", "")) +
                " → " + ux_escape(event.get("name", "")) + f" ({ux_escape(ufc_date_text(event))})"
            )'''

NEW_DIFF = '''        elif previous.get("name") != event.get("name"):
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
                )'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_UFC_SUB_TIERS_V1" not in src or 'BOT_RELEASE = "4.4.4"' not in src:
        raise RuntimeError("Сначала установите релиз 4.4.4 (ступенчатые интервалы). Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.4.4"', 'BOT_RELEASE = "4.4.5"', "версия")
    src = replace_exact(src, OLD_DIFF, NEW_DIFF, "контроль главного боя")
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
    parser = argparse.ArgumentParser(description="Релиз 4.4.5 — контроль смены главного боя UFC")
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
        print("Релиз 4.4.5 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_main_watch_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufcwatch_", suffix=".py", dir=agent_dir)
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
    print("Готово: фоновая проверка следит и за сменой главного боя. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
