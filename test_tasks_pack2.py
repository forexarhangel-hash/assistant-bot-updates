import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for f in (app.STATE_FILE, app.PENDING_FILE):
    if os.path.exists(f):
        os.remove(f)

today = app.today_str()
tasks.clear()
tasks.update({
    'P1': {'id': 'P1', 'content': 'Позвонить Никитину по договору', 'description': 'Проверить подписание', 'project_id': '3L', 'section_id': 'S_NIK', 'priority': 2, 'labels': ['ждём_ответа'], 'due': {'date': today + 'T15:00:00', 'is_recurring': False}},
    'P2': {'id': 'P2', 'content': 'Собрать документы', 'description': 'По Грин Сити проверить выписки', 'project_id': '3L', 'section_id': 'S_DAN', 'priority': 1, 'labels': [], 'due': None},
    'P3': {'id': 'P3', 'content': 'Сделать звонок', 'description': '', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': None},
    'P_REC': {'id': 'P_REC', 'content': 'Повторяющаяся задача', 'project_id': 'LICH', 'priority': 1, 'labels': [], 'due': {'date': today, 'is_recurring': True}},
    'P_KER': {'id': 'P_KER', 'content': 'Вопрос КЭР', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': None},
    '6j5Xc8FhVgf7g6cm': {'id': '6j5Xc8FhVgf7g6cm', 'content': 'Защищённая задача', 'project_id': 'CKR', 'priority': 1, 'labels': [], 'due': None},
})
comments_db.clear()
comments_db.update({
    'P1': [{'id': 'C1', 'content': 'Договор согласовать после звонка', 'posted_at': app.now_nsk().isoformat()}],
    'P3': [{'id': 'C2', 'content': 'Не забыть про Пермяковский', 'posted_at': app.now_nsk().isoformat()}],
})
updates = []
comment_posts = []
close_calls = []
app._comments_cache['ts'] = 0.0

_original_get = fake_get
def pack2_get(url, params=None, timeout=None):
    if url.endswith('/tasks'):
        return Resp({'results': [t for t in tasks.values() if not t.get('checked')], 'next_cursor': None})
    if '/tasks/' in url:
        tid = url.split('/')[-1]
        if tid in tasks:
            return Resp(tasks[tid])
        return Resp({}, 404)
    if url.endswith('/comments'):
        tid = (params or {}).get('task_id')
        return Resp({'results': comments_db.get(tid, []), 'next_cursor': None})
    return _original_get(url, params=params, timeout=timeout)


def pack2_request(method, url, headers=None, json=None, params=None, timeout=None):
    if method == 'GET':
        return pack2_get(url, params=params, timeout=timeout)
    if url.endswith('/close'):
        close_calls.append(url.split('/')[-2])
        tasks[close_calls[-1]]['checked'] = True
        return Resp({})
    if url.endswith('/comments'):
        item = dict(json, id=f'NEW_{len(comment_posts) + 1}', posted_at=app.now_nsk().isoformat())
        comment_posts.append(item)
        comments_db.setdefault(item['task_id'], []).append(item)
        return Resp(item)
    if '/tasks/' in url:
        tid = url.split('/')[-1]
        updates.append((tid, dict(json)))
        tasks[tid].update(json)
        if json.get('due_string'):
            tasks[tid]['due'] = {'date': json['due_string'], 'is_recurring': False}
        if json.get('due_datetime'):
            tasks[tid]['due'] = {'date': json['due_datetime'], 'is_recurring': False}
        return Resp(tasks[tid])
    return fake_request(method, url, headers=headers, json=json, params=params, timeout=timeout)

app.requests.get = pack2_get
app.requests.request = pack2_request
app.requests.post = fake_post


def message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})


def callback(data, mid=700):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def buttons(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row if 'callback_data' in b]

# Поиск по названию сразу открывает подробную карточку без изменений.
message('/find договор')
card = tg_sent[-1]
assert 'Позвонить Никитину' in card['text'] and 'Проверить подписание' in card['text']
assert 'Договор согласовать' in card['text'] and 'Никитин' in card['text']
assert {'dask:P1', 'tdue:P1', 'tprio:P1', 'tcmt:P1'} <= {b['callback_data'] for b in buttons(card)}
assert not updates and not comment_posts and not close_calls

# Поиск по описанию, проекту и комментариям.
message('/find Грин Сити')
assert 'Собрать документы' in tg_sent[-1]['text']
message('Найди задачу Пермяковский')
assert 'Сделать звонок' in tg_sent[-1]['text']
message('/find Личное')
assert 'Повторяющаяся задача' in tg_sent[-1]['text']
message('/find несуществующееслово123')
assert 'не найдено' in tg_sent[-1]['text']

# Поиск через меню ожидает следующий текст и затем очищает состояние.
callback('menu:find', 701)
assert app.get_pending_input()['kind'] == 'search'
message('договор')
assert 'Позвонить Никитину' in tg_sent[-1]['text']
assert app.get_pending_input() is None

# Перенос: выбор даты только показывает подтверждение, применение сохраняет время 15:00.
callback('tdue:P1', 702)
assert 'Перенос срока' in tg_edited[-1]['text']
callback('tpre:P1:tomorrow', 702)
assert not updates
confirm = tg_edited[-1]
assert 'Перенести задачу?' in confirm['text']
apply_due = next(b['callback_data'] for b in buttons(confirm) if b['callback_data'].startswith('tapply:'))
callback(apply_due, 702)
expected = (app.now_nsk() + app.timedelta(days=1)).strftime('%Y-%m-%d')
assert updates[-1] == ('P1', {'due_datetime': expected + 'T15:00:00'}), updates[-1]
callback(apply_due, 702)
assert len(updates) == 1, 'Повторное подтверждение выполнило перенос дважды'

# Другая дата вводится текстом; отмена обезвреживает созданное подтверждение.
callback('tdue:P1', 703)
callback('tpre:P1:custom', 703)
assert app.get_pending_input()['kind'] == 'due_custom'
message('28.12.2027')
confirm = tg_sent[-1]
assert '28.12.2027' in confirm['text']
old_apply = next(b['callback_data'] for b in buttons(confirm) if b['callback_data'].startswith('tapply:'))
callback('tcard:P1', 704)
assert len(updates) == 1
callback(old_apply, 704)
assert len(updates) == 1, 'Отменённый перенос всё же применился'

# Некорректная дата не меняет задачу и оставляет понятный повторный ввод.
callback('tdue:P1', 705)
callback('tpre:P1:custom', 705)
message('когда-нибудь')
assert 'Не понял дату' in tg_sent[-1]['text']
assert len(updates) == 1
message('/cancel')
assert app.get_pending_input() is None

# Приоритет меняется только после явного выбора P1.
callback('tprio:P1', 706)
priority_msg = tg_edited[-1]
assert 'P1' in priority_msg['text']
callback('tprset:P1:1', 706)
assert updates[-1] == ('P1', {'priority': 4})

# Комментарий: сначала предпросмотр, затем один POST; HTML в тексте экранируется.
callback('tcmt:P1', 707)
message('Новый <b>комментарий</b> & текст')
confirm = tg_sent[-1]
assert 'Добавить комментарий?' in confirm['text']
assert 'Новый &lt;b&gt;комментарий&lt;/b&gt; &amp; текст' in confirm['text']
assert not comment_posts
apply_comment = next(b['callback_data'] for b in buttons(confirm) if b['callback_data'].startswith('tapply:'))
callback(apply_comment, 708)
assert len(comment_posts) == 1
assert comment_posts[0]['content'] == 'Новый <b>комментарий</b> & текст'
after_comment_text = tg_edited[-1]['text']
assert '&lt;b&gt;комментарий&lt;/b&gt;' in after_comment_text
callback(apply_comment, 708)
assert len(comment_posts) == 1

# Отмена комментария запрещает старое подтверждение.
callback('tcmt:P1', 709)
message('Отменённый комментарий')
confirm = tg_sent[-1]
old_comment = next(b['callback_data'] for b in buttons(confirm) if b['callback_data'].startswith('tapply:'))
callback('tcard:P1', 710)
callback(old_comment, 710)
assert len(comment_posts) == 1

# Защиты: повторяющиеся, КЭР и защищённые ID не изменяются.
for tid in ('P_REC', 'P_KER', '6j5Xc8FhVgf7g6cm'):
    callback('tdue:' + tid, 711)
    callback('tprio:' + tid, 712)
    callback('tcmt:' + tid, 713)
assert not any(tid in ('P_REC', 'P_KER', '6j5Xc8FhVgf7g6cm') for tid, _ in updates)
assert not comment_posts[1:]
assert not close_calls

# Постраничный общий поиск: 13 дополнительных совпадений -> 3 страницы.
for i in range(13):
    tid = f'S_{i}'
    tasks[tid] = {'id': tid, 'content': f'Нужно проверить документ {i}', 'project_id': 'CKR',
                  'priority': 1, 'labels': [], 'description': '', 'due': None}
app._comments_cache['ts'] = 0.0
message('/find Нужно проверить')
search1 = tg_sent[-1]
assert 'Страница 1/3' in search1['text']
assert len([b for b in buttons(search1) if b['callback_data'].startswith('tdet:')]) == 6
next_search = next(b['callback_data'] for b in buttons(search1) if b['text'] == 'Вперёд →')
callback(next_search, 714)
assert 'Страница 2/3' in tg_edited[-1]['text']
next_search2 = next(b['callback_data'] for b in buttons(tg_edited[-1]) if b['text'] == 'Вперёд →')
callback(next_search2, 714)
assert 'Страница 3/3' in tg_edited[-1]['text']
assert len([b for b in buttons(tg_edited[-1]) if b['callback_data'].startswith('tdet:')]) == 1

# Парсер дат и защита владельца.
assert app.parse_custom_due_date('28.02.2028') == '2028-02-28'
assert app.parse_custom_due_date('31.02.2026') is None
before = len(tg_sent)
app.handle_message({'from': {'id': 999}, 'chat': {'id': 999}, 'text': '/find договор'})
assert len(tg_sent) == before

print('ALL TASKS PACK2 TESTS PASSED')
