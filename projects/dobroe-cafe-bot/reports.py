"""Offline validation and Excel persistence for the daily reporting bot."""
from datetime import datetime
import os
from pathlib import Path
import tempfile

import pandas as pd


def normalize(value):
    phone = str(value).strip().replace(' ', '').removeprefix('+')
    if len(phone) == 11 and phone[0] in '78':
        phone = phone[1:]
    if len(phone) != 10 or not phone.isascii() or not phone.isdigit():
        raise ValueError('Неверный формат телефона')
    return '+7' + phone


def read_users(path):
    frame = pd.read_excel(path, dtype=str, keep_default_na=False)
    frame['phone_number'] = frame['phone_number'].map(normalize)
    if frame['phone_number'].duplicated().any():
        raise ValueError('Повторяющийся номер в справочнике')
    return frame


def read_reports(path):
    if not Path(path).exists():
        return pd.DataFrame(columns=['date', 'time', 'phone_number', 'last_name',
                                     'first_name', 'middle_name', 'kindergarten_number',
                                     'yasli_count', 'sad_count'])
    return pd.read_excel(path, dtype={'phone_number': str, 'date': str, 'kindergarten_number': str},
                         keep_default_na=False)


def record(path, employee, nursery, preschool, *, update=False, now=None):
    if any(type(n) is not int or not 0 <= n <= 1000 for n in (nursery, preschool)):
        raise ValueError('Введите целые значения от 0 до 1000')
    now = now or datetime.now()
    day = now.date().isoformat()
    phone = normalize(employee['phone_number'])
    reports = read_reports(path)
    match = (reports['date'] == day) & (reports['phone_number'] == phone)
    if match.any() and not update:
        raise ValueError('Отчёт за сегодня уже есть. Используйте /change_info.')
    if update and not match.any():
        raise ValueError('Нет отчёта за сегодня. Используйте /send_info.')
    row = dict(date=day, time=now.strftime('%H:%M:%S'), phone_number=phone,
               yasli_count=nursery, sad_count=preschool)
    for key in ('last_name', 'first_name', 'middle_name', 'kindergarten_number'):
        value = str(employee[key])
        if value.lstrip().startswith(('=', '+', '-', '@')):
            raise ValueError('Проверьте данные в справочнике')
        row[key] = value
    index = reports.index[match][0] if update else len(reports)
    reports.loc[index] = row
    with tempfile.NamedTemporaryFile(dir=Path(path).parent, suffix='.xlsx', delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        reports.to_excel(tmp_path, index=False)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return row
