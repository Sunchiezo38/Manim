#!/usr/bin/env python3
"""Create a private env file interactively. Secret values never enter shell history."""
import argparse
import getpass
import os
from pathlib import Path
import re
import secrets
import sys

from bot import DEFAULT_MODEL, Transport, ApiError


def configure(path):
    if path.exists():
        raise ValueError('Файл уже существует. Изменяй его редактором; установщик его не перезапишет.')
    if not sys.stdin.isatty():
        raise ValueError('Запусти настройку в интерактивном терминале.')
    print('Токены вводятся скрыто. Они останутся только в указанном файле сервера.')
    token = getpass.getpass('Токен НОВОГО Telegram-бота из @BotFather: ').strip()
    key = getpass.getpass('NanoGPT API key с разрешённой оплатой с баланса: ').strip()
    if not re.fullmatch(r'\d{5,}:[A-Za-z0-9_-]{20,}', token):
        raise ValueError('Неверный формат Telegram token.')
    if len(key) < 10 or not re.fullmatch(r'[A-Za-z0-9_.\-]+', key):
        raise ValueError('Неверный формат NanoGPT key.')
    http = Transport()
    root = f'https://api.telegram.org/bot{token}/'
    me = http.call('Telegram', root + 'getMe', {})
    hook = http.call('Telegram', root + 'getWebhookInfo', {})
    if not me.get('ok') or not hook.get('ok'):
        raise ValueError('Telegram не подтвердил токен.')
    if hook['result'].get('url'):
        raise ValueError('У этого бота уже есть webhook. Создай отдельного бота в @BotFather.')
    print('Telegram: @' + me['result'].get('username', ''))
    owner = input('Твой числовой Telegram ID (Enter — определить через код в личном чате бота): ').strip()
    if not owner:
        # One-time code protects against claiming the bot as the first arbitrary user.
        code = '/pair ' + secrets.token_urlsafe(18)
        print('Отправь в ЛИЧНЫЙ чат этого бота точную строку:\n' + code)
        input('После отправки нажми Enter здесь: ')
        updates = http.call('Telegram', root + 'getUpdates', {'timeout': 0, 'allowed_updates': ['message']})
        if not updates.get('ok'):
            raise ValueError('Не удалось прочитать сообщения. Возможно, этот токен уже используется другим процессом.')
        matches = []
        for update in updates.get('result', []):
            msg = update.get('message', {})
            chat, user = msg.get('chat', {}), msg.get('from', {})
            if msg.get('text') == code and chat.get('type') == 'private' and chat.get('id') == user.get('id'):
                matches.append(str(user['id']))
        if len(set(matches)) != 1:
            raise ValueError('Код не найден либо неоднозначен. Перезапусти настройку и отправь новый код.')
        owner = matches[0]
        print('Владелец определён: ' + owner)
    if not owner.isdigit() or int(owner) <= 0:
        raise ValueError('Telegram ID должен быть положительным числом.')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as output:
        output.write('\n'.join([
            'TELEGRAM_BOT_TOKEN=' + token, 'NANOGPT_API_KEY=' + key,
            'OWNER_TELEGRAM_ID=' + owner, 'NANOGPT_MODEL=' + DEFAULT_MODEL,
            'DATABASE_PATH=/var/lib/nanogpt-bot/bot.sqlite3', 'MAX_OUTPUT_TOKENS=4096',
            'DAILY_REQUEST_LIMIT=100', 'HISTORY_MAX_CHARS=24000', 'REQUEST_TIMEOUT=180', '',
        ]))
    print('Настройки сохранены. Платных запросов не выполнялось.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('/etc/nanogpt-bot.env'))
    args = parser.parse_args()
    try:
        configure(args.output)
    except ApiError as exc:
        print(f'Проверка API не прошла: {exc.service}, HTTP {exc.status}. Токены не выведены.', file=sys.stderr)
        raise SystemExit(2)
    except (ValueError, OSError):
        print('Настройка не завершена. Проверь ввод, права на файл и отсутствие готового файла настроек.', file=sys.stderr)
        raise SystemExit(2)
