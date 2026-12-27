#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка «Реестра проектов ЦКР» из листа «Проекты ЦКР 2026» рабочей книги.

Листы реестра:
1. «Реестр по предприятиям» — по каждому предприятию последний проект года
   (по дате, при равенстве — разработка важнее), статус по отметке последней
   повестки, навигация «что смотреть», остальные проекты предприятия.
2. «Без проектов 2026» — предприятия свода без рассмотренных проектов.
3. «Проекты вне свода» — недропользователи, отсутствующие в своде.

Использование:
    python3 build_reestr.py КНИГА.xlsx РЕЕСТР.xlsx [--date 18.12.2026]
"""
import argparse
import re
from collections import defaultdict
from datetime import date as _date

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

E_PR = {'Разработка': 4, 'Консервация': 3, 'Ликвидация': 2, 'Техсхема ОФ': 1}


def parse_dates(j):
    return [(int(m.group(3)), int(m.group(2)), int(m.group(1)), m.group(0))
            for m in re.finditer(r'(\d{2})\.(\d{2})\.(\d{4})', str(j))]


def status_of(l):
    if not l:
        return '—', 'grey'
    s = str(l).lower()
    if 'не поступил' in s:
        return 'исправленный не поступил (30 р. дн.)', 'red'
    if 'изменений в лицензию' in s:
        return 'ждёт изменения лицензии', 'amber'
    if 'устранения замечаний' in s:
        return 'ждёт устранения замечаний', 'amber'
    if 'не поступали' in s:
        return 'без замечаний', 'green'
    return '—', 'grey'


def navi(e, st):
    if e == 'Техсхема ОФ':
        return 'Справочно — на добычу и Квскр не влияет'
    if e == 'Консервация':
        return 'Смотреть сроки консервации — добыча 2027 г. не планируется / снижение'
    if e == 'Ликвидация':
        return 'Смотреть сроки ликвидации — добыча не планируется'
    if st == 'без замечаний':
        return 'Смотреть этот проект — замечаний нет'
    if st == 'исправленный не поступил (30 р. дн.)':
        return 'Доработка не поступила — запрашивать актуальную редакцию'
    if st.startswith('ждёт'):
        return 'Редакция с замечаниями — смотреть с оговорками или ждать новую версию'
    return 'Смотреть этот проект'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('dst')
    ap.add_argument('--date', default=_date.today().strftime('%d.%m.%Y'))
    args = ap.parse_args()

    wb = openpyxl.load_workbook(args.src, data_only=True)
    wp = wb['Проекты ЦКР 2026']
    ws = wb['Свод 2026']

    # порядок холдингов как в своде
    holding_order = []
    for r in range(7, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if a and re.match(r'^\d+\.\s', str(a)):
            holding_order.append(re.sub(r'^\d+\.\s*', '', str(a)).strip())

    # читаем проекты (динамически, до первой пустой строки №)
    projects = []
    for r in range(6, wp.max_row + 1):
        n = wp.cell(r, 1).value
        if n is None:
            continue
        rec = dict(num=n, hold=str(wp.cell(r, 2).value or '—'), ent=str(wp.cell(r, 3).value or ''),
                   match=str(wp.cell(r, 4).value or ''), kind=str(wp.cell(r, 5).value or ''),
                   name=str(wp.cell(r, 7).value or ''), designer=str(wp.cell(r, 8).value or ''),
                   user=str(wp.cell(r, 9).value or ''), dates=str(wp.cell(r, 10).value or ''),
                   repeat=str(wp.cell(r, 11).value or ''), mark=str(wp.cell(r, 12).value or ''),
                   note=str(wp.cell(r, 14).value or ''))
        d = parse_dates(rec['dates'])
        rec['last'] = max(d)[3] if d else ''
        rec['last_key'] = max(d)[:3] if d else (0, 0, 0)
        projects.append(rec)

    by_hold_ent = defaultdict(list)
    outside = []
    for p in projects:
        if p['match'] == 'нет в своде' or p['hold'] == '—':
            outside.append(p)
        else:
            by_hold_ent[(p['hold'], p['ent'])].append(p)

    def hold_key(h):
        return holding_order.index(h) if h in holding_order else 999

    out = openpyxl.Workbook()
    wsr = out.active
    wsr.title = 'Реестр по предприятиям'
    wsr.sheet_view.showGridLines = False

    F_TITLE = Font(name='Arial', size=14, bold=True)
    F_NOTE = Font(name='Arial', size=9, italic=True, color='595959')
    F_HDR = Font(name='Arial', size=9, bold=True, color='FFFFFF')
    F_HOLD = Font(name='Arial', size=10, bold=True, color='FFFFFF')
    F_TXT = Font(name='Arial', size=10)
    F_BOLD = Font(name='Arial', size=10, bold=True)
    FILL_HDR = PatternFill('solid', fgColor='44546A')
    FILL_HOLD = PatternFill('solid', fgColor='8496B0')
    FILL_GREEN = PatternFill('solid', fgColor='E2EFDA')
    FILL_AMBER = PatternFill('solid', fgColor='FFF2CC')
    FILL_RED = PatternFill('solid', fgColor='FCE4D6')
    FILL_GREY = PatternFill('solid', fgColor='EDEDED')
    FILL_ENT = PatternFill('solid', fgColor='D9E2F3')
    THIN = Border(*[Side(style='hair', color='BFBFBF')] * 4)
    WRAP = Alignment(vertical='top', wrap_text=True)
    CENTER = Alignment(horizontal='center', vertical='top', wrap_text=True)
    TONE = {'green': FILL_GREEN, 'amber': FILL_AMBER, 'red': FILL_RED}

    import os
    book_name = os.path.basename(args.src)
    HEADERS = ['№', 'Предприятие', 'Сопоставление', 'Вид документа', 'Последний проект (наименование)',
               'Проектировщик', 'Последняя дата', 'Повторное', 'Статус по последней повестке',
               'Что смотреть / брать для свода', 'Всего проектов в 2026',
               'Другие проекты предприятия (дата — название)', 'Примечание']
    WIDTHS = [4, 30, 12, 12, 55, 20, 11, 10, 20, 34, 9, 45, 35]

    wsr.cell(1, 1, 'Реестр актуальных проектов ЦКР-ТПИ Роснедр по предприятиям Кузбасса — 2026 г.').font = F_TITLE
    wsr.merge_cells(start_row=1, start_column=1, end_row=1, end_column=13)
    wsr.cell(2, 1, f'Источник: лист «Проекты ЦКР 2026» книги «{book_name}» '
                   f'({len(projects)} проектов с учётом объединения повторных). '
                   f'Дата сборки: {args.date}.').font = F_NOTE
    wsr.merge_cells(start_row=2, start_column=1, end_row=2, end_column=13)
    wsr.cell(3, 1, 'По каждому предприятию показан последний рассмотренный проект; если проектов несколько, '
                   'остальные — в колонке «Другие проекты». При равной дате первым показан проект разработки.').font = F_NOTE
    wsr.merge_cells(start_row=3, start_column=1, end_row=3, end_column=13)

    row = 5
    for c, (h, w) in enumerate(zip(HEADERS, WIDTHS), start=1):
        cell = wsr.cell(row, c, h)
        cell.font, cell.fill, cell.alignment, cell.border = F_HDR, FILL_HDR, CENTER, THIN
        wsr.column_dimensions[get_column_letter(c)].width = w
    wsr.row_dimensions[row].height = 30
    row += 1

    i = 0
    holds = sorted({k[0] for k in by_hold_ent}, key=hold_key)
    for hold in holds:
        cell = wsr.cell(row, 1, hold)
        wsr.merge_cells(start_row=row, start_column=1, end_row=row, end_column=13)
        cell.font = F_HOLD
        cell.alignment = Alignment(vertical='center')
        for c in range(1, 14):
            wsr.cell(row, c).fill = FILL_HOLD
            wsr.cell(row, c).border = THIN
        row += 1
        ents = sorted([k[1] for k in by_hold_ent if k[0] == hold], key=str.lower)
        for ent in ents:
            plist = by_hold_ent[(hold, ent)]
            plist_sorted = sorted(plist, key=lambda p: (p['last_key'], E_PR.get(p['kind'], 0), p['num']))
            last = plist_sorted[-1]
            others = plist_sorted[:-1][::-1]
            st, tone = status_of(last['mark'])
            i += 1
            others_txt = '\n'.join(f"{o['last']}: {o['name'][:90]}{'…' if len(o['name']) > 90 else ''}"
                                   for o in others)
            vals = [i, ent, last['match'], last['kind'], last['name'], last['designer'], last['last'],
                    last['repeat'], st, navi(last['kind'], st), len(plist), others_txt,
                    last['note'] if last['note'] != 'None' else '']
            for c, v in enumerate(vals, start=1):
                cell = wsr.cell(row, c, v if v != '' else None)
                cell.font = F_BOLD if c == 2 else F_TXT
                cell.border = THIN
                cell.alignment = CENTER if c in (1, 3, 7, 8, 11) else WRAP
                if c == 2:
                    cell.fill = FILL_ENT
            wsr.cell(row, 9).fill = TONE.get(tone, FILL_GREY)
            row += 1
    wsr.freeze_panes = 'A6'

    # ---- лист 2: без проектов ----
    wbz = wb['Без проектов 2026']
    wz = out.create_sheet('Без проектов 2026')
    wz.sheet_view.showGridLines = False
    wz.cell(1, 1, 'Предприятия свода, проекты которых в 2026 г. на ЦКР-ТПИ не рассматривались').font = F_TITLE
    wz.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    wz.cell(2, 1, 'Проекты согласованы ранее: данные о добыче и Квскр на 2027 г. брать из ранее согласованных '
                  'техпроектов либо запрашивать новый проект.').font = F_NOTE
    wz.merge_cells(start_row=2, start_column=1, end_row=2, end_column=8)
    fact_hdr = str(wbz.cell(4, 5).value or 'Факт 2026, тыс. т')
    H2 = ['№', 'Компания / холдинг', 'Предприятие', 'Способ добычи', fact_hdr,
          'ПРГР 2026, тыс. т', 'Что смотреть', 'Примечание']
    W2 = [4, 30, 40, 12, 14, 12, 40, 40]
    row2 = 4
    for c, (h, w) in enumerate(zip(H2, W2), start=1):
        cell = wz.cell(row2, c, h)
        cell.font, cell.fill, cell.alignment, cell.border = F_HDR, FILL_HDR, CENTER, THIN
        wz.column_dimensions[get_column_letter(c)].width = w
    wz.row_dimensions[row2].height = 30
    row2 += 1
    cnt_bez = 0
    for r in range(5, wbz.max_row + 1):
        if wbz.cell(r, 1).value is None and wbz.cell(r, 3).value is None:
            continue
        vals = [wbz.cell(r, 1).value, wbz.cell(r, 2).value, wbz.cell(r, 3).value, wbz.cell(r, 4).value,
                wbz.cell(r, 5).value, wbz.cell(r, 6).value,
                'Ранее согласованный техпроект (в 2026 г. на ЦКР не рассматривался)',
                wbz.cell(r, 8).value]
        cnt_bez += 1
        for c, v in enumerate(vals, start=1):
            cell = wz.cell(row2, c, v)
            cell.font = F_BOLD if c == 3 else F_TXT
            cell.border = THIN
            cell.alignment = CENTER if c in (1, 4, 5, 6) else WRAP
            if c == 3:
                cell.fill = FILL_ENT
            if c == 5:
                cell.number_format = '#,##0.0'
        row2 += 1
    wz.freeze_panes = 'A5'

    # ---- лист 3: проекты вне свода ----
    wo = out.create_sheet('Проекты вне свода')
    wo.sheet_view.showGridLines = False
    wo.cell(1, 1, 'Проекты 2026 г., недропользователи которых отсутствуют в своде добычи').font = F_TITLE
    wo.merge_cells(start_row=1, start_column=1, end_row=1, end_column=9)
    H3 = ['№', 'Недропользователь', 'Вид документа', 'Наименование проекта', 'Проектировщик',
          'Даты рассмотрения', 'Статус по последней повестке', 'Что смотреть', 'Примечание']
    W3 = [4, 25, 12, 60, 22, 18, 22, 30, 35]
    row3 = 3
    for c, (h, w) in enumerate(zip(H3, W3), start=1):
        cell = wo.cell(row3, c, h)
        cell.font, cell.fill, cell.alignment, cell.border = F_HDR, FILL_HDR, CENTER, THIN
        wo.column_dimensions[get_column_letter(c)].width = w
    wo.row_dimensions[row3].height = 30
    row3 += 1
    for p in sorted(outside, key=lambda p: p['num']):
        st, tone = status_of(p['mark'])
        vals = [p['num'], p['user'], p['kind'], p['name'], p['designer'], p['dates'], st,
                navi(p['kind'], st), p['note'] if p['note'] != 'None' else '']
        for c, v in enumerate(vals, start=1):
            cell = wo.cell(row3, c, v if v != '' else None)
            cell.font = F_BOLD if c == 2 else F_TXT
            cell.border = THIN
            cell.alignment = CENTER if c in (1, 3) else WRAP
            if c == 2:
                cell.fill = FILL_ENT
        wo.cell(row3, 7).fill = TONE.get(tone, FILL_GREY)
        row3 += 1
    wo.freeze_panes = 'A4'

    out.save(args.dst)
    print('saved:', args.dst)
    print(f'предприятий в реестре: {i} | без проектов: {cnt_bez} | вне свода: {len(outside)}')


if __name__ == '__main__':
    main()
