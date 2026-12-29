#!/usr/bin/env python3
"""Релиз 5.4.2: только настоящие новые турниры UFC и сводка всех будущих событий."""
import argparse
import base64
import hashlib
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

RELEASE = "5.4.2"
PREVIOUS_RELEASE = "5.4.1"
OLD_SHA256 = "ef85bb95db40c1b7e490e4f0ccbb06458915cc66d1dd77bc778b253c08c00c63"
TARGET_SHA256 = "c668303da1cb5047d132981a6ff93c9f8fc19312f07d1f7e603a8235e3503189"
PATCHES_SHA256 = "837126f55e69d59dcec64e2098ed8e29b5eabbecb2506be7f3f99d4ed3b760c2"
PATCHES_PAYLOAD = (
    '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'
)


def patches():
    raw = zlib.decompress(base64.b64decode(PATCHES_PAYLOAD))
    if hashlib.sha256(raw).hexdigest() != PATCHES_SHA256:
        raise RuntimeError("Внутренняя проверка обновления не прошла. Ничего не изменено.")
    return json.loads(raw.decode("utf-8"))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def patched_app(original):
    current = sha256(original)
    if current == TARGET_SHA256:
        return original, True
    if current != OLD_SHA256:
        raise RuntimeError("app.py отличается от проверенной версии 5.4.1. Файл не изменён.")
    source = original.decode("utf-8")
    for index, item in enumerate(patches(), 1):
        count = source.count(item["old"])
        if count != 1:
            raise RuntimeError("Блок обновления " + str(index) + " имеет " + str(count) + " совпадений вместо одного.")
        source = source.replace(item["old"], item["new"], 1)
    result = source.encode("utf-8")
    if sha256(result) != TARGET_SHA256:
        raise RuntimeError("Итог не совпал с проверенным релизом 5.4.2.")
    compile(source, "app.py", "exec")
    return result, False


def env_values(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
    return result


def write_atomic(path, data):
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def compile_source(agent_dir):
    fd, pyc_name = tempfile.mkstemp(prefix="app.py.", suffix=".pyc", dir=agent_dir)
    os.close(fd)
    try:
        py_compile.compile(str(agent_dir / "app.py"), cfile=pyc_name, doraise=True)
    finally:
        if os.path.exists(pyc_name):
            os.unlink(pyc_name)


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=str(agent_dir), check=True)


def wait_health(expected_release, timeout=240):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health?deep=1", timeout=4) as response:
                data = json.loads(response.read().decode("utf-8"))
                runtime = data.get("runtime") or {}
                mail_ok = not runtime.get("mail_configured") or runtime.get("mail_ok")
                if response.status == 200 and data.get("status") == "ok" and mail_ok:
                    if data.get("release") == expected_release:
                        return data
                    last_error = "неожиданный релиз " + str(data.get("release"))
        except Exception as exc:
            last_error = type(exc).__name__
        time.sleep(2)
    raise RuntimeError("Контейнер не прошёл deep health: " + str(last_error or "таймаут"))


def check_mail_api(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки.")
    request = urllib.request.Request("http://127.0.0.1:8000/mail/status", headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("Проверка /mail/status не прошла: HTTP " + str(exc.code))
    if not status.get("configured") or not status.get("runtime_ok"):
        raise RuntimeError("Почтовый цикл не подтвердил работоспособность.")
    if status.get("send_enabled") or status.get("smtp_configured") or status.get("permanent_delete_enabled"):
        raise RuntimeError("Проверка безопасности: отправка или удаление оказались доступны.")
    return status


def main():
    parser = argparse.ArgumentParser(description="Релиз 5.4.2 — новые турниры UFC и еженедельная сводка")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError("Не найден " + str(app_path))
    original = app_path.read_bytes()
    result, already = patched_app(original)
    if already:
        print("Релиз 5.4.2 уже установлен. Файлы не менял.")
    else:
        backup = agent_dir / "backups" / ("release542_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        backup.mkdir(parents=True, exist_ok=False)
        (backup / "app.py").write_bytes(original)
        write_atomic(app_path, result)
        compile_source(agent_dir)
        print("Код релиза 5.4.2 проверен. Резервная копия: " + str(backup))
    if args.no_deploy:
        print("Docker и ESPN не вызывались. Остальные файлы и .env не изменены.")
        return
    try:
        if not already:
            run_compose(agent_dir)
        wait_health(RELEASE)
        check_mail_api(agent_dir)
    except Exception:
        if already:
            raise
        print("Ошибка запуска или проверки. Восстанавливаю прежний app.py…", file=sys.stderr)
        write_atomic(app_path, original)
        try:
            run_compose(agent_dir)
            wait_health(PREVIOUS_RELEASE)
        except Exception as rollback_exc:
            print("Перезапуск после отката не прошёл: " + str(rollback_exc), file=sys.stderr)
        raise
    print("Готово: релиз 5.4.2, deep health и /mail/status успешны. Отправка и удаление писем отключены.")


if __name__ == "__main__":
    main()
