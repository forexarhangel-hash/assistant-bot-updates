#!/usr/bin/env python3
"""Пакет 8: UFC-подписки — детальное слежение за выбранными турнирами."""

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

MARKER = "# BOT_UFC_SUBSCRIPTIONS_PACK8_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


PACK8_CODE = r'''# BOT_UFC_SUBSCRIPTIONS_PACK8_V1
def ufc_fetch_event_card(event_id):
    response = requests.get(UFC_API_URL, params={"event": event_id}, timeout=25)
    if response.status_code != 200:
        raise RuntimeError(f"ESPN HTTP {response.status_code}")
    payload = response.json()
    events = payload.get("events") or []
    if not events:
        raise RuntimeError("ESPN: турнир не найден")
    raw = events[0]
    fights = []
    for comp in raw.get("competitions") or []:
        names = []
        for competitor in comp.get("competitors") or []:
            name = ((competitor.get("athlete") or {}).get("displayName") or "").strip()
            if name:
                names.append(name)
        if len(names) >= 2:
            fights.append(" vs ".join(names[:2]))
    return fights, ufc_normalize_event(raw)


def ufc_subscribe(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        send_msg(chat_id, "Этого турнира нет в кэше — обновите список через /ufc.")
        return
    subs = cache.setdefault("subscriptions", {})
    if event_id in subs:
        send_ufc_details(chat_id, event_id, message_id=message_id, notice="Уже слежу за этим турниром.")
        return
    try:
        fights, fresh = ufc_fetch_event_card(event_id)
    except Exception:
        traceback.print_exc()
        fights = []
    subs[event_id] = {"fights": fights, "card_seeded": True, "last_card_check": now_nsk().timestamp()}
    ufc_save_cache(cache)
    send_ufc_details(
        chat_id, event_id, message_id=message_id,
        notice=f"Слежу за турниром: в карде {len(fights)} боёв. Проверка каждые 3 часа, за 2 дня до начала — каждый час. Сообщу об отменах и заменах боёв.",
    )


def ufc_unsubscribe(chat_id, event_id, message_id=None):
    cache = ufc_load_cache()
    subs = cache.setdefault("subscriptions", {})
    subs.pop(event_id, None)
    ufc_save_cache(cache)
    send_ufc_details(chat_id, event_id, message_id=message_id, notice="Больше не слежу за турниром. Расписание продолжит обновляться в фоне раз в сутки.")


def send_ufc_details(chat_id, event_id, message_id=None, notice=None):
    text, rows = ufc_details_view(event_id)
    if notice:
        text = ux_escape(notice) + "\n\n" + text
    if message_id is None:
        return send_buttons(chat_id, text, rows, parse_mode="HTML")
    return edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def ufc_check_subscriptions(cache, now):
    subs = cache.get("subscriptions") or {}
    if not subs:
        return
    changed = False
    for event_id, sub in list(subs.items()):
        event = (cache.get("events") or {}).get(event_id)
        if not event:
            continue
        dt = ufc_event_local_dt(event)
        interval = UFC_SUB_CHECK_INTERVAL
        if dt and dt - now <= UFC_SUB_HOT_BEFORE:
            interval = UFC_SUB_HOT_INTERVAL
        last_card = float(sub.get("last_card_check") or 0)
        if now.timestamp() - last_card < interval:
            continue
        try:
            fights, fresh = ufc_fetch_event_card(event_id)
        except Exception as exc:
            record_runtime("ufc_informer", exc)
            traceback.print_exc()
            continue
        notes = []
        old_fights = sub.get("fights") or []
        if sub.get("card_seeded"):
            for fight in old_fights:
                if fight not in fights:
                    notes.append("❌ Отменён бой: " + fight)
            for fight in fights:
                if fight not in old_fights:
                    notes.append("➕ Добавлен бой: " + fight)
        old_date = event.get("date_utc")
        if fresh.get("date_utc") and fresh["date_utc"] != old_date:
            notes.append(
                f"📅 Перенос турнира: было {ux_escape(ufc_date_text(event))}, стало {ux_escape(ufc_date_text(fresh))}"
            )
            event["date_utc"] = fresh["date_utc"]
        if fresh.get("name"):
            event["name"] = fresh["name"]
        sub["fights"] = fights
        sub["card_seeded"] = True
        sub["last_card_check"] = now.timestamp()
        changed = True
        record_runtime("ufc_informer")
        if notes:
            text = (
                "<b>UFC — изменения в отслеживаемом турнире</b>\n\n" +
                ux_escape(ufc_format_event(event)) + "\n\n" +
                "\n".join(ux_escape(note) for note in notes[:8])
            )
            send_msg(OWNER_ID, text, parse_mode="HTML")
    if changed:
        ufc_save_cache(cache)


def ufc_weekly_digest(cache, now, settings):
    if not settings.get("ufc_weekly_digest"):
        return
    if now.weekday() != 0 or now.strftime("%H:%M") < "09:00":
        return
    day = now.strftime("%Y-%m-%d")
    if cache.get("weekly_digest") == day:
        return
    horizon = now + timedelta(days=14)
    items = [(dt, e) for dt, e in ufc_future_items(cache.get("events") or {}, now) if dt <= horizon]
    if not items:
        return
    subs = cache.get("subscriptions") or {}
    lines = ["<b>UFC — турниры ближайших двух недель</b>"]
    rows = []
    for dt, event in items[:6]:
        mark = "👁 " if event["id"] in subs else ""
        lines.append("")
        lines.append(f"{mark}<b>{ux_escape(event.get('name', ''))}</b>")
        lines.append(ux_escape(f"{dt.strftime('%d.%m %H:%M')} · {ufc_place_text(event)}"))
        if event["id"] in subs:
            rows.append([(f"👁 Детали {dt.strftime('%d.%m')}", f"ufcdet:{event['id']}")])
        else:
            rows.append([(f"Следить {dt.strftime('%d.%m')}", f"ufcsub:{event['id']}")])
    result = send_buttons(OWNER_ID, "\n".join(lines), rows, parse_mode="HTML")
    if result is not False:
        cache["weekly_digest"] = day
        ufc_save_cache(cache)

'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_UFC_INFORMER_PACK7_V1" not in src or 'BOT_RELEASE = "4.3.0"' not in src:
        raise RuntimeError("Сначала установите пакет 7 «UFC-информер», версию 4.3.0. Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.3.0"', 'BOT_RELEASE = "4.4.0"', "версия")
    src = replace_exact(src, '''UFC_CHECK_INTERVAL = 3 * 3600
UFC_MAX_EVENTS = 10''', '''UFC_CHECK_INTERVAL = 24 * 3600
UFC_SUB_CHECK_INTERVAL = 3 * 3600
UFC_SUB_HOT_INTERVAL = 3600
UFC_SUB_HOT_BEFORE = timedelta(days=2)
UFC_MAX_EVENTS = 10''', "интервалы")
    src = replace_exact(src, '''    data.setdefault("events", {})
    data.setdefault("notified", {})''', '''    data.setdefault("events", {})
    data.setdefault("notified", {})
    data.setdefault("subscriptions", {})''', "кэш подписок")
    src = replace_exact(src, "def check_ufc_updates(", PACK8_CODE + "def check_ufc_updates(", "функции подписок")
    src = replace_exact(src, '''def check_ufc_updates(now=None):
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
            send_msg(OWNER_ID, "<b>UFC-информер</b>\\n\\n" + "\\n".join(notes[:6]), parse_mode="HTML")
    ufc_send_due_reminders(ufc_load_cache(), now)''', '''def check_ufc_updates(now=None):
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
            fresh = None
        if fresh is not None:
            seeded = bool(cache.get("seeded"))
            notes = ufc_diff_events(cache.get("events") or {}, fresh) if seeded else []
            kept = {
                eid: event for eid, event in fresh.items()
                if (ufc_event_local_dt(event) or now) >= now - timedelta(days=3)
            }
            subs = cache.setdefault("subscriptions", {})
            for gone in set(subs) - set(kept):
                subs.pop(gone, None)
            cache["events"] = kept
            cache["last_check"] = now.timestamp()
            cache["seeded"] = True
            ufc_save_cache(cache)
            record_runtime("ufc_informer")
            if notes:
                send_msg(OWNER_ID, "<b>UFC-информер</b>\\n\\n" + "\\n".join(notes[:6]), parse_mode="HTML")
    cache = ufc_load_cache()
    ufc_check_subscriptions(cache, now)
    cache = ufc_load_cache()
    ufc_send_due_reminders(cache, now)
    ufc_weekly_digest(ufc_load_cache(), now, settings)''', "главный цикл UFC")
    src = replace_exact(src, '''    notified = cache.setdefault("notified", {})
    changed = False
    today = now.date()
    for event_id, event in (cache.get("events") or {}).items():
        dt = ufc_event_local_dt(event)''', '''    notified = cache.setdefault("notified", {})
    changed = False
    today = now.date()
    subs = cache.get("subscriptions") or {}
    events = cache.get("events") or {}
    for event_id in list(subs.keys()):
        event = events.get(event_id)
        if not event:
            continue
        dt = ufc_event_local_dt(event)''', "напоминания по подпискам")
    src = replace_exact(src, '''def ufc_list_view():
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
    return "\\n".join(lines), rows''', '''def ufc_list_view():
    cache = ufc_load_cache()
    subs = cache.get("subscriptions") or {}
    items = ufc_future_items(cache.get("events") or {})
    items.sort(key=lambda item: (item[1]["id"] not in subs, item[0]))
    lines = ["<b>UFC — ближайшие турниры</b>"]
    if subs:
        lines.append("👁 — вы следите за турниром")
    rows = []
    if not items:
        lines.extend(["", "Расписание пока пустое. Нажмите «Обновить», чтобы проверить источник."])
    else:
        for index, (dt, event) in enumerate(items[:UFC_MAX_EVENTS], 1):
            mark = "👁 " if event["id"] in subs else ""
            lines.extend([
                "",
                f"{mark}<b>{index}. {ux_escape(event.get('name', ''))}</b>",
                ux_escape(f"{dt.strftime('%d.%m.%Y %H:%M')} · {ufc_place_text(event)}"),
            ])
            rows.append([(f"Подробнее {index}", f"ufcdet:{event['id']}")])
    last = cache.get("last_check")
    if last:
        checked = datetime.fromtimestamp(float(last), NSK).strftime("%d.%m %H:%M")
        lines.extend(["", f"Проверено: {checked} · фон раз в сутки, подписки каждые 3 часа"])
    rows.append([("Обновить", "ufc:refresh"), ("Главное меню", "menu:home")])
    return "\\n".join(lines), rows''', "список с подписками")
    src = replace_exact(src, '''def ufc_details_view(event_id):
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
    return "\\n".join(lines), rows''', '''def ufc_details_view(event_id):
    cache = ufc_load_cache()
    event = (cache.get("events") or {}).get(event_id)
    if not event:
        return "Турнир уже ушёл из кэша. Обновите список.", [[("К списку UFC", "ufc:back")]]
    sub = (cache.get("subscriptions") or {}).get(event_id)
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
    rows = []
    if sub:
        fights = sub.get("fights") or []
        lines.extend(["", f"👁 <b>Вы следите за турниром</b> — кард из {len(fights)} боёв, проверка каждые 3 часа, за 2 дня до начала — каждый час."])
        if fights:
            lines.append("")
            lines.append("<b>Кард:</b>")
            for index, fight in enumerate(fights[:15], 1):
                lines.append(f"{index}. {ux_escape(fight)}")
            if len(fights) > 15:
                lines.append(f"… и ещё {len(fights) - 15}")
        rows.append([("👁 Не следить", f"ufcunsub:{event_id}")])
    else:
        lines.extend(["", "Подписка даст напоминания за 7 дней, за 1 день и в день турнира, а также отслеживание отмен и замен боёв."])
        rows.append([("👁 Следить за турниром", f"ufcsub:{event_id}")])
    rows.append([("К списку UFC", "ufc:back")])
    rows.append([("Главное меню", "menu:home")])
    return "\\n".join(lines), rows''', "детали с подпиской")
    src = replace_exact(src, '''    if data.startswith("ufcdet:"):
        try:
            text, rows = ufc_details_view(data.split(":", 1)[1])
            edit_buttons(chat_id, mid, text, rows, parse_mode="HTML")
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть турнир: {str(e)[:200]}")
        return''', '''    if data.startswith("ufcsub:"):
        try:
            ufc_subscribe(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось оформить подписку: {str(e)[:200]}")
        return

    if data.startswith("ufcunsub:"):
        try:
            ufc_unsubscribe(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось отменить подписку: {str(e)[:200]}")
        return

    if data.startswith("ufcdet:"):
        try:
            send_ufc_details(chat_id, data.split(":", 1)[1], message_id=mid)
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось открыть турнир: {str(e)[:200]}")
        return''', "callback подписок")
    src = replace_exact(src, '''    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
    "ufc_notifications": True,
}''', '''    "quiet_start": "22:00", "quiet_end": "07:00", "weekly_backup": True,
    "ufc_notifications": True, "ufc_weekly_digest": True,
}''', "настройка дайджеста")
    src = replace_exact(src, '''        f"UFC-информер: <b>{on('ufc_notifications')}</b>\\n\\n"
''', '''        f"UFC-информер: <b>{on('ufc_notifications')}</b>\\n"
        f"UFC-дайджест по понедельникам: <b>{on('ufc_weekly_digest')}</b>\\n\\n"
''', "текст настроек")
    src = replace_exact(src, '''        [(f"{on('ufc_notifications')} UFC-информер", "settoggle:ufc_notifications")],
''', '''        [(f"{on('ufc_notifications')} UFC-информер", "settoggle:ufc_notifications")],
        [(f"{on('ufc_weekly_digest')} UFC-дайджест пн", "settoggle:ufc_weekly_digest")],
''', "кнопка настроек")
    src = replace_exact(src, '''    "• /ufc — ближайшие турниры UFC; бот сам сообщает об анонсах, переносах и напоминает за 7 дней, за 1 день и в день турнира.\\n"
''', '''    "• /ufc — ближайшие турниры UFC; кнопка «Следить» в турнире включает напоминания и отслеживание отмен боёв, остальное фоном раз в сутки.\\n"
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
    parser = argparse.ArgumentParser(description="Пакет 8 — UFC-подписки")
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
        print("Пакет 8 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_subscriptions_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufcsub_", suffix=".py", dir=agent_dir)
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
    print("Готово: UFC-подписки установлены. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
