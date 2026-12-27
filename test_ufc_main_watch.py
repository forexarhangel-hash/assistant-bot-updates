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


def espn_event(eid, name, date, fights):
    return {'id': eid, 'name': name, 'date': date,
            'competitions': [{'venue': {'fullName': 'T-Mobile Arena',
                                        'address': {'city': 'Las Vegas', 'country': 'USA'}},
                              'competitors': [{'athlete': {'displayName': f}} for f in fight.split(' vs ')]}
                             for fight in fights],
            'status': {'type': {'description': 'Scheduled'}}}


espn_db = [espn_event('E_W1', 'UFC Fight Night: Alpha vs Beta', '2027-01-08T12:00Z',
                      ['Undercard One vs Undercard Two', 'Alpha vs Beta'])]
orig_get = app.requests.get


def fake_get_ufc(url, params=None, timeout=None):
    if 'espn.com' in url:
        return Resp({'events': [dict(e) for e in espn_db]})
    return orig_get(url, params=params, timeout=timeout)


app.requests.get = fake_get_ufc


def force_check():
    cache = app.ufc_load_cache()
    cache['last_check'] = 0
    app.ufc_save_cache(cache)
    app.check_ufc_updates()


# Первое наполнение — молча.
before = len(tg_sent)
force_check()
assert len(tg_sent) == before, 'Первичное наполнение молчит'

# Тот же кард — тишина.
force_check()
assert len(tg_sent) == before, 'Без изменений уведомлений нет'

# Поменялся только порядок имён в паре — не уведомляем.
espn_db[0] = espn_event('E_W1', 'UFC Fight Night: Alpha vs Beta', '2027-01-08T12:00Z',
                        ['Undercard One vs Undercard Two', 'Beta vs Alpha'])
force_check()
assert len(tg_sent) == before, 'Перестановка имён — не смена главного боя'

# Сменился главный бой при неизменных названии и дате — уведомление «было → стало».
espn_db[0] = espn_event('E_W1', 'UFC Fight Night: Alpha vs Beta', '2027-01-08T12:00Z',
                        ['Undercard One vs Undercard Two', 'Alpha vs Gamma'])
force_check()
news = [m['text'] for m in tg_sent[before:]]
assert len(news) == 1 and 'Сменился главный бой' in news[0], news
assert 'Было' in news[0] and 'стало Alpha vs Gamma' in news[0], news[0]

# Повтор без изменений — дублей нет.
before = len(tg_sent)
force_check()
assert len(tg_sent) == before

# Кард только публикуется (главного боя не было) — без ложного уведомления.
espn_db[0] = espn_event('E_W1', 'UFC Fight Night: Alpha vs Beta', '2027-01-08T12:00Z', [])
force_check()
espn_db[0] = espn_event('E_W1', 'UFC Fight Night: Alpha vs Beta', '2027-01-08T12:00Z',
                        ['Undercard One vs Undercard Two', 'Alpha vs Gamma'])
before = len(tg_sent)
force_check()
assert len(tg_sent) == before, 'Появление карда из пустого — не «смена» главного боя'

# Смена названия турнира по-прежнему сообщается как обновление (без дубля про бой).
espn_db[0] = espn_event('E_W1', 'UFC Fight Night: Delta vs Epsilon', '2027-01-08T12:00Z',
                        ['Undercard One vs Undercard Two', 'Delta vs Epsilon'])
before = len(tg_sent)
force_check()
news = [m['text'] for m in tg_sent[before:]]
assert len(news) == 1 and 'Обновлён турнир' in news[0] and 'Сменился главный бой' not in news[0], news

print('UFC MAIN EVENT WATCH TESTS PASSED')
