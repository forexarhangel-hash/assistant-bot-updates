#!/usr/bin/env python3
"""Пакет 7: UFC-информер — расписание турниров, изменения и напоминания."""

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

MARKER = "# BOT_UFC_INFORMER_PACK7_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


UFC_CODE = r'''# BOT_UFC_INFORMER_PACK7_V1
UFC_API_URL = "https://site.api.espn.com/apis/site/v2/sports/mma/ufc/scoreboard"
UFC_CACHE_FILE = os.path.join(DATA_DIR, "ufc_cache.json")
UFC_CHECK_INTERVAL = 3 * 3600
UFC_MAX_EVENTS = 10
UFC_REMIND_LABELS = {7: "через неделю", 1: "уже завтра", 0: "уже сегодня"}


def ufc_load_cache():
    data = load_json(UFC_CACHE_FILE, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("events", {})
    data.setdefault("notified", {})
    return data


def ufc_save_cache(data):
    save_json(UFC_CACHE_FILE, data)


def ufc_event_local_dt(event):
    raw = (event or {}).get("date_utc") or ""
    try:
        dt = datetime.strptime(raw, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        return dt.astimezone(NSK)
    except (TypeError, ValueError):
        return None


def ufc_normalize_event(raw):
    comp = (raw.get("competitions") or [{}])[0]
    venue = comp.get("venue") or {}
    address = venue.get("address") or {}
    place = ", ".join(part for part in (address.get("city"), address.get("country")) if part)
    fighters = []
    for competitor in comp.get("competitors") or []:
        name = ((competitor.get("athlete") or {}).get("displayName") or "").strip()
        if name:
            fighters.append(name)
    return {
        "id": str(raw.get("id") or ""),
        "name": (raw.get("name") or "").strip(),
        "date_utc": raw.get("date") or "",
        "venue": venue.get("fullName") or "",
        "place": place,
        "fighters": fighters,
        "status": ((raw.get("status") or {}).get("type") or {}).get("description") or "",
    }


def ufc_fetch_events():
    events = {}
    year = now_nsk().year
    for season_year in (year, year + 1):
        response = requests.get(UFC_API_URL, params={"seasontype": 2, "dates": season_year}, timeout=25)
        if response.status_code != 200:
            raise RuntimeError(f"ESPN HTTP {response.status_code}")
        payload = response.json()
        for raw in payload.get("events") or []:
            event = ufc_normalize_event(raw)
            if event["id"] and event["name"] and event["date_utc"]:
                events[event["id"]] = event
    return events


def ufc_date_text(event):
    dt = ufc_event_local_dt(event)
    return dt.strftime("%d.%m.%Y %H:%M") if dt else "дата уточняется"


def ufc_place_text(event):
    return event.get("place") or event.get("venue") or "место уточняется"


def ufc_format_event(event):
    return f"{ufc_date_text(event)} · {event.get('name', '')} · {ufc_place_text(event)}"


def ufc_future_items(events, now=None):
    now = now or now_nsk()
    items = []
    for event in (events or {}).values():
        dt = ufc_event_local_dt(event)
        if dt and dt >= now - timedelta(days=1):
            items.append((dt, event))
    items.sort(key=lambda item: (item[0], item[1].get("name", "")))
    return items


def ufc_diff_events(old, new):
    notes = []
    for event_id, event in new.items():
        previous = (old or {}).get(event_id)
        if previous is None:
            notes.append("🥊 Новый турнир: " + ux_escape(ufc_format_event(event)))
            continue
        if previous.get("date_utc") != event.get("date_utc"):
            notes.append(
                "📅 Перенесён турнир: " + ux_escape(event.get("name", "")) +
                f". Было {ux_escape(ufc_date_text(previous))}, стало {ux_escape(ufc_date_text(event))}"
            )
        elif previous.get("name") != event.get("name"):
            notes.append(
                "🔄 Обновлён турнир: " + ux_escape(previous.get("name", "")) +
                " → " + ux_escape(event.get("name", "")) + f" ({ux_escape(ufc_date_text(event))})"
            )
    for event_id, previous in (old or {}).items():
        if event_id in new:
            continue
        dt = ufc_event_local_dt(previous)
        if dt and dt >= now_nsk() - timedelta(days=1):
            notes.append("❌ Турнир исчез из расписания: " + ux_escape(ufc_format_event(previous)) + " — возможно, отменён")
    return notes


def ufc_send_due_reminders(cache, now):
    notified = cache.setdefault("notified", {})
    changed = False
    today = now.date()
    for event_id, event in (cache.get("events") or {}).items():
        dt = ufc_event_local_dt(event)
        if not dt:
            continue
        days = (dt.date() - today).days
        marks = notified.setdefault(event_id, {})
        for days_left, label in UFC_REMIND_LABELS.items():
            tag = f"d{days_left}"
            if days != days_left or marks.get(tag):
                continue
            text = (
                f"<b>UFC — {label}!</b>\n\n" + ux_escape(ufc_format_event(event)) +
                "\n\nСборка таблицы турнира — как обычно, через навык «Контора UFC»."
            )
            if send_msg(OWNER_ID, text, parse_mode="HTML") is False:
                continue
            marks[tag] = True
            changed = True
    keep = set((cache.get("events") or {}).keys())
    cleaned = {key: value for key, value in notified.items() if key in keep}
    if len(cleaned) != len(notified):
        cache["notified"] = cleaned
        changed = True
    if changed:
        ufc_save_cache(cache)


def check_ufc_updates(now=None):
    now = now or now_nsk()
    settings = bot_settings()
    if not settings.get("ufc_notifications"):
        return
    if is_quiet_time(now, settings):
        return
    cache = ufc_load_cache()
    last_check = float(cache.get("last_check") or 0)
    if now.timestamp() - last_check >= UFC_CHECK_INTERVAL:
        try:
            fresh = ufc_fetch_events()
        except Exception as exc:
            record_runtime("ufc_informer", exc)
            traceback.print_exc()
            return
        seeded = bool(cache.get("seeded"))
        notes = ufc_diff_events(cache.get("events") or {}, fresh) if seeded else []
        cache["events"] = {
            eid: event for eid, event in fresh.items()
            if (ufc_event_local_dt(event) or now) >= now - timedelta(days=3)
        }
        cache["last_check"] = now.timestamp()
        cache["seeded"] = True
        ufc_save_cache(cache)
        record_runtime("ufc_informer")
        if notes:
            send_msg(OWNER_ID, "<b>UFC-информер</b>\n\n" + "\n".join(notes[:6]), parse_mode="HTML")
    ufc_send_due_reminders(ufc_load_cache(), now)


def ufc_list_view():
    cache = ufc_load_cache()
    items = ufc_future_items(cache.get("events") or {})
    lines = ["<b>UFC — ближайшие турниры</b>"]
    rows = []
    if not items:
        lines.extend(["", "Расписание пока пустое. Нажмите «Обновить», чтобы проверить источник."])
    else:
        for index, (dt, event) in enumerate(items[:UFC_MAX_EVENTS], 1):
            lines.extend([
                "",
                f"<b>{index}. {ux_escape(event.get('name', ''))}</b>",
                ux_escape(f"{dt.strftime('%d.%m.%Y %H:%M')} · {ufc_place_text(event)}"),
            ])
            rows.append([(f"Подробнее {index}", f"ufcdet:{event['id']}")])
    last = cache.get("last_check")
    if last:
        checked = datetime.fromtimestamp(float(last), NSK).strftime("%d.%m %H:%M")
        lines.extend(["", f"Проверено: {checked} · автопроверка каждые 3 часа"])
    rows.append([("Обновить", "ufc:refresh"), ("Главное меню", "menu:home")])
    return "\n".join(lines), rows


def send_ufc_list(chat_id, message_id=None):
    text, rows = ufc_list_view()
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def ufc_refresh(chat_id, message_id=None):
    try:
        fresh = ufc_fetch_events()
    except Exception as exc:
        send_msg(chat_id, f"Не удалось получить расписание: {safe_runtime_error(exc)[:200]}")
        return
    cache = ufc_load_cache()
    now = now_nsk()
    cache["events"] = {
        eid: event for eid, event in fresh.items()
        if (ufc_event_local_dt(event) or now) >= now - timedelta(days=3)
    }
    cache["last_check"] = now.timestamp()
    cache["seeded"] = True
    ufc_save_cache(cache)
    record_runtime("ufc_informer")
    send_ufc_list(chat_id, message_id=message_id)


def ufc_details_view(event_id):
    event = (ufc_load_cache().get("events") or {}).get(event_id)
    if not event:
        return "Турнир уже ушёл из кэша. Обновите список.", [[("К списку UFC", "ufc:back")]]
    dt = ufc_event_local_dt(event)
    lines = [f"<b>{ux_escape(event.get('name', ''))}</b>", ""]
    lines.append("Начало (Новокузнецк): " + (dt.strftime("%d.%m.%Y %H:%M") if dt else "уточняется"))
    if event.get("venue"):
        lines.append("Арена: " + ux_escape(event["venue"]))
    if event.get("place"):
        lines.append("Место: " + ux_escape(event["place"]))
    if event.get("status"):
        lines.append("Статус: " + ux_escape(event["status"]))
    if event.get("fighters"):
        lines.append("Главный бой: " + ux_escape(" vs ".join(event["fighters"])))
    if dt:
        days = (dt.date() - now_nsk().date()).days
        if days >= 0:
            lines.append(f"До турнира: {days} дн.")
    lines.extend(["", "Уведомления придут за 7 дней, за 1 день и в день турнира."])
    rows = [[("К списку UFC", "ufc:back")], [("Главное меню", "menu:home")]]
    return "\n".join(lines), rows

'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_FOCUS_REMINDERS_PACK6_V1" not in src or 'BOT_RELEASE = "4.2.0"' not in src:
        raise RuntimeError("Сначала установите пакет 6, версию 4.2.0. Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.2.0"', 'BOT_RELEASE = "4.3.0"', "версия")
    src = replace_exact(src, "def handle_svod_document(", UFC_CODE + "def handle_svod_document(", "UFC-модуль")
    src = replace_exact(src, '''    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
}''', '''    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
    "ufc_notifications": True,
}''', "настройка UFC")
    src = replace_exact(src, '''        f"Еженедельная копия в Telegram, вс 20:00: <b>{on('weekly_backup')}</b>\\n\\n"
''', '''        f"Еженедельная копия в Telegram, вс 20:00: <b>{on('weekly_backup')}</b>\\n"
        f"UFC-информер: <b>{on('ufc_notifications')}</b>\\n\\n"
''', "текст настроек")
    src = replace_exact(src, '''        [(f"{on('weekly_backup')} Еженедельная копия", "settoggle:weekly_backup")],
''', '''        [(f"{on('weekly_backup')} Еженедельная копия", "settoggle:weekly_backup")],
        [(f"{on('ufc_notifications')} UFC-информер", "settoggle:ufc_notifications")],
''', "кнопка настроек")
    src = replace_exact(src, '''    [("Свод", "menu:svod"), ("Память", "menu:memory")],
''', '''    [("Свод", "menu:svod"), ("Память", "menu:memory")],
    [("UFC-информер", "menu:ufc")],
''', "кнопка меню")
    src = replace_exact(src, '''        ("focus", "Главное на сегодня — три задачи"),
''', '''        ("focus", "Главное на сегодня — три задачи"),
        ("ufc", "Ближайшие турниры UFC"),
''', "команда ufc")
    src = replace_exact(src, '''        elif cmd == "/inbox":
''', '''        elif cmd == "/ufc":
            send_ufc_list(chat_id)
        elif cmd == "/inbox":
''', "обработка /ufc")
    src = replace_exact(src, '''            elif action == "settings":
                show_bot_settings(chat_id, message_id=mid)
''', '''            elif action == "settings":
                show_bot_settings(chat_id, message_id=mid)
            elif action == "ufc":
                send_ufc_list(chat_id, message_id=mid)
''', "menu ufc")
    src = replace_exact(src, '''    if data.startswith("menu:"):
''', '''    if data == "ufc:refresh":
        try:
            ufc_refresh(chat_id, message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось обновить расписание: {str(e)[:200]}")
        return

    if data == "ufc:back":
        send_ufc_list(chat_id, message_id=mid)
        return

    if data.startswith("ufcdet:"):
        try:
            text, rows = ufc_details_view(data.split(":", 1)[1])
            edit_buttons(chat_id, mid, text, rows, parse_mode="HTML")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть турнир: {str(e)[:200]}")
        return

    if data.startswith("menu:"):
''', "callback UFC")
    src = replace_exact(src, '''            try:
                check_scheduled_operations(now)
            except Exception as exc:
                record_runtime("scheduled_jobs", exc)
                traceback.print_exc()
''', '''            try:
                check_scheduled_operations(now)
            except Exception as exc:
                record_runtime("scheduled_jobs", exc)
                traceback.print_exc()
            try:
                check_ufc_updates(now)
            except Exception as exc:
                record_runtime("ufc_informer", exc)
                traceback.print_exc()
''', "планировщик UFC")
    src = replace_exact(src, '''    lines.extend(runtime_status_lines())
''', '''    ufc_info = runtime_component("ufc_informer", UFC_CHECK_INTERVAL * 2)
    if ufc_info["ok"]:
        lines.append(f"UFC-информер: ✅ проверка {ufc_info['age'] // 60} мин назад")
    elif ufc_info["age"] is None:
        lines.append("UFC-информер: ⏳ первая проверка ещё не выполнялась")
    else:
        lines.append(f"UFC-информер: ❌ последняя проверка {ufc_info['age'] // 3600} ч назад")
    lines.extend(runtime_status_lines())
''', "статус UFC")
    src = replace_exact(src, '''    "• /settings — напоминания, дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы.\\n"
''', '''    "• /ufc — ближайшие турниры UFC; бот сам сообщает об анонсах, переносах и напоминает за 7 дней, за 1 день и в день турнира.\\n"
    "• /settings — напоминания, дайджесты, тихие часы и еженедельная копия; /quiet 22:30 07:30 — свои тихие часы.\\n"
''', "справка UFC")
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
    parser = argparse.ArgumentParser(description="Пакет 7 — UFC-информер")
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
        print("Пакет 7 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_informer_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufc_", suffix=".py", dir=agent_dir)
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
    print("Готово: UFC-информер установлен. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
