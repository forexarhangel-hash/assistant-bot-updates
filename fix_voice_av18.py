#!/usr/bin/env python3
"""Исправление voice для пакета 3: совместимость faster-whisper 1.2.1 с PyAV."""

import argparse
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path


def patch_requirements(text):
    lines = [line for line in text.splitlines() if not line.startswith(("faster-whisper", "av==", "av<", "av>"))]
    lines.extend(["faster-whisper==1.2.1", "av==18.1.1"])
    return "\n".join(lines) + "\n"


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
    parser = argparse.ArgumentParser(description="Фикс metadata_errors для голосового ввода")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    req_path = agent_dir / "requirements.txt"
    if not app_path.is_file() or not req_path.is_file():
        raise RuntimeError("Не найден app.py или requirements.txt.")
    if "# BOT_INPUT_PACK3_BEGIN" not in app_path.read_text(encoding="utf-8"):
        raise RuntimeError("Пакет 3 не найден. Ничего не изменено.")
    original = req_path.read_text(encoding="utf-8")
    patched = patch_requirements(original)
    if patched == original:
        print("Совместимые версии уже закреплены. Файл не изменён.")
        return

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"requirements_before_av18_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    shutil.copy2(req_path, backup)
    req_path.write_text(patched, encoding="utf-8")
    print(f"Установлено ограничение av==18.1.1. Резервная копия: {backup}")
    if args.no_deploy:
        print("Docker не запускался (--no-deploy).")
        return
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        shutil.copy2(backup, req_path)
        print("Прежний requirements.txt восстановлен. Пересобираю прежнюю версию…", file=sys.stderr)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    print("Готово: контейнер пересобран, /health отвечает. Отправьте короткое голосовое ещё раз.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
