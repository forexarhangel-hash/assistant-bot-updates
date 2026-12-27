from datetime import datetime
import io
import json
import os
import zipfile

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for f in (app.STATE_FILE, app.PENDING_FILE, app.BOT_SETTINGS_FILE):
    if os.path.exists(f):
        os.remove(f)


def message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})


def callback(data, mid=1100):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def buttons(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]

# Настройки: экран, переключатели, сохранение и свои тихие часы.
message('/settings')
settings_msg = tg_sent[-1]
assert 'Напоминания за 30 минут' in settings_msg['text']
callback('settoggle:evening_digest', 1101)
assert app.bot_settings()['evening_digest'] is True
callback('setquiet', 1102)
assert app.bot_settings()['quiet_start'] == '23:00'
message('/quiet 22:45 06:45')
assert app.bot_settings()['quiet_start'] == '22:45' and app.bot_settings()['quiet_end'] == '06:45'
message('/quiet неправильно')
assert app.bot_settings()['quiet_start'] == '22:45'
callback('menu:settings', 1103)
assert 'Настройки' in tg_edited[-1]['text'] or 'Уведомления' in tg_edited[-1]['text']
assert app.is_quiet_time(datetime(2026, 12, 26, 23, 0, tzinfo=app.NSK))
assert not app.is_quiet_time(datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK))
app.set_quiet_hours(111, '22:00', '07:00')

# Напоминания: время, повтор, тихие часы и snooze без изменения срока.
fixed = datetime(2026, 12, 26, 10, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed
app.today_str = lambda: fixed.strftime('%Y-%m-%d')
tasks.clear()
tasks.update({
    'R1': {'id': 'R1', 'content': 'Задача с напоминанием', 'project_id': 'CKR', 'priority': 2,
           'labels': [], 'due': {'date': '2026-12-26T10:30:00', 'is_recurring': False}},
    'R_DATE': {'id': 'R_DATE', 'content': 'Только дата', 'project_id': 'CKR', 'priority': 1,
               'labels': [], 'due': {'date': '2026-12-26', 'is_recurring': False}},
    'R_LATE': {'id': 'R_LATE', 'content': 'Поздняя задача', 'project_id': 'CKR', 'priority': 1,
               'labels': [], 'due': {'date': '2026-12-26T12:30:00', 'is_recurring': False}},
})
_original_get = fake_get
def ops_get(url, params=None, timeout=None):
    if url.endswith('/tasks'):
        return Resp({'results': list(tasks.values()), 'next_cursor': None})
    if '/tasks/' in url:
        return Resp(tasks[url.split('/')[-1]])
    return _original_get(url, params=params, timeout=timeout)
app.requests.get = ops_get
# requests.request из базы вызывает актуальный fake_get через глобальную функцию.
fake_get = ops_get
app.requests.request = fake_request
before_messages = len(tg_sent)
assert app.check_due_reminders(fixed) == 1
assert len(tg_sent) == before_messages + 1
reminder = tg_sent[-1]
assert 'Задача с напоминанием' in reminder['text'] and '10:30' in reminder['text']
assert {'dask:R1', 'tdet:R1', 'remsnooze:R1'} <= {b['callback_data'] for b in buttons(reminder)}
assert app.check_due_reminders(fixed) == 0
callback('remsnooze:R1', 1104)
assert 'через час' in tg_edited[-1]['text']
key = app.reminder_key(tasks['R1'])
assert app.load_json(app.STATE_FILE, {})['reminder_snoozes'][key] > fixed.timestamp()
assert app.check_due_reminders(fixed) == 0
# Через час уведомление может прийти повторно именно благодаря snooze.
app.now_nsk = lambda: fixed + app.timedelta(hours=1)
assert app.check_due_reminders(fixed + app.timedelta(hours=1)) == 1
# Выключение полностью подавляет новые напоминания.
s = app.bot_settings(); s['reminders'] = False; app.save_bot_settings(s)
tasks['R2'] = {'id': 'R2', 'content': 'Не уведомлять', 'project_id': 'CKR', 'priority': 1,
               'labels': [], 'due': {'date': '2026-12-26T11:30:00', 'is_recurring': False}}
assert app.check_due_reminders(fixed + app.timedelta(hours=1)) == 0
s['reminders'] = True; app.save_bot_settings(s)

# Утренний/вечерний дайджест и еженедельная копия — один раз в окне.
app.now_nsk = lambda: fixed
sent_pages = []
app.send_today_report = lambda chat_id, done_mode=False: sent_pages.append((chat_id, done_mode))
morning = datetime(2026, 12, 26, 8, 30, tzinfo=app.NSK)
app.check_scheduled_operations(morning)
assert len(sent_pages) == 1
app.check_scheduled_operations(morning)
assert len(sent_pages) == 1
evening = datetime(2026, 12, 26, 19, 30, tzinfo=app.NSK)
app.check_scheduled_operations(evening)
assert len(sent_pages) == 2
backup_calls = []
real_send_backup = app.send_backup_archive
app.send_backup_archive = lambda chat_id, full=False, automatic=False: backup_calls.append((chat_id, full, automatic))
sunday = datetime(2026, 12, 27, 20, 0, tzinfo=app.NSK)
app.check_scheduled_operations(sunday)
app.check_scheduled_operations(sunday)
assert backup_calls == [(111, False, True)]

# Диагностика не раскрывает секреты.
app.tg_call = lambda method, payload: {'username': 'ForexarhangelBot'} if method == 'getMe' else {'ok': True}
app.get_projects = lambda force=False: projects
app.requests.get = lambda *a, **kw: Resp({'data': []})
status = app.build_status_report()
assert 'Telegram: ✅' in status and 'Todoist: ✅' in status and 'Kimi: ✅' in status
assert 'test-todoist' not in status and 'test-moonshot' not in status and 'secret-agent-key' not in status
version = app.build_version_report()
assert '5.4.0' in version and 'PyAV' in version

# Резервная копия: SQLite согласованно копируется, настройки входят, секреты и models не входят.
app.MEMORY.add(project='general', content='Проверка резервной копии', source='test')
app.save_bot_settings(app.bot_settings())
archive_bytes = app.create_backup_archive(full=False)
with zipfile.ZipFile(io.BytesIO(archive_bytes)) as z:
    names = set(z.namelist())
    manifest = json.loads(z.read('manifest.json'))
assert {'memory.sqlite3', 'bot_settings.json', 'manifest.json'} <= names
assert not any(name in names for name in ('.env', 'state.json', 'pending.json'))
assert not any(name.startswith(('models/', 'tmp/', 'backups/')) for name in names)
assert manifest['full'] is False

# Полная копия — только явно, с рабочими файлами, но без вложенных backups.
with open(app.SVOD_MASTER, 'wb') as f:
    f.write(b'xlsx-test')
os.makedirs(os.path.join(app.DATA_DIR, 'zu'), exist_ok=True)
with open(os.path.join(app.DATA_DIR, 'zu', 'plan.docx'), 'wb') as f:
    f.write(b'docx-test')
os.makedirs(os.path.join(app.DATA_DIR, 'zu', 'backups'), exist_ok=True)
with open(os.path.join(app.DATA_DIR, 'zu', 'backups', 'old.docx'), 'wb') as f:
    f.write(b'old')
with zipfile.ZipFile(io.BytesIO(app.create_backup_archive(full=True))) as z:
    full_names = set(z.namelist())
assert {'svod_master.xlsx', 'zu/plan.docx'} <= full_names
assert 'zu/backups/old.docx' not in full_names

# /backup отправляет ZIP владельцу в Telegram.
app.send_backup_archive = real_send_backup
sent_docs = []
app.send_generic_doc = lambda chat_id, filename, data, caption='', mime='': sent_docs.append((chat_id, filename, data, caption, mime))
message('/backup')
assert sent_docs and sent_docs[-1][0] == 111 and sent_docs[-1][2]
assert sent_docs[-1][4] == 'application/zip'
message('/backup full')
assert 'полная' in sent_docs[-1][3]

# Чужой пользователь не получает настройки, статус и копии.
before = len(tg_sent)
for command in ('/settings', '/status', '/version', '/backup'):
    app.handle_message({'from': {'id': 999}, 'chat': {'id': 999}, 'text': command})
assert len(tg_sent) == before

print('ALL OPS PACK4 TESTS PASSED')
