from datetime import datetime
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for path in (app.STATE_FILE, app.PENDING_FILE, app.BOT_SETTINGS_FILE):
    if os.path.exists(path):
        os.remove(path)
fixed = datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed
app.today_str = lambda: '2026-12-26'


def message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})


def callback(data, mid=1500):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def flat(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]

# Три главные: сначала API priority, затем просроченные; будущее и задачи без даты не попадают.
tasks.clear()
tasks.update({
    'F1': {'id': 'F1', 'content': 'P1 сегодня', 'project_id': 'CKR', 'priority': 4, 'labels': [], 'due': {'date': '2026-12-26T16:00:00'}},
    'F2': {'id': 'F2', 'content': 'P1 просрочено', 'project_id': '3L', 'priority': 4, 'labels': [], 'due': {'date': '2026-12-25T09:00:00'}},
    'F3': {'id': 'F3', 'content': 'P2 сегодня', 'project_id': 'LICH', 'priority': 3, 'labels': [], 'due': {'date': '2026-12-26T14:00:00'}},
    'F4': {'id': 'F4', 'content': 'P4 просрочено', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': {'date': '2025-01-01'}},
    'F5': {'id': 'F5', 'content': 'P1 без даты', 'project_id': 'CKR', 'priority': 4, 'labels': [], 'due': None},
    'F6': {'id': 'F6', 'content': 'P1 будущее', 'project_id': 'CKR', 'priority': 4, 'labels': [], 'due': {'date': '2026-12-27T09:00:00'}},
})
selected = app.select_focus_tasks(list(tasks.values()), '2026-12-26')
assert [t['id'] for t in selected] == ['F2', 'F1', 'F3']
message('/focus')
focus = tg_sent[-1]
assert 'Главное на 26.12.2026' in focus['text']
assert all(tasks[f'F{i}']['content'] in focus['text'] for i in (1, 2, 3))
assert all(tasks[f'F{i}']['content'] not in focus['text'] for i in (4, 5, 6))
assert {b['callback_data'] for b in flat(focus) if 'callback_data' in b} >= {'tdet:F1', 'tdet:F2', 'tdet:F3', 'menu:today'}
callback('menu:focus', 1501)
assert 'Главное на 26.12.2026' in tg_edited[-1]['text']
message('Главное на сегодня')
assert 'P1 просрочено' in tg_sent[-1]['text']

# Пустой обзор не выдумывает задачи.
tasks.clear()
message('/focus')
assert 'задач нет' in tg_sent[-1]['text']

# Карточка содержит кнопку индивидуального напоминания и текущее значение по умолчанию.
reminder_task = {'id': 'REM', 'content': 'Встреча с напоминанием', 'project_id': 'MEET', 'priority': 2,
                 'labels': [], 'due': {'date': '2026-12-26T15:00:00'}}
tasks['REM'] = reminder_task
comments_db['REM'] = []
base_request = app.requests.request
def request_with_task_details(method, url, **kw):
    if method == 'GET' and '/tasks/' in url:
        return Resp(tasks[url.rsplit('/', 1)[-1]])
    return base_request(method, url, **kw)
app.requests.request = request_with_task_details
app.send_task_details(111, 'REM')
card = tg_sent[-1]
assert 'Напоминание: за 30 минут' in card['text']
assert 'trem:REM' in {b.get('callback_data') for b in flat(card)}
callback('trem:REM', 1502)
menu = tg_edited[-1]
callbacks = {b.get('callback_data') for b in flat(menu)}
assert {'tremset:REM:15', 'tremset:REM:60', 'tremset:REM:120', 'tremset:REM:1440', 'tremset:REM:30'} <= callbacks
assert 'Срок задачи не изменяется' in menu['text']

# Смена интервала — только локальная настройка, никаких POST в Todoist и никакого изменения срока.
methods = []
real_request = app.requests.request
def tracking_request(method, url, **kw):
    methods.append(method)
    return real_request(method, url, **kw)
app.requests.request = tracking_request
original_due = dict(reminder_task['due'])
callback('tremset:REM:15', 1503)
assert app.reminder_offset_text('REM') == 'за 15 минут'
assert 'POST' not in methods
assert reminder_task['due'] == original_due
assert 'Срок задачи' in tg_edited[-1]['text'] and 'не изменён' in tg_edited[-1]['text']

# Каждый интервал используется в фактическом планировщике.
settings = app.bot_settings()
settings.update({'reminders': True, 'quiet_start': '00:00', 'quiet_end': '00:00'})
app.save_bot_settings(settings)
app.get_all_tasks = lambda: [reminder_task]
for minutes, expected_hour, expected_minute, day in (
    (15, 14, 45, 26), (60, 14, 0, 26), (120, 13, 0, 26), (1440, 15, 0, 25), (30, 14, 30, 26),
):
    app.set_task_reminder_offset('REM', minutes)
    app.save_json(app.STATE_FILE, {**app.load_json(app.STATE_FILE, {}), 'reminded_tasks': {}, 'reminder_snoozes': {}})
    sent = []
    app.send_due_reminder = lambda task: sent.append(task['id']) or True
    expected = datetime(2026, 12, day, expected_hour, expected_minute, tzinfo=app.NSK)
    assert app.check_due_reminders(expected - app.timedelta(minutes=1)) == 0, (minutes, 'слишком рано')
    assert app.check_due_reminders(expected) == 1, (minutes, 'не сработало')
    assert sent == ['REM']
    assert app.check_due_reminders(expected) == 0

# Возврат к 30 минутам удаляет индивидуальное переопределение; неверный интервал отклоняется.
app.set_task_reminder_offset('REM', 30)
assert 'reminder_offsets' not in app.load_json(app.STATE_FILE, {}) or 'REM' not in app.load_json(app.STATE_FILE, {}).get('reminder_offsets', {})
before = app.load_json(app.STATE_FILE, {})
try:
    app.set_task_reminder_offset('REM', 10)
except RuntimeError:
    pass
else:
    raise AssertionError('Интервал 10 минут не входит в согласованные варианты')
assert app.load_json(app.STATE_FILE, {}) == before

# Без точного времени напоминание не отправляется, а меню честно это объясняет.
reminder_task['due'] = {'date': '2026-12-26'}
callback('trem:REM', 1504)
assert 'точное время' in tg_edited[-1]['text']
app.save_json(app.STATE_FILE, {})
assert app.check_due_reminders(datetime(2026, 12, 26, 14, 45, tzinfo=app.NSK)) == 0

# Закрытая задача не попадает в главное.
closed = dict(reminder_task, id='CLOSED', content='Закрытая P1', priority=4, checked=True,
              due={'date': '2026-12-26T10:00:00'})
assert all(t['id'] != 'CLOSED' for t in app.select_focus_tasks([closed], '2026-12-26'))
assert '5.4.0' in app.build_version_report()
print('ALL FOCUS AND REMINDER PACK6 TESTS PASSED')
