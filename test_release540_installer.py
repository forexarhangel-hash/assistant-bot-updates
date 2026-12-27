import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
INSTALLER = ROOT / "update_bot_release540.py"
spec = importlib.util.spec_from_file_location("release540", INSTALLER)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
bundle = release.bundle()
OLD_REQUIREMENTS = b"fastapi\nuvicorn\npydantic\nrequests\nopenpyxl\npython-docx\nfaster-whisper==1.2.1\nav==18.1.1\ncaldav==2.2.6\nicalendar==6.3.2\npypdf>=5,<7\n"
OLD_DOCKERFILE = b"FROM python:3.12-slim\nRUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libreoffice-calc && rm -rf /var/lib/apt/lists/*\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt\nCOPY . .\nCMD [\"uvicorn\", \"app:app\", \"--host\", \"0.0.0.0\", \"--port\", \"8000\"]\n"


def old_source(name):
    source = (ROOT / "agent" / name).read_text(encoding="utf-8")
    for item in reversed(bundle["patches"][name]):
        assert source.count(item["new"]) == 1, name
        source = source.replace(item["new"], item["old"], 1)
    data = source.encode()
    assert hashlib.sha256(data).hexdigest() == release.OLD_SHA256[name]
    return data


def populate(agent):
    agent.mkdir()
    (agent / "app.py").write_bytes(old_source("app.py"))
    (agent / "mail_assistant.py").write_bytes(old_source("mail_assistant.py"))
    (agent / "requirements.txt").write_bytes(OLD_REQUIREMENTS)
    (agent / "Dockerfile").write_bytes(OLD_DOCKERFILE)
    (agent / ".env").write_text("AGENT_KEY=test-key\n")


def assert_old(agent):
    for name in ("app.py", "mail_assistant.py", "requirements.txt", "Dockerfile"):
        assert hashlib.sha256((agent / name).read_bytes()).hexdigest() == release.OLD_SHA256[name]
    assert not (agent / "requirements.lock").exists()


with tempfile.TemporaryDirectory(prefix="release540_install_") as td:
    agent = Path(td) / "agent"
    populate(agent)
    env_before = (agent / ".env").read_bytes()
    subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", str(agent), "--no-deploy"], check=True)
    for name, expected in release.TARGET_SHA256.items():
        assert hashlib.sha256((agent / name).read_bytes()).hexdigest() == expected, name
    assert (agent / ".env").read_bytes() == env_before
    subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", str(agent), "--no-deploy"], check=True)
    (agent / "app.py").write_bytes(b"unknown local change")
    rejected = subprocess.run([sys.executable, str(INSTALLER), "--agent-dir", str(agent), "--no-deploy"], capture_output=True)
    assert rejected.returncode != 0
    assert (agent / "app.py").read_bytes() == b"unknown local change"

with tempfile.TemporaryDirectory(prefix="release540_rollback_") as td:
    agent = Path(td) / "agent"
    populate(agent)
    originals = {name: (agent / name).read_bytes() for name in ("app.py", "mail_assistant.py", "requirements.txt", "Dockerfile", ".env")}
    release.run_compose = lambda _agent: None
    release.wait_health = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("simulated health failure"))
    release.check_mail_api = lambda _agent: None
    sys.argv = [str(INSTALLER), "--agent-dir", str(agent)]
    try:
        release.main()
    except RuntimeError:
        pass
    else:
        raise AssertionError("Expected simulated deployment failure")
    for name, data in originals.items():
        assert (agent / name).read_bytes() == data, name
    assert not (agent / "requirements.lock").exists()

print("RELEASE 5.4.0 INSTALLER TESTS PASSED")
