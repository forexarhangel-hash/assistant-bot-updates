from datetime import datetime
import io
import json
import os
import stat
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for path in (app.STATE_FILE, app.PENDING_FILE, app.BOT_SETTINGS_FILE, app.RUNTIME_STATUS_FILE):
    if os.path.exists(path):
        os.remove(path)

# Heartbeat: процесс после grace-period должен иметь свежие успешные циклы.
app.PROCESS_STARTED_AT = time.time() - 400
runtime = app.runtime_health()
assert not runtime['ok'] and not runtime['starting']
app.record_runtime('telegram')
app.record_runtime('scheduler')
assert app.runtime_health()['ok']
assert app.health()['status'] == 'ok'
assert app.health(deep=True)['runtime']['ok']
status = app.build_status_report()
assert 'Фон Telegram: ✅' in status and 'Планировщик: ✅' in status

# Старый heartbeat делает только глубокий health неуспешным; секреты не попадают в ошибку.
app.record_runtime('telegram', RuntimeError('failed ' + app.BOT_TOKEN + ' ' + app.TODOIST_TOKEN))
runtime_data = app.load_json(app.RUNTIME_STATUS_FILE, {})
runtime_data['telegram']['last_ok'] = time.time() - 500
app.save_json(app.RUNTIME_STATUS_FILE, runtime_data)
try:
    app.health(deep=True)
except app.HTTPException as exc:
    assert exc.status_code == 503
else:
    raise AssertionError('Глубокий health обязан вернуть 503 при зависшем Telegram-цикле')
assert app.BOT_TOKEN not in runtime_data['telegram']['last_error']
assert app.TODOIST_TOKEN not in runtime_data['telegram']['last_error']
assert app.health()['status'] == 'ok'

# send_msg сообщает вызывающему коду о реальной ошибке Telegram.
real_tg_call = app.tg_call
app.tg_call = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('Telegram down'))
assert app.send_msg(111, 'Тест сбоя') is False
app.tg_call = real_tg_call

# Напоминание ночью молчит, после 07:00 доставляется один раз; старое не поднимается.
settings = app.bot_settings()
settings.update({'reminders': True, 'quiet_start': '22:00', 'quiet_end': '07:00'})
app.save_bot_settings(settings)
app.save_json(app.STATE_FILE, {})
night_task = {'id': 'NIGHT', 'content': 'Ночная задача', 'due': {'date': '2026-12-27T06:30:00'}}
old_task = {'id': 'OLD', 'content': 'Старая задача', 'due': {'date': '2026-12-25T06:30:00'}}
app.get_all_tasks = lambda: [night_task, old_task]
reminder_calls = []
app.send_due_reminder = lambda task: reminder_calls.append(task['id']) or True
quiet_time = datetime(2026, 12, 27, 6, 45, tzinfo=app.NSK)
assert app.check_due_reminders(quiet_time) == 0 and reminder_calls == []
morning_after_quiet = datetime(2026, 12, 27, 7, 0, tzinfo=app.NSK)
assert app.check_due_reminders(morning_after_quiet) == 1 and reminder_calls == ['NIGHT']
assert app.check_due_reminders(morning_after_quiet) == 0 and reminder_calls == ['NIGHT']

# Ошибка отправки не отмечает напоминание выполненным.
app.save_json(app.STATE_FILE, {})
app.get_all_tasks = lambda: [{'id': 'FAIL', 'content': 'Повтор', 'due': {'date': '2026-12-27T08:30:00'}}]
app.send_due_reminder = lambda task: False
at_reminder = datetime(2026, 12, 27, 8, 0, tzinfo=app.NSK)
assert app.check_due_reminders(at_reminder) == 0
key = app.reminder_key(app.get_all_tasks()[0])
assert key not in app.load_json(app.STATE_FILE, {}).get('reminded_tasks', {})
app.send_due_reminder = lambda task: True
assert app.check_due_reminders(at_reminder) == 1

# Плановая отправка: после сбоя отметки нет, повтор проходит после backoff.
app.save_json(app.STATE_FILE, {})
settings['morning_digest'] = True
settings['evening_digest'] = False
settings['weekly_backup'] = False
app.save_bot_settings(settings)
attempts = []
app.send_msg = lambda *a, **kw: attempts.append('send') or (len(attempts) > 1)
app.send_today_report = lambda *a, **kw: True
morning = datetime(2026, 12, 28, 8, 30, tzinfo=app.NSK)
app.check_scheduled_operations(morning)
state = app.load_json(app.STATE_FILE, {})
assert state.get('last_morning_digest') != '2026-12-28'
app.check_scheduled_operations(morning + app.timedelta(seconds=30))
assert len(attempts) == 1, 'Повтор должен ждать окончания backoff'
app.check_scheduled_operations(morning + app.timedelta(minutes=2))
assert len(attempts) == 2
assert app.load_json(app.STATE_FILE, {})['last_morning_digest'] == '2026-12-28'

# Пропущенная воскресная копия может быть отправлена утром понедельника.
app.save_json(app.STATE_FILE, {})
settings['morning_digest'] = False
settings['weekly_backup'] = True
app.save_bot_settings(settings)
backup_calls = []
app.send_backup_archive = lambda *a, **kw: backup_calls.append((a, kw)) or True
monday_after_outage = datetime(2027, 1, 4, 7, 0, tzinfo=app.NSK)
app.check_scheduled_operations(monday_after_outage)
assert len(backup_calls) == 1
assert app.load_json(app.STATE_FILE, {})['last_weekly_backup'] == '2027-01-03'

# Backup: ZIP, manifest, настройки и SQLite реально читаются; повреждение отклоняется.
app.MEMORY.add(project='general', content='Проверка надёжной копии', source='test')
app.save_bot_settings(settings)
archive = app.create_backup_archive(full=False)
verification = app.verify_backup_archive(archive)
assert verification['verified'] and verification['release'] == '5.4.0'
try:
    app.verify_backup_archive(archive[:-20])
except Exception:
    pass
else:
    raise AssertionError('Повреждённый ZIP не должен проходить проверку')
bad = io.BytesIO()
with zipfile.ZipFile(bad, 'w') as z:
    z.writestr('manifest.json', '{}')
    z.writestr('memory.sqlite3', b'not sqlite')
try:
    app.verify_backup_archive(bad.getvalue())
except Exception:
    pass
else:
    raise AssertionError('Повреждённая SQLite не должна проходить проверку')

# Watchdog: одиночный сбой не перезапускает; три сбоя запускают один restart; cooldown работает.
with tempfile.TemporaryDirectory(prefix='watchdog_test_', dir='/mnt/agents/.tmp') as td:
    root = Path(td)
    agent = root / 'agent'
    data = agent / 'data'
    data.mkdir(parents=True)
    script = agent / 'agent_watchdog.sh'
    source = Path('/mnt/agents/.tmp/bot_mail_pack11/agent/agent_watchdog.sh')
    script.write_bytes(source.read_bytes())
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    fakebin = root / 'bin'
    fakebin.mkdir()
    docker_log = root / 'docker.log'
    curl_ok = root / 'curl_ok'
    (fakebin / 'curl').write_text('#!/bin/sh\n[ -f "$CURL_OK" ]\n', encoding='utf-8')
    (fakebin / 'docker').write_text('#!/bin/sh\necho "$@" >> "$DOCKER_LOG"\n', encoding='utf-8')
    for path in fakebin.iterdir():
        path.chmod(0o755)
    env = dict(os.environ, PATH=str(fakebin) + ':/usr/bin:/bin', DOCKER_LOG=str(docker_log), CURL_OK=str(curl_ok))
    subprocess.run([str(script)], env=env, check=True)
    subprocess.run([str(script)], env=env, check=True)
    assert not docker_log.exists()
    subprocess.run([str(script)], env=env, check=True)
    assert docker_log.read_text().count('compose restart agent') == 1
    subprocess.run([str(script)], env=env, check=True)
    assert docker_log.read_text().count('compose restart agent') == 1
    curl_ok.touch()
    subprocess.run([str(script)], env=env, check=True)
    assert not (data / 'watchdog_failures').exists()
    (data / 'reliability_deploying').touch()
    curl_ok.unlink()
    subprocess.run([str(script)], env=env, check=True)
    assert not (data / 'watchdog_failures').exists()

compose = Path('/mnt/agents/.tmp/bot_mail_pack11/agent/docker-compose.yml').read_text()
assert compose.count('healthcheck:') == 1 and '/health?deep=1' in compose
print('ALL RELIABILITY PACK5 TESTS PASSED')
