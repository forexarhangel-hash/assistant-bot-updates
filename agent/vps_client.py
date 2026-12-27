#!/usr/bin/env python3
"""Клиент Kimi для памяти и рабочей книги на VPS. Ключ хранится только в локальном JSON с правами 0600."""
import argparse
import json
import os
import sys
from pathlib import Path

import requests

CONFIG_DIR = Path("/mnt/agents/.vps_memory")
CONFIG_PATH = CONFIG_DIR / "connection.json"


def bootstrap(source):
    src = Path(source)
    cfg = json.loads(src.read_text(encoding="utf-8"))
    base = str(cfg.get("base_url", "")).rstrip("/")
    key = str(cfg.get("api_key", ""))
    if not base.startswith("https://") or len(key) < 16:
        raise SystemExit("Файл подключения некорректен: нужны https:// base_url и непустой api_key")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"base_url": base, "api_key": key}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)
    print(json.dumps({"connected": True, "base_url": base, "config_path": str(CONFIG_PATH)}, ensure_ascii=False))


def config():
    if not CONFIG_PATH.exists():
        raise SystemExit("Подключение ещё не настроено: нет " + str(CONFIG_PATH))
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def call(method, path, timeout=120, headers=None, **kw):
    cfg = config()
    h = {"x-api-key": cfg["api_key"]}
    h.update(headers or {})
    r = requests.request(method, cfg["base_url"] + path, headers=h, timeout=timeout, **kw)
    if r.status_code >= 400:
        detail = r.text[:700]
        raise RuntimeError(f"VPS API {r.status_code} {method} {path}: {detail}")
    return r


def status():
    mem = call("GET", "/memory/status").json()
    files = call("GET", "/workspace/svod").json()
    return {"memory": mem, "files": files}


def download(directory):
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    saved = {}
    for kind, filename in (("master", "svod_master.xlsx"), ("reestr", "reestr_latest.xlsx")):
        r = call("GET", f"/workspace/svod/{kind}", timeout=180)
        sha = r.headers.get("x-file-sha256")
        p = out / filename
        p.write_bytes(r.content)
        import hashlib
        actual = hashlib.sha256(r.content).hexdigest()
        if sha and actual != sha:
            raise RuntimeError(f"Контрольная сумма при скачивании {kind} не совпала")
        saved[kind] = {"path": str(p), "sha256": actual, "size": len(r.content)}
    (out / "download_info.json").write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    return saved


def upload(path, expected_sha256, note="", allow_fewer=False):
    data = Path(path).read_bytes()
    headers = {"x-expected-sha256": expected_sha256}
    if allow_fewer:
        headers["x-allow-fewer"] = "yes"
    r = call("PUT", "/workspace/svod/master", data=data, headers=headers, params={"note": note}, timeout=300)
    return r.json()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("bootstrap")
    p.add_argument("--input", required=True)
    sub.add_parser("status")
    p = sub.add_parser("download")
    p.add_argument("--dir", required=True)
    p = sub.add_parser("upload")
    p.add_argument("--file", required=True)
    p.add_argument("--expected-sha256", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--allow-fewer", action="store_true")
    p = sub.add_parser("search")
    p.add_argument("--query", required=True)
    p.add_argument("--project", default="svod")
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("add")
    p.add_argument("--content", required=True)
    p.add_argument("--project", default="svod")
    p.add_argument("--title", default="")
    p.add_argument("--tags", default="Kimi,ручная запись")
    p = sub.add_parser("ask")
    p.add_argument("--question", required=True)
    p.add_argument("--project", default="svod")
    sub.add_parser("calendar-status")
    p = sub.add_parser("calendar-events")
    p.add_argument("--start", required=True, help="YYYY-MM-DD")
    p.add_argument("--end", default="", help="YYYY-MM-DD, не включительно")
    p.add_argument("--days", type=int, default=1)
    p = sub.add_parser("calendar-create")
    p.add_argument("--title", required=True)
    p.add_argument("--start", required=True, help="YYYY-MM-DD или YYYY-MM-DDTHH:MM")
    p.add_argument("--end", default="")
    p.add_argument("--all-day", action="store_true")
    p.add_argument("--description", default="")
    p.add_argument("--location", default="")
    p.add_argument("--reminder-minutes", type=int, default=None)
    p.add_argument("--request-id", default="")
    p.add_argument("--confirmed", action="store_true", help="Пользователь явно подтвердил создание")
    p = sub.add_parser("calendar-move")
    p.add_argument("--uid", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", default="")
    p.add_argument("--expected-start", required=True)
    p.add_argument("--confirmed", action="store_true")
    p = sub.add_parser("calendar-delete")
    p.add_argument("--uid", required=True)
    p.add_argument("--expected-start", required=True)
    p.add_argument("--confirmed", action="store_true")
    sub.add_parser("mail-status")
    p = sub.add_parser("mail-list")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--query", default="")
    p.add_argument("--reply-only", action="store_true")
    p = sub.add_parser("mail-search")
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("mail-message")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-check")
    p.add_argument("--recent", type=int, default=0)
    p = sub.add_parser("mail-draft")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--instructions", default="")
    p.add_argument("--body", default="")
    p = sub.add_parser("mail-mark-read")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-archive")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--destination", default="Ассистент/Архив")
    p = sub.add_parser("mail-reprocess")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-actions")
    p.add_argument("--limit", type=int, default=50)
    p = sub.add_parser("mail-attachment")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--attachment-id", type=int, required=True)
    p.add_argument("--out", required=True)
    sub.add_parser("mail-rules")
    p = sub.add_parser("mail-rule-add")
    p.add_argument("--match", required=True)
    p.add_argument("--mode", choices=("important", "normal", "quiet", "archive"), default="normal")
    p.add_argument("--no-tasks", action="store_true")
    p.add_argument("--category", default="")
    p = sub.add_parser("mail-rule-delete")
    p.add_argument("--rule-id", type=int, required=True)
    sub.add_parser("mail-review")
    p = sub.add_parser("mail-reviewed")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-undo")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-correct")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--kind", choices=("not_task", "not_event", "category"), required=True)
    p.add_argument("--value", default="")
    p = sub.add_parser("mail-tasks")
    p.add_argument("--id", type=int, required=True)
    p = sub.add_parser("mail-bulk-archive")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("mail-followups")
    p.add_argument("--status", default="open")
    p.add_argument("--due-only", action="store_true")
    p = sub.add_parser("mail-follow-done")
    p.add_argument("--followup-id", type=int, required=True)
    p = sub.add_parser("mail-follow-snooze")
    p.add_argument("--followup-id", type=int, required=True)
    p.add_argument("--days", type=int, default=1)
    p = sub.add_parser("mail-digest")
    p.add_argument("--days", type=int, default=1)
    p = sub.add_parser("birthdays")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if args.cmd == "bootstrap":
        return bootstrap(args.input)
    if args.cmd == "status":
        result = status()
    elif args.cmd == "download":
        result = download(args.dir)
    elif args.cmd == "upload":
        result = upload(args.file, args.expected_sha256, args.note, args.allow_fewer)
    elif args.cmd == "search":
        result = call("GET", "/memory/search", params={"q": args.query, "project": args.project, "limit": args.limit}).json()
    elif args.cmd == "add":
        result = call("POST", "/memory/items", json={
            "content": args.content, "project": args.project, "title": args.title,
            "tags": args.tags, "source": "Kimi, запись через локальный API-клиент",
        }).json()
    elif args.cmd == "ask":
        result = call("POST", "/memory/ask", json={"question": args.question, "project": args.project}, timeout=180).json()
    elif args.cmd == "calendar-status":
        result = call("GET", "/calendar/status", timeout=60).json()
    elif args.cmd == "calendar-events":
        result = call("GET", "/calendar/events", params={"start": args.start, "end": args.end, "days": args.days}, timeout=90).json()
    elif args.cmd == "calendar-create":
        result = call("POST", "/calendar/events", json={
            "title": args.title, "start": args.start, "end": args.end or None,
            "all_day": args.all_day, "description": args.description, "location": args.location,
            "reminder_minutes": args.reminder_minutes, "request_id": args.request_id,
            "confirmed": args.confirmed,
        }, timeout=90).json()
    elif args.cmd == "calendar-move":
        result = call("POST", "/calendar/events/" + args.uid + "/move", json={
            "start": args.start, "end": args.end or None, "expected_start": args.expected_start,
            "confirmed": args.confirmed,
        }, timeout=90).json()
    elif args.cmd == "calendar-delete":
        result = call("POST", "/calendar/events/" + args.uid + "/delete", json={
            "expected_start": args.expected_start, "confirmed": args.confirmed,
        }, timeout=90).json()
    elif args.cmd == "mail-status":
        result = call("GET", "/mail/status", timeout=60).json()
    elif args.cmd == "mail-list":
        result = call("GET", "/mail/messages", params={"limit": args.limit, "query": args.query, "reply_only": args.reply_only}, timeout=90).json()
    elif args.cmd == "mail-search":
        result = call("GET", "/mail/search", params={"q": args.query, "limit": args.limit}, timeout=180).json()
    elif args.cmd == "mail-message":
        result = call("GET", f"/mail/messages/{args.id}", timeout=90).json()
    elif args.cmd == "mail-check":
        result = call("POST", "/mail/check", json={"recent": args.recent}, timeout=300).json()
    elif args.cmd == "mail-draft":
        result = call("POST", f"/mail/messages/{args.id}/draft", json={"instructions": args.instructions, "body": args.body}, timeout=180).json()
    elif args.cmd == "mail-mark-read":
        result = call("POST", f"/mail/messages/{args.id}/read", timeout=90).json()
    elif args.cmd == "mail-archive":
        result = call("POST", f"/mail/messages/{args.id}/archive", json={"destination": args.destination}, timeout=90).json()
    elif args.cmd == "mail-reprocess":
        result = call("POST", f"/mail/messages/{args.id}/reprocess", timeout=300).json()
    elif args.cmd == "mail-actions":
        result = call("GET", "/mail/actions", params={"limit": args.limit}, timeout=90).json()
    elif args.cmd == "mail-attachment":
        response = call("GET", f"/mail/messages/{args.id}/attachments/{args.attachment_id}", timeout=180)
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(response.content)
        result = {"saved": str(output), "size": len(response.content)}
    elif args.cmd == "mail-rules":
        result = call("GET", "/mail/rules", timeout=90).json()
    elif args.cmd == "mail-rule-add":
        result = call("POST", "/mail/rules", json={"match_value": args.match, "mode": args.mode,
                      "no_tasks": args.no_tasks, "category": args.category}, timeout=90).json()
    elif args.cmd == "mail-rule-delete":
        result = call("DELETE", f"/mail/rules/{args.rule_id}", timeout=90).json()
    elif args.cmd == "mail-review":
        result = call("GET", "/mail/review", timeout=90).json()
    elif args.cmd == "mail-reviewed":
        result = call("POST", f"/mail/messages/{args.id}/review", timeout=90).json()
    elif args.cmd == "mail-undo":
        result = call("POST", f"/mail/messages/{args.id}/undo", timeout=90).json()
    elif args.cmd == "mail-correct":
        result = call("POST", f"/mail/messages/{args.id}/correct", json={"kind": args.kind, "value": args.value}, timeout=90).json()
    elif args.cmd == "mail-tasks":
        result = call("POST", f"/mail/messages/{args.id}/tasks", timeout=120).json()
    elif args.cmd == "mail-bulk-archive":
        result = call("POST", f"/mail/messages/{args.id}/bulk-archive", json={"limit": args.limit}, timeout=180).json()
    elif args.cmd == "mail-followups":
        result = call("GET", "/mail/followups", params={"status": args.status, "due_only": args.due_only}, timeout=90).json()
    elif args.cmd == "mail-follow-done":
        result = call("POST", f"/mail/followups/{args.followup_id}/complete", timeout=90).json()
    elif args.cmd == "mail-follow-snooze":
        result = call("POST", f"/mail/followups/{args.followup_id}/snooze", json={"days": args.days}, timeout=90).json()
    elif args.cmd == "mail-digest":
        result = call("GET", "/mail/digest", params={"days": args.days}, timeout=90).json()
    elif args.cmd == "birthdays":
        result = call("GET", "/contacts/birthdays", params={"days": args.days, "force": args.force}, timeout=120).json()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
