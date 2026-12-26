#!/usr/bin/env python3
"""Hotfix 4.4.3: загрузка карда UFC по дате со сверкой ID + ремонт кэша.

Причина: ESPN игнорирует параметр event= и всегда отдаёт текущий турнир.
Из-за этого разворот показывал один и тот же кард, а дата турниров в кэше
перезаписывалась датой чужого события. Hotfix ищет кард по дате события,
обязательно сверяет ID и разово чинит повреждённый кэш.
"""

import argparse
import json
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

MARKER = "# BOT_UFC_CARD_FETCH_FIX_V1"


def replace_exact(src, old, new, label):
    if src.count(old) != 1:
        raise RuntimeError(f"Блок {label}: ожидалось 1, найдено {src.count(old)}. Файл не изменён.")
    return src.replace(old, new)


OLD_FETCH = '''def ufc_fetch_event_card(event_id):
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
'''

NEW_FETCH = '''# BOT_UFC_CARD_FETCH_FIX_V1
def ufc_fetch_event_card(event_id, date_utc=None):
    # ESPN игнорирует параметр event и отдаёт текущий турнир, поэтому кард
    # ищем по дате события и обязательно сверяем id: чужой кард не показываем.
    def find_in(payload):
        for item in payload.get("events") or []:
            if str(item.get("id") or "") == str(event_id):
                return item
        return None

    raw = None
    base_dt = None
    if date_utc:
        try:
            base_dt = datetime.strptime(date_utc, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        except ValueError:
            base_dt = None
    if base_dt is not None:
        for offset in (0, 1, -1):
            day = (base_dt + timedelta(days=offset)).strftime("%Y%m%d")
            response = requests.get(UFC_API_URL, params={"dates": day}, timeout=25)
            if response.status_code != 200:
                raise RuntimeError(f"ESPN HTTP {response.status_code}")
            raw = find_in(response.json())
            if raw is not None:
                break
    if raw is None:
        years = {now_nsk().year, now_nsk().year + 1}
        if base_dt is not None:
            years.add(base_dt.year)
        for season_year in sorted(years):
            response = requests.get(
                UFC_API_URL, params={"seasontype": 2, "dates": season_year}, timeout=25)
            if response.status_code != 200:
                raise RuntimeError(f"ESPN HTTP {response.status_code}")
            raw = find_in(response.json())
            if raw is not None:
                break
    if raw is None:
        raise RuntimeError("ESPN: кард этого турнира не найден")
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
'''

OLD_SHOW = '''    try:
        fights, fresh = ufc_fetch_event_card(event_id)
        if fresh.get("date_utc"):
            event["date_utc"] = fresh["date_utc"]'''

NEW_SHOW = '''    try:
        fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
        if fresh.get("date_utc"):
            event["date_utc"] = fresh["date_utc"]'''

OLD_SUB = '''    try:
        fights, fresh = ufc_fetch_event_card(event_id)
    except Exception:
        traceback.print_exc()
        fights = []'''

NEW_SUB = '''    try:
        fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
    except Exception:
        traceback.print_exc()
        fights = []'''

OLD_CHECK = '''        try:
            fights, fresh = ufc_fetch_event_card(event_id)
        except Exception as exc:'''

NEW_CHECK = '''        try:
            fights, fresh = ufc_fetch_event_card(event_id, event.get("date_utc"))
        except Exception as exc:'''


def patch_source(src):
    if MARKER in src:
        return src, False
    if "# BOT_UFC_CARD_EXPAND_V1" not in src or 'BOT_RELEASE = "4.4.2"' not in src:
        raise RuntimeError("Сначала установите релиз 4.4.2 (разворот карда). Файл не изменён.")
    src = replace_exact(src, 'BOT_RELEASE = "4.4.2"', 'BOT_RELEASE = "4.4.3"', "версия")
    src = replace_exact(src, OLD_FETCH, NEW_FETCH, "загрузка карда по дате")
    src = replace_exact(src, OLD_SHOW, NEW_SHOW, "дата в развороте карда")
    src = replace_exact(src, OLD_SUB, NEW_SUB, "дата в подписке")
    src = replace_exact(src, OLD_CHECK, NEW_CHECK, "дата в проверке подписок")
    compile(src, "app.py", "exec")
    return src, True


def repair_ufc_cache(agent_dir):
    """Разовый ремонт кэша после показа чужих кардов.

    Даты и главные бои событий могли быть перезаписаны чужим турниром,
    а подписки — наполнены чужими боями. Сбрасываем события на молчаливое
    повторное наполнение из ESPN, а подписки переводим в режим первичной
    загрузки карда (без ложных уведомлений об отменах/добавлениях боёв).
    """
    cache_path = Path(agent_dir) / "data" / "ufc_cache.json"
    if not cache_path.is_file():
        return None
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    backup = cache_path.with_name(cache_path.name + ".bak_ufc_card_fetch")
    shutil.copy2(cache_path, backup)
    data["events"] = {}
    data["seeded"] = False
    data["last_check"] = 0
    subs = data.get("subscriptions") or {}
    for sub in subs.values():
        sub["fights"] = []
        sub["card_seeded"] = False
        sub["last_card_check"] = 0
    data["subscriptions"] = subs
    cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return backup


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
    parser = argparse.ArgumentParser(description="Hotfix 4.4.3 — кард UFC по дате со сверкой ID")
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
        print("Hotfix 4.4.3 уже установлен. Файл не менял.")
        return
    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"app_before_ufc_card_fetch_{datetime.now().strftime('%Y%m%d_%H%M%S')}.py"
    shutil.copy2(app_path, backup)
    data_dir = agent_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    deploy_lock = data_dir / "reliability_deploying"
    fd, tmp_name = tempfile.mkstemp(prefix="app_ufcfetch_", suffix=".py", dir=agent_dir)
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
    cache_backup = repair_ufc_cache(agent_dir)
    if cache_backup:
        print(f"Кэш UFC отремонтирован (копия: {cache_backup}). "
              "События и карды подписок обновятся молча при ближайшей проверке.")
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
        if cache_backup:
            shutil.copy2(cache_backup, Path(agent_dir) / "data" / "ufc_cache.json")
        print("Прежние app.py и кэш восстановлены. Пересобираю прежнюю версию…", file=sys.stderr)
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
    print("Готово: кард загружается по дате турнира со сверкой ID, кэш отремонтирован. /health отвечает.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
