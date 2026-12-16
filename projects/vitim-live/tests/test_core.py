import math
import threading
import unittest

from vitim_live.core import Clip, Config, Engine, Event, commentary


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.config = Config()
        self.engine = Engine(self.config)

    def event(self, event_id="one", at=0.0, **changes):
        data = dict(id=event_id, at=at, kind="score", team="home", points=2, confirmed=True, source="operator")
        data.update(changes)
        return Event.from_dict(data)

    def clip(self, event, duration=1.0, **changes):
        data = dict(event_id=event.id, at=event.at + self.config.delay, duration=duration, text=commentary(event, self.config), url="/audio/one.wav")
        data.update(changes)
        return Clip(**data)

    def test_no_speech_before_corresponding_delayed_picture(self):
        event = self.event(at=1)
        self.assertEqual(self.engine.submit(event, now=1), "accepted")
        clip = self.clip(event)
        self.assertTrue(self.engine.schedule(clip, now=2))
        self.assertIsNone(self.engine.pop_due(now=10.999))
        self.assertEqual(self.engine.pop_due(now=11), clip)
        self.assertFalse(self.engine.is_active(event.id))
        self.assertFalse(self.engine.schedule(clip, now=11))

    def test_stale_ready_result_is_discarded(self):
        event = self.event()
        self.engine.submit(event, now=0)
        self.assertFalse(self.engine.schedule(self.clip(event), now=12.001))
        self.assertFalse(self.engine.is_active(event.id))
        self.assertIsNone(self.engine.pop_due(now=12.001))
        self.assertEqual(self.engine.status()["expired"], 1)

    def test_no_overlap_and_no_catchup_backlog(self):
        events = [self.event(str(index), at=index / 10) for index in range(3)]
        for event in events:
            self.engine.submit(event, now=event.at)
            self.engine.schedule(self.clip(event, duration=2.5), now=1)
        self.assertEqual(self.engine.pop_due(now=10).event_id, "0")
        self.assertIsNone(self.engine.pop_due(now=10.2))
        self.assertIsNone(self.engine.pop_due(now=12.5))
        self.assertEqual(self.engine.status()["dropped"], 2)
        self.assertEqual(self.engine.status()["queue"], 0)

    def test_second_clip_can_play_after_first_if_still_current(self):
        first = self.event("first")
        second = self.event("second", at=0.2)
        for event in (first, second):
            self.engine.submit(event, now=1)
            self.engine.schedule(self.clip(event), now=1)
        self.assertEqual(self.engine.pop_due(now=10).event_id, "first")
        self.assertIsNone(self.engine.pop_due(now=10.2))
        self.assertEqual(self.engine.pop_due(now=11).event_id, "second")

    def test_duplicate_identity_and_conflicting_reuse(self):
        event = self.event()
        self.assertEqual(self.engine.submit(event, now=0), "accepted")
        self.assertEqual(self.engine.submit(self.event(), now=0), "duplicate")
        with self.assertRaises(ValueError):
            self.engine.submit(self.event(points=3), now=0)
        self.assertEqual(self.engine.status()["accepted"], 1)

    def test_unconfirmed_and_vision_are_not_facts(self):
        for index, changes in enumerate((dict(confirmed=False), dict(source="vision", confidence=1.0), dict(source="vision", confirmed=False))):
            event = self.event(str(index), **changes)
            self.assertEqual(self.engine.submit(event, now=0), "unconfirmed")
            self.assertFalse(self.engine.is_active(event.id))
            self.assertFalse(self.engine.schedule(self.clip(event), now=0))
        self.assertEqual(self.engine.status()["accepted"], 0)

    def test_cancel_during_tts_prevents_late_ready_result(self):
        event = self.event()
        self.engine.submit(event, now=0)
        started = threading.Event()
        finish_tts = threading.Event()
        results = []

        def worker():
            self.assertTrue(self.engine.is_active(event.id))
            started.set()
            finish_tts.wait(timeout=2)
            results.append(self.engine.schedule(self.clip(event), now=1))

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(timeout=2))
        self.assertTrue(self.engine.cancel(event.id))
        finish_tts.set()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [False])
        self.assertIsNone(self.engine.pop_due(now=10))

    def test_cancel_after_tts_removes_queue_but_does_not_preempt_audio(self):
        event = self.event()
        self.engine.submit(event, now=0)
        self.engine.schedule(self.clip(event), now=0)
        self.assertTrue(self.engine.cancel(event.id))
        self.assertIsNone(self.engine.pop_due(now=10))
        other = self.event("other", at=1)
        self.engine.submit(other, now=1)
        self.engine.schedule(self.clip(other), now=1)
        self.assertIsNotNone(self.engine.pop_due(now=11))
        self.assertFalse(self.engine.cancel(other.id))
        self.assertTrue(self.engine.status()["playing"])

    def test_arbitrary_text_target_and_overlong_audio_are_rejected(self):
        changes = (dict(text="Игрок Петров набрал сорок очков!"), dict(at=9), dict(duration=5.01))
        for index, change in enumerate(changes):
            event = self.event(str(index))
            self.engine.submit(event, now=0)
            self.assertFalse(self.engine.schedule(self.clip(event, **change), now=0))
            self.assertFalse(self.engine.is_active(event.id))
        self.assertEqual(self.engine.status()["clip_rejected"], 3)

    def test_no_invented_author_or_accumulated_score(self):
        first = self.event(points=2)
        second = self.event("two", points=3, team=None)
        self.assertEqual(commentary(first, self.config), "«Витим-Телеком»: два очка!")
        self.assertEqual(commentary(second, self.config), "Три очка!")
        self.assertEqual(commentary(self.event(points=None, team=None), self.config), "Результативная атака!")
        snapshot = self.event(home_score=42, away_score=39)
        self.assertIn("Счёт 42:39", commentary(snapshot, self.config))
        for event in (first, second):
            self.engine.submit(event, now=0)
        self.assertNotIn("5", commentary(second, self.config))

    def test_future_and_expired_events(self):
        with self.assertRaises(ValueError):
            self.engine.submit(self.event(at=0.501), now=0)
        self.assertEqual(self.engine.submit(self.event(at=0.5), now=0), "accepted")
        self.assertEqual(self.engine.submit(self.event("late"), now=12.001), "expired")

    def test_backpressure_and_immediate_repeats(self):
        capacity = self.engine.status()["capacity"]
        for index in range(capacity):
            self.assertEqual(self.engine.submit(self.event(str(index)), now=0), "accepted")
        overflow = self.event("overflow")
        self.assertEqual(self.engine.submit(overflow, now=0), "expired")
        self.assertEqual(self.engine.submit(overflow, now=0), "duplicate")
        self.assertEqual(self.engine.status()["pending"], capacity)
        self.assertEqual(self.engine.status()["capacity_dropped"], 1)

    def test_history_is_bounded_and_does_not_evict_live_jobs(self):
        event = self.event("live")
        self.engine.submit(event, now=0)
        for index in range(4200):
            self.engine.submit(self.event(str(index), confirmed=False), now=0)
        self.assertLessEqual(self.engine.status()["history"], 4096)
        self.assertTrue(self.engine.is_active("live"))
        self.assertEqual(self.engine.submit(event, now=0), "duplicate")

    def test_invalid_event_fields(self):
        bad = [
            dict(at=math.nan), dict(at=math.inf), dict(at=-1), dict(at=True),
            dict(id=""), dict(id="x" * 121), dict(kind="dunk"), dict(team="unknown"),
            dict(player="x" * 121), dict(points=True), dict(points=0), dict(points=4),
            dict(kind="rebound", points=2), dict(confirmed="true"),
            dict(source="model"), dict(confidence=math.nan), dict(confidence=True), dict(confidence=1.1),
            dict(home_score=2), dict(home_score=True, away_score=2), dict(home_score=-1, away_score=0),
        ]
        for changes in bad:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.event(**changes)
        with self.assertRaises(ValueError):
            Event.from_dict({"id": "x", "at": 0, "kind": "score", "extra": 1})
        with self.assertRaises(ValueError):
            Event.from_dict({"id": "x"})

    def test_all_clocks_reject_nonfinite_and_bool_values(self):
        event = self.event()
        clip = self.clip(event)
        for bad in (math.nan, math.inf, -1, True):
            for method, argument in ((self.engine.submit, event), (self.engine.schedule, clip)):
                with self.subTest(method=method.__name__, bad=bad), self.assertRaises(ValueError):
                    method(argument, now=bad)
            with self.assertRaises(ValueError):
                self.engine.pop_due(now=bad)
            with self.assertRaises(ValueError):
                Config(delay=bad)
            with self.assertRaises(ValueError):
                self.clip(event, duration=bad)
        with self.assertRaises(ValueError):
            Config(max_clip=0)
        with self.assertRaises(ValueError):
            self.clip(event, duration=0)


if __name__ == "__main__":
    unittest.main()
