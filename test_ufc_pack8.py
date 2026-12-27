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
app.UFC_SUB_CHECK_INTERVAL = 3 * 3600
app.UFC_SUB_HOT_INTERVAL = 3600


def message(text):
    app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'text': text})


def callback(data, mid=1500):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def flat(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]


def espn_event(eid, name, date, fights):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'T-Mobile Arena',
                                        'address': {'city': 'Las Vegas', 'country': 'USA'}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fight.split(' vs ')]}
                             for fight in fights],
            'status': {'type': {'description': 'Scheduled'}}}


espn_db = []
card_db = {}
espn_fail = {'on': False}
orig_get = app.requests.get


def fake_get_ufc(url, params=None, timeout=None):
    if 'espn.com' in url:
        params = params or {}
        dates = str(params.get('dates') or '')
        if len(dates) == 8:  # точечный запрос карда по дню
            prefix = f"{dates[:4]}-{dates[4:6]}-{dates[6:8]}"
            shaped = [espn_event(ev['id'], ev['name'], ev['date'], card_db.get(ev['id'], []))
                      for ev in espn_db if str(ev['date']).startswith(prefix)]
            return Resp({'events': shaped})
        if espn_fail['on']:
            raise RuntimeError('ESPN down')
        return Resp({'events': [dict(e) for e in espn_db]})
    return orig_get(url, params=params, timeout=timeout)


app.requests.get = fake_get_ufc

assert '5.4.0' in app.build_version_report()

# Подписка через кнопку: кард сохраняется, подтверждение и кнопка отписки.
espn_db[:] = [espn_event('E_SUB', 'UFC Fight Night: A vs B', '2027-01-05T12:00Z', ['A vs B'])]
card_db['E_SUB'] = ['A vs B', 'C vs D', 'E vs F']
app.ufc_refresh(111)
callback('ufcdet:E_SUB', 1700)
assert 'ufcsub:E_SUB' in {b.get('callback_data') for b in flat(tg_edited[-1])}
callback('ufcsub:E_SUB', 1701)
confirm = tg_edited[-1]['text']
assert 'Слежу за турниром: в карде 3 боёв' in confirm
assert 'C vs D' in confirm and 'ufcunsub:E_SUB' in {b.get('callback_data') for b in flat(tg_edited[-1])}
sub = app.ufc_load_cache()['subscriptions']['E_SUB']
assert sub['fights'] == ['A vs B', 'C vs D', 'E vs F']

# Повторная подписка не дублируется.
callback('ufcsub:E_SUB', 1702)
assert 'Уже слежу' in tg_edited[-1]['text']

# Изменения карда: отмена и добавление боя, без дублей.
card_db['E_SUB'] = ['A vs B', 'E vs F', 'G vs H']
sub['last_card_check'] = 0
cache = app.ufc_load_cache()
cache['subscriptions']['E_SUB'] = sub
app.ufc_save_cache(cache)
before = len(tg_sent)
app.check_ufc_updates()
news = [m['text'] for m in tg_sent[before:]]
assert len(news) == 1 and 'изменения в отслеживаемом турнире' in news[0]
assert '❌ Отменён бой: C vs D' in news[0] and '➕ Добавлен бой: G vs H' in news[0]
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before

# Интервалы: далёкий турнир (10 дней) — раз в сутки, горячий (за 2 дня) — каждый час.
cache = app.ufc_load_cache()
cache['subscriptions']['E_SUB']['last_card_check'] = fixed.timestamp() - 3700
app.ufc_save_cache(cache)
app.check_ufc_updates()
still = app.ufc_load_cache()['subscriptions']['E_SUB']['last_card_check']
assert still == fixed.timestamp() - 3700, 'Далёкий турнир проверяется не чаще раза в сутки'
cache = app.ufc_load_cache()
cache['subscriptions']['E_SUB']['last_card_check'] = fixed.timestamp() - 25 * 3600
app.ufc_save_cache(cache)
app.check_ufc_updates()
daily = app.ufc_load_cache()['subscriptions']['E_SUB']['last_card_check']
assert daily == fixed.timestamp(), 'Через сутки далёкий турнир проверяется'

espn_db.append(espn_event('E_NEAR', 'UFC Fight Night: Near vs Hot', '2026-12-27T12:00Z', ['N vs H']))
card_db['E_NEAR'] = ['N vs H']
cache = app.ufc_load_cache()
cache['events']['E_NEAR'] = espn_db[-1] and app.ufc_normalize_event(espn_db[-1])
cache['subscriptions']['E_NEAR'] = {'fights': ['N vs H'], 'card_seeded': True, 'last_card_check': fixed.timestamp() - 3700}
app.ufc_save_cache(cache)
app.check_ufc_updates()
hot = app.ufc_load_cache()['subscriptions']['E_NEAR']['last_card_check']
assert hot == fixed.timestamp(), 'Горячий турнир проверяется каждый час'

# Напоминание приходит только по подписке.
os.remove(app.UFC_CACHE_FILE)
espn_db[:] = [espn_event('E_UN', 'UFC Fight Night: Un vs Sub', '2026-12-27T05:00Z', ['U vs S'])]
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before, 'Без подписки напоминания нет'
card_db['E_UN'] = ['U vs S']
app.ufc_refresh(111)
callback('ufcdet:E_UN', 1710)
callback('ufcsub:E_UN', 1711)
before = len(tg_sent)
app.check_ufc_updates()
texts = [m['text'] for m in tg_sent[before:]]
assert any('уже завтра' in t for t in texts), texts

# Отписка: напоминания прекращаются.
callback('ufcdet:E_UN', 1712)
callback('ufcunsub:E_UN', 1713)
assert 'Больше не слежу' in tg_edited[-1]['text']
assert not app.ufc_load_cache()['subscriptions']

# Понедельничный дайджест с кнопками подписки, без дублей, уважает настройку.
monday = datetime(2026, 12, 28, 10, 0, tzinfo=app.NSK)
app.now_nsk = lambda: monday
os.remove(app.UFC_CACHE_FILE)
espn_db[:] = [espn_event('E_W', 'UFC Fight Night: Digest vs Week', '2027-01-02T12:00Z', ['D vs W'])]
card_db['E_W'] = ['D vs W']
before = len(tg_sent)
app.check_ufc_updates()
digest = tg_sent[-1]
assert 'турниры ближайших двух недель' in digest['text']
assert 'ufcsub:E_W' in {b.get('callback_data') for b in flat(digest)}
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before, 'Дайджест за день не дублируется'
settings = app.bot_settings()
settings['ufc_weekly_digest'] = False
app.save_bot_settings(settings)
os.remove(app.UFC_CACHE_FILE)
before = len(tg_sent)
app.check_ufc_updates()
assert len(tg_sent) == before, 'Отключённый дайджест не отправляется'
settings['ufc_weekly_digest'] = True
app.save_bot_settings(settings)
app.now_nsk = lambda: fixed

# Список помечает отслеживаемые турниры и ставит их первыми.
os.remove(app.UFC_CACHE_FILE)
espn_db[:] = [
    espn_event('E_FAR2', 'UFC Fight Night: Second vs List', '2027-01-05T12:00Z', ['S vs L']),
    espn_event('E_FIRST', 'UFC Fight Night: First vs List', '2027-01-08T12:00Z', ['F vs L']),
]
card_db['E_FIRST'] = ['F vs L']
app.ufc_refresh(111)
callback('ufcdet:E_FIRST', 1720)
callback('ufcsub:E_FIRST', 1721)
app.send_ufc_list(111)
listing = tg_sent[-1]['text']
assert '👁' in listing
assert listing.index('First vs List') < listing.index('Second vs List'), 'Подписка должна быть выше по списку'

# Сбой фоновой проверки не мешает проверке подписок.
cache = app.ufc_load_cache()
cache['last_check'] = 0
cache['subscriptions']['E_FIRST']['last_card_check'] = 0
app.ufc_save_cache(cache)
espn_fail['on'] = True
card_db['E_FIRST'] = []
before = len(tg_sent)
app.check_ufc_updates()
texts = [m['text'] for m in tg_sent[before:]]
assert any('❌ Отменён бой: F vs L' in t for t in texts), texts
espn_fail['on'] = False

print('UFC PACK8 TESTS PASSED')
