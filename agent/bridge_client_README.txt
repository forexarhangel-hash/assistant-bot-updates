Приватное локальное подключение Kimi к VPS.
Файл connection.json содержит API-ключ. Не копировать в output, память Kimi, репозитории или чат.

Использование из Python:
import sys
sys.path.insert(0, '/mnt/agents/.vps_memory')
import vps_client

status = vps_client.status()
items = vps_client.call('GET', '/memory/search', params={'q': '...', 'project': 'svod'}).json()['items']
new_item = vps_client.call('POST', '/memory/items', json={'project': 'svod', 'content': '...', 'source': 'Kimi' }).json()

Рабочая книга — единая на VPS:
1. Перед работой скачать vps_client.download('/mnt/agents/.tmp/work_svod') и сохранить master['sha256'] как expected.
2. Редактировать скачанный svod_master.xlsx по скиллу svod-dobychi-kuzbass, включая журнал и гейты.
3. Загрузить обратно: vps_client.upload(file, expected, note='...'). Если API вернул 409 — серверная книга изменилась; ничего не перезаписывать принудительно, а скачать заново и перенести изменения.
4. После успешной загрузки скачать серверные master/reestr через download, чтобы работать именно с версией, прошедшей пересчёт LibreOffice.

В конце существенной работы добавлять только содержательные решения и итоги в память VPS, без секретов.
