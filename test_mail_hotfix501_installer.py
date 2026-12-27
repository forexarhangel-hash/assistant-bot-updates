import hashlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import update_bot_mail_hotfix501 as installer

OLD_APP = (ROOT / "tests" / "fixtures" / "app_5_0_0.py").read_bytes()
assert hashlib.sha256(OLD_APP).hexdigest() == installer.OLD_APP_SHA256
assert hashlib.sha256(installer.new_app_bytes(OLD_APP)).hexdigest() == installer.EXPECTED_SHA256["app.py"]
for name in ("mail_assistant.py", "patches.json"):
    assert hashlib.sha256(installer.payload_bytes(name)).hexdigest() == installer.EXPECTED_SHA256[name]


def make_live(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "app.py").write_bytes(OLD_APP)
    (path / "requirements.txt").write_text("fastapi\npypdf>=5,<7\n", encoding="utf-8")
    (path / ".env").write_text("AGENT_KEY=test\nYANDEX_EMAIL=owner@yandex.ru\nYANDEX_APP_PASSWORD=secret-password\n", encoding="utf-8")


def run(path, *args):
    old = sys.argv
    sys.argv = ["installer.py", "--agent-dir", str(path)] + list(args)
    try:
        installer.main()
    finally:
        sys.argv = old


with tempfile.TemporaryDirectory(prefix="hotfix501_install_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    env = (agent / ".env").read_bytes()
    run(agent, "--no-deploy", "--no-configure")
    assert hashlib.sha256((agent / "app.py").read_bytes()).hexdigest() == installer.EXPECTED_SHA256["app.py"]
    assert hashlib.sha256((agent / "mail_assistant.py").read_bytes()).hexdigest() == installer.EXPECTED_SHA256["mail_assistant.py"]
    assert (agent / ".env").read_bytes() == env
    run(agent, "--no-deploy", "--no-configure")

with tempfile.TemporaryDirectory(prefix="hotfix501_rollback_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    before = {name: (agent / name).read_bytes() for name in ("app.py", "requirements.txt", ".env")}
    installer.test_imap_login = lambda updates: None
    calls = []
    def fail(agent_dir):
        calls.append(agent_dir)
        if len(calls) == 1:
            raise RuntimeError("docker test failure")
    installer.run_compose = fail
    installer.wait_health = lambda timeout=240: None
    try:
        run(agent)
        raise AssertionError("failure ignored")
    except RuntimeError:
        pass
    for name, content in before.items():
        assert (agent / name).read_bytes() == content
    assert not (agent / "mail_assistant.py").exists()
    assert len(calls) == 2

print("MAIL HOTFIX 5.0.1 INSTALLER TESTS PASSED")
