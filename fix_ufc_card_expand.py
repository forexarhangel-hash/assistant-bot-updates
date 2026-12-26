#!/usr/bin/env python3
"""Релиз 4.4.2: кнопка «Развернуть кард» без подписки на турнир."""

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

MARKER = "# BOT_UFC_CARD_EXPAND_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


EXPAND_CODE = r'''# BOT_UFC_CARD_EXPAND_V1
def ufc_card_text(event, fights):
    lines = [f"<b>Кард: {ux_escape(event.get('name', ''))}</b>", ""]
    dt = ufc_event_local_dt(event)
    if dt:
        lines.append(ux_escape(dt.strftime("%d.%m.%Y %H:%M") + " · " + ufc_place_text(event)))
        lines.append("")
    if not fights:
        lines.append("Кард пока не опубликован источником — появится ближе к турниру.")
        return "\n".join(lines)
    shown = list(reversed(fights))
    for index, fight in enumerate(shown, 1):
        lines.append(f"{index}. {ux_escape(fight)}")
    lines.extend(["", f"Всего боёв: {len(fights)} · от главного к первому."])
    return "\n".join(lines)


def ufc_show_card(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        send_msg(chat_id, "Турнир уже ушёл из кэша. Обновите список через /ufc.")
        return
    sub = (cache.get("subscriptions") or {}).get(event_id)
    try:
        fights, fresh = ufc_fetch_event_card(event_id)
        if fresh.get("date_utc"):
            event["date_utc"] = fresh["date_utc"]
        if sub is not None:
            sub["fights"] = fights
            sub["card_seeded"] = True
            sub["last_card_check"] = now_nsk().timestamp()
        ufc_save_cache(cache)
    except Exception as exc:
        if sub and sub.get("fights"):
            fights = sub["fights"]
        else:
            send_msg(chat_id, f"Не удалось получить кард: {safe_runtime_error(exc)[:200]}")
            return
    text = ufc_card_text(event, fights)
    if sub:
        rows = [[("👁 Не следить", f"ufcunsub:{event_id}")]]
    else:
        rows = [[("👁 Следить за турниром", f"ufcsub:{event_id}")]]
    rows.append([("К турниру", f"ufcdet:{event_id}"), ("К списку UFC", "ufc:back")])
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")

'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_UFC_MAIN_EVENT_FIX_V1" not in src or 'BOT_RELEASE = "4.4.1"' not in src:
        raise RuntimeError("Сначала установите hotfix главного боя, версию 4.4.1. Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.4.1"\n# BOT_UFC_MAIN_EVENT_FIX_V1', 'BOT_RELEASE = "4.4.2"\n# BOT_UFC_MAIN_EVENT_FIX_V1', "версия")
    src = replace_exact(src, "def ufc_subscribe(", EXPAND_CODE + "def ufc_subscribe(", "функции разворота")
    src = replace_exact(src, '''        rows.append([("👁 Следить за турниром", f"ufcsub:{event_id}")])
    rows.append([("К списку UFC", "ufc:back")])''', '''        rows.append([("Развернуть кард", f"ufccard:{event_id}"), ("👁 Следить", f"ufcsub:{event_id}")])
    rows.append([("К списку UFC", "ufc:back")])''', "кнопка без подписки")
    src = replace_exact(src, '''        rows.append([("👁 Не следить", f"ufcunsub:{event_id}")])
    else:''', '''        rows.append([("Развернуть кард", f"ufccard:{event_id}"), ("👁 Не следить", f"ufcunsub:{event_id}")])
    else:''', "кнопка в подписке")
    src = replace_exact(src, '''    if data.startswith("ufcdet:"):
''', '''    if data.startswith("ufccard:"):
        try:
            ufc_show_card(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось развернуть кард: {str(e)[:200]}")
        return

    if data.startswith("ufcdet:"):
''', "callback разворота")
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
    parser = argparse.ArgumentParser(description="Релиз 4.4.2 — разворот карда UFC")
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
        print("Релиз 4.4.2 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_card_expand_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufccard_", suffix=".py", dir=agent_dir)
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
    print("Готово: кнопка «Развернуть кард» установлена. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
