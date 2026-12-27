import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
import vps_client as client

calls = []


class Response:
    content = b"attachment-data"

    def __init__(self, payload=None):
        self.payload = payload if payload is not None else {"ok": True}

    def json(self):
        return self.payload


def fake_call(method, path, **kwargs):
    calls.append((method, path, kwargs))
    return Response({"path": path})


client.call = fake_call


def run(args):
    old = sys.argv
    sys.argv = ["vps_client.py"] + args
    try:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            client.main()
        return json.loads(output.getvalue())
    finally:
        sys.argv = old


assert run(["mail-status"])["path"] == "/mail/status"
assert run(["mail-search", "--query", "Роснедр", "--limit", "5"])["path"] == "/mail/search"
assert calls[-1][2]["params"] == {"q": "Роснедр", "limit": 5}
assert run(["mail-check", "--recent", "3"])["path"] == "/mail/check"
assert calls[-1][2]["json"] == {"recent": 3}
assert run(["mail-draft", "--id", "7", "--instructions", "Коротко"])["path"] == "/mail/messages/7/draft"
assert run(["mail-archive", "--id", "7"])["path"] == "/mail/messages/7/archive"
with tempfile.TemporaryDirectory() as tmp:
    result = run(["mail-attachment", "--id", "7", "--attachment-id", "2", "--out", str(Path(tmp) / "file.bin")])
    assert result["size"] == len(b"attachment-data") and Path(result["saved"]).read_bytes() == b"attachment-data"
assert run(["mail-rules"])["path"] == "/mail/rules"
assert run(["mail-rule-add", "--match", "example.com", "--mode", "archive", "--no-tasks"])["path"] == "/mail/rules"
assert calls[-1][2]["json"]["no_tasks"] is True
assert run(["mail-review"])["path"] == "/mail/review"
assert run(["mail-undo", "--id", "7"])["path"] == "/mail/messages/7/undo"
assert run(["mail-correct", "--id", "7", "--kind", "not_task"])["path"] == "/mail/messages/7/correct"
assert run(["mail-followups", "--due-only"])["path"] == "/mail/followups"
assert run(["mail-digest", "--days", "2"])["path"] == "/mail/digest"
print("VPS CLIENT MAIL TESTS PASSED")
