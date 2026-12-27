from datetime import datetime
import os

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


def flat(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]


def espn_event(eid, name, date, fights):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'T-Mobile Arena',
                                        'address': {'city': 'Las Vegas', 'country': 'USA'}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fight.split(' vs ')]}
                             for fight in fights],
            'status': {'type': {'description': 'Scheduled'}}}


fights_full = [f'Fighter{i} vs Rival{i}' for i in range(1, 19)]
espn_db = [espn_event('E_X', 'UFC Fight Night: Fighter18 vs Rival18', '2027-01-26T12:00Z', fights_full)]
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

# Разворот без подписки: все 18 боёв, от главного, подписка не создаётся.
app.ufc_refresh(111)
callback('ufcdet:E_X', 1800)
assert 'ufccard:E_X' in {b.get('callback_data') for b in flat(tg_edited[-1])}
callback('ufccard:E_X', 1801)
card = tg_edited[-1]['text']
assert 'Кард: UFC Fight Night: Fighter18 vs Rival18' in card
assert '1. Fighter18 vs Rival18' in card and '18. Fighter1 vs Rival1' in card
assert card.index('1. Fighter18 vs Rival18') < card.index('18. Fighter1 vs Rival1')
assert 'Всего боёв: 18' in card
assert not app.ufc_load_cache()['subscriptions'], 'Разворот не должен создавать подписку'
assert 'ufcsub:E_X' in {b.get('callback_data') for b in flat(tg_edited[-1])}

# Сбой сети без подписки — честное сообщение, без падения.
espn_fail['on'] = True
callback('ufccard:E_X', 1802)
assert 'Не удалось получить кард' in tg_sent[-1]['text']
espn_fail['on'] = False

# В подписке разворот обновляет сохранённый кард и доступен из деталей.
callback('ufcdet:E_X', 1803)
callback('ufcsub:E_X', 1804)
assert app.ufc_load_cache()['subscriptions']['E_X']['fights'] == fights_full
callback('ufcdet:E_X', 1805)
assert 'ufccard:E_X' in {b.get('callback_data') for b in flat(tg_edited[-1])}
fights_full.append('New One vs Added Two')
espn_db[0] = espn_event('E_X', 'UFC Fight Night: Fighter18 vs Rival18', '2027-01-26T12:00Z', fights_full)
callback('ufccard:E_X', 1806)
assert '19. Fighter1 vs Rival1' in tg_edited[-1]['text']
assert app.ufc_load_cache()['subscriptions']['E_X']['fights'][-1] == 'New One vs Added Two'

print('UFC CARD EXPAND TESTS PASSED')
