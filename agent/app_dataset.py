import re
import os
from datetime import datetime, timezone, timedelta
from collections import Counter

import openpyxl

NSK = timezone(timedelta(hours=7))
MONTHS_SHORT = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]
METHODS = {"открытый", "подземный", "смешанный"}


def clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def norm_name(s):
    s = clean(s).lower().replace("ё", "е")
    s = re.sub(r"^(?:\d+\.\s*)", "", s)
    s = s.replace("«", "").replace("»", "").replace('"', "")
    s = re.sub(r"\b(?:ооо|ао|оао|зао|пао|ук|компания|акционерное общество)\b", " ", s)
    return re.sub(r"[^a-zа-я0-9]+", " ", s).strip()


def num(v):
    if v is None or v == "":
        return None
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return None


def pct(v):
    n = num(v)
    if n is None:
        return None
    # В книге Q уже доля (0,80), но поддержим и процентный вариант.
    return round(n / 100, 6) if n > 1.5 else n


def date_key(text):
    ds = []
    for d, m, y in re.findall(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", str(text or "")):
        try:
            ds.append((int(y), int(m), int(d)))
        except ValueError:
            pass
    return max(ds) if ds else (0, 0, 0)


def build_dataset(xlsx_path, source_sha=""):
    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=False)
    ws = wb["Свод 2026"]
    o5 = clean(ws["O5"].value)
    m_period = re.search(r"(\d+)\s*мес", o5)
    months_count = int(m_period.group(1)) if m_period else 11
    months_count = max(1, min(12, months_count))

    items = []
    holding_by_row = {}
    current_h = None
    enterprise_rows = []
    root = None
    subs_by_parent = {}

    for r in range(7, ws.max_row + 1):
        a_raw = ws.cell(r, 1).value
        a = clean(a_raw)
        b = clean(ws.cell(r, 2).value).lower()
        if not a:
            continue
        outline = int(ws.row_dimensions[r].outlineLevel or 0)
        months = [num(ws.cell(r, c).value) for c in range(3, 15)]
        fact = num(ws.cell(r, 15).value)

        if r == 7 or a.upper().replace(" ", "") == "КУЗБАСС":
            root = {
                "id": "k", "lvl": "k", "name": "Кузбасс", "hid": None,
                "fact": fact, "prgr": num(ws.cell(r, 16).value), "pct": pct(ws.cell(r, 17).value),
                "kvf": num(ws.cell(r, 19).value), "kvp": num(ws.cell(r, 18).value),
                "p27": num(ws.cell(r, 21).value), "kv27": num(ws.cell(r, 22).value),
                "grade": None, "cckr": None, "method": None,
                "m": months[:months_count], "subs": [],
            }
            items.append(root)
            current_h = None
            continue

        if re.match(r"^\d+\.\s*", a):
            hm = re.match(r"^(\d+)\.\s*(.*)$", a)
            hid = "h" + hm.group(1)
            hname = hm.group(2).strip()
            it = {
                "id": hid, "lvl": "h", "name": hname, "hid": None,
                "fact": fact, "prgr": num(ws.cell(r, 16).value), "pct": pct(ws.cell(r, 17).value),
                "kvf": num(ws.cell(r, 19).value), "kvp": num(ws.cell(r, 18).value),
                "p27": num(ws.cell(r, 21).value), "kv27": num(ws.cell(r, 22).value),
                "grade": clean(ws.cell(r, 23).value) or None, "cckr": clean(ws.cell(r, 24).value) or None,
                "method": None, "m": months[:months_count], "subs": [],
            }
            items.append(it)
            holding_by_row[r] = it
            current_h = it
            subs_by_parent[it["id"]] = []
            continue

        if b in METHODS and outline <= 1:
            parent = current_h
            it = {
                "id": f"e{r}", "lvl": "e", "name": a, "hid": parent["id"] if parent else None,
                "fact": fact, "prgr": num(ws.cell(r, 16).value), "pct": pct(ws.cell(r, 17).value),
                "kvf": num(ws.cell(r, 19).value), "kvp": num(ws.cell(r, 18).value),
                "p27": num(ws.cell(r, 21).value), "kv27": num(ws.cell(r, 22).value),
                "grade": clean(ws.cell(r, 23).value) or None, "cckr": clean(ws.cell(r, 24).value) or None,
                "method": b, "m": months[:months_count], "subs": [],
            }
            items.append(it)
            enterprise_rows.append((r, it))
            subs_by_parent[it["id"]] = []
            continue

        # Строки детализации «открытым/подземным способом» внутри предприятия.
        if outline >= 2 and current_h and enterprise_rows and b in METHODS:
            last_it = enterprise_rows[-1][1]
            subs_by_parent.setdefault(last_it["id"], []).append({"name": a, "fact": fact})

    for it in items:
        it["subs"] = subs_by_parent.get(it["id"], [])

    # Карта для связи проектов с карточками.
    enterprises_by_norm = {}
    for r, it in enterprise_rows:
        enterprises_by_norm.setdefault(norm_name(it["name"]), []).append(it)
    holdings_by_norm = {norm_name(h["name"]): h for h in items if h["lvl"] == "h"}

    def find_enterprise(c):
        n = norm_name(c)
        if n in enterprises_by_norm and len(enterprises_by_norm[n]) == 1:
            return enterprises_by_norm[n][0]
        if not n:
            return None
        matches = [it for nn, arr in enterprises_by_norm.items() if len(arr) == 1 and (n == nn or (len(n) > 10 and n in nn)) for it in arr]
        return matches[0] if len(matches) == 1 else None

    journal = []
    pj = wb["Проекты ЦКР 2026"]
    for r in range(6, pj.max_row + 1):
        num_a = pj.cell(r, 1).value
        if not isinstance(num_a, (int, float)):
            continue
        company = clean(pj.cell(r, 2).value)
        ent_name = clean(pj.cell(r, 3).value)
        dtype = clean(pj.cell(r, 5).value)
        status = clean(pj.cell(r, 4).value)
        ent_item = find_enterprise(ent_name) if status == "точно" else None
        # Для «уточнить» карточку предприятия не подставляем, но к холдингу можно отнести.
        h_item = holdings_by_norm.get(norm_name(company))
        if not h_item and company:
            for hn, h in holdings_by_norm.items():
                if len(norm_name(company)) > 8 and (norm_name(company) in hn or hn in norm_name(company)):
                    h_item = h
                    break
        journal.append({
            "id": "j" + str(int(num_a)),
            "num": int(num_a),
            "type": dtype,
            "ent": ent_name,
            "company": company,
            "take": clean(pj.cell(r, 6).value),
            "name": clean(pj.cell(r, 7).value),
            "designer": clean(pj.cell(r, 8).value),
            "user": clean(pj.cell(r, 9).value),
            "dates": clean(pj.cell(r, 10).value),
            "repeat": clean(pj.cell(r, 11).value),
            "mark": clean(pj.cell(r, 12).value),
            "curator": clean(pj.cell(r, 13).value),
            "note": clean(pj.cell(r, 14).value),
            "status": status,
            "hid": h_item["id"] if h_item else (ent_item["hid"] if ent_item else None),
            "eid": ent_item["id"] if ent_item else None,
            "_sort": (date_key(pj.cell(r, 10).value), int(num_a)),
        })
    journal.sort(key=lambda x: x["_sort"], reverse=True)
    for j in journal:
        j.pop("_sort", None)

    now = datetime.now(NSK)
    notes = []
    if "Пояснения" in wb.sheetnames:
        pn = wb["Пояснения"]
        for r in range(3, min(pn.max_row, 40) + 1):
            t = clean(pn.cell(r, 1).value)
            if t.startswith("•"):
                notes.append(t)
            if len(notes) >= 18:
                break
    notes.append(f"Данные на телефоне формируются автоматически из рабочей книги на VPS. Проектов ЦКР в журнале: {len(journal)}.")

    built = now.strftime("%d.%m.%Y %H:%M") + " НСК"
    data = {
        "meta": {
            "period": f"{months_count} мес. 2026",
            "unit": "тыс. т",
            "months": MONTHS_SHORT[:months_count],
            "built": built,
            "src": clean(ws["A2"].value) + " Приложение получает данные напрямую с VPS.",
            "sha256": source_sha,
        },
        "items": items,
        "journal": journal,
        "notes": notes,
    }
    return data
