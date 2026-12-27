from datetime import datetime
import os

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

assert '5.4.0' in app.build_version_report()

# ESPN отдаёт кард от раннего боя к главному: главный бой — последняя запись.
raw = {
    'id': 'EVT', 'name': 'UFC Fight Night: Main vs Event', 'date': '2027-01-16T22:00Z',
    'competitions': [
        {'venue': {'fullName': 'Arena', 'address': {'city': 'Dallas', 'country': 'USA'}},
         'competitors': [{'athlete': {'displayName': 'Prelim One'}}, {'athlete': {'displayName': 'Prelim Two'}}]},
        {'competitors': [{'athlete': {'displayName': 'Mid One'}}, {'athlete': {'displayName': 'Mid Two'}}]},
        {'competitors': [{'athlete': {'displayName': 'Main One'}}, {'athlete': {'displayName': 'Main Two'}}]},
    ],
    'status': {'type': {'description': 'Scheduled'}},
}
event = app.ufc_normalize_event(raw)
assert event['fighters'] == ['Main One', 'Main Two'], event['fighters']
assert event['venue'] == 'Arena' and event['place'] == 'Dallas, USA'

# В деталях кард показывается от главного боя.
fixed = datetime(2026, 12, 26, 12, 0, tzinfo=app.NSK)
app.now_nsk = lambda: fixed
cache = app.ufc_load_cache()
cache['events'] = {'EVT': event}
cache['subscriptions'] = {'EVT': {'fights': ['Prelim One vs Prelim Two', 'Mid One vs Mid Two', 'Main One vs Main Two'],
                                  'card_seeded': True, 'last_card_check': fixed.timestamp()}}
app.ufc_save_cache(cache)
text, rows = app.ufc_details_view('EVT')
assert 'Главный бой: Main One vs Main Two' in text
assert text.index('1. Main One vs Main Two') < text.index('3. Prelim One vs Prelim Two')
assert 'от главного боя' in text

print('HOTFIX UFC MAIN EVENT TESTS PASSED')
