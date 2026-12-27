# -*- coding: utf-8 -*-
"""Внесение повесток ЦКР-ТПИ в книгу «Свод добычи по компаниям 2026».
Механика и правила повторены по скиллу svod-dobychi-kuzbass:
- разбор docx по абзацам со словом «недропользователь», фильтр «Кемеровская область» ПОСЛЕ слова «недропользователь»;
- повторные — в одну строку со всеми датами (J), K='да', L=отметка последней повестки, колонки O/P (15/16) не трогаются;
- привязка к предприятию только точная (иначе «уточнить» — не угадывать);
- стили новых строк копируются _style; журнал дописывается на лист «Пояснения».
"""
import copy
import io
import os
import sys
import glob
import re
import subprocess
import tempfile
import shutil
import difflib
from datetime import datetime

import openpyxl
from docx import Document

MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
              'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
MONTH_RE = r'(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)'

REQUIRED_SHEETS = {'Свод 2026', 'Проекты ЦКР 2026', 'Без проектов 2026', 'Пояснения'}
TPL_ROWS = {'точно': 8, 'уточнить': 8, 'нет в своде': 98}
F_BY_KIND = {
    'Разработка': 'Добыча и Квскр на 2027 г. (календарный план)',
    'Консервация': 'Сроки консервации — добыча 2027 г. не планируется / снижение',
    'Ликвидация': 'Сроки ликвидации — добыча не планируется',
    'Техсхема ОФ': 'Справочно (переработка, на добычу и Квскр не влияет)',
}
X_KIND_LABEL = {'Разработка': 'разработка', 'Консервация': 'консервация', 'Ликвидация': 'ликвидация', 'Техсхема ОФ': 'техсхема ОФ'}
X_LABEL_ORDER = ['разработка', 'разработка (уточнить)', 'консервация', 'консервация (уточнить)',
                 'ликвидация', 'ликвидация (справочно)', 'техсхема ОФ', 'техсхема ОФ (уточнить)']


def clean_text(t):
    return ' '.join(str(t or '').replace('\xa0', ' ').split())


# -------------------- Даты и нормализация --------------------

def ru_date_to_iso_and_dmy(m_str):
    m = re.search(r'(\d{1,2})\s+' + MONTH_RE + r'\s+(\d{4})', m_str, re.I)
    if not m:
        return None, None
    day = int(m.group(1))
    month = MONTHS_GEN.index(m.group(2).lower()) + 1
    year = int(m.group(3))
    try:
        dt = datetime(year, month, day)
        return dt.strftime('%Y-%m-%d'), dt.strftime('%d.%m.%Y')
    except Exception:
        return None, None


def iso_to_dmy(iso_str):
    try:
        return datetime.strptime(iso_str[:10], '%Y-%m-%d').strftime('%d.%m.%Y')
    except Exception:
        return ''


def norm_name(s):
    s = (s or '').lower()
    # убрать организационно-правовые формы и кавычки
    s = re.sub(r'\b(ооо|ао|пао|зао|оао|ип|паб|нко)\b', ' ', s)
    s = re.sub(r'[^а-яё0-9a-z]+', ' ', s)
    return ' '.join(s.split())


def extract_licenses(text):
    """Номера лицензий вида КЕМ 13639 ТЭ -> {(13639, 'ТЭ'), ...}."""
    out = set()
    for m in re.finditer(r'КЕМ\s*0*(\d+)\s*([А-ЯЁ]{2})', (text or '').upper()):
        out.add((int(m.group(1)), m.group(2)))
    return out


# -------------------- Разбор docx (по скрипту parse_povestka.py скилла) --------------------

def parse_docx_bytes(data):
    doc = Document(io.BytesIO(data))
    paras = [p.text.strip() for p in doc.paragraphs]

    date_iso, date_dmy = None, None
    for t in paras[:12]:
        date_iso, date_dmy = ru_date_to_iso_and_dmy(t or '')
        if date_iso:
            break

    items = []
    n = len(paras)
    for i, t in enumerate(paras):
        if not t or 'недропользователь' not in t:
            continue
        after = t.split('недропользователь', 1)[1]
        if 'Кемеровская область' not in after:
            continue
        mark = ''
        mark_j = i
        for j in range(i + 1, min(i + 4, n)):
            if paras[j]:
                mark = paras[j]
                mark_j = j
                break
        curator = ''
        for j in range(mark_j + 1, min(mark_j + 14, n)):
            pj = paras[j]
            if 'недропользователь' in pj:
                break
            mc = re.search(r'\(куратор\)\s*([А-ЯЁ][а-яё]+)', pj)
            if mc:
                curator = mc.group(1)
                break
        items.append(_split_item(t, mark, curator))
    return date_iso, date_dmy, items


def _split_item(text, mark, curator_from_doc=''):
    text = clean_text(re.sub(r'^\d+\.\s*', '', (text or '').replace('\xa0', ' ')))
    repeat = text.startswith('Повторное рассмотрение')
    m = re.match(r'(?:Повторное рассмотрение\s*)?«(.+)»\s*\(([^)]+)\)\s*,?\s*недропользователь\s+(.+)', text, re.S)
    if m:
        name, designer, rest = m.groups()
        name = clean_text(name)
        designer = clean_text(designer)
    else:
        name, designer, rest = clean_text(text), '', text
    designer = re.sub(r',\s*20\d{2}\s*г\.?\s*$', '', designer).strip()
    user = clean_text(re.split(r'\s*\(Кемеровская', rest)[0].strip())
    if user.endswith('»»'):
        user = user[:-1]
    curator = curator_from_doc or ''
    if not curator:
        mc = re.search(r'\)\s*([А-ЯЁ][а-яё]+)\s*$', text)
        if mc:
            curator = mc.group(1)
    return {
        'raw': text, 'repeat': repeat, 'name': name, 'designer': designer,
        'user': user, 'mark': clean_text(mark), 'curator': curator,
    }


# -------------------- Разбор текста сообщения через Kimi --------------------

def parse_text_via_kimi(text, kimi_fn):
    sys_prompt = (
        "Ты извлекаешь пункты повестки комиссии ЦКР-ТПИ Роснедр из пересланного текстового сообщения Telegram. "
        "Верни ТОЛЬКО JSON: {\"date\": \"YYYY-MM-DD или null\", \"items\": [...]}. "
        "Каждый элемент items — проект на рассмотрении: {\"name\": \"точное наименование проекта в кавычках если есть\", "
        "\"designer\": \"проектировщик\", \"user\": \"недропользователь\", \"region\": \"регион недропользователя\", "
        "\"mark\": \"отметка в повестке (пусто, если повестка будущая — тогда пиши 'рассмотрение по повестке')\", "
        "\"curator\": \"фамилия куратора или пусто\", \"repeat\": true/false (истина если явно указано повторное рассмотрение), "
        "\"kuzbass\": true/false (true ТОЛЬКО если недропользователь находится в Кемеровской области / Кузбассе)}. "
        "Не выдумывай проекты, даты и лицензии: бери строго из текста сообщения. Если в тексте несколько проектов — перечисли все кузбасские. "
        "Если дата заседания указана днями и месяцами — приведи к YYYY-MM-DD (год текущий 2026, если не указан иной). "
        "Если это не повестка ЦКР и проектов нет — верни пустой список items."
    )
    res = kimi_fn([
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": text[:12000]},
    ], expect_json=True)
    items = []
    date_iso = res.get('date') if isinstance(res, dict) else None
    date_dmy = iso_to_dmy(date_iso) if date_iso else None
    if date_dmy is None and isinstance(res, dict) and res.get('date'):
        date_iso, date_dmy = ru_date_to_iso_and_dmy(str(res['date']))

    for it in (res.get('items') or [] if isinstance(res, dict) else []):
        reg = (it.get('region') or '') + (' Кемеровская область' if it.get('kuzbass') else '')
        if not it.get('kuzbass') and 'кемеровск' not in reg.lower():
            continue
        name = (it.get('name') or '').strip()
        if not name:
            continue
        items.append({
            'raw': name, 'repeat': bool(it.get('repeat')), 'name': name,
            'designer': (it.get('designer') or '').strip(),
            'user': (it.get('user') or '').strip(),
            'mark': (it.get('mark') or 'рассмотрение по повестке').strip(),
            'curator': (it.get('curator') or '').strip(),
        })
    return date_iso, date_dmy, items


# -------------------- Работа с книгой --------------------

def validate_book(path):
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
        missing = REQUIRED_SHEETS - set(wb.sheetnames)
        if missing:
            return False, f"В книге не хватает листов: {', '.join(sorted(missing))}. Нужна основная книга «Свод добычи».", 0
        ws = wb['Проекты ЦКР 2026']
        count = sum(1 for row in ws.iter_rows(min_row=6, min_col=1, max_col=1, values_only=True) if row[0] is not None)
        wb.close()
        return True, "OK", count
    except Exception as e:
        return False, f"Не удалось прочитать файл Excel: {e}", 0


def _read_existing_projects(wb):
    wp = wb['Проекты ЦКР 2026']
    rows = []
    for r in range(6, wp.max_row + 1):
        num = wp.cell(r, 1).value
        if num is None and wp.cell(r, 7).value is None:
            continue
        try:
            num_int = int(num)
        except Exception:
            num_int = num
        j_dates = str(wp.cell(r, 10).value or '')
        full_text = f"{wp.cell(r, 7).value or ''} {wp.cell(r, 14).value or ''} {j_dates}"
        rows.append({
            'row': r, 'num': num_int,
            'B': wp.cell(r, 2).value, 'C': wp.cell(r, 3).value, 'D': wp.cell(r, 4).value, 'E': wp.cell(r, 5).value or '',
            'G': wp.cell(r, 7).value or '', 'H': wp.cell(r, 8).value or '',
            'I': wp.cell(r, 9).value or '', 'J': j_dates,
            'K': wp.cell(r, 11).value or '', 'L': wp.cell(r, 12).value or '',
            'licenses': extract_licenses(full_text),
            'norm_name': norm_name(wp.cell(r, 7).value or ''),
            'norm_user': norm_name(wp.cell(r, 9).value or ''),
        })
    return rows


def _find_svod_enterprise_rows(wb, user_name):
    """Точное сопоставление недропользователя с колонкой A листа «Свод 2026»."""
    ws = wb['Свод 2026']
    nu = norm_name(user_name)
    if not nu:
        return []
    out = []
    for r in range(7, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if not a:
            continue
        na = norm_name(str(a))
        # убрать ведущий номер группы «12 ...» если есть
        na_clean = re.sub(r'^\d+\s+', '', na).strip()
        if nu == na or nu == na_clean:
            out.append((r, str(a).strip(), str(ws.cell(r, 2).value or '').strip()))
    return out


def _sort_dates_str(dates_list):
    parsed, other = [], []
    for d in dates_list:
        try:
            parsed.append(datetime.strptime(d.strip(), '%d.%m.%Y'))
        except Exception:
            if d.strip():
                other.append(d.strip())
    parsed.sort()
    out = [d.strftime('%d.%m.%Y') for d in parsed]
    for o in other:
        if o not in out:
            out.append(o)
    return ', '.join(out)


def _doc_kind(name):
    nl = (name or '').lower()
    if 'консервац' in nl:
        return 'Консервация'
    if 'ликвидац' in nl:
        return 'Ликвидация'
    if 'техсхем' in nl or 'технологическ' in nl and 'схем' in nl or 'обогатительн' in nl:
        return 'Техсхема ОФ'
    return 'Разработка'


def build_plan(book_path, date_iso, date_dmy, source_desc, items):
    if not date_dmy:
        # дата не указана в тексте — предупредим, но дату ставить текущую без подтверждения нельзя: берём из шапки/текста позже
        raise ValueError("Не удалось определить дату заседания ЦКР. Пришлите повестку файлом .docx или текстом, где указана дата заседания.")
    wb = openpyxl.load_workbook(book_path, data_only=False)
    ex = _read_existing_projects(wb)
    known_agenda_dates = set()
    for x in ex:
        for d in str(x['J'] or '').split(','):
            if d.strip():
                known_agenda_dates.add(d.strip())
    ws_svod = wb['Свод 2026']
    svod_map = {}
    cur_hold = ''
    for r in range(7, ws_svod.max_row + 1):
        a_val = ws_svod.cell(r, 1).value
        if not a_val:
            continue
        s_a = clean_text(a_val)
        if re.match(r'^\d+\.\s', s_a):
            cur_hold = re.sub(r'^\d+\.\s*', '', s_a).strip()
            continue  # строка-холдинг, не предприятие
        na_raw = norm_name(s_a)
        na_clean = re.sub(r'^\d+\s+', '', na_raw).strip()
        svod_map.setdefault(na_raw, []).append((r, s_a, cur_hold))
        if na_clean != na_raw:
            svod_map.setdefault(na_clean, []).append((r, s_a, cur_hold))
    wb.close()

    max_num = max([int(x['num']) for x in ex if isinstance(x['num'], int)] + [0])
    merges, new_items, skipped_dup, ambiguous = [], [], [], []
    merges_meta = {}
    next_num = max_num
    bez_remove = []

    for it in items:
        name_l = extract_licenses(it['name'] + ' ' + it['raw'])
        nu = norm_name(it['user'])
        nn = norm_name(it['name'])

        lic_matches = [x for x in ex if name_l and (x['licenses'] & name_l)]
        merge_target = None
        if len(lic_matches) == 1:
            merge_target = lic_matches[0]
        elif len(lic_matches) > 1:
            ambiguous.append((it, f"лицензия совпала с несколькими строками: №{', '.join(str(m['num']) for m in lic_matches)}"))
            continue

        if merge_target is None:
            name_cands = [x for x in ex if nn and x['norm_name'] == nn and (not nu or x['norm_user'] == nu)]
            if len(name_cands) == 1:
                merge_target = name_cands[0]
            elif len(name_cands) > 1:
                ambiguous.append((it, f"одинаковое название в нескольких строках: №{', '.join(str(m['num']) for m in name_cands)}"))
                continue
            elif it.get('repeat'):
                close = [x for x in ex if nu and x['norm_user'] == nu and difflib.SequenceMatcher(None, nn, x['norm_name']).ratio() >= 0.6]
                if close:
                    c = close[0]
                    ambiguous.append((it, f"похоже на повтор строки №{c['num']} «{c['G'][:55]}», но название изменилось — автоматически НЕ сливаю"))
                    continue

        if merge_target is not None:
            row_key = merge_target['row']
            prev_m = merges_meta.get(row_key)
            all_dates = prev_m['J'] if prev_m else merge_target['J']
            dlist = [d.strip() for d in all_dates.split(',') if d.strip()]
            if date_dmy in dlist:
                skipped_dup.append(f"{it['name'][:65]} — дата {date_dmy} уже есть в строке №{merge_target['num']}")
                continue
            dlist.append(date_dmy)
            new_j = _sort_dates_str(dlist)
            note_add = None
            des_new = (it.get('designer') or '').strip()
            old_des = (merge_target['H'] or '').strip()
            if des_new and old_des and des_new.lower() != old_des.lower() and des_new.lower() not in old_des.lower():
                note_add = f" В повестке {date_dmy} проектировщик {des_new} (ранее {old_des})."
            if prev_m:
                prev_m['J'] = new_j
                prev_m['L'] = it.get('mark') or prev_m['L']
                if note_add:
                    prev_m['note_add'] = (prev_m.get('note_add') or '') + note_add
            else:
                m_obj = {
                    'num': merge_target['num'], 'J': new_j, 'L': it.get('mark') or '',
                    'note_add': note_add, 'title': it['name'][:65], 'C': merge_target['C'], 'D': merge_target['D'], 'E': merge_target['E'],
                }
                merges_meta[row_key] = m_obj
                merges.append(m_obj)
            if merge_target['D'] == 'точно' and merge_target['C']:
                bez_remove.append(str(merge_target['C']).strip())
            continue

        # Новый проект — проверка дубликата по имени+дате
        already_by_name = [x for x in ex if nn and x['norm_name'] == nn and (not nu or x['norm_user'] == nu)]
        dup = next((x for x in already_by_name if date_dmy in [d.strip() for d in x['J'].split(',')]), None)
        if dup:
            skipped_dup.append(f"{it['name'][:65]} — дата {date_dmy} уже есть в строке №{dup['num']}")
            continue

        prior_exact = next((x for x in ex if x['D'] == 'точно' and nu and x['norm_user'] == nu and x['C']), None)
        hold_B, ent_C, match_D = None, None, None
        if prior_exact:
            hold_B = re.sub(r'^\d+\.\s*', '', str(prior_exact['B'] or '')).strip()
            ent_C, match_D = prior_exact['C'], 'точно'
        else:
            cands = svod_map.get(norm_name(it['user']), [])
            if len(cands) == 1:
                ent_C = cands[0][1]
                hold_B = cands[0][2]
                match_D = 'точно'

        doc_kind = _doc_kind(it['name'])
        next_num += 1
        new_item = {
            'num': next_num, 'B': hold_B, 'C': ent_C, 'D': match_D, 'E': doc_kind,
            'F': F_BY_KIND.get(doc_kind, 'уточнить по материалам проекта'),
            'G': it['name'], 'H': it.get('designer') or '', 'I': it.get('user') or '',
            'J': date_dmy, 'K': 'да' if it.get('repeat') else 'нет',
            'L': it.get('mark') or '', 'M': it.get('curator') or '',
            'N': None if match_D == 'точно' else 'Привязку к предприятию в своде уточнить.',
        }
        if match_D != 'точно':
            new_item['D'] = 'уточнить'
            new_item['C'] = ent_C or it.get('user') or ''
        else:
            bez_remove.append(str(ent_C).strip())
        new_items.append(new_item)

    agenda_is_new = date_dmy not in known_agenda_dates

    plan = {
        'date_iso': date_iso, 'date_dmy': date_dmy, 'source_desc': source_desc,
        'agenda_is_new': agenda_is_new, 'total_items': len(items),
        'merges': merges, 'new_items': new_items,
        'skipped_dup': skipped_dup, 'ambiguous': ambiguous,
        'bez_remove': sorted(set(bez_remove)),
    }
    return plan, format_plan_preview(plan)


def format_plan_preview(plan):
    lines = [
        f"Повестка от {plan['date_dmy']} — предпросмотр (в книге пока НИЧЕГО не менялось).",
        f"Кузбасских пунктов разобрано: {plan['total_items']}",
        f"Будет добавлено новых строк: {len(plan['new_items'])}",
        f"Будет объединено с существующими (повторные): {len(plan['merges'])}",
    ]
    if plan['merges']:
        lines.append("\nПовторные — объединяю даты в одну строку:")
        for m in plan['merges']:
            lines.append(f"• №{m['num']}: {m['title']}\n   все даты: {m['J']}")
    if plan['new_items']:
        lines.append("\nНовые проекты:")
        for n in plan['new_items'][:15]:
            flag = "точно" if n['D'] == 'точно' else "⚠️ уточнить"
            lines.append(f"• №{n['num']} [{flag}] {n['G'][:75]}\n   привязка: {n['C'] or '—'} ({n['D']})")
        if len(plan['new_items']) > 15:
            lines.append(f"… и ещё {len(plan['new_items']) - 15} новых строк.")
    if plan['skipped_dup']:
        lines.append("\nУже учтены ранее (дубли даты — пропускаю):")
        lines.extend(f"• {s}" for s in plan['skipped_dup'][:10])
    if plan['ambiguous']:
        lines.append("\n⚠️ НЕ вношу автоматически — нужно ваше решение (не угадываю):")
        for it, why in plan['ambiguous']:
            lines.append(f"• {it['name'][:75]}\n   причина: {why}")
        lines.append("Сомнительные пункты после обновления можно разобрать со мной здесь в Kimi по готовому файлу.")
    if plan['bez_remove']:
        lines.append(f"\nИз листа «Без проектов 2026» будут исключены (только точные совпадения): {len(plan['bez_remove'])}")
    lines.append("\nНажмите «✅ Внести в свод» для записи в книгу на сервере. После записи бот пришлёт обновлённый файл .xlsx.")
    return "\n".join(lines)


_LO_FORCE_RECALC_XCU = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
    ' <item oor:path="/org.openoffice.Office.Calc/Formula/Load">'
    '<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop>'
    '</item>\n</oor:items>\n'
)


def _count_formulas(path):
    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    cnt, refs = 0, 0
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str) and v.startswith('='):
                    cnt += 1
                    if '#REF!' in v:
                        refs += 1
    wb.close()
    return cnt, refs


def update_x_text(cur, add_dict):
    """Добавляет даты дд.мм в нужные разделы строки X формата «ЦКР 2026 — вид: даты; вид2: даты»."""
    buckets, order_seen = {}, []
    body = cur
    if cur.startswith('ЦКР 2026 — '):
        body = cur[len('ЦКР 2026 — '):]
    elif cur.startswith('ЦКР 2026:'):
        body = ''
    for part in [p.strip() for p in body.split(';') if p.strip()]:
        if ':' in part:
            k, vals = part.split(':', 1)
            k = k.strip()
            if k not in buckets:
                buckets[k] = []
                order_seen.append(k)
            for d in vals.split(','):
                d = d.strip()
                if d and d not in buckets[k]:
                    buckets[k].append(d)
    for k, dset in add_dict.items():
        if k not in buckets:
            buckets[k] = []
            order_seen.append(k)
        for d in dset:
            if d not in buckets[k]:
                buckets[k].append(d)
    labels = [k for k in X_LABEL_ORDER if k in buckets] + [k for k in order_seen if k not in X_LABEL_ORDER]
    out_parts = []
    for k in labels:
        ds = [d for d in buckets[k] if re.match(r'^\d{2}\.\d{2}$', d)]
        ds.sort(key=lambda d: (int(d[3:]), int(d[:2])))
        if ds:
            out_parts.append(f"{k}: {', '.join(ds)}")
    return 'ЦКР 2026 — ' + '; '.join(out_parts) if out_parts else cur


def recalc_with_libreoffice(path):
    lo_bin = shutil.which('soffice') or shutil.which('libreoffice')
    if not lo_bin:
        return False, 'LibreOffice не найден — откройте файл в Excel и пересохраните.'
    try:
        f_before, _ = _count_formulas(path)
        tmpdir = tempfile.mkdtemp(prefix='svd_recalc_')
        profile = tempfile.mkdtemp(prefix='svd_profile_')
        user_dir = os.path.join(profile, 'user')
        os.makedirs(user_dir, exist_ok=True)
        with open(os.path.join(user_dir, 'registrymodifications.xcu'), 'w', encoding='utf-8') as f:
            f.write(_LO_FORCE_RECALC_XCU)
        try:
            from pathlib import Path
            subprocess.run([
                lo_bin, '--headless', '--calc',
                f'-env:UserInstallation={Path(profile).resolve().as_uri()}',
                '--convert-to', 'xlsx', '--outdir', tmpdir, os.path.abspath(path),
            ], check=True, capture_output=True, timeout=120)
            conv = glob.glob(os.path.join(tmpdir, '*.xlsx'))
            if not conv:
                return False, 'LibreOffice не выдал файл после пересчёта.'
            f_after, refs_after = _count_formulas(conv[0])
            if f_after < int(f_before * 0.95) or refs_after > 0:
                return False, f'Проверка формул не прошла (было {f_before}, стало {f_after}, #REF!: {refs_after}).'
            shutil.copyfile(conv[0], path)
            return True, 'формулы пересчитаны и проверены'
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
            shutil.rmtree(profile, ignore_errors=True)
    except Exception as e:
        return False, f'Пересчёт LibreOffice не удался: {str(e)[:150]}'


def build_reestr_bytes(master_path, out_dir):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'build_reestr.py')
    out_file = os.path.join(out_dir, 'reestr_build_tmp.xlsx')
    today_str = datetime.now().strftime('%d.%m.%Y')
    r = subprocess.run(
        [sys.executable, script, master_path, out_file, '--date', today_str],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0 or not os.path.exists(out_file):
        raise RuntimeError(f'Сборка реестра не удалась: {(r.stderr or r.stdout)[-250:]}')
    with open(out_file, 'rb') as f:
        b = f.read()
    os.remove(out_file)
    return b


def apply_plan(master_path, plan):
    """Вносит план в книгу на сервере с бэкапом. Возвращает (bytes книги, текст итога)."""
    backup_dir = os.path.join(os.path.dirname(master_path), 'svod_backups')
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    bak_path = os.path.join(backup_dir, f'svod_{stamp}.xlsx')
    shutil.copy2(master_path, bak_path)

    wb = openpyxl.load_workbook(master_path, data_only=False)
    wp = wb['Проекты ЦКР 2026']

    # Маппинг номера A -> строка (защита от смещения строк)
    row_by_num = {}
    for r in range(6, wp.max_row + 1):
        v = wp.cell(r, 1).value
        try:
            row_by_num[int(v)] = r
        except Exception:
            pass

    for m in plan['merges']:
        r = row_by_num.get(int(m['num']))
        if not r:
            continue
        # пишем только J (10), K (11), L (12), примечание N (14); O/P (15,16) НЕ трогаем
        wp.cell(r, 10).value = m['J']
        wp.cell(r, 11).value = 'да'
        wp.cell(r, 12).value = m['L']
        if m.get('note_add'):
            old = wp.cell(r, 14).value
            wp.cell(r, 14).value = (str(old).rstrip() + m['note_add']) if old else m['note_add'].strip()

    # Максимальный номер в A на момент записи
    max_a = max([int(v) for v in [wp.cell(r, 1).value for r in range(6, wp.max_row + 1)] if isinstance(v, (int, float))] + [0])
    last_r = max(r for r in range(6, wp.max_row + 1) if wp.cell(r, 1).value is not None or wp.cell(r, 7).value is not None)

    orig_max_row = wp.max_row
    for i, n in enumerate(plan['new_items'], start=1):
        last_r += 1
        tpl = next((rr for rr in range(6, orig_max_row + 1) if wp.cell(rr, 4).value == n['D']), None)
        if tpl is None:
            tpl = TPL_ROWS.get(n['D'], 6)
            if tpl > wp.max_row:
                tpl = 6
        for c in range(1, 17):
            wp.cell(last_r, c)._style = copy.copy(wp.cell(tpl, c)._style)
            # Колонки O (15) и P (16) — пометки пользователя, на новых строках оставляем пустыми
            if c in (15, 16):
                wp.cell(last_r, c).value = None
        vals = [n['num'], n['B'], n['C'], n['D'], n['E'], n['F'], n['G'], n['H'],
                n['I'], n['J'], n['K'], n['L'], n['M'], n['N']]
        for c, v in enumerate(vals, start=1):
            if v is not None:
                wp.cell(last_r, c).value = v

    # Колонка X на «Свод 2026» — дописываем только новую дату в нужный вид работ
    ws = wb['Свод 2026']
    ent_add = {}
    d_short = plan['date_dmy'][:5]
    for m in plan['merges']:
        if m.get('D') == 'точно' and m.get('C'):
            kl = X_KIND_LABEL.get(m.get('E'), 'разработка')
            ent_add.setdefault(m['C'], {}).setdefault(kl, set()).add(d_short)
    for n in plan['new_items']:
        if n.get('D') == 'точно' and n.get('C'):
            kl = X_KIND_LABEL.get(n.get('E'), 'разработка')
            ent_add.setdefault(n['C'], {}).setdefault(kl, set()).add(d_short)

    for r in range(7, ws.max_row + 1):
        a_val = ws.cell(r, 1).value
        if not a_val or re.match(r'^\d+\.\s', str(a_val).strip()):
            continue
        a_clean = clean_text(a_val)
        for ent_name, kdict in ent_add.items():
            if a_clean.lower() == clean_text(ent_name).lower():
                cur = str(ws.cell(r, 24).value or '').strip()
                ws.cell(r, 24).value = update_x_text(cur, kdict)

    # A2 листа «Проекты ЦКР 2026»
    a2 = str(wp.cell(2, 1).value or '')
    written_cnt = len(plan['merges']) + len(plan['new_items'])
    if a2 and written_cnt:
        if plan['agenda_is_new']:
            a2 = re.sub(r'(\d+) повесток, (\d+) пункт(?:ов)?',
                        lambda m: f"{int(m.group(1)) + 1} повесток, {int(m.group(2)) + written_cnt} пунктов", a2, count=1)
            a2 = re.sub(r'по \d{2}\.\d{2}\.\d{4}', f"по {plan['date_dmy']}", a2, count=1)
        wp.cell(2, 1).value = a2

    # Лист «Без проектов 2026» — по механике скилла apply_month.py
    wbz = wb['Без проектов 2026']
    if plan['bez_remove']:
        names = {x.lower() for x in plan['bez_remove']}
        to_del = [r for r in range(5, wbz.max_row + 1)
                  if str(wbz.cell(r, 3).value or '').strip().lower() in names]
        for r in sorted(to_del, reverse=True):
            wbz.delete_rows(r)
    svod_o = {}
    for r in range(7, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if a:
            svod_o[str(a).strip().lower()] = ws.cell(r, 15).value
    i = 0
    for r in range(5, wbz.max_row + 1):
        if wbz.cell(r, 1).value is None and wbz.cell(r, 3).value is None:
            continue
        i += 1
        wbz.cell(r, 1).value = i
        key = str(wbz.cell(r, 3).value or '').strip().lower()
        if key in svod_o and isinstance(svod_o[key], (int, float)):
            wbz.cell(r, 5).value = svod_o[key]

    # Журнал на листе «Пояснения»
    wt = wb['Пояснения']
    nonempty = [r for r in range(1, wt.max_row + 1) if wt.cell(r, 1).value]
    log = [
        f"Сегодня ({datetime.now().strftime('%d.%m.%Y')}) — внесена повестка ЦКР от {plan['date_dmy']} (через Telegram-бота). Источники: {plan['source_desc']}.",
        f"• Новых проектов: {len(plan['new_items'])} (№{', '.join(str(n['num']) for n in plan['new_items'][:15])}); повторных объединено: {len(plan['merges'])} (№{', '.join(str(m['num']) for m in plan['merges'][:15])}); «уточнить» привязок: {sum(1 for n in plan['new_items'] if n['D'] != 'точно')}.",
    ]
    if plan['ambiguous']:
        log.append(f"• Не внесены автоматически (нужно решение пользователя): {len(plan['ambiguous'])} пункт(ов) — см. переписку с ботом.")
    if log:
        if nonempty:
            last = max(nonempty)
            base = wt.cell(last, 1)
        else:
            last, base = 0, wt.cell(1, 1)
        for k, text in enumerate(log, start=1):
            cell = wt.cell(last + k, 1)
            cell.value = text
            if base is not None:
                cell._style = copy.copy(base._style)

    try:
        wb.calculation.calcMode = 'auto'
    except Exception:
        pass
    tmp_out = master_path + '.tmp.xlsx'
    wb.save(tmp_out)
    wb.close()

    recalc_ok, recalc_note = recalc_with_libreoffice(tmp_out)
    os.replace(tmp_out, master_path)

    reestr_bytes = None
    try:
        reestr_bytes = build_reestr_bytes(master_path, backup_dir)
    except Exception as e:
        recalc_note += f' | Ошибка сборки реестра: {str(e)[:120]}'

    with open(master_path, 'rb') as f:
        data = f.read()

    summary = (
        f"✅ Повестка от {plan['date_dmy']} внесена в рабочую копию свода на сервере.\n"
        f"• Новых проектов: {len(plan['new_items'])} (из них с привязкой «уточнить»: {sum(1 for n in plan['new_items'] if n['D'] != 'точно')})\n"
        f"• Повторных объединено: {len(plan['merges'])}"
        + (f"\n• Пропущено дублей даты: {len(plan['skipped_dup'])}" if plan['skipped_dup'] else "")
        + (f"\n• Не внесено автоматически (сомнительные): {len(plan['ambiguous'])} — разберите со мной в Kimi при необходимости." if plan['ambiguous'] else "")
        + f"\n• Пересчёт и реестр: {recalc_note}"
        + "\n\nСейчас пришлю два файла: 1) обновлённый «Свод добычи» и 2) пересобранный «Реестр проектов ЦКР». Перед изменением сохранена резервная копия."
    )
    return data, reestr_bytes, summary
