import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

_original_fake_get = fake_get
def fake_get(url, params=None, timeout=None):
    if '/tasks/' in url:
        tid = url.split('/')[-1]
        if tid in tasks:
            return Resp(tasks[tid])
    return _original_fake_get(url, params=params, timeout=timeout)
app.requests.get = fake_get

for f in (app.STATE_FILE, app.PENDING_FILE):
    if os.path.exists(f):
        os.remove(f)

def owner_message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})

def owner_callback(data, mid=500):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})

def flat_buttons(message):
    return [b for row in message.get('reply_markup', {}).get('inline_keyboard', []) for b in row]

# Короткий /start и полноценная отдельная справка.
owner_message('/start')
start = tg_sent[-1]
assert 'Ваш личный ассистент' in start['text']
assert 'Автоматически по времени' not in start['text']
assert start['parse_mode'] == 'HTML'
assert {b['callback_data'] for b in flat_buttons(start)} == {
    'menu:today', 'menu:calendar', 'menu:add', 'menu:mail', 'menu:tasks', 'menu:more'
}
assert len(flat_buttons(start)) == 6
owner_callback('menu:tasks', 499)
assert {b['callback_data'] for b in flat_buttons(tg_edited[-1])} >= {
    'menu:focus', 'menu:batch', 'menu:find', 'menu:done', 'menu:comments', 'menu:home'
}
owner_callback('menu:more', 499)
assert {b['callback_data'] for b in flat_buttons(tg_edited[-1])} >= {
    'menu:birthdays', 'menu:settings', 'menu:svod', 'menu:memory', 'menu:ufc', 'menu:help', 'menu:home'
}
owner_message('/help')
assert 'Автоматически по времени' in tg_sent[-1]['text']
assert '/cancel' in tg_sent[-1]['text']
owner_message('/menu')
assert 'Главное меню' in tg_sent[-1]['text']

# Кнопка добавления и возврат обновляют сообщение, а не создают задачу.
owner_callback('menu:add')
assert 'Новая задача' in tg_edited[-1]['text']
assert tg_edited[-1]['reply_markup']['inline_keyboard'][0][0]['callback_data'] == 'menu:home'
owner_callback('menu:home')
assert 'Главное меню' in tg_edited[-1]['text']

# Готовим 14 задач: должно получиться три страницы по 6, 6 и 2.
tasks.clear()
today = app.today_str()
for i in range(1, 15):
    due = '2020-01-01' if i <= 4 else today
    tasks[f'UX_{i}'] = {
        'id': f'UX_{i}', 'content': f'Задача номер {i}', 'project_id': 'CKR',
        'priority': 1, 'labels': [], 'due': {'date': due, 'is_recurring': False},
    }
owner_message('/today')
page1 = tg_sent[-1]
assert 'Просрочено (4)' in page1['text'] and 'На сегодня (10)' in page1['text']
assert 'Страница 1/3' in page1['text']
assert len([b for b in flat_buttons(page1) if b['callback_data'].startswith('tdet:')]) == 6
next1 = next(b['callback_data'] for b in flat_buttons(page1) if b['text'] == 'Вперёд →')
owner_callback(next1, 600)
page2 = tg_edited[-1]
assert 'Страница 2/3' in page2['text']
assert len([b for b in flat_buttons(page2) if b['callback_data'].startswith('tdet:')]) == 6
next2 = next(b['callback_data'] for b in flat_buttons(page2) if b['text'] == 'Вперёд →')
owner_callback(next2, 600)
page3 = tg_edited[-1]
assert 'Страница 3/3' in page3['text']
assert len([b for b in flat_buttons(page3) if b['callback_data'].startswith('tdet:')]) == 2
back2 = next(b['callback_data'] for b in flat_buttons(page3) if b['text'] == '← Назад')
owner_callback(back2, 600)
assert 'Страница 2/3' in tg_edited[-1]['text']

# /done использует тот же интерфейс, а выбор задачи по-прежнему требует подтверждения.
owner_message('/done')
done = tg_sent[-1]
assert 'Закрытие сегодняшних' in done['text']
first_task = next(b['callback_data'] for b in flat_buttons(done) if b['callback_data'].startswith('dask:'))
owner_callback(first_task, 601)
confirm = tg_sent[-1]
assert 'Закрыть эту задачу?' in confirm['text'] and confirm['parse_mode'] == 'HTML'
assert confirm['reply_markup']['inline_keyboard'][0][0]['text'] == '✅ Закрыть'
# Финальную кнопку не нажимаем: базовый HTTP-мок запрещает /close, значит закрытия не было.

# Специальные символы не могут сломать HTML-разметку.
tasks['UX_HTML'] = {'id': 'UX_HTML', 'content': '<b>Важное</b> & проверка', 'project_id': 'CKR',
                    'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': False}}
text = app.task_card_html(tasks['UX_HTML'], app.project_names_map())
assert '<b>Важное</b> & проверка' not in text
assert '&lt;b&gt;Важное&lt;/b&gt; &amp; проверка' in text
preview = app.format_task_preview_html({'content': '<i>Тест</i> & текст', 'project_name': '3 лица',
                                       'priority': 2, 'due_date': today, 'due_time': None,
                                       'section_name': None, 'labels': [], 'description': ''})
assert '&lt;i&gt;Тест&lt;/i&gt; &amp; текст' in preview

# Все остальные кнопки меню выполняют реальные действия.
before = len(tg_sent)
owner_callback('menu:comments', 602)
assert len(tg_sent) > before
before = len(tg_sent)
owner_callback('menu:svod', 603)
assert len(tg_sent) > before
before = len(tg_sent)
owner_callback('menu:memory', 604)
assert len(tg_sent) > before and 'Память работает' in tg_sent[-1]['text']
before = len(tg_sent)
owner_callback('menu:help', 605)
assert len(tg_sent) > before and 'Автоматически по времени' in tg_sent[-1]['text']

# /cancel очищает разные виды pending и удаляет только временный файл внутри data.
os.makedirs(app.DATA_DIR, exist_ok=True)
tmp_path = os.path.join(app.DATA_DIR, 'pending_upload_test.xlsx')
with open(tmp_path, 'wb') as f:
    f.write(b'test')
app.save_json(app.PENDING_FILE, {
    'close1': {'kind': 'close_task_conf', 'task_id': 'UX_1', 'ts': app.time.time()},
    'create1': {'kind': 'create_task', 'task': {}, 'ts': app.time.time()},
    'upload1': {'kind': 'svod_book', 'path': tmp_path, 'ts': app.time.time()},
})
owner_message('/cancel')
assert app.load_json(app.PENDING_FILE, {}) == {}
assert not os.path.exists(tmp_path)
assert 'Отменено незавершённых действий: 3' in tg_sent[-1]['text']
owner_message('/cancel')
assert 'отменять нечего' in tg_sent[-1]['text']

# После общей отмены старая кнопка закрытия неактивна.
owner_callback('dok:close1', 606)
assert 'неактивно' in tg_edited[-1]['text'] or 'неактивно' in tg_sent[-1]['text']

# Чужой пользователь не получает меню и не управляет им.
before = len(tg_sent)
app.handle_message({'from': {'id': 999}, 'chat': {'id': 999}, 'text': '/menu'})
assert len(tg_sent) == before
before_edit = len(tg_edited)
app.handle_callback({'id': 'foreign', 'from': {'id': 999}, 'data': 'menu:today',
                     'message': {'message_id': 999, 'chat': {'id': 999}}})
assert len(tg_edited) == before_edit

# Список команд Telegram содержит только реально работающие команды.
command_calls = []
_original_tg_call = app.tg_call
app.tg_call = lambda method, payload: command_calls.append((method, payload)) or {'ok': True}
app.setup_bot_commands()
assert command_calls and command_calls[0][0] == 'setMyCommands'
registered = {c['command'] for c in command_calls[0][1]['commands']}
assert {'menu', 'today', 'done', 'find', 'batch', 'settings', 'status', 'backup', 'cancel', 'help'} <= registered
app.tg_call = _original_tg_call

print('ALL UX PACK1 TESTS PASSED')
