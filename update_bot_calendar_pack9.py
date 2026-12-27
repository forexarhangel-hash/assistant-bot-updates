#!/usr/bin/env python3
"""Релиз 4.5.0: iCloud Calendar для Telegram-бота и защищённого API Kimi.

Секреты запрашиваются интерактивно и сохраняются только в /root/agent/.env.
При ошибке развёртывания или проверки iCloud восстанавливаются прежние файлы и .env.
"""
import argparse
import base64
import getpass
import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

RELEASE = "4.5.0"
MARKER = "# BOT_CALENDAR_PACK9_V1"
OLD_APP_SHA256 = "136b52cebf8315f615787fecae209cff0a062a1c6df5ef1e370e71447b1dec4b"
EXPECTED_SHA256 = {
    "app.py": "9ce104b167b80838393cadd44c312e48877e7328000f75b779b56cec5982282a",
    "calendar_bridge.py": "c2ffb941742686239ed10b5a44403d75fe0ce1b2ad9a93e47071591d52244ef1",
    "requirements.txt": "077fbfcf4dc654609dc3c9c4c8b26e23be7e4fe2038dd46cf26f181eeff6f0aa",
    "patches.json": "55436436303a6b1659fe97ea0dccf59844e279ebdad5747937671618bc837034",
}
PAYLOADS = {
    "calendar_bridge.py": (
        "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"
    ),
    "patches.json": (
        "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"
    ),
}
ENV_KEYS = ("APPLE_ID", "APPLE_APP_PASSWORD", "CALENDAR_ASSISTANT_NAME", "CALENDAR_TIMEZONE", "ICLOUD_CALDAV_URL")


def payload_bytes(name):
    data = zlib.decompress(base64.b64decode(PAYLOADS[name]))
    actual = hashlib.sha256(data).hexdigest()
    if actual != EXPECTED_SHA256[name]:
        raise RuntimeError(f"Внутренняя проверка {name} не прошла. Ничего не изменено.")
    return data


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def patch_source(src):
    if MARKER in src and 'BOT_RELEASE = "4.5.0"' in src:
        return src
    if src.count('BOT_RELEASE = "4.4.5"') != 1:
        raise RuntimeError("Не найдена однозначная метка релиза 4.4.5. Файл не изменён.")
    baseline = sha256_bytes(src.encode("utf-8")) == OLD_APP_SHA256
    import json
    patches = json.loads(payload_bytes("patches.json").decode("utf-8"))
    for item in patches:
        count = src.count(item["old"])
        if count != 1:
            raise RuntimeError(f"Блок {item['label']}: ожидалось 1 совпадение, найдено {count}. Файл не изменён.")
        src = src.replace(item["old"], item["new"])
    if MARKER not in src or 'BOT_RELEASE = "4.5.0"' not in src:
        raise RuntimeError("Внутренняя проверка метки релиза не прошла.")
    if baseline and sha256_bytes(src.encode("utf-8")) != EXPECTED_SHA256["app.py"]:
        raise RuntimeError("Результат правок не совпал с проверенным релизом.")
    compile(src, "app.py", "exec")
    return src


def patch_requirements(text):
    text = text or ""
    for package, version in (("caldav", "2.2.6"), ("icalendar", "6.3.2")):
        lines = [line for line in text.splitlines() if line.strip().lower().startswith(package + "==")]
        required = package + "==" + version
        if lines and lines != [required]:
            raise RuntimeError(f"В requirements.txt уже есть другая версия {package}. Нужна ручная сверка.")
        if not lines:
            text = text.rstrip() + "\n" + required + "\n"
    return text


def env_values(path):
    result = {}
    if not path.exists():
        return result
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def write_atomic(path, data, mode=0o600):
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def set_calendar_env(env_path, apple_id, app_password):
    old_text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    kept = []
    for line in old_text.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
        if key not in ENV_KEYS:
            kept.append(line)
    kept.extend([
        "",
        "# iCloud Calendar: пароль только для этого приложения, не основной пароль Apple",
        f"APPLE_ID={apple_id}",
        f"APPLE_APP_PASSWORD={app_password}",
        "CALENDAR_ASSISTANT_NAME=Ассистент",
        "CALENDAR_TIMEZONE=Asia/Novokuznetsk",
        "ICLOUD_CALDAV_URL=https://caldav.icloud.com/",
    ])
    write_atomic(env_path, ("\n".join(kept).rstrip() + "\n").encode("utf-8"), 0o600)


def configure_credentials(agent_dir, reconfigure=False):
    env_path = agent_dir / ".env"
    current = env_values(env_path)
    if not reconfigure and current.get("APPLE_ID") and current.get("APPLE_APP_PASSWORD"):
        # Дополняем только недостающие безопасные настройки, пароль не выводим.
        set_calendar_env(env_path, current["APPLE_ID"], current["APPLE_APP_PASSWORD"])
        print("Доступ к iCloud: использую уже сохранённые на VPS данные.")
        return
    print("Данные iCloud вводятся один раз и сохраняются только в /root/agent/.env.")
    apple_id = input("Apple ID (e-mail или телефон): ").strip()
    app_password = getpass.getpass("Пароль приложения Apple (ввод скрыт): ").strip()
    if not apple_id or len(app_password) < 8:
        raise RuntimeError("Apple ID и пароль приложения не заданы. Файлы бота не изменены.")
    set_calendar_env(env_path, apple_id, app_password)
    os.chmod(env_path, 0o600)
    print("Доступ сохранён. Пароль не выводится и не включается в резервные копии бота.")


def compile_sources(agent_dir):
    for name in ("app.py", "calendar_bridge.py"):
        path = agent_dir / name
        fd, pyc_name = tempfile.mkstemp(prefix=name + ".", suffix=".pyc", dir=agent_dir)
        os.close(fd)
        try:
            py_compile.compile(str(path), cfile=pyc_name, doraise=True)
        finally:
            if os.path.exists(pyc_name):
                os.unlink(pyc_name)


def run_compose(agent_dir, build=True):
    command = ["docker", "compose", "up", "-d"]
    if build:
        command.append("--build")
    subprocess.run(command, cwd=str(agent_dir), check=True)


def wait_health(timeout=240):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as response:
                payload = json.loads(response.read().decode("utf-8"))
                if response.status == 200 and payload.get("status") == "ok":
                    return
        except Exception as exc:
            last_error = type(exc).__name__
        time.sleep(2)
    raise RuntimeError(f"Контейнер не прошёл /health: {last_error or 'таймаут'}")


def check_calendar_connection(agent_dir):
    key = env_values(agent_dir / ".env").get("AGENT_KEY", "")
    if not key or key == "change-me":
        raise RuntimeError("Не найден существующий AGENT_KEY для локальной проверки API.")
    request = urllib.request.Request("http://127.0.0.1:8000/calendar/status", headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail", "")
        except Exception:
            detail = ""
        raise RuntimeError("Проверка iCloud не прошла: " + (detail or f"HTTP {exc.code}"))
    except Exception as exc:
        raise RuntimeError("Локальная проверка календаря не прошла: " + type(exc).__name__)
    if not payload.get("connected") or payload.get("assistant_calendar") != "Ассистент":
        raise RuntimeError("iCloud не подтвердил наличие календаря «Ассистент».")
    print(f"iCloud подключён. Календарь «Ассистент» найден; доступно календарей: {payload.get('calendars_count')}.")
    print("Проверка только прочитала список календарей. События не создавались и не изменялись.")


def restore_files(agent_dir, originals, modes):
    for name, content in originals.items():
        path = agent_dir / name
        if content is None:
            if path.exists():
                path.unlink()
        else:
            write_atomic(path, content, modes.get(name) or (0o600 if name == ".env" else 0o644))


def reconfigure_existing(agent_dir):
    env_path = agent_dir / ".env"
    original = env_path.read_bytes() if env_path.exists() else None
    mode = (env_path.stat().st_mode & 0o777) if env_path.exists() else 0o600
    try:
        configure_credentials(agent_dir, reconfigure=True)
        run_compose(agent_dir, build=False)
        wait_health(timeout=90)
        check_calendar_connection(agent_dir)
    except Exception:
        if original is None:
            if env_path.exists():
                env_path.unlink()
        else:
            write_atomic(env_path, original, mode)
        run_compose(agent_dir, build=False)
        wait_health(timeout=60)
        raise
    print("Новые данные iCloud проверены. Код бота не менялся.")


def main():
    parser = argparse.ArgumentParser(description="Релиз 4.5.0 — iCloud Calendar")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true", help="Проверить и записать код без Docker и ввода пароля")
    parser.add_argument("--reconfigure", action="store_true", help="Заново спросить Apple ID и пароль приложения")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}.")
    original_app = app_path.read_bytes()

    already_installed = MARKER.encode() in original_app and b'BOT_RELEASE = "4.5.0"' in original_app
    if already_installed:
        if args.reconfigure:
            if args.no_deploy:
                raise RuntimeError("Для смены доступа уберите --no-deploy: нужно перезапустить контейнер и проверить iCloud.")
            reconfigure_existing(agent_dir)
        else:
            print(f"Релиз {RELEASE} уже установлен. Файлы не менял.")
            if not args.no_deploy:
                wait_health(timeout=30)
                check_calendar_connection(agent_dir)
        return
    patched_app = patch_source(original_app.decode("utf-8"))
    original_requirements = (agent_dir / "requirements.txt").read_text(encoding="utf-8") if (agent_dir / "requirements.txt").exists() else ""
    patched_requirements = patch_requirements(original_requirements)

    names = ("app.py", "calendar_bridge.py", "requirements.txt", ".env")
    originals = {}
    modes = {}
    for name in names:
        path = agent_dir / name
        originals[name] = path.read_bytes() if path.exists() else None
        modes[name] = (path.stat().st_mode & 0o777) if path.exists() else None
    backup_dir = agent_dir / "backups" / ("calendar_pack9_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "calendar_bridge.py", "requirements.txt"):
        if originals[name] is not None:
            backup = backup_dir / name
            backup.write_bytes(originals[name])
            if modes[name] is not None:
                os.chmod(backup, modes[name])

    deploy_lock = agent_dir / "data" / "reliability_deploying"
    deploy_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not args.no_deploy:
            configure_credentials(agent_dir, reconfigure=args.reconfigure)
        write_atomic(agent_dir / "app.py", patched_app.encode("utf-8"), modes.get("app.py") or 0o644)
        write_atomic(agent_dir / "calendar_bridge.py", payload_bytes("calendar_bridge.py"), modes.get("calendar_bridge.py") or 0o644)
        write_atomic(agent_dir / "requirements.txt", patched_requirements.encode("utf-8"), modes.get("requirements.txt") or 0o644)
        compile_sources(agent_dir)
        print(f"Код релиза {RELEASE} записан и проверен. Резервные копии: {backup_dir}")
        if args.no_deploy:
            print("Docker и iCloud не вызывались; Apple ID и пароль не запрашивались.")
            return
        deploy_lock.touch()
        run_compose(agent_dir, build=True)
        wait_health()
        check_calendar_connection(agent_dir)
    except Exception:
        if not args.no_deploy:
            print("Запуск или проверка не удались. Восстанавливаю прежние файлы и настройки…", file=sys.stderr)
        restore_files(agent_dir, originals, modes)
        if args.no_deploy:
            raise
        try:
            run_compose(agent_dir, build=True)
            wait_health(timeout=90)
        except Exception as rollback_exc:
            print("Перезапуск после отката не прошёл: " + type(rollback_exc).__name__, file=sys.stderr)
        raise
    finally:
        try:
            deploy_lock.unlink()
        except FileNotFoundError:
            pass
    print(f"Готово: релиз {RELEASE} установлен. Используйте /calendar или главное меню.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
