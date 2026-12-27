#!/usr/bin/env python3
"""Релиз 5.0.0: автономная Яндекс Почта без SMTP и окончательного удаления."""
import argparse
import base64
import getpass
import hashlib
import imaplib
import json
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

RELEASE = "5.0.0"
MARKER = "# BOT_MAIL_PACK11_V1"
OLD_APP_SHA256 = "8725ac2edc16faf3382c3bc25d85f1f4ada0c4f887540390fc44eb28e864c437"
EXPECTED_SHA256 = {
    "app.py": "ef809c7c3ddc9184b8b82825080b170e8f7ae754152e6902719cfaf5dcb81b09",
    "mail_assistant.py": "45fde294bfc3796a29e3a04119199481272e473847c5ff73a9b52a8aea42ff12",
    "patches.json": "2bdcb10e18c71af88cb08c70b636cb8fd5c188170b5f54040bf25e91953704c7"
}
PAYLOADS = {
    'mail_assistant.py': (
        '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'
        'dtHxGVXUgIBKi7v9f7Svwx4='
    ),
    'patches.json': (
        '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'
    )
}


def payload_bytes(name):
    data = zlib.decompress(base64.b64decode(PAYLOADS[name]))
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256[name]:
        raise RuntimeError(f"Внутренняя проверка {name} не прошла. Ничего не изменено.")
    return data


def new_app_bytes(original):
    if MARKER.encode() in original and b'BOT_RELEASE = "5.0.0"' in original:
        if hashlib.sha256(original).hexdigest() != EXPECTED_SHA256["app.py"]:
            raise RuntimeError("Метка релиза 5.0.0 найдена, но app.py изменён вручную. Остановлено без изменений.")
        return original
    if hashlib.sha256(original).hexdigest() != OLD_APP_SHA256:
        raise RuntimeError("app.py отличается от проверенной серверной версии 4.6.0. Файл не изменён.")
    src = original.decode("utf-8")
    for item in json.loads(payload_bytes("patches.json").decode("utf-8")):
        count = src.count(item["old"])
        if count != 1:
            raise RuntimeError(f"Блок {item['label']}: ожидалось 1 совпадение, найдено {count}. Файл не изменён.")
        src = src.replace(item["old"], item["new"], 1)
    if hashlib.sha256(src.encode("utf-8")).hexdigest() != EXPECTED_SHA256["app.py"]:
        raise RuntimeError("Результат не совпал с проверенным релизом 5.0.0.")
    compile(src, "app.py", "exec")
    return src.encode("utf-8")


def env_values(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
    return result


def env_update_bytes(original, updates):
    lines = original.decode("utf-8").splitlines() if original else []
    remaining = dict(updates)
    output = []
    for line in lines:
        if line and not line.lstrip().startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in remaining:
                output.append(key + "=" + remaining.pop(key))
                continue
        output.append(line)
    for key, value in remaining.items():
        output.append(key + "=" + value)
    return ("\n".join(output).rstrip() + "\n").encode("utf-8")


def mail_credentials(agent_dir, reconfigure=False):
    current = env_values(agent_dir / ".env")
    address = current.get("YANDEX_EMAIL", "").strip().lower()
    password = current.get("YANDEX_APP_PASSWORD", "").strip()
    if reconfigure or not address or not password:
        print("Подключение Яндекс Почты. Основной пароль не нужен.")
        entered = input("Полный адрес Яндекс Почты: ").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", entered):
            raise RuntimeError("Некорректный адрес почты. Ничего не изменено.")
        address = entered
        password = getpass.getpass("Пароль приложения Яндекса (ввод скрыт): ").strip()
    password = "".join(password.split())
    if len(password) < 8:
        raise RuntimeError("Пароль приложения пустой или слишком короткий. Ничего не изменено.")
    updates = {
        "YANDEX_EMAIL": address,
        "YANDEX_APP_PASSWORD": password,
        "YANDEX_IMAP_HOST": current.get("YANDEX_IMAP_HOST", "imap.yandex.com") or "imap.yandex.com",
        "YANDEX_IMAP_PORT": current.get("YANDEX_IMAP_PORT", "993") or "993",
        "MAIL_POLL_SECONDS": current.get("MAIL_POLL_SECONDS", "300") or "300",
        "MAIL_AUTOMATION": current.get("MAIL_AUTOMATION", "1") or "1",
        "MAIL_AUTOMOVE": current.get("MAIL_AUTOMOVE", "1") or "1",
        "MAIL_AUTODRAFT": current.get("MAIL_AUTODRAFT", "1") or "1",
    }
    return updates


def test_imap_login(updates):
    host = updates.get("YANDEX_IMAP_HOST", "imap.yandex.com")
    try:
        port = int(updates.get("YANDEX_IMAP_PORT", "993"))
    except ValueError:
        raise RuntimeError("Некорректный порт IMAP.")
    connection = None
    try:
        connection = imaplib.IMAP4_SSL(host, port, timeout=40)
        connection.login(updates["YANDEX_EMAIL"], updates["YANDEX_APP_PASSWORD"])
        kind, _ = connection.select("INBOX", readonly=True)
        if kind != "OK":
            raise RuntimeError("Яндекс не открыл входящие в режиме чтения.")
    except imaplib.IMAP4.error as exc:
        raise RuntimeError("Яндекс отклонил вход. Проверьте IMAP и пароль приложения, не основной пароль.") from exc
    except Exception as exc:
        raise RuntimeError("Проверка Яндекс Почты не прошла: " + type(exc).__name__) from exc
    finally:
        if connection is not None:
            try:
                connection.logout()
            except Exception:
                pass
    print("Яндекс Почта доступна. Проверка только читала входящие; письма не изменялись.")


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
        raise RuntimeError(f"Проверка {path} не прошла: " + (detail or f"HTTP {exc.code}"))


def check_mail_api(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки.")
    status = api_request("/mail/status", key)
    if not status.get("configured"):
        raise RuntimeError("Приложение не видит настройки Яндекс Почты.")
    if status.get("send_enabled") or status.get("smtp_configured") or status.get("permanent_delete_enabled"):
        raise RuntimeError("Проверка безопасности: отправка или удаление оказались доступны.")
    live = api_request("/mail/test", key, method="POST", payload={})
    if not live.get("connected") or live.get("messages_changed") != 0:
        raise RuntimeError("Живой контейнер не подтвердил безопасное подключение к Яндекс Почте.")
    print("Почтовый API работает. SMTP выключен, окончательное удаление отсутствует.")


def main():
    parser = argparse.ArgumentParser(description="Релиз 5.0.0 — автономная Яндекс Почта")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    parser.add_argument("--no-configure", action="store_true", help="Только для теста/ручной настройки .env")
    parser.add_argument("--reconfigure", action="store_true", help="Сменить адрес или пароль приложения")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}.")
    original_app = app_path.read_bytes()
    patched_app = new_app_bytes(original_app)
    already = hashlib.sha256(original_app).hexdigest() == EXPECTED_SHA256["app.py"]
    if already and not args.reconfigure:
        print(f"Релиз {RELEASE} уже установлен. Файлы не менял.")
        if not args.no_deploy:
            wait_health(timeout=30)
            check_mail_api(agent_dir)
        return

    updates = None
    if not args.no_configure and not args.no_deploy:
        updates = mail_credentials(agent_dir, reconfigure=args.reconfigure)
        test_imap_login(updates)

    names = ("app.py", "mail_assistant.py", "requirements.txt", ".env")
    originals, modes = {}, {}
    for name in names:
        path = agent_dir / name
        originals[name] = path.read_bytes() if path.exists() else None
        modes[name] = (path.stat().st_mode & 0o777) if path.exists() else None
    backup_dir = agent_dir / "backups" / ("mail_pack11_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name, content in originals.items():
        if content is not None:
            backup = backup_dir / name
            backup.write_bytes(content)
            os.chmod(backup, 0o600 if name == ".env" else modes[name])

    requirements = originals["requirements.txt"] or b""
    text = requirements.decode("utf-8")
    if not re.search(r"(?m)^pypdf(?:[<>=]|$)", text):
        text = text.rstrip() + "\npypdf>=5,<7\n"
    patched_requirements = text.encode("utf-8")

    deploy_lock = agent_dir / "data" / "reliability_deploying"
    deploy_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_atomic(agent_dir / "app.py", patched_app, modes["app.py"] or 0o644)
        write_atomic(agent_dir / "mail_assistant.py", payload_bytes("mail_assistant.py"), modes["mail_assistant.py"] or 0o644)
        write_atomic(agent_dir / "requirements.txt", patched_requirements, modes["requirements.txt"] or 0o644)
        if updates is not None:
            env_data = env_update_bytes(originals[".env"] or b"", updates)
            write_atomic(agent_dir / ".env", env_data, 0o600)
        compile_sources(agent_dir)
        print(f"Код релиза {RELEASE} проверен. Резервные копии: {backup_dir}")
        if args.no_deploy:
            print("Docker и Яндекс не вызывались. .env не изменён.")
            return
        deploy_lock.touch()
        run_compose(agent_dir)
        wait_health()
        check_mail_api(agent_dir)
    except Exception:
        print("Ошибка запуска или проверки. Восстанавливаю прежние файлы и настройки…", file=sys.stderr)
        for name, content in originals.items():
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
    print(f"Готово: релиз {RELEASE}. Откройте /mail. Старый архив автоматически не обрабатывается; для проверки последних писем используйте /mail_check 3.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
