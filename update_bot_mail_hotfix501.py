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

RELEASE = "5.0.1"
MARKER = "# BOT_MAIL_SECURITY_HOTFIX_V1"
OLD_APP_SHA256 = "ef809c7c3ddc9184b8b82825080b170e8f7ae754152e6902719cfaf5dcb81b09"
EXPECTED_SHA256 = {
    "app.py": "3bf77a7e123cc0f8e0a362365548db3b8dc7e3d1c3adfbdd4663fb12de8c2420",
    "mail_assistant.py": "bb287ee0127ff8fc857924d407eb346fbbc0eca632702dcf6003e764105ff4ac",
    "patches.json": "9c0cf0885333a95defb263e73c38a4c1b63a7472b190aba69f3240f660369d16"
}
PAYLOADS = {
    'mail_assistant.py': (
        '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'
        'D+9Zs6tOz6iiJgRYmt/t/wOQ2x1e'
    ),
    'patches.json': (
        'eNqL5lKo5lJQUMpJTErNUbJSUMrIL0nLrIg3VNIBCefnpIAEnfxD4oNcfVwdg10VbBVilEz1DPQMYpRi8iCq8lLLcakyBKlSVgBJ+Tp6+sQHuzqHBnmGRMZ7'
        '+Ie4eUbEhxkCDeFSqOWKBQCTVSPr'
    )
}


def payload_bytes(name):
    data = zlib.decompress(base64.b64decode(PAYLOADS[name]))
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256[name]:
        raise RuntimeError(f"Внутренняя проверка {name} не прошла. Ничего не изменено.")
    return data


def new_app_bytes(original):
    if MARKER.encode() in original and b'BOT_RELEASE = "5.0.1"' in original:
        if hashlib.sha256(original).hexdigest() != EXPECTED_SHA256["app.py"]:
            raise RuntimeError("Метка релиза 5.0.0 найдена, но app.py изменён вручную. Остановлено без изменений.")
        return original
    if hashlib.sha256(original).hexdigest() != OLD_APP_SHA256:
        raise RuntimeError("app.py отличается от проверенной серверной версии 5.0.0. Файл не изменён.")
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
    parser = argparse.ArgumentParser(description="Релиз 5.0.1 — защита от лишних задач")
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
    print(f"Готово: релиз {RELEASE}. Откройте /mail. Сервисные уведомления больше не создают поручения из условных советов.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
