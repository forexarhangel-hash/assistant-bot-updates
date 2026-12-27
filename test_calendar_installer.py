import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path('/mnt/agents/.tmp/bot_mail_pack11')
spec = importlib.util.spec_from_file_location('calendar_installer', ROOT / 'update_bot_calendar_pack9.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

for name, expected in installer.EXPECTED_SHA256.items():
    if name in installer.PAYLOADS:
        assert hashlib.sha256(installer.payload_bytes(name)).hexdigest() == expected


def old_tree():
    directory = Path(tempfile.mkdtemp(prefix='calendar_installer_', dir='/mnt/agents/.tmp'))
    shutil.copy2('/mnt/agents/.tmp/bot_ufc_pack7/agent/app.py', directory / 'app.py')
    shutil.copy2('/mnt/agents/.tmp/bot_ufc_pack7/agent/requirements.txt', directory / 'requirements.txt')
    (directory / '.env').write_text('TELEGRAM_BOT_TOKEN=old-token\nAGENT_KEY=old-agent-key\n', encoding='utf-8')
    os.chmod(directory / '.env', 0o600)
    return directory


def run(directory, *extra):
    sys.argv = ['update_bot_calendar_pack9.py', '--agent-dir', str(directory)] + list(extra)
    installer.main()


# Фактический app.py с VPS: все правки применяются, контур ЗУ сохраняется.
dir_live = old_tree()
shutil.copy2('/mnt/agents/temp/app.py', dir_live / 'app.py')
run(dir_live, '--no-deploy')
live_result = (dir_live / 'app.py').read_text(encoding='utf-8')
for marker in ('import zu_workspace', 'ZU_WS = zu_workspace.ZuWorkspace(DATA_DIR)', '# ZU_BRIDGE_V1_API',
               '# ZU_BRIDGE_V1_SEED', '# ZU_TG_UPLOAD_V1', 'BOT_CALENDAR_PACK9_V1', 'HTTP API iCloud Calendar'):
    assert marker in live_result, marker

# Установка без Docker: точные payload, синтаксис и идемпотентность.
dir1 = old_tree()
run(dir1, '--no-deploy')
for name in ("app.py", "calendar_bridge.py", "requirements.txt"):
    expected = installer.EXPECTED_SHA256[name]
    assert hashlib.sha256((dir1 / name).read_bytes()).hexdigest() == expected
assert not installer.env_values(dir1 / '.env').get('APPLE_ID')
run(dir1, '--no-deploy')

# Незнакомый исходный app.py останавливает установку без изменений.
dir2 = old_tree()
(dir2 / 'app.py').write_text('# changed\n', encoding='utf-8')
try:
    run(dir2, '--no-deploy')
    raise AssertionError('Незнакомая версия принята')
except RuntimeError as exc:
    assert '4.4.5' in str(exc)
assert (dir2 / 'app.py').read_text(encoding='utf-8') == '# changed\n'
assert not (dir2 / 'calendar_bridge.py').exists()

# Небольшое дополнительное изменение на сервере сохраняется, а не мешает обновлению.
dir2b = old_tree()
with (dir2b / 'app.py').open('a', encoding='utf-8') as handle:
    handle.write('\n# LOCAL_SERVER_CHANGE\n')
run(dir2b, '--no-deploy')
patched_local = (dir2b / 'app.py').read_text(encoding='utf-8')
assert patched_local.endswith('# LOCAL_SERVER_CHANGE\n')
assert 'BOT_RELEASE = "4.5.0"' in patched_local

# Ошибка проверки iCloud: полный откат кода, requirements и .env.
dir3 = old_tree()
before = {name: ((dir3 / name).read_bytes() if (dir3 / name).exists() else None)
          for name in ('app.py', 'requirements.txt', '.env', 'calendar_bridge.py')}
installer.configure_credentials = lambda agent_dir, reconfigure=False: installer.set_calendar_env(
    agent_dir / '.env', 'test@example.com', 'test-app-password')
installer.run_compose = lambda agent_dir, build=True: None
installer.wait_health = lambda timeout=240: None
installer.check_calendar_connection = lambda agent_dir: (_ for _ in ()).throw(RuntimeError('test iCloud failure'))
try:
    run(dir3)
    raise AssertionError('Ошибка проверки не вызвала откат')
except RuntimeError as exc:
    assert 'test iCloud failure' in str(exc)
for name, content in before.items():
    path = dir3 / name
    assert (path.read_bytes() if path.exists() else None) == content, name

# Успешный запуск и повторная настройка уже установленного релиза.
dir4 = old_tree()
installer.check_calendar_connection = lambda agent_dir: None
run(dir4)
assert hashlib.sha256((dir4 / 'app.py').read_bytes()).hexdigest() == installer.EXPECTED_SHA256['app.py']
assert installer.env_values(dir4 / '.env')['APPLE_ID'] == 'test@example.com'
run(dir4)  # повтор: только health/status, без перезаписи
run(dir4, '--reconfigure')
assert hashlib.sha256((dir4 / 'app.py').read_bytes()).hexdigest() == installer.EXPECTED_SHA256['app.py']

# В установщике нет реальных или тестовых значений паролей из запуска.
source = (ROOT / 'update_bot_calendar_pack9.py').read_text(encoding='utf-8')
assert 'test-app-password' not in source and 'old-agent-key' not in source

print('CALENDAR INSTALLER TESTS PASSED')
