#!/usr/bin/env python3
"""Hotfix 5.4.1: достоверные предупреждения и сохранение первичной ошибки почты."""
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

RELEASE = "5.4.1"
PREVIOUS_RELEASE = "5.4.0"
OLD_SHA256 = "e340d131370ad737694c408c6fb90672b903bbe8d1d81c4ff3988a5920d3704c"
TARGET_SHA256 = "ef85bb95db40c1b7e490e4f0ccbb06458915cc66d1dd77bc778b253c08c00c63"
PATCHES_SHA256 = "ec3e5c47db35d28c2e110104825f84192d2859ad4cabb11331d93f53f4d9d127"
PATCHES_PAYLOAD = (
    'eNrdV+tq40YUfpVB+2Nl1oiE3f3j4kJalG4gm0LjLoUoCNUeJWoUyWikpEsw5EIvy5aaQunfvkKSxlttHDuvMHqFPknPGcmyJEuO'
    'U9q0VAZbnjlz5ju378xsHUmu3ZEa0keftvTP1HV1ZVMlTaJJz5VnypImSXXJoYcV88sw36tPNDwiKPP56sf6y5W1DV19pW609NW1'
    'L/RXy5qDU5tqq7W28ckmDK6rqeK5y+JJmFjXX6gr660XOPP82XKFzikYkjyWSajnuR6xGNlwHdrQHJJ5qON7r7c0yTaYr7t7mrQN'
    'xjnu4VSK2mzuIqE9XscMk+pe4PjWPo3HZfFdu2u5bvjpzqlf/jYL5kHWJPgsim7pX/RKPrLMN3wKwvuGZeu71LD9Xd2wqZcsONIk'
    'o+1bB1STGqTlBbQOhqK2BurSHbYn1xSLuabr7Ru+XOvFUJhxQPWvmOvIm62VlipSqh7vVcuF5c7tU8tmgOSmqhHl5BJnNqpdmYgv'
    'YsfUkR1qEmGB7bpduZaEs+tZji9r0kuYIQZjFqxzfIIyqMLzaUeT6sS0A7bbRJOSOJogH3iUTfOk69EDyw2Y3n7dtqmOArQD06sG'
    'JE8scrgLY8IxmWSCPCiklpUATeEobdcxrR3Yr5MCzz6AI7B92AuZQ+m6ti3XZqVAbSyo7FA0WfiSaVKZRqHVsBgtIkE/qSIUpibx'
    'X6NjPuaXfAC/1/yc8N/5efw3+p4P+AiGohPCx/Av5Bcowm94SPgtD6MTELhpkKMY09bjGM7j7R4guhs827O6XYxNjRhOp9z5f82u'
    'xKwBf8dHUT/q5+Aj9HH0XXQavSVg5pvoJwJWDkh0Fp3A4DEYOIoN/4CAgqvoDBzAhzAEr9GP0Rt4ew9Kcn4LlVKTGXU6eieguoBq'
    'QlTdw6DLKkLruH6Vh6r8QNuu15kUmBzXdymS8oQvPgsUQPGZYRQZQR1QSPRssQnC/LpNuz5RxY/lOlCsOFawLUX5pEmW81NV8HCf'
    'vGSFY+q4X8E7vme06ZdGe08RRKKDRDE+EJsU1YdN8rQkGrMUUO0gUSbNWSRVPhKr9FlPzTW2wPL1qZbMriivMJvSrvx0CcbTnvFP'
    'M61peZOmmevppfQKqneoEIOKE3WHjAQcNOYXol4vYOR0UtsJLWVPCQ/Gz49Iwqe3yCb8mgBXDhISgbE+oAyRPoGWzuB9FL2NyTQ1'
    'K2HXP45/jkkJvpBkzmc4LEzmL3EVEpegLZQdCvIK+UC5DwVXpBZ4xbecgP7PWlEmo65hy5Hg/TEfRj+gtoHoHbHWMb8unjfvSezT'
    'vVBd9E2mw4TYdk5EBE/hu49DUb9sv8WJfj7JV9VdBeAzdD+/Ai/cTPMKIjAv78IynQ/ZJdqB51FnamVszxOC51FNgpeyQ+kMGSf9'
    'OOOwxl3uzG28YD/KrakV212GbkXLI0nLM/zYqolB+F7Cu/doccBcvwAnHWOV8WFMQBj3WywLkZenEF8oEBRANrqCUJ/z3zD4Ig1C'
    'rEc4MQ1gbCyyGsgZJy5FXiDVvcdh4Go8PgnyuhLK36EASdRMsgn2g2KMvhV6h0rRnrJmK5iZ+a5HFdvd0fEaAxeKJbxJifSLDw3J'
    '1aSOVy7hN3FNwZdeIRr16UWmePMrpGgJmC6Q3AMcIjIJ+N87TPS2/wS4n0L9'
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
        raise RuntimeError("app.py отличается от проверенной версии 5.4.0. Файл не изменён.")
    source = original.decode("utf-8")
    for index, item in enumerate(patches(), 1):
        count = source.count(item["old"])
        if count != 1:
            raise RuntimeError("Блок обновления " + str(index) + " имеет " + str(count) + " совпадений вместо одного.")
        source = source.replace(item["old"], item["new"], 1)
    result = source.encode("utf-8")
    if sha256(result) != TARGET_SHA256:
        raise RuntimeError("Итог не совпал с проверенным релизом 5.4.1.")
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
    parser = argparse.ArgumentParser(description="Hotfix 5.4.1 — достоверные предупреждения почты")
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
        print("Релиз 5.4.1 уже установлен. Файлы не менял.")
    else:
        backup = agent_dir / "backups" / ("release541_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        backup.mkdir(parents=True, exist_ok=False)
        (backup / "app.py").write_bytes(original)
        write_atomic(app_path, result)
        compile_source(agent_dir)
        print("Код релиза 5.4.1 проверен. Резервная копия: " + str(backup))
    if args.no_deploy:
        print("Docker и Яндекс не вызывались. Остальные файлы и .env не изменены.")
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
    print("Готово: релиз 5.4.1, deep health и /mail/status успешны. Отправка и удаление писем отключены.")


if __name__ == "__main__":
    main()
