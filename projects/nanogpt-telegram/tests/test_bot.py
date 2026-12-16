import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bot import ApiError, Bot, Config, Store, Transport, chunks, extract_answer, instance_lock


def response(text='Ответ с источником https://nano-gpt.com/'):
    return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.result = response()
        self.fail_send = False

    def call(self, service, url, payload=None, headers=None, timeout=30):
        self.calls.append((service, url, payload, headers))
        if service == 'NanoGPT':
            if url.endswith('models?detailed=true'):
                return {'data': [{'id': 'z-ai/glm-5.3'}]}
            if isinstance(self.result, Exception):
                raise self.result
            return self.result
        if url.endswith('getMe'):
            return {'ok': True, 'result': {'username': 'test_nano_bot'}}
        if url.endswith('getWebhookInfo'):
            return {'ok': True, 'result': {'url': ''}}
        if self.fail_send and url.endswith('sendMessage'):
            raise ApiError('Telegram')
        return {'ok': True, 'result': True}

    def paid(self):
        return [c for c in self.calls if c[0] == 'NanoGPT' and c[1].endswith('/chat/completions')]

    def messages(self):
        return [c[2]['text'] for c in self.calls if c[1].endswith('sendMessage')]


class BotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'db.sqlite3')
        self.cfg = Config('123456:fake_token_not_a_secret', 'fake-api-key', 100, db_path=self.path)
        self.store = Store(self.path)
        self.http = FakeTransport()
        self.bot = Bot(self.cfg, self.store, self.http)
        self.serial = 0

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def update(self, text, uid=100, **overrides):
        self.serial += 1
        msg = {'from': {'id': uid}, 'chat': {'id': uid, 'type': 'private'},
               'text': text, 'date': int(time.time()), **overrides}
        return {'update_id': self.serial, 'message': msg}

    def test_unapproved_user_and_group_cannot_spend(self):
        self.bot.handle(self.update('Поищи новости', uid=200))
        self.bot.handle(self.update('Поищи новости', chat={'id': -123, 'type': 'group'}))
        self.assertEqual(self.http.paid(), [])
        self.assertIn('Доступ закрыт', self.http.messages()[0])

    def test_authorized_user_cannot_grant_access(self):
        self.store.set_allowed(200, True)
        self.bot.handle(self.update('/allow 300', uid=200))
        self.assertFalse(self.store.allowed(300, 100))
        self.bot.handle(self.update('/allow 300'))
        self.assertTrue(self.store.allowed(300, 100))
        self.bot.handle(self.update('/deny 300'))
        self.assertFalse(self.store.allowed(300, 100))
        self.assertEqual(self.http.paid(), [])

    def test_duplicate_after_restart_does_not_spend_twice(self):
        update = self.update('Новости')
        self.bot.handle(update)
        self.store.db.close()
        self.store = Store(self.path)
        self.bot = Bot(self.cfg, self.store, self.http)
        self.bot.handle(update)
        self.assertEqual(len(self.http.paid()), 1)
        self.assertEqual(self.store.offset(), update['update_id'] + 1)

    def test_crash_after_accept_never_replays_paid_call(self):
        update = self.update('Новости')
        self.store.accept(update['update_id'])
        self.bot.handle(update)
        self.assertEqual(self.http.paid(), [])

    def test_search_and_paygo_are_present_on_default_request(self):
        self.bot.handle(self.update('Найди новости'))
        payload = self.http.paid()[0][2]
        self.assertEqual(payload['model'], 'z-ai/glm-5.3:online/linkup')
        self.assertEqual(payload['billing_mode'], 'paygo')
        self.assertEqual(payload['max_tokens'], 4096)
        self.assertFalse(payload['stream'])

    def test_search_off_removes_suffix_and_web_can_override(self):
        self.bot.handle(self.update('/search off'))
        self.bot.handle(self.update('Объясни'))
        self.bot.handle(self.update('/web что нового'))
        self.assertEqual([c[2]['model'] for c in self.http.paid()],
                         ['z-ai/glm-5.3', 'z-ai/glm-5.3:online/linkup'])
        self.assertFalse(self.store.search_enabled(100))

    def test_ask_disables_search_for_one_request(self):
        self.bot.handle(self.update('/ask привет'))
        self.assertEqual(self.http.paid()[0][2]['model'], 'z-ai/glm-5.3')
        self.assertTrue(self.store.search_enabled(100))

    def test_timeout_has_no_automatic_retry_or_history_pollution(self):
        self.http.result = ApiError('NanoGPT')
        self.bot.handle(self.update('Найди'))
        self.assertEqual(len(self.http.paid()), 1)
        self.assertEqual(self.store.history(100, 24000), [])
        self.assertIn('мог быть оплачен', self.http.messages()[-1])

    def test_answer_survives_telegram_delivery_failure(self):
        self.http.fail_send = True
        with self.assertRaises(ApiError):
            self.bot.handle(self.update('Найди'))
        self.http.fail_send = False
        self.bot.handle(self.update('/last'))
        self.assertEqual(len(self.http.paid()), 1)
        self.assertIn('https://nano-gpt.com/', self.http.messages()[-1])

    def test_history_is_isolated_and_new_clears_only_callers_data(self):
        self.store.set_allowed(200, True)
        self.bot.handle(self.update('СЕКРЕТ владельца'))
        self.bot.handle(self.update('Вопрос друга', uid=200))
        serialized = json.dumps(self.http.paid()[1][2], ensure_ascii=False)
        self.assertNotIn('СЕКРЕТ', serialized)
        self.bot.handle(self.update('/new'))
        self.assertEqual(self.store.history(100, 24000), [])
        self.assertTrue(self.store.history(200, 24000))

    def test_history_budget_keeps_complete_pairs_in_order(self):
        self.store.save_turn(100, 'aaaa', 'bbbb')
        self.store.save_turn(100, 'cccc', 'dddd')
        self.assertEqual([m['content'] for m in self.store.history(100, 8)], ['cccc', 'dddd'])
        self.assertEqual(self.store.history(100, 7), [])

    def test_limit_rejects_before_paid_request(self):
        self.cfg = Config('fake', 'fake', 100, db_path=self.path, daily_limit=1)
        self.bot = Bot(self.cfg, self.store, self.http)
        self.bot.handle(self.update('Первый'))
        self.bot.handle(self.update('Второй'))
        self.assertEqual(len(self.http.paid()), 1)
        self.assertIn('лимит', self.http.messages()[-1])

    def test_old_messages_and_unsupported_media_do_not_spend(self):
        self.bot.handle(self.update('Старый', date=int(time.time()) - 1000))
        self.bot.handle(self.update('', photo=[{}]))
        self.assertEqual(self.http.paid(), [])

    def test_startup_check_has_no_paid_calls(self):
        self.assertEqual(self.bot.check(), 'test_nano_bot')
        self.assertEqual(self.http.paid(), [])


class ParsingTests(unittest.TestCase):
    def test_emoji_chunks_fit_telegram_utf16_limit(self):
        original = '😎' * 5000 + '\nПривет'
        parts = chunks(original)
        self.assertEqual(''.join(parts), original)
        self.assertTrue(all(len(x.encode('utf-16-le')) // 2 <= 3500 for x in parts))

    def test_malformed_or_reasoning_only_response_is_not_delivered(self):
        for data in ({}, {'choices': []}, response(''), response('<think>secret</think>'), response('<think>secret')):
            with self.subTest(data=data), self.assertRaises(ApiError):
                extract_answer(data)

    def test_citations_are_preserved_and_reasoning_is_hidden(self):
        data = response('<think>hidden</think>Ответ')
        data['citations'] = ['https://example.org/source', 'javascript:alert(1)']
        answer = extract_answer(data)
        self.assertNotIn('hidden', answer)
        self.assertIn('https://example.org/source', answer)
        self.assertNotIn('javascript:', answer)

    def test_transport_timeout_never_retries_and_redacts_url(self):
        transport = Transport()
        with patch.object(transport.opener, 'open', side_effect=urllib.error.URLError('TOKEN_IN_URL')) as opened:
            with self.assertRaises(ApiError) as caught:
                transport.call('NanoGPT', 'https://example.org/secret', {'question': 'x'})
            self.assertEqual(opened.call_count, 1)
            self.assertNotIn('TOKEN_IN_URL', str(caught.exception))
            self.assertNotIn('secret', str(caught.exception))

    def test_two_local_instances_cannot_share_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = str(Path(tmp) / 'bot.lock')
            with instance_lock(lock):
                with self.assertRaises(ValueError):
                    with instance_lock(lock):
                        pass


if __name__ == '__main__':
    unittest.main()
