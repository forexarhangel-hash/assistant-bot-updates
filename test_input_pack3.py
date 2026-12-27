import os
import sys
import types

base_src = open('/mnt/agents/.tmp/bot_mail_pack11/run_tests.py', encoding='utf-8').read().split('# 1. Owner check')[0]
exec(base_src)
import app

for f in (app.STATE_FILE, app.PENDING_FILE):
    if os.path.exists(f):
        os.remove(f)


def message(text, mid=None):
    data = {'from': {'id': 111}, 'chat': {'id': 111}, 'text': text}
    if mid is not None:
        data['message_id'] = mid
    app.handle_message(data)


def callback(data, mid=800):
    app.handle_callback({'id': 'cb_' + data.replace(':', '_'), 'from': {'id': 111}, 'data': data,
                         'message': {'message_id': mid, 'chat': {'id': 111}}})


def buttons(payload):
    return [b for row in payload.get('reply_markup', {}).get('inline_keyboard', []) for b in row]

# Голосовое: скачивание и распознавание замокированы, проверяется сам процесс подтверждения.
transcribed = []
def fake_download(file_id, destination):
    with open(destination, 'wb') as f:
        f.write(b'audio')
def fake_transcribe(path):
    transcribed.append(path)
    return 'Завтра позвонить Степанову по межеванию'
real_transcribe = app.transcribe_audio_file
app.download_telegram_media = fake_download
app.transcribe_audio_file = fake_transcribe
before = len(tasks)
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'voice': {'file_id': 'V1', 'duration': 10, 'file_size': 10000}})
voice = tg_sent[-1]
assert 'Распознанный текст' in voice['text'] and 'Завтра позвонить' in voice['text']
assert len(tasks) == before
voice_ok = next(b['callback_data'] for b in buttons(voice) if b['callback_data'].startswith('voiceok:'))
callback(voice_ok, 801)
# После подтверждения текста появляется обычный предпросмотр, но задача ещё не создана.
assert 'Создать задачу?' in tg_sent[-1]['text']
assert len(tasks) == before
create_cb = next(b['callback_data'] for b in buttons(tg_sent[-1]) if b['callback_data'].startswith('ok:'))
callback(create_cb, 802)
assert len(tasks) == before + 1
callback(voice_ok, 801)
assert len(tasks) == before + 1, 'Повтор voiceok выполнил действие ещё раз'

# Исправление распознанного текста не выполняет его автоматически.
app.transcribe_audio_file = lambda path: 'Неверный исходный текст'
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'voice': {'file_id': 'V2', 'duration': 8}})
voice = tg_sent[-1]
edit = next(b['callback_data'] for b in buttons(voice) if b['callback_data'].startswith('voiceedit:'))
callback(edit, 803)
assert app.get_pending_input()['kind'] == 'voice_edit'
message('Исправленный <b>текст</b> & проверка')
corrected = tg_sent[-1]
assert 'Исправленный &lt;b&gt;текст&lt;/b&gt; &amp; проверка' in corrected['text']
assert app.get_pending_input() is None
cancel_voice = next(b['callback_data'] for b in buttons(corrected) if b['callback_data'].startswith('voiceno:'))
callback(cancel_voice, 804)
assert 'отменено' in tg_edited[-1]['text']

# Ограничения и чужой пользователь.
count_before = len(transcribed)
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'voice': {'file_id': 'LONG', 'duration': 121}})
assert len(transcribed) == count_before
app.handle_message({'from': {'id': 111}, 'chat': {'id': 111}, 'voice': {'file_id': 'BIG', 'duration': 10, 'file_size': 11 * 1024 * 1024}})
assert len(transcribed) == count_before
before_messages = len(tg_sent)
app.handle_message({'from': {'id': 999}, 'chat': {'id': 999}, 'voice': {'file_id': 'FOREIGN'}})
assert len(tg_sent) == before_messages

# Ленивая модель: CPU int8, русский язык, генератор segments реально потребляется.
class Segment:
    def __init__(self, text): self.text = text
class FakeModel:
    def __init__(self, model, **kwargs):
        self.model = model; self.kwargs = kwargs
    def transcribe(self, path, **kwargs):
        assert kwargs['language'] == 'ru' and kwargs['vad_filter'] is True
        return iter([Segment('Привет'), Segment('задача')]), {}
fake_module = types.SimpleNamespace(WhisperModel=FakeModel)
sys.modules['faster_whisper'] = fake_module
app._voice_model = None
assert real_transcribe('dummy.audio') == 'Привет задача'
assert app._voice_model.kwargs['device'] == 'cpu' and app._voice_model.kwargs['compute_type'] == 'int8'

# Серия: сообщения только копятся, никаких задач или естественных команд не выполняется.
message('/batch')
message('Позвонить Никитину по договору', 901)
message('Запомни в общую память: это не должно записаться', 902)
assert app.get_batch_capture()['messages'] == [
    'Позвонить Никитину по договору',
    'Запомни в общую память: это не должно записаться',
]
message('/batch_done')
choices = tg_sent[-1]
assert 'Собрано сообщений: 2' in choices['text']
callback('batchone', 803 + 100)
assert 'Создать задачу?' in tg_sent[-1]['text']
assert app.get_batch_capture() is None
# Создание общей задачи подтверждается отдельно.
one_create = next(b['callback_data'] for b in buttons(tg_sent[-1]) if b['callback_data'].startswith('ok:'))
before = len(tasks)
callback(one_create, 904)
assert len(tasks) == before + 1

# Несколько задач: один Kimi-разбор, общий предпросмотр, затем одно массовое подтверждение.
def fake_batch_kimi(messages, expect_json=False):
    return {'tasks': [
        {'content': 'Первая задача из серии', 'project_name': '3 лица', 'section_name': 'Никитин', 'priority_ui': 3},
        {'content': 'Вторая задача из серии', 'project_name': 'Inbox', 'priority_ui': 4, 'due_date': '2026-12-28'},
    ]}
app.kimi_chat = fake_batch_kimi
message('/batch')
message('Первая заметка', 910)
message('Вторая заметка', 911)
callback('batchfinish', 912)
callback('batchmany', 913)
preview = tg_sent[-1]
assert 'Создать задачи: 2' in preview['text']
assert 'Первая задача из серии' in preview['text'] and 'Вторая задача из серии' in preview['text']
assert '28.12.2026' in preview['text']
batch_ok = next(b['callback_data'] for b in buttons(preview) if b['callback_data'].startswith('batchok:'))
before = len(tasks)
callback(batch_ok, 914)
assert len(tasks) == before + 2
callback(batch_ok, 914)
assert len(tasks) == before + 2, 'Повтор batchok создал дубли'

# Отмена серии и универсальная /cancel.
message('/batch')
message('Отменяемая заметка', 920)
callback('batchcancel', 921)
assert app.get_batch_capture() is None
message('/batch')
message('Заметка для общей отмены', 922)
message('/cancel')
assert app.get_batch_capture() is None

# Предельное количество: 13-е сообщение не попадает в серию.
message('/batch')
for i in range(12):
    message(f'Заметка {i}', 1000 + i)
message('Лишняя заметка', 1013)
assert len(app.get_batch_capture()['messages']) == 12
message('/cancel')

print('ALL INPUT PACK3 TESTS PASSED')
