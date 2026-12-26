#!/usr/bin/env python3
"""Релиз 4.4.4: ступенчатые интервалы проверки UFC-подписок.

По запросу пользователя: дальше 14 дней до турнира кард не проверяем,
за 14–7 дней — раз в сутки, за 7–2 дня — каждые 3 часа,
в последние 2 суток — каждый час (как раньше).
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

MARKER = "# BOT_UFC_SUB_TIERS_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


OLD_CONST = '''UFC_SUB_CHECK_INTERVAL = 3 * 3600
UFC_SUB_HOT_INTERVAL = 3600
UFC_SUB_HOT_BEFORE = timedelta(days=2)'''

NEW_CONST = '''# BOT_UFC_SUB_TIERS_V1
UFC_SUB_CHECK_INTERVAL = 3 * 3600
UFC_SUB_HOT_INTERVAL = 3600
UFC_SUB_HOT_BEFORE = timedelta(days=2)
UFC_SUB_DAILY_INTERVAL = 24 * 3600
UFC_SUB_FAR_BEFORE = timedelta(days=14)
UFC_SUB_DAILY_BEFORE = timedelta(days=7)'''

OLD_INTERVAL = '''        dt = ufc_event_local_dt(event)
        interval = UFC_SUB_CHECK_INTERVAL
        if dt and dt - now <= UFC_SUB_HOT_BEFORE:
            interval = UFC_SUB_HOT_INTERVAL
        last_card = float(sub.get("last_card_check") or 0)
        if now.timestamp() - last_card < interval:
            continue'''

NEW_INTERVAL = '''        dt = ufc_event_local_dt(event)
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
                continue'''

OLD_NOTICE = '''        notice=f"Слежу за турниром: в карде {len(fights)} боёв. Проверка каждые 3 часа, за 2 дня до начала — каждый час. Сообщу об отменах и заменах боёв.",'''

NEW_NOTICE = '''        notice=f"Слежу за турниром: в карде {len(fights)} боёв. Проверка: за 14–7 дней — раз в сутки, за 7–2 дня — каждые 3 часа, в последние 2 суток — каждый час; раньше — без лишних проверок. Сообщу об отменах и заменах боёв.",'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_UFC_CARD_FETCH_FIX_V1" not in src or 'BOT_RELEASE = "4.4.3"' not in src:
        raise RuntimeError("Сначала установите hotfix 4.4.3 (кард по дате). Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.4.3"', 'BOT_RELEASE = "4.4.4"', "версия")
    src = replace_exact(src, OLD_CONST, NEW_CONST, "константы интервалов")
    src = replace_exact(src, OLD_INTERVAL, NEW_INTERVAL, "ступенчатые интервалы")
    src = replace_exact(src, OLD_NOTICE, NEW_NOTICE, "текст подписки")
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
    parser = argparse.ArgumentParser(description="Релиз 4.4.4 — ступенчатые интервалы UFC-подписок")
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
        print("Релиз 4.4.4 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_sub_tiers_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufctiers_", suffix=".py", dir=agent_dir)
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
    print("Готово: интервалы проверки подписок — за 14–7 дней раз в сутки, за 7–2 дня каждые 3 часа, "
          "в последние 2 суток каждый час, дальше 14 дней — без проверок. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
