from datetime import datetime, timedelta
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for path in (app.STATE_FILE, app.PENDING_FILE, app.BOT_SETTINGS_FILE, app.UFC_CACHE_FILE, app.RUNTIME_STATUS_FILE):
    if os.path.exists(path):
        os.remove(path)

fixed = datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed
app.today_str = lambda: '2026-12-26'
app.UFC_CHECK_INTERVAL = 0


def message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})


def callback(data, mid=1500):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def flat(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]


def espn_event(eid, name, date, fighters=('Fighter A', 'Fighter B'), city='Dallas', country='USA'):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'American Airlines Center',
                                        'address': {'city': city, 'country': country}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fighters]}],
            'status': {'type': {'description': 'Scheduled'}}}


espn_db = []
espn_fail = {'on': False}
orig_get = app.requests.get


def fake_get_ufc(url, params=None, timeout=None):
    if 'espn.com' in url:
        if espn_fail['on']:
            raise RuntimeError('ESPN down')
        params = params or {}
        dates = str(params.get('dates') or '')
        if len(dates) == 8:  # точечный запрос карда по дню
            prefix = f"{dates[:4]}-{dates[4:6]}-{dates[6:8]}"
            return Resp({'events': [dict(e) for e in espn_db if str(e['date']).startswith(prefix)]})
        return Resp({'events': [dict(e) for e in espn_db]})
    return orig_get(url, params=params, timeout=timeout)


app.requests.get = fake_get_ufc

# Версия пакета.
assert '5.4.0' in app.build_version_report()

# Пустое расписание: честный ответ и кнопка обновления.
message('/ufc')
empty = tg_sent[-1]
assert 'Расписание пока пустое' in empty['text']
assert 'ufc:refresh' in {b.get('callback_data') for b in flat(empty)}

# Первое слежение: кэш заполняется молча, прошедшие турниры отбрасываются.
espn_db[:] = [
    espn_event('E1', 'UFC Fight Night: A vs B', '2027-01-25T12:00Z'),
    espn_event('E_OLD', 'UFC 300: Old vs Old', '2026-12-10T12:00Z'),
]
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before, 'Первое слежение должно пройти без уведомлений'
cache = app.ufc_load_cache()
assert cache['seeded'] and set(cache['events']) == {'E1'}

# Изменения расписания: перенос даты и новый турнир.
espn_db[:] = [
    espn_event('E1', 'UFC Fight Night: A vs B', '2027-01-26T12:00Z'),
    espn_event('E3', 'UFC 336: X vs Y', '2027-02-01T12:00Z'),
]
app.check_ufc_updates()
notice = tg_sent[-1]['text']
assert 'UFC-информер' in notice and '📅 Перенесён турнир' in notice and '🥊 Новый турнир' in notice
assert '26.01.2027' in notice
count_after_diff = len(tg_sent)

# Повторная проверка без изменений — без дублей.
app.check_ufc_updates()
assert len(tg_sent) == count_after_diff

# Напоминания за 7 дней, 1 день и в день турнира.
os.remove(app.UFC_CACHE_FILE)
espn_db[:] = [
    espn_event('W1', 'UFC Fight Night: Week vs Far', '2027-01-02T12:00Z'),
    espn_event('D1', 'UFC Fight Night: Tomorrow vs Soon', '2026-12-27T05:00Z'),
    espn_event('D0', 'UFC 335: Today vs Now', '2026-12-26T10:00Z'),
]
# Напоминания работают только по подпискам: оформляем все три.
cache = app.ufc_load_cache()
cache['subscriptions'] = {
    eid: {'fights': ['Fighter A vs Fighter B'], 'card_seeded': True, 'last_card_check': fixed.timestamp()}
    for eid in ('W1', 'D1', 'D0')
}
app.ufc_save_cache(cache)
before = len(tg_sent)
app.check_ufc_updates()
texts = [m['text'] for m in tg_sent[before:]]
assert len(texts) == 3, texts
assert any('через неделю' in t for t in texts)
assert any('уже завтра' in t for t in texts)
assert any('уже сегодня' in t for t in texts)
assert any('Today vs Now' in t for t in texts)

# Дубли напоминаний не отправляются.
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before

# Тихие часы: ничего не проверяется и не отправляется.
late = fixed.replace(hour=23, minute=0)
app.now_nsk = lambda: late
espn_db.append(espn_event('E4', 'UFC 337: Quiet vs Night', '2027-03-01T12:00Z'))
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before
assert 'E4' not in app.ufc_load_cache()['events']
app.now_nsk = lambda: fixed

# После тихих часов догрузка срабатывает.
app.check_ufc_updates()
assert 'E4' in app.ufc_load_cache()['events']

# Отключённая настройка — полный покой.
settings = app.bot_settings()
assert settings['ufc_notifications'] is True
settings['ufc_notifications'] = False
app.save_bot_settings(settings)
os.remove(app.UFC_CACHE_FILE)
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before and not os.path.exists(app.UFC_CACHE_FILE)
settings['ufc_notifications'] = True
app.save_bot_settings(settings)

# Сбой сети: без падений и без сообщений, кэш не портится.
espn_fail['on'] = True
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before
espn_fail['on'] = False

# Список и детали турнира.
espn_db[:] = [espn_event('E1', 'UFC Fight Night: A vs B', '2027-01-26T12:00Z', fighters=('Alpha', 'Beta'), city='New York', country='USA')]
app.ufc_refresh(111)
listing = tg_sent[-1]
assert 'UFC — ближайшие турниры' in listing['text'] and 'A vs B' in listing['text']
assert '26.01.2027' in listing['text'] and 'New York' in listing['text']
callbacks = {b.get('callback_data') for b in flat(listing)}
assert 'ufcdet:E1' in callbacks and 'ufc:refresh' in callbacks
callback('ufcdet:E1', 1601)
details = tg_edited[-1]['text']
assert 'American Airlines Center' in details and 'Alpha vs Beta' in details
assert 'за 7 дней' in details

# Кнопка обновления редактирует сообщение, меню содержит UFC.
callback('ufc:refresh', 1602)
assert 'UFC — ближайшие турниры' in tg_edited[-1]['text']
callback('menu:ufc', 1603)
assert 'UFC — ближайшие турниры' in tg_edited[-1]['text']
menu_callbacks = {button[1] for row in app.MORE_MENU_ROWS for button in row}
assert 'menu:ufc' in menu_callbacks

# Настройки и статус показывают информер.
message('/settings')
assert 'UFC-информер' in tg_sent[-1]['text']
assert 'UFC-информер' in app.build_status_report()

# Удалённый турнир сообщается как возможная отмена.
os.remove(app.UFC_CACHE_FILE)
espn_db[:] = [espn_event('E5', 'UFC 338: Gone vs Missing', '2027-01-10T12:00Z')]
app.check_ufc_updates()
before = len(tg_sent)
espn_db[:] = []
app.check_ufc_updates()
texts = [m['text'] for m in tg_sent[before:]]
assert any('исчез из расписания' in t and 'возможно, отменён' in t for t in texts), texts

print('UFC PACK7 TESTS PASSED')
