import contextlib
import hashlib
import io
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import update_bot_mail_pack11 as installer

OLD_APP = (ROOT / "tests" / "fixtures" / "app_4_6_0.py").read_bytes()
assert hashlib.sha256(OLD_APP).hexdigest() == installer.OLD_APP_SHA256


def make_live(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "app.py").write_bytes(OLD_APP)
    (path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (path / ".env").write_text("AGENT_KEY=test-agent-key\nYANDEX_EMAIL=owner@yandex.ru\nYANDEX_APP_PASSWORD=secret-password\n", encoding="utf-8")
    os.chmod(path / ".env", 0o600)


def run_main(agent_dir, extra=()):
    old = sys.argv
    sys.argv = ["installer.py", "--agent-dir", str(agent_dir)] + list(extra)
    try:
        installer.main()
    finally:
        sys.argv = old


# Внутренние полезные данные совпадают с проверенным релизом.
for name in ("mail_assistant.py", "patches.json"):
    assert hashlib.sha256(installer.payload_bytes(name)).hexdigest() == installer.EXPECTED_SHA256[name]
assert hashlib.sha256(installer.new_app_bytes(OLD_APP)).hexdigest() == installer.EXPECTED_SHA256["app.py"]

with tempfile.TemporaryDirectory(prefix="mail_install_no_deploy_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    env_before = (agent / ".env").read_bytes()
    run_main(agent, ("--no-deploy", "--no-configure"))
    assert hashlib.sha256((agent / "app.py").read_bytes()).hexdigest() == installer.EXPECTED_SHA256["app.py"]
    assert (agent / "mail_assistant.py").is_file()
    assert b"pypdf" in (agent / "requirements.txt").read_bytes()
    assert (agent / ".env").read_bytes() == env_before
    assert list((agent / "backups").iterdir())
    # Повторный запуск ничего не меняет.
    run_main(agent, ("--no-deploy", "--no-configure"))

with tempfile.TemporaryDirectory(prefix="mail_install_unknown_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    (agent / "app.py").write_text("changed", encoding="utf-8")
    before = (agent / "app.py").read_bytes()
    try:
        run_main(agent, ("--no-deploy", "--no-configure"))
        raise AssertionError("Unknown app hash accepted")
    except RuntimeError:
        pass
    assert (agent / "app.py").read_bytes() == before
    assert not (agent / "mail_assistant.py").exists()

with tempfile.TemporaryDirectory(prefix="mail_install_success_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    installer.test_imap_login = lambda updates: None
    installer.run_compose = lambda agent_dir: None
    installer.wait_health = lambda timeout=240: None
    checks = []
    installer.check_mail_api = lambda agent_dir: checks.append(agent_dir)
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        run_main(agent)
    assert checks == [agent]
    assert "secret-password" not in output.getvalue() + errors.getvalue()
    assert (agent / ".env").stat().st_mode & 0o077 == 0
    assert "MAIL_AUTOMATION=1" in (agent / ".env").read_text(encoding="utf-8")

with tempfile.TemporaryDirectory(prefix="mail_install_rollback_") as tmp:
    agent = Path(tmp)
    make_live(agent)
    before = {name: (agent / name).read_bytes() for name in ("app.py", "requirements.txt", ".env")}
    installer.test_imap_login = lambda updates: None
    calls = []
    def fail_compose(agent_dir):
        calls.append(agent_dir)
        if len(calls) == 1:
            raise RuntimeError("simulated docker failure")
    installer.run_compose = fail_compose
    installer.wait_health = lambda timeout=240: None
    try:
        run_main(agent)
        raise AssertionError("Docker failure was ignored")
    except RuntimeError as exc:
        assert "simulated docker failure" in str(exc)
    for name, content in before.items():
        assert (agent / name).read_bytes() == content, name
    assert not (agent / "mail_assistant.py").exists()
    assert len(calls) == 2  # вторая попытка — перезапуск после отката

print("MAIL INSTALLER TESTS PASSED")
