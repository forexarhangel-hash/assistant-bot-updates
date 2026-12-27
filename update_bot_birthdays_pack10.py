#!/usr/bin/env python3
"""Релиз 4.6.0: дни рождения iCloud Contacts, только чтение CardDAV."""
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

RELEASE = "4.6.0"
MARKER = "# BOT_BIRTHDAYS_PACK10_V1"
OLD_APP_SHA256 = "6f71ca31ca992de40199f752b2ee37a693b379a7dc39918e464d8627b2f76eb2"
EXPECTED_SHA256 = {
    "app.py": "8725ac2edc16faf3382c3bc25d85f1f4ada0c4f887540390fc44eb28e864c437",
    "birthdays_bridge.py": "1ba307b3ed8439d443e2e1553b876df8a969cb8aa8d14d8851670748a1f593b4",
    "patches.json": "567dc404a35e5f38ed701da49d97f3137d8692b03e0533f205b49b2f9762df6a",
}
PAYLOADS = {
    "birthdays_bridge.py": (
        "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"
    ),
    "patches.json": (
        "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"
    ),
}


def payload_bytes(name):
    data = zlib.decompress(base64.b64decode(PAYLOADS[name]))
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256[name]:
        raise RuntimeError(f"Внутренняя проверка {name} не прошла. Ничего не изменено.")
    return data


def patch_source(src):
    if MARKER in src and 'BOT_RELEASE = "4.6.0"' in src:
        return src
    if hashlib.sha256(src.encode("utf-8")).hexdigest() != OLD_APP_SHA256:
        raise RuntimeError("app.py отличается от проверенной серверной версии 4.5.0. Файл не изменён.")
    for item in json.loads(payload_bytes("patches.json").decode("utf-8")):
        count = src.count(item["old"])
        if count != 1:
            raise RuntimeError(f"Блок {item['label']}: ожидалось 1, найдено {count}. Файл не изменён.")
        src = src.replace(item["old"], item["new"])
    if hashlib.sha256(src.encode("utf-8")).hexdigest() != EXPECTED_SHA256["app.py"]:
        raise RuntimeError("Результат не совпал с проверенным релизом 4.6.0.")
    compile(src, "app.py", "exec")
    return src


def env_values(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
    return result


def write_atomic(path, data, mode=0o644):
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def compile_sources(agent_dir):
    for name in ("app.py", "birthdays_bridge.py"):
        fd, pyc_name = tempfile.mkstemp(prefix=name + ".", suffix=".pyc", dir=agent_dir)
        os.close(fd)
        try:
            py_compile.compile(str(agent_dir / name), cfile=pyc_name, doraise=True)
        finally:
            if os.path.exists(pyc_name):
                os.unlink(pyc_name)


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=str(agent_dir), check=True)


def wait_health(timeout=240):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as response:
                if response.status == 200 and json.loads(response.read().decode("utf-8")).get("status") == "ok":
                    return
        except Exception as exc:
            last_error = type(exc).__name__
        time.sleep(2)
    raise RuntimeError(f"Контейнер не прошёл /health: {last_error or 'таймаут'}")


def check_contacts(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки.")
    request = urllib.request.Request("http://127.0.0.1:8000/contacts/status", headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail", "")
        except Exception:
            detail = ""
        raise RuntimeError("Проверка iCloud Contacts не прошла: " + (detail or f"HTTP {exc.code}"))
    if not payload.get("connected") or not payload.get("read_only"):
        raise RuntimeError("iCloud Contacts не подтвердил безопасное подключение только для чтения.")
    print(f"iCloud Contacts подключён. Адресных книг: {payload.get('addressbooks_count')}.")
    print("Проверка ничего не записывала: ни контакты, ни события не изменялись.")


def main():
    parser = argparse.ArgumentParser(description="Релиз 4.6.0 — дни рождения iCloud Contacts")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}.")
    original_app = app_path.read_bytes()
    if MARKER.encode() in original_app and b'BOT_RELEASE = "4.6.0"' in original_app:
        print(f"Релиз {RELEASE} уже установлен. Файлы не менял.")
        if not args.no_deploy:
            wait_health(timeout=30)
            check_contacts(agent_dir)
        return
    patched_app = patch_source(original_app.decode("utf-8")).encode("utf-8")

    originals = {}
    modes = {}
    for name in ("app.py", "birthdays_bridge.py"):
        path = agent_dir / name
        originals[name] = path.read_bytes() if path.exists() else None
        modes[name] = (path.stat().st_mode & 0o777) if path.exists() else None
    backup_dir = agent_dir / "backups" / ("birthdays_pack10_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name, content in originals.items():
        if content is not None:
            backup = backup_dir / name
            backup.write_bytes(content)
            os.chmod(backup, modes[name])

    deploy_lock = agent_dir / "data" / "reliability_deploying"
    deploy_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_atomic(agent_dir / "app.py", patched_app, modes["app.py"] or 0o644)
        write_atomic(agent_dir / "birthdays_bridge.py", payload_bytes("birthdays_bridge.py"), modes["birthdays_bridge.py"] or 0o644)
        compile_sources(agent_dir)
        print(f"Код релиза {RELEASE} проверен. Резервные копии: {backup_dir}")
        if args.no_deploy:
            print("Docker и iCloud не вызывались. .env не изменён.")
            return
        deploy_lock.touch()
        run_compose(agent_dir)
        wait_health()
        check_contacts(agent_dir)
    except Exception:
        print("Ошибка запуска или проверки. Восстанавливаю прежние файлы…", file=sys.stderr)
        for name, content in originals.items():
            path = agent_dir / name
            if content is None:
                if path.exists():
                    path.unlink()
            else:
                write_atomic(path, content, modes[name])
        if not args.no_deploy:
            try:
                run_compose(agent_dir)
                wait_health(timeout=90)
            except Exception as rollback_exc:
                print("Перезапуск после отката не прошёл: " + type(rollback_exc).__name__, file=sys.stderr)
        raise
    finally:
        try:
            deploy_lock.unlink()
        except FileNotFoundError:
            pass
    print(f"Готово: релиз {RELEASE}. Используйте /birthdays или /calendar.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
