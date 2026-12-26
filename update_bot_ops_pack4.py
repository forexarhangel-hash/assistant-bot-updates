#!/usr/bin/env python3
"""Пакет 4: напоминания, настройки, диагностика и резервные копии в Telegram."""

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

MARKER = "# BOT_OPS_PACK4_BEGIN"
PREREQUISITE = "# BOT_INPUT_PACK3_BEGIN"
PACK4_CODE = r'''# BOT_OPS_PACK4_BEGIN
BOT_RELEASE = "4.0.0"
BOT_SETTINGS_FILE = os.path.join(DATA_DIR, "bot_settings.json")
DEFAULT_BOT_SETTINGS = {
    "reminders": True, "morning_digest": True, "evening_digest": False,
    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
}


def bot_settings():
    saved = load_json(BOT_SETTINGS_FILE, {})
    return dict(DEFAULT_BOT_SETTINGS, **saved if isinstance(saved, dict) else {})


def save_bot_settings(settings):
    allowed = dict(DEFAULT_BOT_SETTINGS)
    clean = {key: settings.get(key, default) for key, default in allowed.items()}
    save_json(BOT_SETTINGS_FILE, clean)
    return clean


def valid_hhmm(value):
    try:
        datetime.strptime(value, "%H:%M")
        return True
    except Exception:
        return False


def is_quiet_time(now, settings=None):
    settings = settings or bot_settings()
    start, end = settings.get("quiet_start"), settings.get("quiet_end")
    if not valid_hhmm(start) or not valid_hhmm(end) or start == end:
        return False
    hm = now.strftime("%H:%M")
    if start < end:
        return start <= hm < end
    return hm >= start or hm < end


def settings_text():
    s = bot_settings()
    on = lambda key: "вкл" if s.get(key) else "выкл"
    return (
        "<b>Уведомления и резервные копии</b>\n\n"
        f"Напоминания за 30 минут: <b>{on('reminders')}</b>\n"
        f"Утренний план 08:30: <b>{on('morning_digest')}</b>\n"
        f"Вечерний итог 19:30: <b>{on('evening_digest')}</b>\n"
        f"Тихие часы: <b>{s['quiet_start']}–{s['quiet_end']}</b>\n"
        f"Еженедельная копия в Telegram, вс 20:00: <b>{on('weekly_backup')}</b>\n\n"
        "Тихие часы не мешают ответам на ваши команды. Изменения задач автоматически не выполняются."
    )


def settings_rows():
    s = bot_settings()
    on = lambda key: "✅" if s.get(key) else "◻️"
    return [
        [(f"{on('reminders')} Напоминания", "settoggle:reminders")],
        [(f"{on('morning_digest')} Утренний план", "settoggle:morning_digest"), (f"{on('evening_digest')} Вечерний итог", "settoggle:evening_digest")],
        [("Изменить тихие часы", "setquiet")],
        [(f"{on('weekly_backup')} Еженедельная копия", "settoggle:weekly_backup")],
        [("Создать копию сейчас", "backupnow"), ("Главное меню", "menu:home")],
    ]


def show_bot_settings(chat_id, message_id=None):
    if message_id is None:
        send_buttons(chat_id, settings_text(), settings_rows(), parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, settings_text(), settings_rows(), parse_mode="HTML")


def set_quiet_hours(chat_id, start, end, message_id=None):
    if not valid_hhmm(start) or not valid_hhmm(end):
        send_msg(chat_id, "Используйте время ЧЧ:ММ, например: /quiet 22:30 07:30")
        return
    s = bot_settings()
    s.update({"quiet_start": start, "quiet_end": end})
    save_bot_settings(s)
    if message_id is None:
        send_msg(chat_id, f"Тихие часы установлены: {start}–{end}.")
    else:
        show_bot_settings(chat_id, message_id=message_id)


def cycle_quiet_hours(chat_id, message_id):
    s = bot_settings()
    current = (s["quiet_start"], s["quiet_end"])
    presets = [("22:00", "07:00"), ("23:00", "07:00"), ("21:00", "08:00")]
    try:
        start, end = presets[(presets.index(current) + 1) % len(presets)]
    except ValueError:
        start, end = presets[0]
    set_quiet_hours(chat_id, start, end, message_id=message_id)


def task_due_datetime(t):
    due = t.get("due") or {}
    raw = due.get("datetime") or due.get("date") or ""
    if len(raw) < 16 or "T" not in raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=NSK)
        return dt.astimezone(NSK)
    except ValueError:
        return None


def reminder_key(t):
    due = t.get("due") or {}
    return t.get("id", "") + "|" + (due.get("datetime") or due.get("date") or "")


def send_due_reminder(t):
    due_dt = task_due_datetime(t)
    text = "<b>Напоминание</b>\n\n" + task_card_html(t, project_names_map()) + f"\n\nСрок: {due_dt.strftime('%d.%m.%Y %H:%M')}"
    rows = [
        [("✅ Закрыть", f"dask:{t['id']}"), ("Подробнее", f"tdet:{t['id']}")],
        [("Напомнить через час", f"remsnooze:{t['id']}")],
    ]
    send_buttons(OWNER_ID, text, rows, parse_mode="HTML")


def check_due_reminders(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if not settings.get("reminders") or is_quiet_time(now, settings):
        return 0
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
        notify_at = due_dt - timedelta(minutes=30)
        snooze_until = float(snoozes.get(key, 0))
        if snooze_until:
            if now.timestamp() < snooze_until:
                continue
        elif not (notify_at <= now <= due_dt + timedelta(minutes=15)):
            continue
        if key in reminded:
            continue
        send_due_reminder(t)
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


def check_scheduled_operations(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if is_quiet_time(now, settings):
        return
    state = load_json(STATE_FILE, {})
    day = now.strftime("%Y-%m-%d")
    hm = now.strftime("%H:%M")
    if settings.get("morning_digest") and "08:30" <= hm <= "08:34" and state.get("last_morning_digest") != day:
        state["last_morning_digest"] = day
        save_json(STATE_FILE, state)
        send_msg(OWNER_ID, "Доброе утро! План на сегодня:")
        send_today_report(OWNER_ID)
    state = load_json(STATE_FILE, {})
    if settings.get("evening_digest") and "19:30" <= hm <= "19:34" and state.get("last_evening_digest") != day:
        state["last_evening_digest"] = day
        save_json(STATE_FILE, state)
        send_msg(OWNER_ID, "Вечерний итог — сегодняшние и просроченные задачи:")
        send_today_report(OWNER_ID)
    state = load_json(STATE_FILE, {})
    if settings.get("weekly_backup") and now.weekday() == 6 and "20:00" <= hm <= "20:04" and state.get("last_weekly_backup") != day:
        state["last_weekly_backup"] = day
        save_json(STATE_FILE, state)
        send_backup_archive(OWNER_ID, full=False, automatic=True)


def build_status_report():
    lines = ["<b>Состояние бота</b>"]
    try:
        me = tg_call("getMe", {})
        lines.append(f"Telegram: ✅ @{me.get('username', 'подключён')}")
    except Exception as e:
        lines.append("Telegram: ❌ " + ux_escape(str(e)[:100]))
    try:
        projects = get_projects(force=True)
        lines.append(f"Todoist: ✅ проектов — {len(projects)}")
    except Exception as e:
        lines.append("Todoist: ❌ " + ux_escape(str(e)[:100]))
    if not MOONSHOT_KEY:
        lines.append("Kimi: ⚠️ ключ не задан")
    else:
        try:
            response = requests.get(KIMI_URL.rsplit("/chat/completions", 1)[0] + "/models", headers={"Authorization": f"Bearer {MOONSHOT_KEY}"}, timeout=15)
            lines.append("Kimi: ✅ API доступен" if response.status_code < 400 else f"Kimi: ❌ HTTP {response.status_code}")
        except Exception as e:
            lines.append("Kimi: ❌ " + ux_escape(str(e)[:100]))
    try:
        stats = MEMORY.stats()
        lines.append(f"Память: ✅ активных записей — {stats['total']}")
    except Exception as e:
        lines.append("Память: ❌ " + ux_escape(str(e)[:100]))
    try:
        info = SVOD_WS.info()
        lines.append("Свод: ✅ рабочая книга сохранена" if info.get("master") else "Свод: ⚠️ книга не загружена")
    except Exception as e:
        lines.append("Свод: ❌ " + ux_escape(str(e)[:100]))
    zu_dir = os.path.join(DATA_DIR, "zu")
    zu_count = sum(len(files) for _, _, files in os.walk(zu_dir)) if os.path.isdir(zu_dir) else 0
    lines.append(f"Файлы ЗУ: ✅ {zu_count}" if zu_count else "Файлы ЗУ: ⚠️ не найдены")
    model_dir = os.path.join(DATA_DIR, "models")
    lines.append("Распознавание речи: ✅ модель загружена" if os.path.isdir(model_dir) and os.listdir(model_dir) else "Распознавание речи: ⚠️ модель ещё не скачана")
    import shutil
    disk = shutil.disk_usage(DATA_DIR)
    lines.append(f"Диск: свободно {disk.free / 1024 ** 3:.1f} ГБ из {disk.total / 1024 ** 3:.1f} ГБ")
    lines.append(f"Версия: {BOT_RELEASE}")
    return "\n".join(lines)


def build_version_report():
    import hashlib
    import importlib.metadata
    with open(__file__, "rb") as handle:
        app_sha = hashlib.sha256(handle.read()).hexdigest()[:16]
    def package_version(name):
        try:
            return importlib.metadata.version(name)
        except Exception:
            return "не установлен"
    return (
        f"<b>Версия бота: {BOT_RELEASE}</b>\n\n"
        "Пакеты: интерфейс · задачи · голос и серии · автоматизация\n"
        f"faster-whisper: {package_version('faster-whisper')}\n"
        f"PyAV: {package_version('av')}\n"
        f"Контрольная метка app.py: <code>{app_sha}</code>"
    )


def create_backup_archive(full=False):
    import io
    import sqlite3
    import zipfile
    output = io.BytesIO()
    tmp_dir = os.path.join(DATA_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    memory_copy = os.path.join(tmp_dir, "backup_memory.sqlite3")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if os.path.exists(MEMORY_DB):
            source = sqlite3.connect(MEMORY_DB)
            target = sqlite3.connect(memory_copy)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            archive.write(memory_copy, "memory.sqlite3")
        if os.path.exists(BOT_SETTINGS_FILE):
            archive.write(BOT_SETTINGS_FILE, "bot_settings.json")
        manifest = {
            "created": now_nsk().isoformat(), "release": BOT_RELEASE, "full": full,
            "contents": "память и настройки; без токенов и .env" + ("; рабочие файлы свода и ЗУ" if full else ""),
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if full:
            for path, name in ((SVOD_MASTER, "svod_master.xlsx"), (os.path.join(DATA_DIR, "reestr_latest.xlsx"), "reestr_latest.xlsx")):
                if os.path.isfile(path):
                    archive.write(path, name)
            zu_dir = os.path.join(DATA_DIR, "zu")
            if os.path.isdir(zu_dir):
                for root, dirs, files in os.walk(zu_dir):
                    dirs[:] = [d for d in dirs if d != "backups"]
                    for filename in files:
                        path = os.path.join(root, filename)
                        archive.write(path, os.path.relpath(path, DATA_DIR))
    try:
        os.remove(memory_copy)
    except OSError:
        pass
    return output.getvalue()


def send_backup_archive(chat_id, full=False, automatic=False):
    data = create_backup_archive(full=full)
    if len(data) > 49 * 1024 * 1024:
        raise RuntimeError("Архив больше 49 МБ — отправка в Telegram невозможна.")
    kind = "полная" if full else "память и настройки"
    caption = ("Автоматическая резервная копия: " if automatic else "Резервная копия: ") + kind + ". Токены и .env не включены."
    send_generic_doc(chat_id, f"assistant_backup_{now_nsk().strftime('%Y%m%d_%H%M')}.zip", data, caption=caption, mime="application/zip")
    if not automatic:
        send_msg(chat_id, "Резервная копия отправлена в этот чат — теперь она хранится также за пределами VPS.")

# BOT_OPS_PACK4_END
'''

PACK4_CALLBACKS = r'''    if data.startswith("settoggle:"):
        key = data.split(":", 1)[1]
        if key in DEFAULT_BOT_SETTINGS and isinstance(DEFAULT_BOT_SETTINGS[key], bool):
            current = bot_settings()
            current[key] = not current.get(key)
            save_bot_settings(current)
        show_bot_settings(chat_id, message_id=mid)
        return

    if data == "setquiet":
        cycle_quiet_hours(chat_id, mid)
        return

    if data == "backupnow":
        try:
            send_backup_archive(chat_id, full=False)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось создать копию: {str(e)[:200]}")
        return

    if data.startswith("remsnooze:"):
        try:
            task = fresh_open_task(data.split(":", 1)[1])
            state = load_json(STATE_FILE, {})
            key = reminder_key(task)
            snoozes = state.setdefault("reminder_snoozes", {})
            snoozes[key] = now_nsk().timestamp() + 3600
            state.setdefault("reminded_tasks", {}).pop(key, None)
            save_json(STATE_FILE, state)
            edit_msg(chat_id, mid, "Напомню об этой задаче через час. Срок в Todoist не изменён.")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось отложить уведомление: {str(e)[:200]}")
        return

'''


def replace_exact(src, old, new, count=1, label=""):
    actual = src.count(old)
    if actual != count:
        raise RuntimeError(f"Блок {label or old[:50]!r}: ожидалось {count}, найдено {actual}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    if PREREQUISITE not in src:
        raise RuntimeError("Сначала установите пакет 3 BOT_INPUT_PACK3. Файл не изменён.")
    src = replace_exact(src, "# BOT_INPUT_PACK3_END\n", "# BOT_INPUT_PACK3_END\n" + PACK4_CODE, label="модуль пакета 4")
    src = replace_exact(
        src,
        '''        elif cmd == "/find":
''',
        '''        elif cmd in ("/settings", "/notify"):
            show_bot_settings(chat_id)
        elif cmd == "/quiet":
            parts = text.split()
            if len(parts) == 3:
                set_quiet_hours(chat_id, parts[1], parts[2])
            else:
                send_msg(chat_id, "Укажите начало и конец, например: /quiet 22:30 07:30")
        elif cmd == "/status":
            send_msg(chat_id, "Проверяю связи и состояние сервера…")
            send_msg(chat_id, build_status_report(), buttons=None, parse_mode="HTML")
        elif cmd == "/version":
            send_msg(chat_id, build_version_report(), parse_mode="HTML")
        elif cmd == "/backup":
            full = len(text.split()) > 1 and text.split()[1].lower() == "full"
            try:
                send_backup_archive(chat_id, full=full)
            except Exception as e:
                traceback.print_exc()
                send_msg(chat_id, f"Не удалось создать копию: {str(e)[:200]}")
        elif cmd == "/find":
''', label="команды пакета 4")
    # Добавляем настройки в меню после пакета 3.
    src = replace_exact(
        src,
        '''    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("Память", "menu:memory"), ("Все возможности", "menu:help")],
''',
        '''    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("Настройки", "menu:settings"), ("Все возможности", "menu:help")],
''', label="меню настроек")
    src = replace_exact(
        src,
        '''            elif action == "find":
''',
        '''            elif action == "settings":
                show_bot_settings(chat_id, message_id=mid)
            elif action == "find":
''', label="действие настроек")
    src = replace_exact(
        src,
        '        ("batch", "Собрать серию сообщений"),\n',
        '        ("batch", "Собрать серию сообщений"),\n'
        '        ("settings", "Уведомления и копии"),\n'
        '        ("status", "Состояние бота"),\n'
        '        ("backup", "Резервная копия в Telegram"),\n',
        label="команды Telegram",
    )
    src = replace_exact(src, '    if data.startswith("voiceok:")', PACK4_CALLBACKS + '    if data.startswith("voiceok:")', label="callback пакета 4")
    src = replace_exact(
        src,
        '''                send_msg(OWNER_ID, "☀️ Понедельник 08:43 — недельный обзор:\\n\\n" + build_weekly_review())
        except Exception:
''',
        '''                send_msg(OWNER_ID, "☀️ Понедельник 08:43 — недельный обзор:\\n\\n" + build_weekly_review())
            try:
                check_due_reminders(now)
            except Exception:
                traceback.print_exc()
            try:
                check_scheduled_operations(now)
            except Exception:
                traceback.print_exc()
        except Exception:
''', label="планировщик пакета 4",
    )
    src = replace_exact(
        src,
        '    "• /batch — собрать серию сообщений, затем подготовить одну общую или отдельные задачи; /batch_done — закончить ввод.\\n"\n',
        '    "• /batch — собрать серию сообщений, затем подготовить одну общую или отдельные задачи; /batch_done — закончить ввод.\\n"\n'
        '    "• /settings — напоминания, дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы.\\n"\n'
        '    "• /status — проверка связей и сервера; /version — версии; /backup — память и настройки в Telegram; /backup full — также рабочие файлы.\\n"\n',
        label="справка пакета 4",
    )
    compile(src, "app.py", "exec")
    return src, True


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=90):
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
    parser = argparse.ArgumentParser(description="Пакет 4: автоматизация и резервные копии")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    if not app_path.is_file():
        raise RuntimeError(f"Не найден {app_path}. Ничего не изменено.")
    original = app_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original)
    if not changed:
        print("Пакет 4 уже установлен. Повторно код не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"app_before_ops_pack4_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup_path)
    fd, tmp_name = tempfile.mkstemp(prefix="app_ops_pack4_", suffix=".py", dir=agent_dir)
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
    print(f"Код обновлён. Резервная копия: {backup_path}")
    if args.no_deploy:
        print("Синтаксис проверен. Docker не запускался (--no-deploy).")
        return
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        shutil.copy2(backup_path, app_path)
        print("Прежний app.py восстановлен. Пересобираю прежнюю версию…", file=sys.stderr)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    print("Готово: пакет 4 установлен, контейнер пересобран, /health отвечает.")
    print("Проверьте /settings, /status, /version и /backup.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
