#!/usr/bin/env python3
"""Пакет 5: мониторинг, повторная доставка, напоминания и проверка backup."""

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

MARKER = "# BOT_RELIABILITY_PACK5_V1"
CRON_NAME = "assistant-bot-watchdog"
CRON_DIR = Path(os.environ.get("ASSISTANT_CRON_DIR", "/etc/cron.d"))


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


def replace_between(src, start, end, new, label):
    if src.count(start) != 1:
        raise RuntimeError(f"Начало блока {label}: ожидалось 1, найдено {src.count(start)}.")
    begin = src.index(start)
    finish = src.find(end, begin)
    if finish < 0:
        raise RuntimeError(f"Не найден конец блока {label}. Файл не изменён.")
    return src[:begin] + new + src[finish:]


RUNTIME_CODE = '''# BOT_RELIABILITY_PACK5_V1
BOT_RELEASE = "4.1.0"
BOT_SETTINGS_FILE = os.path.join(DATA_DIR, "bot_settings.json")
RUNTIME_STATUS_FILE = os.path.join(DATA_DIR, "runtime_status.json")
PROCESS_STARTED_AT = time.time()
TELEGRAM_STALE_AFTER = 150
SCHEDULER_STALE_AFTER = 120
REMINDER_CATCHUP = timedelta(hours=12)


def safe_runtime_error(error):
    text = str(error or "")[:300]
    for secret in (BOT_TOKEN, TODOIST_TOKEN, MOONSHOT_KEY, AGENT_KEY, SVOD_APP_KEY):
        if secret:
            text = text.replace(secret, "***")
    return text


def record_runtime(component, error=None):
    with _lock:
        status = load_json(RUNTIME_STATUS_FILE, {})
        entry = status.setdefault(component, {})
        now = time.time()
        entry["last_beat"] = now
        if error is None:
            entry["last_ok"] = now
        else:
            entry["last_error"] = safe_runtime_error(error)
            entry["last_error_at"] = now
        save_json(RUNTIME_STATUS_FILE, status)


def runtime_component(component, stale_after, now=None):
    now = now or time.time()
    entry = load_json(RUNTIME_STATUS_FILE, {}).get(component, {})
    last_ok = entry.get("last_ok")
    age = max(0, int(now - float(last_ok))) if last_ok else None
    starting = now - PROCESS_STARTED_AT < 180
    ok = age is not None and age <= stale_after
    return {"ok": ok, "age": age, "starting": starting, "entry": entry}


def runtime_health(now=None):
    telegram = runtime_component("telegram", TELEGRAM_STALE_AFTER, now)
    scheduler = runtime_component("scheduler", SCHEDULER_STALE_AFTER, now)
    starting = telegram["starting"] or scheduler["starting"]
    enabled = bool(BOT_TOKEN and OWNER_ID)
    return {
        "ok": enabled and (starting or (telegram["ok"] and scheduler["ok"])),
        "starting": starting,
        "telegram_ok": telegram["ok"],
        "scheduler_ok": scheduler["ok"],
        "telegram_age": telegram["age"],
        "scheduler_age": scheduler["age"],
    }


def runtime_status_lines():
    lines = []
    for component, title, limit in (
        ("telegram", "Фон Telegram", TELEGRAM_STALE_AFTER),
        ("scheduler", "Планировщик", SCHEDULER_STALE_AFTER),
    ):
        info = runtime_component(component, limit)
        age = info["age"]
        if info["ok"]:
            lines.append(f"{title}: ✅ успешный цикл {age} с назад")
        elif info["starting"] and age is None:
            lines.append(f"{title}: ⏳ запускается")
        else:
            age_text = "ещё не было" if age is None else f"{age // 60} мин назад"
            error = info["entry"].get("last_error", "")
            lines.append(f"{title}: ❌ последний успех — {age_text}" + (f"; {ux_escape(error[:100])}" if error else ""))
    return lines


def run_scheduled_operation(state, key, target, now, action):
    retries = state.setdefault("scheduled_retries", {})
    info = retries.get(key, {})
    if info.get("target") != target:
        info = {"target": target, "attempts": 0, "next_attempt": 0}
    if now.timestamp() < float(info.get("next_attempt", 0)):
        return False
    try:
        result = action()
        if result is False:
            raise RuntimeError("Telegram не подтвердил отправку")
    except Exception as exc:
        attempts = int(info.get("attempts", 0)) + 1
        delay = min(900, 60 * (2 ** min(attempts - 1, 3)))
        retries[key] = {
            "target": target, "attempts": attempts,
            "next_attempt": now.timestamp() + delay,
            "last_error": safe_runtime_error(exc),
        }
        save_json(STATE_FILE, state)
        record_runtime("scheduled_jobs", exc)
        return False
    state[key] = target
    retries.pop(key, None)
    save_json(STATE_FILE, state)
    record_runtime("scheduled_jobs")
    return True

'''


SEND_MSG_CODE = '''def send_msg(chat_id, text, buttons=None, parse_mode=None):
    text = str(text)
    chunks = []
    while len(text) > 3800:
        cut = text.rfind("\\n", 0, 3800)
        if cut < 1000:
            cut = 3800
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\\n")
    chunks.append(text)
    success = True
    for i, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if buttons is not None and i == len(chunks) - 1:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        try:
            tg_call("sendMessage", payload)
        except Exception:
            success = False
            traceback.print_exc()
    return success

'''

REMINDERS_CODE = '''def send_due_reminder(t):
    due_dt = task_due_datetime(t)
    text = "<b>Напоминание</b>\\n\\n" + task_card_html(t, project_names_map()) + f"\\n\\nСрок: {due_dt.strftime('%d.%m.%Y %H:%M')}"
    rows = [
        [("✅ Закрыть", f"dask:{t['id']}"), ("Подробнее", f"tdet:{t['id']}")],
        [("Напомнить через час", f"remsnooze:{t['id']}")],
    ]
    return send_buttons(OWNER_ID, text, rows, parse_mode="HTML")


def check_due_reminders(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if not settings.get("reminders"):
        return 0
    quiet = is_quiet_time(now, settings)
    state = load_json(STATE_FILE, {})
    reminded = state.setdefault("reminded_tasks", {})
    snoozes = state.setdefault("reminder_snoozes", {})
    changed = False
    sent = 0
    for t in get_all_tasks():
        due_dt = task_due_datetime(t)
        if not due_dt:
            continue
        key = reminder_key(t)
        if key in reminded:
            continue
        notify_at = due_dt - timedelta(minutes=30)
        snooze_until = float(snoozes.get(key, 0))
        if snooze_until:
            if now.timestamp() < snooze_until:
                continue
            # После snooze разрешена отложенная доставка, но не старше 12 часов.
            if now.timestamp() - snooze_until > REMINDER_CATCHUP.total_seconds():
                continue
        elif not (notify_at <= now <= notify_at + REMINDER_CATCHUP):
            continue
        if quiet:
            continue
        if send_due_reminder(t) is False:
            continue
        reminded[key] = now.timestamp()
        changed = True
        sent += 1
    cutoff = now.timestamp() - 14 * 86400
    for name in ("reminded_tasks", "reminder_snoozes"):
        old = state.get(name, {})
        cleaned = {key: value for key, value in old.items() if float(value or 0) >= cutoff}
        if len(cleaned) != len(old):
            state[name] = cleaned
            changed = True
    if changed:
        save_json(STATE_FILE, state)
    return sent

'''


SCHEDULED_CODE = '''def check_scheduled_operations(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if is_quiet_time(now, settings):
        return
    state = load_json(STATE_FILE, {})
    day = now.strftime("%Y-%m-%d")
    hm = now.strftime("%H:%M")
    if settings.get("morning_digest") and hm >= "08:30" and state.get("last_morning_digest") != day:
        def morning_action():
            if send_msg(OWNER_ID, "Доброе утро! План на сегодня:") is False:
                return False
            return send_today_report(OWNER_ID)
        run_scheduled_operation(state, "last_morning_digest", day, now, morning_action)
    state = load_json(STATE_FILE, {})
    if settings.get("evening_digest") and hm >= "19:30" and state.get("last_evening_digest") != day:
        def evening_action():
            if send_msg(OWNER_ID, "Вечерний итог — сегодняшние и просроченные задачи:") is False:
                return False
            return send_today_report(OWNER_ID)
        run_scheduled_operation(state, "last_evening_digest", day, now, evening_action)
    state = load_json(STATE_FILE, {})
    days_since_sunday = (now.weekday() + 1) % 7
    backup_day = now - timedelta(days=days_since_sunday)
    backup_at = backup_day.replace(hour=20, minute=0, second=0, microsecond=0)
    backup_target = backup_day.strftime("%Y-%m-%d")
    if settings.get("weekly_backup") and now >= backup_at and state.get("last_weekly_backup") != backup_target:
        run_scheduled_operation(
            state, "last_weekly_backup", backup_target, now,
            lambda: send_backup_archive(OWNER_ID, full=False, automatic=True),
        )

'''


BACKUP_CODE = '''def verify_backup_archive(data):
    import io
    import json as json_module
    import sqlite3
    import tempfile
    import zipfile
    if not data:
        raise RuntimeError("Пустой архив резервной копии")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        bad_file = archive.testzip()
        if bad_file:
            raise RuntimeError(f"Повреждён файл в архиве: {bad_file}")
        names = set(archive.namelist())
        if "manifest.json" not in names:
            raise RuntimeError("В архиве нет manifest.json")
        manifest = json_module.loads(archive.read("manifest.json"))
        if "bot_settings.json" in names:
            settings = json_module.loads(archive.read("bot_settings.json"))
            if not isinstance(settings, dict):
                raise RuntimeError("Настройки в архиве имеют неверный формат")
        if "memory.sqlite3" in names:
            fd, path = tempfile.mkstemp(prefix="verify_backup_", suffix=".sqlite3")
            os.close(fd)
            try:
                with open(path, "wb") as handle:
                    handle.write(archive.read("memory.sqlite3"))
                connection = sqlite3.connect(path)
                try:
                    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                    if integrity != "ok":
                        raise RuntimeError(f"SQLite integrity_check: {integrity}")
                    connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
                finally:
                    connection.close()
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
    return {"files": len(names), "release": manifest.get("release", "?"), "verified": True}


def send_backup_archive(chat_id, full=False, automatic=False):
    data = create_backup_archive(full=full)
    verification = verify_backup_archive(data)
    if len(data) > 49 * 1024 * 1024:
        raise RuntimeError("Архив больше 49 МБ — отправка в Telegram невозможна.")
    kind = "полная" if full else "память и настройки"
    caption = ("Автоматическая резервная копия: " if automatic else "Резервная копия: ") + kind + ". Токены и .env не включены. Архив и SQLite проверены."
    send_generic_doc(chat_id, f"assistant_backup_{now_nsk().strftime('%Y%m%d_%H%M')}.zip", data, caption=caption, mime="application/zip")
    if not automatic:
        send_msg(chat_id, f"Резервная копия отправлена и проверена: файлов — {verification['files']}, SQLite читается. Копия хранится также за пределами VPS.")

'''

BOT_LOOP_CODE = '''def bot_loop():
    offset = 0
    print("Telegram bot polling started", flush=True)
    while True:
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                params={"offset": offset, "timeout": 25, "allowed_updates": json.dumps(["message", "callback_query"])},
                timeout=35,
            )
            data = r.json()
            if not data.get("ok"):
                print(f"getUpdates not ok: {data}", flush=True)
                record_runtime("telegram", data)
                time.sleep(5)
                continue
            record_runtime("telegram")
            for upd in data.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                try:
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                except Exception as exc:
                    record_runtime("telegram_handler", exc)
                    traceback.print_exc()
        except Exception as e:
            record_runtime("telegram", e)
            print(f"bot_loop error: {safe_runtime_error(e)}", flush=True)
            time.sleep(5)

'''


SCHEDULER_LOOP_CODE = '''def scheduler_loop():
    print("Scheduler started (MSK-NSK UTC+7)", flush=True)
    while True:
        try:
            now = now_nsk()
            state = load_json(STATE_FILE, {})
            stamp_day = now.strftime("%Y-%m-%d")
            hm = now.strftime("%H:%M")
            if hm >= "19:00" and hm <= "19:04" and state.get("last_inbox") != stamp_day:
                state["last_inbox"] = stamp_day
                save_json(STATE_FILE, state)
                res, err = build_inbox_plan()
                if err and not err.startswith("Входящие (Inbox) пусты"):
                    send_msg(OWNER_ID, err)
                elif res:
                    lines, pid = res
                    send_buttons(OWNER_ID, "⏰ 19:00 — плановый разбор Входящих:\\n\\n" + "\\n".join(lines),
                                 [[("✅ Применить разбор", f"apply:{pid}"), ("❌ Отмена", f"no:{pid}")]])
            if now.weekday() == 0 and hm >= "08:43" and hm <= "08:47" and state.get("last_review") != stamp_day:
                state["last_review"] = stamp_day
                save_json(STATE_FILE, state)
                send_msg(OWNER_ID, "☀️ Понедельник 08:43 — недельный обзор:\\n\\n" + build_weekly_review())
            try:
                check_due_reminders(now)
            except Exception as exc:
                record_runtime("reminders", exc)
                traceback.print_exc()
            try:
                check_scheduled_operations(now)
            except Exception as exc:
                record_runtime("scheduled_jobs", exc)
                traceback.print_exc()
            record_runtime("scheduler")
        except Exception as exc:
            record_runtime("scheduler", exc)
            traceback.print_exc()
        time.sleep(30)

'''


HEALTH_CODE = '''@app.get("/health")
def health(deep: bool = False):
    payload = {"status": "ok", "mode": "telegram-todoist", "bot_enabled": bool(BOT_TOKEN and OWNER_ID)}
    if deep:
        runtime = runtime_health()
        payload["runtime"] = runtime
        if not runtime["ok"]:
            payload["status"] = "degraded"
            raise HTTPException(status_code=503, detail=payload)
    return payload

'''


WATCHDOG_SCRIPT = '''#!/bin/sh
set -eu
AGENT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA_DIR="$AGENT_DIR/data"
LOCK="$DATA_DIR/reliability_deploying"
FAILURES="$DATA_DIR/watchdog_failures"
COOLDOWN="$DATA_DIR/watchdog_last_restart"
mkdir -p "$DATA_DIR"
[ -f "$LOCK" ] && exit 0
if curl -fsS --max-time 10 "http://127.0.0.1:8000/health?deep=1" >/dev/null 2>&1; then
    rm -f "$FAILURES"
    exit 0
fi
count=0
[ ! -f "$FAILURES" ] || count=$(cat "$FAILURES" 2>/dev/null || echo 0)
case "$count" in ''|*[!0-9]*) count=0 ;; esac
count=$((count + 1))
echo "$count" > "$FAILURES"
[ "$count" -lt 3 ] && exit 0
now=$(date +%s)
last=0
[ ! -f "$COOLDOWN" ] || last=$(cat "$COOLDOWN" 2>/dev/null || echo 0)
case "$last" in ''|*[!0-9]*) last=0 ;; esac
[ $((now - last)) -ge 900 ] || exit 0
echo "$now" > "$COOLDOWN"
echo "$(date -Is) watchdog: перезапуск agent после трёх неуспешных проверок"
cd "$AGENT_DIR"
docker compose restart agent || docker compose up -d agent
rm -f "$FAILURES"
'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_TODAY_DONE_SPLIT_V1" not in src:
        if "# BOT_TODOIST_LINK_V1" not in src or 'BOT_RELEASE = "4.0.1"' not in src:
            raise RuntimeError("Нужна версия 4.0.1 с кнопкой Todoist или версия 4.0.2. Файл не изменён.")
        src = replace_exact(
            src,
            '        rows.append([(f"✅ Закрыть {index}", f"dask:{t[\'id\']}"), (f"Подробнее {index}", f"tdet:{t[\'id\']}")])\n    lines.extend(["", "Кнопка откроет отдельное подтверждение — сразу задача не закроется."])\n',
            '''        if done_mode:
            rows.append([(f"✅ Закрыть {index}", f"dask:{t['id']}")])
        else:
            rows.append([(f"Подробнее {index}", f"tdet:{t['id']}")])
    if done_mode:
        lines.extend(["", "Быстрое закрытие: кнопка откроет отдельное подтверждение — сразу задача не закроется."])
    else:
        lines.extend(["", "Обзор дня: откройте задачу через «Подробнее». Закрытие, перенос и комментарии доступны внутри карточки."])
''', "разделение today и done")
        src = replace_exact(src, 'BOT_RELEASE = "4.0.1"', 'BOT_RELEASE = "4.0.2"', "промежуточная версия")
        src = src.replace("# BOT_TODOIST_LINK_V1_END\n", "# BOT_TODOIST_LINK_V1_END\n# BOT_TODAY_DONE_SPLIT_V1\n", 1)
    if 'BOT_RELEASE = "4.0.2"' not in src:
        raise RuntimeError("Не удалось подготовить версию 4.0.2. Файл не изменён.")
    src = replace_between(src, 'BOT_RELEASE = "4.0.2"', "DEFAULT_BOT_SETTINGS = {", RUNTIME_CODE, "мониторинг")
    src = replace_between(src, "def send_msg(", "def send_buttons(", SEND_MSG_CODE, "подтверждение отправки")
    src = replace_exact(src, '''def send_today_report(chat_id, done_mode=False):
    show_today_page(chat_id, done_mode=done_mode)
''', '''def send_today_report(chat_id, done_mode=False):
    return show_today_page(chat_id, done_mode=done_mode)
''', "результат обзора")
    src = replace_exact(src, '''def show_today_page(chat_id, done_mode=False, page=0, message_id=None):
    text, rows, _, _ = today_page_html(get_all_tasks(), page=page, done_mode=done_mode)
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")
''', '''def show_today_page(chat_id, done_mode=False, page=0, message_id=None):
    text, rows, _, _ = today_page_html(get_all_tasks(), page=page, done_mode=done_mode)
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")
''', "результат страницы")
    src = replace_between(src, "def send_due_reminder(", "def check_scheduled_operations(", REMINDERS_CODE, "догрузка напоминаний")
    src = replace_between(src, "def check_scheduled_operations(", "def build_status_report(", SCHEDULED_CODE, "повторы плановых операций")
    src = replace_exact(src, '''    lines.append(f"Версия: {BOT_RELEASE}")
''', '''    lines.extend(runtime_status_lines())
    lines.append(f"Версия: {BOT_RELEASE}")
''', "статус фоновых потоков")
    src = replace_between(src, "def send_backup_archive(", "# BOT_OPS_PACK4_END", BACKUP_CODE, "проверка резервной копии")
    src = replace_exact(src, '''        elif cmd == "/backup":
            full = len(text.split()) > 1 and text.split()[1].lower() == "full"
            try:
                send_backup_archive(chat_id, full=full)
            except Exception as e:
                traceback.print_exc()
                send_msg(chat_id, f"Не удалось создать копию: {str(e)[:200]}")
''', '''        elif cmd == "/backup":
            parts = [part.lower() for part in text.split()[1:]]
            full = "full" in parts
            check_only = "check" in parts or "test" in parts
            try:
                if check_only:
                    checked = verify_backup_archive(create_backup_archive(full=full))
                    send_msg(chat_id, f"Проверка копии пройдена: файлов — {checked['files']}, архив цел, SQLite и настройки читаются. Ничего не восстанавливалось и не изменялось.")
                else:
                    send_backup_archive(chat_id, full=full)
            except Exception as e:
                traceback.print_exc()
                send_msg(chat_id, f"Не удалось создать или проверить копию: {safe_runtime_error(e)[:200]}")
''', "команда проверки backup")
    src = replace_between(src, "def bot_loop(", "def scheduler_loop(", BOT_LOOP_CODE, "heartbeat Telegram")
    src = replace_between(src, "def scheduler_loop(", "@asynccontextmanager", SCHEDULER_LOOP_CODE, "heartbeat планировщика")
    src = replace_between(src, '@app.get("/health")', '@app.post("/agent")', HEALTH_CODE, "глубокий health")
    compile(src, "app.py", "exec")
    return src, True


def patch_compose(text):
    if "healthcheck:" in text:
        return text
    return replace_exact(text, '''    ports:
      - "127.0.0.1:8000:8000"
    volumes:
''', '''    ports:
      - "127.0.0.1:8000:8000"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health?deep=1', timeout=5)"]
      interval: 60s
      timeout: 10s
      retries: 3
      start_period: 180s
    volumes:
''', "Docker healthcheck")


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


def restore_file(path, backup):
    if backup and backup.is_file():
        shutil.copy2(backup, path)
    elif path.exists():
        path.unlink()


def main():
    parser = argparse.ArgumentParser(description="Пакет 5 — надёжность бота")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    compose_path = agent_dir / "docker-compose.yml"
    if not app_path.is_file() or not compose_path.is_file():
        raise RuntimeError("Не найдены app.py и docker-compose.yml в папке бота.")
    original_app = app_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original_app)
    if not changed:
        print("Пакет надёжности уже установлен. Файлы не менялись.")
        return
    original_compose = compose_path.read_text(encoding="utf-8")
    patched_compose = patch_compose(original_compose)
    if patched_compose.count("healthcheck:") != 1:
        raise RuntimeError("Не удалось однозначно установить Docker healthcheck.")
    compile(patched, "app.py", "exec")

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    app_backup = backup_dir / f"app_before_reliability_{stamp}.py"
    compose_backup = backup_dir / f"compose_before_reliability_{stamp}.yml"
    watchdog_path = agent_dir / "agent_watchdog.sh"
    cron_path = CRON_DIR / CRON_NAME
    watchdog_backup = backup_dir / f"watchdog_before_reliability_{stamp}.sh"
    cron_backup = backup_dir / f"cron_before_reliability_{stamp}"
    shutil.copy2(app_path, app_backup)
    shutil.copy2(compose_path, compose_backup)
    if watchdog_path.exists():
        shutil.copy2(watchdog_path, watchdog_backup)
    if cron_path.exists():
        shutil.copy2(cron_path, cron_backup)

    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_reliability_", suffix=".py", dir=agent_dir)
    pyc_name = tmp_name + ".pyc"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(patched)
        shutil.copymode(app_path, tmp_name)
        py_compile.compile(tmp_name, cfile=pyc_name, doraise=True)
        os.replace(tmp_name, app_path)
        compose_path.write_text(patched_compose, encoding="utf-8")
        watchdog_path.write_text(WATCHDOG_SCRIPT, encoding="utf-8")
        watchdog_path.chmod(0o700)
    finally:
        for path in (tmp_name, pyc_name):
            if os.path.exists(path):
                os.unlink(path)
    print(f"Код обновлён. Резервные копии: {app_backup}, {compose_backup}")
    if args.no_deploy:
        print("Синтаксис проверен, watchdog подготовлен. Docker и cron не запускались.")
        return

    deploy_lock.touch()
    try:
        run_compose(str(agent_dir))
        wait_health()
        cron_path.parent.mkdir(parents=True, exist_ok=True)
        cron_text = f"* * * * * root {watchdog_path} >> {data_dir / 'watchdog.log'} 2>&1\n"
        cron_path.write_text(cron_text, encoding="utf-8")
        cron_path.chmod(0o644)
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        restore_file(app_path, app_backup)
        restore_file(compose_path, compose_backup)
        restore_file(watchdog_path, watchdog_backup if watchdog_backup.exists() else None)
        restore_file(cron_path, cron_backup if cron_backup.exists() else None)
        print("Прежние app.py, compose и watchdog восстановлены. Пересобираю прежнюю версию…", file=sys.stderr)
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
    print("Готово: heartbeat, глубокий /health, повторы отправки, догрузка напоминаний, проверка backup и watchdog установлены.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
