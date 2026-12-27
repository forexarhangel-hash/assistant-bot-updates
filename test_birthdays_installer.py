import hashlib
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path('/mnt/agents/.tmp/bot_mail_pack11')
spec = importlib.util.spec_from_file_location('birthdays_installer', ROOT / 'update_bot_birthdays_pack10.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

for name in installer.PAYLOADS:
    assert hashlib.sha256(installer.payload_bytes(name)).hexdigest() == installer.EXPECTED_SHA256[name]


def old_tree():
    directory = Path(tempfile.mkdtemp(prefix='birthdays_installer_', dir='/mnt/agents/.tmp'))
    shutil.copy2('/mnt/agents/.tmp/app_patched_live.py', directory / 'app.py')
    (directory / '.env').write_text('AGENT_KEY=old-agent-key\n', encoding='utf-8')
    return directory


def run(directory, *extra):
    sys.argv = ['update_bot_birthdays_pack10.py', '--agent-dir', str(directory)] + list(extra)
    installer.main()


# Фактическая серверная 4.5.0: установка и повторный запуск.
dir1 = old_tree()
env_before = (dir1 / '.env').read_bytes()
run(dir1, '--no-deploy')
for name in ('app.py', 'birthdays_bridge.py'):
    assert hashlib.sha256((dir1 / name).read_bytes()).hexdigest() == installer.EXPECTED_SHA256[name]
assert (dir1 / '.env').read_bytes() == env_before
run(dir1, '--no-deploy')

# Незнакомый исходник не меняется.
dir2 = old_tree()
(dir2 / 'app.py').write_text('# unknown\n', encoding='utf-8')
try:
    run(dir2, '--no-deploy')
    raise AssertionError('Незнакомый app.py принят')
except RuntimeError as exc:
    assert '4.5.0' in str(exc)
assert (dir2 / 'app.py').read_text(encoding='utf-8') == '# unknown\n'
assert not (dir2 / 'birthdays_bridge.py').exists()

# Сбой проверки контактов: прежний app.py восстановлен, новый модуль удалён, .env не тронут.
dir3 = old_tree()
installer.run_compose = lambda agent_dir: None
installer.wait_health = lambda timeout=240: None
installer.check_contacts = lambda agent_dir: (_ for _ in ()).throw(RuntimeError('test contacts failure'))
try:
    run(dir3)
    raise AssertionError('Сбой не вызвал откат')
except RuntimeError as exc:
    assert 'test contacts failure' in str(exc)
assert hashlib.sha256((dir3 / 'app.py').read_bytes()).hexdigest() == installer.OLD_APP_SHA256
assert not (dir3 / 'birthdays_bridge.py').exists()
assert (dir3 / '.env').read_bytes() == env_before

# Успешный запуск и повторная проверка установленного релиза.
dir4 = old_tree()
installer.check_contacts = lambda agent_dir: None
run(dir4)
assert hashlib.sha256((dir4 / 'app.py').read_bytes()).hexdigest() == installer.EXPECTED_SHA256['app.py']
run(dir4)

source = (ROOT / 'update_bot_birthdays_pack10.py').read_text(encoding='utf-8')
assert 'old-agent-key' not in source
print('BIRTHDAYS INSTALLER TESTS PASSED')
