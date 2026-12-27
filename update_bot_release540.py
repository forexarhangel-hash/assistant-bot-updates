#!/usr/bin/env python3
"""Релиз 5.4.0: CI, наблюдаемость почты, меню и настройки дайджеста."""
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

RELEASE = "5.4.0"
OLD_SHA256 = {'app.py': 'e257564215af994d5d718b291b763ae396b2acd1e4813ba54d30ddd3691af2bf', 'mail_assistant.py': '15a55148d2b2eb3278b3a623f8a96ce9ac6d319e442f169171a884ba103e1e37', 'requirements.txt': 'f92c095ddc422d5bb4f6c73d90a928e065442ab62535375a09564c6f34ff6ecb', 'Dockerfile': '04ff6b3bca889f8077a0a98eee70240d7884bdcfa2cda5dee10b82c0f97a2fd6'}
TARGET_SHA256 = {'app.py': 'e340d131370ad737694c408c6fb90672b903bbe8d1d81c4ff3988a5920d3704c', 'mail_assistant.py': 'fb917f21a7ad6ee523a22f44d3f52970686579174eda374e63436a5fb20f73bd', 'requirements.txt': 'b2451840a64e525df0ddaf01c2455f9f43b7fbcc514b42cf0d9b7dfecc049f36', 'requirements.lock': '60a1486c228ce9d9a9d5c50e753dfd05e801fa148eab3ba5495c50bb91af1021', 'Dockerfile': '70f77255b9d09dc9158b599a8f0a88971f0069364dd211c6ae4c84ba907d0fd7'}
BUNDLE_SHA256 = "6ec84f683f9dc356a72a06765e29b3bedb8c60e2867211b939d33cd36932930a"
BUNDLE_PAYLOAD = (
    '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'
    'Ka3X6I8swKWffz9aF+9HK62v/z8p2AY3'
)


def bundle():
    data = zlib.decompress(base64.b64decode(BUNDLE_PAYLOAD))
    if hashlib.sha256(data).hexdigest() != BUNDLE_SHA256:
        raise RuntimeError("Внутренняя проверка обновления не прошла. Ничего не изменено.")
    return json.loads(data.decode("utf-8"))


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def patched_bytes(name, original, patches):
    current = sha_bytes(original)
    if current == TARGET_SHA256[name]:
        return original
    if current != OLD_SHA256[name]:
        raise RuntimeError(name + " отличается от проверенной версии 5.3.0. Файл не изменён.")
    source = original.decode("utf-8")
    for index, item in enumerate(patches[name], 1):
        count = source.count(item["old"])
        if count != 1:
            raise RuntimeError(name + ": блок " + str(index) + " имеет " + str(count) + " совпадений вместо одного.")
        source = source.replace(item["old"], item["new"], 1)
    result = source.encode("utf-8")
    if sha_bytes(result) != TARGET_SHA256[name]:
        raise RuntimeError(name + ": итог не совпал с проверенным релизом 5.4.0.")
    compile(source, name, "exec")
    return result


def static_bytes(name, original, files):
    if original is not None and sha_bytes(original) == TARGET_SHA256[name]:
        return original
    if original is not None and name in OLD_SHA256 and sha_bytes(original) != OLD_SHA256[name]:
        raise RuntimeError(name + " отличается от проверенной версии 5.3.0. Файл не изменён.")
    if original is None and name != "requirements.lock":
        raise RuntimeError("Не найден обязательный файл " + name)
    result = files[name].encode("utf-8")
    if sha_bytes(result) != TARGET_SHA256[name]:
        raise RuntimeError(name + ": эталонная контрольная сумма не совпала.")
    return result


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
    for name in ("app.py", "mail_assistant.py"):
        fd, pyc_name = tempfile.mkstemp(prefix=name + ".", suffix=".pyc", dir=agent_dir)
        os.close(fd)
        try:
            py_compile.compile(str(agent_dir / name), cfile=pyc_name, doraise=True)
        finally:
            if os.path.exists(pyc_name):
                os.unlink(pyc_name)


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=str(agent_dir), check=True)


def wait_health(timeout=240, expected_release=None, deep=False):
    deadline = time.time() + timeout
    last_error = None
    url = "http://127.0.0.1:8000/health" + ("?deep=1" if deep else "")
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                data = json.loads(response.read().decode("utf-8"))
                runtime = data.get("runtime") or {}
                mail_ok = not runtime.get("mail_configured") or runtime.get("mail_ok")
                if response.status == 200 and data.get("status") == "ok" and (not deep or mail_ok):
                    if expected_release and data.get("release") != expected_release:
                        last_error = "неожиданный релиз " + str(data.get("release"))
                    else:
                        return data
        except Exception as exc:
            last_error = type(exc).__name__
        time.sleep(2)
    raise RuntimeError("Контейнер не прошёл /health: " + str(last_error or "таймаут"))


def api_request(path, key, method="GET", payload=None, timeout=60):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        "http://127.0.0.1:8000" + path, data=data, method=method,
        headers={"x-api-key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail", "")
        except Exception:
            detail = ""
        raise RuntimeError("Проверка " + path + " не прошла: " + (detail or "HTTP " + str(exc.code)))


def api_error_status(path, key):
    request = urllib.request.Request("http://127.0.0.1:8000" + path, headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=20):
            return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def check_mail_api(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки.")
    status = api_request("/mail/status", key)
    if not status.get("configured") or not status.get("runtime_ok"):
        raise RuntimeError("Почтовый цикл не подтвердил работоспособность.")
    if status.get("send_enabled") or status.get("smtp_configured") or status.get("permanent_delete_enabled"):
        raise RuntimeError("Проверка безопасности: отправка или удаление оказались доступны.")
    for path, field in (("/mail/rules", "items"), ("/mail/review", "count"), ("/mail/followups", "items")):
        data = api_request(path, key)
        if field not in data:
            raise RuntimeError("Почтовый API не прошёл проверку: " + path)
    if api_error_status("/mail/messages/999999999", key) != 404:
        raise RuntimeError("Несуществующее письмо не вернуло ожидаемый HTTP 404.")
    live = api_request("/mail/test", key, method="POST", payload={})
    if not live.get("connected") or live.get("messages_changed") != 0:
        raise RuntimeError("Живой контейнер не подтвердил безопасное подключение к Яндекс Почте.")
    print("Deep health, почта и коды ошибок работают. Отправка и окончательное удаление отключены.")


def main():
    parser = argparse.ArgumentParser(description="Релиз 5.4.0 — наблюдаемость, меню и дайджест")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    names = ("app.py", "mail_assistant.py", "requirements.txt", "requirements.lock", "Dockerfile")
    if not (agent_dir / "app.py").is_file() or not (agent_dir / "mail_assistant.py").is_file():
        raise RuntimeError("Не найдены app.py и mail_assistant.py в " + str(agent_dir))
    bundle_data = bundle()
    originals = {name: (agent_dir / name).read_bytes() if (agent_dir / name).exists() else None for name in names}
    patched = {}
    for name in ("app.py", "mail_assistant.py"):
        patched[name] = patched_bytes(name, originals[name], bundle_data["patches"])
    for name in ("requirements.txt", "requirements.lock", "Dockerfile"):
        patched[name] = static_bytes(name, originals[name], bundle_data["files"])
    current = {name: sha_bytes(data) if data is not None else None for name, data in originals.items()}
    expected_current = {name: TARGET_SHA256[name] for name in names}
    if current == expected_current:
        print("Релиз " + RELEASE + " уже установлен. Файлы не менял.")
        if not args.no_deploy:
            wait_health(timeout=45, expected_release=RELEASE, deep=True)
            check_mail_api(agent_dir)
        return

    backup_names = names + (".env",)
    backup_originals, modes = {}, {}
    for name in backup_names:
        path = agent_dir / name
        backup_originals[name] = path.read_bytes() if path.exists() else None
        modes[name] = (path.stat().st_mode & 0o777) if path.exists() else None
    backup_dir = agent_dir / "backups" / ("release540_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name, content in backup_originals.items():
        if content is not None:
            backup = backup_dir / name
            backup.write_bytes(content)
            os.chmod(backup, 0o600 if name == ".env" else modes[name])

    deploy_lock = agent_dir / "data" / "reliability_deploying"
    deploy_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        for name, data in patched.items():
            write_atomic(agent_dir / name, data, modes[name] or 0o644)
        compile_sources(agent_dir)
        print("Код релиза " + RELEASE + " проверен. Резервные копии: " + str(backup_dir))
        if args.no_deploy:
            print("Docker и Яндекс не вызывались. .env не изменён.")
            return
        deploy_lock.touch()
        run_compose(agent_dir)
        wait_health(expected_release=RELEASE, deep=True)
        check_mail_api(agent_dir)
    except Exception:
        print("Ошибка запуска или проверки. Восстанавливаю прежние файлы…", file=sys.stderr)
        for name, content in backup_originals.items():
            path = agent_dir / name
            if content is None:
                if path.exists():
                    path.unlink()
            else:
                write_atomic(path, content, 0o600 if name == ".env" else modes[name])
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
    print("Готово: релиз " + RELEASE + ". Главное меню сокращено; настройки: /mail → «Настройки дайджеста».")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ОШИБКА: " + str(error), file=sys.stderr)
        sys.exit(1)
