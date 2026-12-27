from datetime import datetime
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for path in (app.UFC_CACHE_FILE, app.RUNTIME_STATUS_FILE):
    if os.path.exists(path):
        os.remove(path)

fixed = datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK)  # 05:00 UTC
app.now_nsk = lambda: fixed

assert '5.4.0' in app.build_version_report()


def espn_event(eid, name, date, fights):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'T-Mobile Arena',
                                        'address': {'city': 'Las Vegas', 'country': 'USA'}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fight.split(' vs ')]}
                             for fight in fights],
            'status': {'type': {'description': 'Scheduled'}}}


# Границы от fixed (2026-12-26 12:00 NSK):
# E_FAR  — 57 дней: без проверок; E_D14 — 13 суток: раз в сутки;
# E_D7 — 5 суток: раз в 3 часа; E_D1 — 1 сутки: каждый час.
espn_db = [
    espn_event('E_FAR', 'UFC Fight Night: Far vs Away', '2027-02-21T12:00Z', ['Far vs Away']),
    espn_event('E_D14', 'UFC Fight Night: Two vs Weeks', '2027-01-08T12:00Z', ['Two vs Weeks']),
    espn_event('E_D7', 'UFC Fight Night: Seven vs Days', '2026-12-31T12:00Z', ['Seven vs Days']),
    espn_event('E_D1', 'UFC Fight Night: One vs Day', '2026-12-27T12:00Z', ['One vs Day']),
]
orig_get = app.requests.get


def fake_get_ufc(url, params=None, timeout=None):
    if 'espn.com' in url:
        params = params or {}
        dates = str(params.get('dates') or '')
        if len(dates) == 8:
            prefix = f"{dates[:4]}-{dates[4:6]}-{dates[6:8]}"
            return Resp({'events': [dict(e) for e in espn_db if str(e['date']).startswith(prefix)]})
        return Resp({'events': [dict(e) for e in espn_db]})
    return orig_get(url, params=params, timeout=timeout)


app.requests.get = fake_get_ufc

app.ufc_refresh(111)


def set_sub(eid, last_check, seeded=True):
    cache = app.ufc_load_cache()
    cache.setdefault('subscriptions', {})[eid] = {
        'fights': ['X vs Y'], 'card_seeded': seeded, 'last_card_check': last_check}
    cache['last_check'] = fixed.timestamp()
    app.ufc_save_cache(cache)


def last_check(eid):
    return app.ufc_load_cache()['subscriptions'][eid]['last_card_check']


# Дальше 14 дней: даже с нулевой отметкой кард не проверяется.
set_sub('E_FAR', 0)
app.check_ufc_updates()
assert last_check('E_FAR') == 0, 'Дальше 14 дней кард не проверяем'

# Но если кард ещё не загружен (после ремонта кэша) — догружаем сразу.
set_sub('E_FAR', 0, seeded=False)
app.check_ufc_updates()
sub = app.ufc_load_cache()['subscriptions']['E_FAR']
assert sub['card_seeded'] is True and sub['fights'] == ['Far vs Away']
assert sub['last_card_check'] == fixed.timestamp()

# 14–7 дней: раз в сутки.
set_sub('E_D14', fixed.timestamp() - 23 * 3600)
app.check_ufc_updates()
assert last_check('E_D14') == fixed.timestamp() - 23 * 3600, '13 дней: раньше суток не проверяем'
set_sub('E_D14', fixed.timestamp() - 25 * 3600)
app.check_ufc_updates()
assert last_check('E_D14') == fixed.timestamp(), '13 дней: через сутки проверяем'

# 7–2 дня: раз в 3 часа.
set_sub('E_D7', fixed.timestamp() - 2 * 3600)
app.check_ufc_updates()
assert last_check('E_D7') == fixed.timestamp() - 2 * 3600, '5 дней: раньше 3 часов не проверяем'
set_sub('E_D7', fixed.timestamp() - 4 * 3600)
app.check_ufc_updates()
assert last_check('E_D7') == fixed.timestamp(), '5 дней: через 3 часа проверяем'

# Последние 2 суток: каждый час.
set_sub('E_D1', fixed.timestamp() - 30 * 60)
app.check_ufc_updates()
assert last_check('E_D1') == fixed.timestamp() - 30 * 60, '1 день: раньше часа не проверяем'
set_sub('E_D1', fixed.timestamp() - 70 * 60)
app.check_ufc_updates()
assert last_check('E_D1') == fixed.timestamp(), '1 день: через час проверяем'

# Изменение карда в среднем ярусе по-прежнему приходит уведомлением.
cache = app.ufc_load_cache()
cache['subscriptions']['E_D7']['last_card_check'] = fixed.timestamp() - 4 * 3600
app.ufc_save_cache(cache)
espn_db[2] = espn_event('E_D7', 'UFC Fight Night: Seven vs Days', '2026-12-31T12:00Z',
                        ['Seven vs Days', 'New vs Fight'])
before = len(tg_sent)
app.check_ufc_updates()
news = [m['text'] for m in tg_sent[before:]]
assert len(news) == 1 and '➕ Добавлен бой: New vs Fight' in news[0], news

print('UFC SUB TIERS TESTS PASSED')
