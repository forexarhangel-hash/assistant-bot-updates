import os
import time

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)

import app

for f in (app.STATE_FILE, app.PENDING_FILE):
    if os.path.exists(f):
        os.remove(f)

today = app.today_str()
tasks.clear()
tasks.update({
    'A_OVER': {'id': 'A_OVER', 'content': 'Сдать отчёт по ВИМС', 'project_id': 'CKR', 'priority': 4, 'labels': [], 'due': {'date': '2020-01-01', 'is_recurring': False}},
    'A_TODAY': {'id': 'A_TODAY', 'content': 'Позвонить Степанову', 'project_id': '3L', 'priority': 2, 'labels': [], 'due': {'date': today, 'is_recurring': False}},
    'A_INBOX': {'id': 'A_INBOX', 'content': 'Оплатить интернет', 'project_id': 'INB', 'priority': 1, 'labels': [], 'due': None},
    'A_REC': {'id': 'A_REC', 'content': 'Передать показания', 'project_id': 'LICH', 'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': True}},
    'A_KER': {'id': 'A_KER', 'content': 'Вопрос КЭР', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': False}},
    'A_PARENT': {'id': 'A_PARENT', 'content': 'Родительский этап', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': False}},
    'A_CHILD': {'id': 'A_CHILD', 'content': 'Подзадача', 'project_id': 'CKR', 'parent_id': 'A_PARENT', 'priority': 1, 'labels': [], 'due': None},
    '6j5Xc8FhVgf7g6cm': {'id': '6j5Xc8FhVgf7g6cm', 'content': 'Защищённая задача', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': False}},
})
projects.append({'id': 'VIMS', 'name': 'ВИМС'})

close_calls = []

def fake_get_done(url, params=None, timeout=None):
    if url.endswith('/tasks'):
        return Resp({'results': [t for t in tasks.values() if not t.get('checked')], 'next_cursor': None})
    if '/tasks/' in url:
        tid = url.split('/')[-1]
        if tid in tasks:
            return Resp(tasks[tid])
        return Resp({}, 404)
    return fake_get(url, params=params, timeout=timeout)


def fake_request_done(method, url, headers=None, json=None, params=None, timeout=None):
    if method == 'GET':
        return fake_get_done(url, params=params, timeout=timeout)
    if url.endswith('/close'):
        tid = url.split('/')[-2]
        close_calls.append(tid)
        tasks[tid]['checked'] = True
        return Resp({})
    return fake_request(method, url, headers=headers, json=json, params=params, timeout=timeout)

app.requests.get = fake_get_done
app.requests.request = fake_request_done
app.requests.post = fake_post


def message_with(text):
    return next(m for m in reversed(tg_sent) if text in m['text'])


def callback(data, mid=100):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def confirm_for(task_id):
    confirmations = [m for m in tg_sent if 'Закрыть эту задачу?' in m['text'] and tasks[task_id]['content'] in m['text']]
    assert confirmations, f'Нет подтверждения для {task_id}'
    keyboard = confirmations[-1]['reply_markup']['inline_keyboard']
    assert keyboard[0][0]['text'] == '✅ Закрыть' and keyboard[0][1]['text'] == '❌ Отмена'
    return keyboard[0][0]['callback_data'], keyboard[0][1]['callback_data']

# /today: две обычные задачи и защищённые в списке, но любая кнопка лишь открывает подтверждение.
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': '/today'})
msg = tg_sent[-1]
assert 'Просрочено' in msg['text'] and 'На сегодня' in msg['text']
buttons = [b for row in msg['reply_markup']['inline_keyboard'] for b in row]
assert any(b['callback_data'] == 'tdet:A_OVER' for b in buttons)
assert any(b['callback_data'] == 'tdet:A_TODAY' for b in buttons)
assert not close_calls
callback('dask:A_TODAY', 1)
assert not close_calls
ok, no = confirm_for('A_TODAY')
callback(no, 2)
assert not close_calls and not tasks['A_TODAY'].get('checked')

# /done: отдельные кнопки для сегодняшних и просроченных, затем обязательное подтверждение.
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': '/done@ForexarhangelBot'})
msg = tg_sent[-1]
assert 'Закрытие сегодняшних' in msg['text']
buttons = [b for row in msg['reply_markup']['inline_keyboard'] for b in row]
assert any(b['callback_data'] == 'dask:A_OVER' for b in buttons)
callback('dask:A_OVER', 3)
assert not close_calls
ok, _ = confirm_for('A_OVER')
callback(ok, 4)
assert close_calls == ['A_OVER']
callback(ok, 4)
assert close_calls == ['A_OVER'], 'Повторное нажатие закрыло задачу повторно'

# Поиск по фразе идёт по всем проектам, не только по Inbox.
tasks['A_SEARCH'] = {'id': 'A_SEARCH', 'content': 'Подписать письмо в Роснедра', 'project_id': 'VIMS', 'priority': 2, 'labels': [], 'due': None}
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': 'закрой задачу письмо Роснедра'})
assert not close_calls[-1:] or close_calls[-1] == 'A_OVER'
ok, _ = confirm_for('A_SEARCH')
callback(ok, 5)
assert close_calls[-1] == 'A_SEARCH'

# «Выполнено: …» работает без ИИ и тоже не закрывает до финальной кнопки.
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': 'Выполнено: оплатить интернет'})
assert close_calls.count('A_INBOX') == 0
ok, _ = confirm_for('A_INBOX')
callback(ok, 6)
assert close_calls.count('A_INBOX') == 1

# Несколько совпадений: сначала выбор, потом второе подтверждение.
tasks['A_MULTI1'] = {'id': 'A_MULTI1', 'content': 'Позвонить Никитину по договору', 'project_id': '3L', 'priority': 1, 'labels': [], 'due': None}
tasks['A_MULTI2'] = {'id': 'A_MULTI2', 'content': 'Позвонить Никитину по оплате', 'project_id': 'LICH', 'priority': 1, 'labels': [], 'due': None}
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': 'закрой задачу позвонить Никитину'})
msg = tg_sent[-1]
assert 'Нашёл несколько' in msg['text']
assert not any(x in close_calls for x in ('A_MULTI1', 'A_MULTI2'))
rows = msg['reply_markup']['inline_keyboard']
assert rows[-1][0]['callback_data'] == 'dcancel'
pick = next(b['callback_data'] for row in rows for b in row if b['callback_data'] == 'dask:A_MULTI2')
callback(pick, 7)
assert 'A_MULTI2' not in close_calls
ok, _ = confirm_for('A_MULTI2')
callback(ok, 8)
assert close_calls[-1] == 'A_MULTI2' and 'A_MULTI1' not in close_calls

# Отмена списка ничего не закрывает.
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': 'закрой задачу позвонить Никитину'})
msg = tg_sent[-1]
if 'Нашёл несколько' in msg['text']:
    callback('dcancel', 9)
assert 'A_MULTI1' not in close_calls

# Все существующие защиты работают до показа финальной кнопки.
for protected in ('A_REC', 'A_KER', 'A_PARENT', '6j5Xc8FhVgf7g6cm'):
    before = len(tg_sent)
    callback('dask:' + protected, 10)
    assert protected not in close_calls
    new_text = '\n'.join(m['text'] for m in tg_sent[before:])
    assert 'Закрыть эту задачу?' not in new_text

# Если задачу закрыли вручную после показа карточки, бот не отправляет /close повторно.
tasks['A_MANUAL'] = {'id': 'A_MANUAL', 'content': 'Ручное закрытие', 'project_id': 'INB', 'priority': 1, 'labels': [], 'due': None}
callback('dask:A_MANUAL', 11)
ok, _ = confirm_for('A_MANUAL')
tasks['A_MANUAL']['checked'] = True
callback(ok, 12)
assert 'A_MANUAL' not in close_calls

# Просроченное подтверждение безопасно отклоняется.
tasks['A_OLD'] = {'id': 'A_OLD', 'content': 'Старое подтверждение', 'project_id': 'INB', 'priority': 1, 'labels': [], 'due': None}
callback('dask:A_OLD', 13)
ok, _ = confirm_for('A_OLD')
pid = ok.split(':', 1)[1]
pend = app.load_json(app.PENDING_FILE, {})
pend[pid]['ts'] = time.time() - app.CLOSE_CONFIRM_TTL - 1
app.save_json(app.PENDING_FILE, pend)
callback(ok, 14)
assert 'A_OLD' not in close_calls

# Посторонний пользователь не получает даже подтверждение.
before = len(tg_sent)
callback('dask:A_TODAY', 15)
# callback() выше использует владельца; отдельно чужой callback:
app.handle_callback({'id': 'stranger', 'from': {'id': 999}, 'data': 'dask:A_TODAY',
                     'message': {'message_id': 16, 'chat': {'id': 999}}})
assert 'A_TODAY' not in close_calls

print('ALL TODOIST CLOSE TESTS PASSED')
