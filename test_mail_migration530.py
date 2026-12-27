import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
import mail_assistant as module

with tempfile.TemporaryDirectory() as tmp:
    db_path = Path(tmp) / "mail" / "mail.sqlite3"
    db_path.parent.mkdir(parents=True)
    db = sqlite3.connect(db_path)
    db.executescript("""
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,dedupe_key TEXT NOT NULL UNIQUE,
            message_id TEXT DEFAULT '',thread_id TEXT DEFAULT '',refs TEXT DEFAULT '',
            folder TEXT NOT NULL,uid INTEGER NOT NULL,uidvalidity TEXT DEFAULT '',
            from_name TEXT DEFAULT '',from_email TEXT DEFAULT '',to_value TEXT DEFAULT '',
            subject TEXT DEFAULT '',received_at TEXT DEFAULT '',body_text TEXT DEFAULT '',
            snippet TEXT DEFAULT '',bulk INTEGER DEFAULT 0,category TEXT DEFAULT 'other',
            importance INTEGER DEFAULT 1,summary TEXT DEFAULT '',action_required INTEGER DEFAULT 0,
            reply_needed INTEGER DEFAULT 0,confidence REAL DEFAULT 0,analysis_json TEXT DEFAULT '',
            status TEXT DEFAULT 'new',todoist_ids TEXT DEFAULT '[]',calendar_uids TEXT DEFAULT '[]',
            draft_info TEXT DEFAULT '',error_text TEXT DEFAULT '',created_at TEXT NOT NULL,
            processed_at TEXT DEFAULT '',notified_at TEXT DEFAULT '',moved_to TEXT DEFAULT ''
        );
        CREATE TABLE attachments (id INTEGER PRIMARY KEY AUTOINCREMENT,message_db_id INTEGER NOT NULL,
            filename TEXT DEFAULT '',mime TEXT DEFAULT '',size INTEGER DEFAULT 0,sha256 TEXT DEFAULT '',
            path TEXT DEFAULT '',extracted_text TEXT DEFAULT '',supported INTEGER DEFAULT 0);
        CREATE TABLE settings (key TEXT PRIMARY KEY,value TEXT DEFAULT '');
        CREATE TABLE actions (id INTEGER PRIMARY KEY AUTOINCREMENT,message_db_id INTEGER DEFAULT 0,
            action TEXT NOT NULL,payload_hash TEXT DEFAULT '',status TEXT DEFAULT 'ok',detail TEXT DEFAULT '',
            created_at TEXT NOT NULL,UNIQUE(message_db_id,action,payload_hash));
        INSERT INTO messages(dedupe_key,folder,uid,from_email,subject,created_at,status)
        VALUES('legacy','INBOX',1,'old@example.com','Старое письмо','2026-12-01','processed');
        INSERT INTO settings(key,value) VALUES('inbox_last_uid','10');
    """)
    db.close()
    store = module.MailStore(tmp)
    item = store.get(1, include_body=False)
    assert item["subject"] == "Старое письмо" and item["rule_mode"] == "normal"
    assert store.get_setting("inbox_last_uid") == "10"
    assert store.list_rules() == []
    with store.connect() as conn:
        action_columns = {x["name"] for x in conn.execute("PRAGMA table_info(actions)")}
        assert "payload_json" in action_columns
        assert conn.execute("SELECT count(*) c FROM mail_followups").fetchone()["c"] == 0
print("MAIL 5.3.0 LEGACY DB MIGRATION TEST PASSED")
