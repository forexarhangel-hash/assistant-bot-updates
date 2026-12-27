import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INSTALLER = ROOT / "update_bot_mail_features530.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hotfix = load("hotfix501_for_test", ROOT / "update_bot_mail_hotfix501.py")
old_app = hotfix.new_app_bytes((ROOT / "tests" / "fixtures" / "app_5_0_0.py").read_bytes())
old_mail = hotfix.payload_bytes("mail_assistant.py")
assert hashlib.sha256(old_app).hexdigest() == hotfix.EXPECTED_SHA256["app.py"]
assert hashlib.sha256(old_mail).hexdigest() == hotfix.EXPECTED_SHA256["mail_assistant.py"]
installer = load("mail_features530_installer", INSTALLER)


def prepare(directory):
    directory = Path(directory)
    (directory / "app.py").write_bytes(old_app)
    (directory / "mail_assistant.py").write_bytes(old_mail)
    (directory / "requirements.txt").write_bytes(b"requests\npypdf>=5,<7\n")
    (directory / ".env").write_bytes(b"AGENT_KEY=test-agent-key\nYANDEX_EMAIL=owner@yandex.ru\n")
    os.chmod(directory / ".env", 0o600)


with tempfile.TemporaryDirectory() as tmp:
    prepare(tmp)
    env_before = (Path(tmp) / ".env").read_bytes()
    req_before = (Path(tmp) / "requirements.txt").read_bytes()
    subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", tmp, "--no-deploy"], check=True)
    assert hashlib.sha256((Path(tmp) / "app.py").read_bytes()).hexdigest() == installer.TARGET_SHA256["app.py"]
    assert hashlib.sha256((Path(tmp) / "mail_assistant.py").read_bytes()).hexdigest() == installer.TARGET_SHA256["mail_assistant.py"]
    assert (Path(tmp) / ".env").read_bytes() == env_before
    assert (Path(tmp) / "requirements.txt").read_bytes() == req_before
    assert list((Path(tmp) / "backups").glob("mail_features530_*/app.py"))
    # Повторный запуск ничего не меняет.
    subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", tmp, "--no-deploy"], check=True)

with tempfile.TemporaryDirectory() as tmp:
    prepare(tmp)
    (Path(tmp) / "app.py").write_bytes(b"custom live changes\n")
    before = (Path(tmp) / "app.py").read_bytes()
    result = subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", tmp, "--no-deploy"], capture_output=True)
    assert result.returncode != 0 and (Path(tmp) / "app.py").read_bytes() == before

with tempfile.TemporaryDirectory() as tmp:
    prepare(tmp)
    installer.run_compose = lambda agent_dir: None
    installer.wait_health = lambda timeout=240, expected_release=None: {"status": "ok", "release": expected_release}
    installer.check_mail_api = lambda agent_dir: (_ for _ in ()).throw(RuntimeError("simulated deploy failure"))
    old_argv = sys.argv
    try:
        sys.argv = [str(INSTALLER), "--agent-dir", tmp]
        try:
            installer.main()
            raise AssertionError("Deploy failure was not propagated")
        except RuntimeError as exc:
            assert "simulated deploy failure" in str(exc)
    finally:
        sys.argv = old_argv
    assert (Path(tmp) / "app.py").read_bytes() == old_app
    assert (Path(tmp) / "mail_assistant.py").read_bytes() == old_mail
    assert not (Path(tmp) / "data" / "reliability_deploying").exists()

print("MAIL FEATURES 5.3.0 INSTALLER TESTS PASSED")
