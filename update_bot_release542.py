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
TARGET_SHA256 = "9ad7cfb30a2275a81a5f3f7bb709bde3a106b94fdd8aa387b48099940909038e"
PATCHES_SHA256 = "fba57da3bef294c3262daa6f14e82781526f6c335585af92685c1504d16ca542"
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
