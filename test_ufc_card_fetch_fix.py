from datetime import datetime
import importlib.util
import json
import os
import tempfile

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for path in (app.UFC_CACHE_FILE, app.RUNTIME_STATUS_FILE):
    if os.path.exists(path):
        os.remove(path)

fixed = datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed

assert '5.4.0' in app.build_version_report()


def callback(data, mid=1500):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def espn_event(eid, name, date, fights):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'T-Mobile Arena',
                                        'address': {'city': 'Las Vegas', 'country': 'USA'}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fight.split(' vs ')]}
                             for fight in fights],
            'status': {'type': {'description': 'Scheduled'}}}


# Как живой API: ЛЮБОЙ запрос возвращает текущий (чужой) турнир.
WRONG = espn_event('W_WRONG', 'UFC Fight Night: Wrong vs Card', '2027-01-16T22:00Z',
                   ['Prelim One vs Prelim Two', 'Wrong Main vs Wrong Card'])
RIGHT = espn_event('E_FIX', 'UFC Fight Night: Good vs Bad', '2027-01-26T12:00Z',
                   ['Opener A vs Opener B', 'Good Co-Main vs Bad Co-Main', 'Good vs Bad'])
espn_db = [WRONG]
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
        # Сезонный запрос — как живой API: возвращает всё, что есть.
        return Resp({'events': [dict(e) for e in espn_db]})
    return orig_get(url, params=params, timeout=timeout)


app.requests.get = fake_get_ufc

# Наполняем кэш событием (сезонная выдача содержит нужный турнир).
espn_db.insert(0, RIGHT)
app.ufc_refresh(111)
cache = app.ufc_load_cache()
assert cache['events']['E_FIX']['date_utc'] == '2027-01-26T12:00Z'

# 1. Баг: ESPN возвращает чужой турнир на любой запрос — кард не должен
#    показаться, дата события в кэше не должна измениться.
espn_db[:] = [WRONG]
callback('ufccard:E_FIX', 1901)
assert 'Не удалось получить кард' in tg_sent[-1]['text'], tg_sent[-1]['text']
cache = app.ufc_load_cache()
assert cache['events']['E_FIX']['date_utc'] == '2027-01-26T12:00Z'
assert not cache.get('subscriptions')

# 2. Чужой кард не подменяет подписку: подписка при живом баге не сохраняет
#    чужие бои (пустой список, честное поведение).
callback('ufcdet:E_FIX', 1902)
callback('ufcsub:E_FIX', 1903)
sub = app.ufc_load_cache()['subscriptions']['E_FIX']
assert sub['fights'] == [], sub

# 3. Исправленный источник: кард находится по дате, ID совпадает.
espn_db[:] = [RIGHT]
callback('ufccard:E_FIX', 1904)
card = tg_edited[-1]['text']
assert 'Кард: UFC Fight Night: Good vs Bad' in card
assert '1. Good vs Bad' in card and '3. Opener A vs Opener B' in card
assert 'Wrong' not in card
sub = app.ufc_load_cache()['subscriptions']['E_FIX']
assert sub['fights'] == ['Opener A vs Opener B', 'Good Co-Main vs Bad Co-Main', 'Good vs Bad']

# 4. Дата обновляется только от совпавшего события (реальный перенос).
MOVED = espn_event('E_FIX', 'UFC Fight Night: Good vs Bad', '2027-01-27T13:00Z',
                   ['Opener A vs Opener B', 'Good Co-Main vs Bad Co-Main', 'Good vs Bad'])
espn_db[:] = [MOVED]
callback('ufccard:E_FIX', 1905)
assert app.ufc_load_cache()['events']['E_FIX']['date_utc'] == '2027-01-27T13:00Z'

# 5. Fallback: в кэше устаревшая дата, турнир перенесён далеко — находим
#    через сезонный запрос.
FAR = espn_event('E_FIX', 'UFC Fight Night: Good vs Bad', '2027-03-15T12:00Z',
                 ['Opener A vs Opener B', 'Good Co-Main vs Bad Co-Main', 'Good vs Bad'])
cache = app.ufc_load_cache()
cache['events']['E_FIX']['date_utc'] = '2027-01-26T12:00Z'
app.ufc_save_cache(cache)
espn_db[:] = [FAR]
callback('ufccard:E_FIX', 1906)
assert 'Кард: UFC Fight Night: Good vs Bad' in tg_edited[-1]['text']
assert app.ufc_load_cache()['events']['E_FIX']['date_utc'] == '2027-03-15T12:00Z'

# 6. Ремонт кэша установщиком: повреждённые даты/подписки сбрасываются на
#    молчаливое обновление, отметки напоминаний сохраняются.
spec = importlib.util.spec_from_file_location(
    'fix_ufc_card_fetch', '/mnt/agents/.tmp/bot_mail_pack11/fix_ufc_card_fetch.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

with tempfile.TemporaryDirectory() as tmp:
    data_dir = os.path.join(tmp, 'data')
    os.makedirs(data_dir)
    cache_path = os.path.join(data_dir, 'ufc_cache.json')
    corrupted = {
        'events': {'E_FIX': {'id': 'E_FIX', 'name': 'UFC Fight Night: Good vs Bad',
                             'date_utc': '2027-01-16T22:00Z', 'fighters': ['Wrong', 'Card'],
                             'venue': '', 'place': '', 'status': ''}},
        'subscriptions': {'E_FIX': {'fights': ['Wrong Main vs Wrong Card'],
                                    'card_seeded': True, 'last_card_check': 123.0}},
        'notified': {'E_FIX': {'d7': True}},
        'seeded': True, 'last_check': 999.0,
    }
    with open(cache_path, 'w', encoding='utf-8') as fh:
        json.dump(corrupted, fh)
    backup = installer.repair_ufc_cache(tmp)
    assert backup and os.path.exists(backup)
    repaired = json.load(open(cache_path, encoding='utf-8'))
    assert repaired['events'] == {}
    assert repaired['seeded'] is False and repaired['last_check'] == 0
    assert repaired['subscriptions']['E_FIX'] == {'fights': [], 'card_seeded': False,
                                                  'last_card_check': 0}
    assert repaired['notified'] == {'E_FIX': {'d7': True}}

print('UFC CARD FETCH FIX TESTS PASSED')
