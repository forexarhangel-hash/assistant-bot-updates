import os
import re
import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone

_STOP = {
    "и", "в", "во", "на", "но", "а", "с", "со", "по", "за", "от", "до", "для", "из",
    "о", "об", "про", "к", "ко", "что", "как", "это", "мы", "мы", "он", "она", "они",
    "не", "ни", "у", "же", "ли", "бы", "то", "так", "вот", "при", "или", "если", "был",
    "была", "было", "были", "есть", "бы", "пользователь", "решил", "решили", "какой",
    "какая", "какое", "какие", "почему", "зачем", "когда", "где", "сколько", "сейчас",
    "нам", "мне", "мой", "моя", "моё", "мои", "наш", "наша", "наше", "наши", "его", "её",
}

_ALIASES = {
    "свод": "svod", "свода": "svod", "своду": "svod", "сводом": "svod",
    "свод добычи": "svod", "свода добычи": "svod", "свод проектов": "svod",
    "проекты цкр": "svod", "проектов цкр": "svod", "реестр проектов": "svod",
    "svod": "svod",
    "общее": "general", "общая": "general", "общей памяти": "general",
    "общая память": "general", "general": "general",
}


def norm_text(value):
    return (value or "").lower().replace("ё", "е")


def canonical_project(value):
    raw = norm_text((value or "svod").strip()).strip(" :")
    if raw in _ALIASES:
        return _ALIASES[raw]
    slug = re.sub(r"[^a-zа-я0-9_-]+", "_", raw).strip("_")
    return slug[:50] or "general"


def tokens(value):
    out = []
    for tok in re.findall(r"[a-zа-я0-9]{2,}", norm_text(value)):
        if tok in _STOP:
            continue
        # Небольшое усечение помогает находить «зенковская», «зенковскую» и т.п.
        out.append(tok[:7] if len(tok) > 7 else tok)
    return list(dict.fromkeys(out))


class MemoryStore:
    def __init__(self, db_path):
        self.db_path = db_path
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    def _connect(self):
        con = sqlite3.connect(self.db_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=20000")
        return con

    def _init_db(self):
        with self._lock, closing(self._connect()) as con, con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_memories_project_active ON memories(project, active)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_memories_project_content ON memories(project, content)")

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _row(row):
        return dict(row) if row is not None else None

    def add(self, project, content, title="", tags="", source="", pinned=False):
        content = (content or "").strip().lstrip(":").strip()
        if not content:
            raise ValueError("Пустая запись памяти")
        if len(content) > 20000:
            raise ValueError("Запись слишком длинная (максимум 20 000 знаков)")
        project = canonical_project(project)
        title = (title or "").strip()[:200] or content.splitlines()[0][:90]
        tags = (tags or "").strip()[:300]
        source = (source or "").strip()[:300]
        now = self._now()
        with self._lock, closing(self._connect()) as con, con:
            dup = con.execute(
                "SELECT * FROM memories WHERE project=? AND content=? AND active=1 ORDER BY id DESC LIMIT 1",
                (project, content),
            ).fetchone()
            if dup:
                item = self._row(dup)
                item["duplicate"] = True
                return item
            cur = con.execute(
                "INSERT INTO memories(project,title,content,tags,source,pinned,active,created_at,updated_at) VALUES(?,?,?,?,?,?,1,?,?)",
                (project, title, content, tags, source, 1 if pinned else 0, now, now),
            )
            row = con.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone()
            item = self._row(row)
            item["duplicate"] = False
            return item

    def get(self, item_id):
        with self._lock, closing(self._connect()) as con:
            return self._row(con.execute("SELECT * FROM memories WHERE id=?", (int(item_id),)).fetchone())

    def update(self, item_id, content=None, title=None, tags=None, pinned=None):
        old = self.get(item_id)
        if not old:
            raise KeyError("Запись не найдена")
        new_content = old["content"] if content is None else content.strip()
        if not new_content or len(new_content) > 20000:
            raise ValueError("Некорректный текст записи")
        new_title = old["title"] if title is None else title.strip()[:200]
        new_tags = old["tags"] if tags is None else tags.strip()[:300]
        new_pinned = old["pinned"] if pinned is None else (1 if pinned else 0)
        with self._lock, closing(self._connect()) as con, con:
            con.execute(
                "UPDATE memories SET content=?,title=?,tags=?,pinned=?,updated_at=? WHERE id=?",
                (new_content, new_title, new_tags, new_pinned, self._now(), int(item_id)),
            )
        return self.get(item_id)

    def archive(self, item_id):
        old = self.get(item_id)
        if not old:
            raise KeyError("Запись не найдена")
        with self._lock, closing(self._connect()) as con, con:
            con.execute("UPDATE memories SET active=0,updated_at=? WHERE id=?", (self._now(), int(item_id)))
        return True

    def list_recent(self, project=None, limit=20):
        limit = max(1, min(int(limit), 200))
        with self._lock, closing(self._connect()) as con:
            if project:
                rows = con.execute(
                    "SELECT * FROM memories WHERE active=1 AND project=? ORDER BY pinned DESC,updated_at DESC,id DESC LIMIT ?",
                    (canonical_project(project), limit),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM memories WHERE active=1 ORDER BY updated_at DESC,id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [self._row(r) for r in rows]

    def search(self, query, project="svod", limit=8, include_general=True):
        limit = max(1, min(int(limit), 50))
        query = (query or "").strip()
        q_norm = norm_text(query)
        q_tokens = tokens(query)
        projects = [canonical_project(project)] if project else []
        if include_general and "general" not in projects:
            projects.append("general")
        where = "active=1"
        params = []
        if projects:
            where += " AND project IN (%s)" % ",".join("?" * len(projects))
            params.extend(projects)
        with self._lock, closing(self._connect()) as con:
            rows = con.execute(f"SELECT * FROM memories WHERE {where}", params).fetchall()
        scored = []
        for r in rows:
            item = self._row(r)
            hay_title = norm_text(item["title"] + " " + item["tags"])
            hay_content = norm_text(item["content"])
            score = 0.0
            if not query:
                score = 1.0
            else:
                if q_norm and q_norm in hay_content:
                    score += 18
                for tok in q_tokens:
                    if tok in hay_title:
                        score += 5
                    count = hay_content.count(tok)
                    if count:
                        score += min(count, 4) * 2
                if item["project"] == canonical_project(project) and project:
                    score += 1
            if score > 0 or not query:
                scored.append((score, item["pinned"], item["updated_at"], item))
        scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        return [x[3] for x in scored[:limit]]

    def stats(self):
        with self._lock, closing(self._connect()) as con:
            total = con.execute("SELECT COUNT(*) FROM memories WHERE active=1").fetchone()[0]
            by_project = {
                r[0]: r[1]
                for r in con.execute("SELECT project,COUNT(*) FROM memories WHERE active=1 GROUP BY project ORDER BY project").fetchall()
            }
            return {"total": total, "by_project": by_project}

    def seed_if_empty(self, project, items):
        project = canonical_project(project)
        with self._lock, closing(self._connect()) as con:
            count = con.execute("SELECT COUNT(*) FROM memories WHERE project=?", (project,)).fetchone()[0]
        if count:
            return 0
        added = 0
        for item in items:
            self.add(
                project=project,
                content=item["content"],
                title=item.get("title", ""),
                tags=item.get("tags", ""),
                source=item.get("source", "Начальная память проекта"),
                pinned=item.get("pinned", False),
            )
            added += 1
        return added

    def context_for_question(self, question, project="svod"):
        found = self.search(question, project=project, limit=10)
        core = self.list_recent(project=project, limit=200)
        core = [x for x in core if x["pinned"]][:8]
        selected = []
        seen = set()
        for item in core + found:
            if item["id"] not in seen:
                selected.append(item)
                seen.add(item["id"])
            if len(selected) >= 16:
                break
        return selected

    def answer(self, question, project="svod", kimi_chat=None):
        items = self.context_for_question(question, project=project)
        if not items:
            return "В этой памяти пока нет подходящих записей. Можно сначала добавить их командой «Запомни для свода: …».", []
        if kimi_chat is None:
            return format_search_results(items[:8], heading="Ближайшие записи (ИИ не использован)"), [x["id"] for x in items[:8]]
        context = []
        total_chars = 0
        for item in items:
            block = (
                f"Запись #{item['id']} (раздел {item['project']}, обновлено {item['updated_at'][:10]}):\n"
                f"{item['title']}\n{item['content']}\n"
            )
            if total_chars + len(block) > 26000:
                continue
            context.append(block)
            total_chars += len(block)
        sys_prompt = (
            "Ты отвечаешь пользователю по его внешней памяти на VPS. Используй только приведённые ниже записи. "
            "Не выдумывай факты, даты, номера проектов и решения. Если сведений недостаточно или они относятся к старой дате, "
            "прямо скажи об этом и назови дату снимка. Различай постоянные правила, текущее состояние и решения пользователя. "
            "В конце коротко укажи использованные номера записей в формате «Записи: #…, #…». "
            "Отвечай по-русски, ясно и компактно. Соблюдай правило проекта о компании, исключённой из конкурентных сравнений, "
            "если вопрос касается анализа конкурентов.\n\nПАМЯТЬ:\n" + "\n".join(context)
        )
        answer = kimi_chat([
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": question},
        ])
        return answer, [x["id"] for x in items]

    def export_markdown(self, project=None):
        items = []
        # Экспортируем в том числе архивные? Нет: файл предназначен для чтения человеком.
        if project:
            items = self.list_recent(project=project, limit=200)
        else:
            items = self.list_recent(limit=200)
        items = sorted(items, key=lambda x: (x["project"], -x["pinned"], x["id"]))
        lines = ["# Экспорт памяти VPS", "", f"Выгружено: {self._now()}", ""]
        last_project = None
        for item in items:
            if item["project"] != last_project:
                last_project = item["project"]
                lines.extend([f"## Раздел {last_project}", ""])
            pin = " · основная" if item["pinned"] else ""
            lines.extend([
                f"### #{item['id']} {item['title']}",
                "",
                item["content"],
                "",
                f"Метки: {item['tags'] or '—'} · Обновлено: {item['updated_at'][:10]}{pin}",
                f"Источник: {item['source'] or '—'}",
                "",
            ])
        return "\n".join(lines)


def format_search_results(items, heading="Найдено в памяти"):
    if not items:
        return "Ничего не найдено. Попробуйте сформулировать иначе или добавьте запись через «Запомни для свода: …»."
    lines = [f"{heading}: {len(items)}", ""]
    for item in items:
        content = item["content"]
        if len(content) > 650:
            content = content[:647] + "…"
        lines.append(f"#{item['id']} · {item['title']}\n{content}")
        lines.append("")
    return "\n".join(lines).strip()
