"""Confirmed basketball events and deadline-based commentary scheduling.

This starter does not recognise a match from video. ``confirmed`` means an
operator or a trusted feed confirmed an event; vision proposals never become
facts because a model attached a high confidence value.

All times use one source-relative clock in seconds. Event.at is the source
event time; Clip.at is its target playout time, Event.at + Config.delay.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, fields
import heapq
import math
import threading
from typing import Any


KINDS = frozenset({"score", "rebound", "steal", "block", "foul", "timeout", "period_end"})
SOURCES = frozenset({"operator", "feed", "vision"})
MAX_PENDING = 64
MAX_HISTORY = 4096


def _number(name: str, value: Any, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(result) or result < 0 or (positive and result == 0):
        boundary = "positive" if positive else "nonnegative"
        raise ValueError(f"{name} must be finite and {boundary}")
    return result


def _label(name: str, value: Any, *, limit: int = 120) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be a nonempty string of at most {limit} characters")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{name} cannot contain control characters")
    return value


def _total(name: str, value: Any) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    at: float
    kind: str
    team: str | None = None
    player: str | None = None
    points: int | None = None
    confirmed: bool = False
    source: str = "operator"
    confidence: float | None = None
    home_score: int | None = None
    away_score: int | None = None

    def __post_init__(self) -> None:
        _label("id", self.id)
        object.__setattr__(self, "at", _number("at", self.at))
        if not isinstance(self.kind, str) or self.kind not in KINDS:
            raise ValueError("unknown event kind")
        if self.team is not None and self.team not in ("home", "away"):
            raise ValueError("team must be home, away, or null")
        if self.player is not None:
            _label("player", self.player)
        if self.points is not None:
            if type(self.points) is not int or self.points not in (1, 2, 3):
                raise ValueError("points must be 1, 2, 3, or null")
            if self.kind != "score":
                raise ValueError("only score events can carry points")
        if type(self.confirmed) is not bool:
            raise ValueError("confirmed must be a boolean")
        if not isinstance(self.source, str) or self.source not in SOURCES:
            raise ValueError("source must be operator, feed, or vision")
        if self.confidence is not None:
            confidence = _number("confidence", self.confidence)
            if confidence > 1:
                raise ValueError("confidence must be between 0 and 1")
            object.__setattr__(self, "confidence", confidence)
        if (self.home_score is None) != (self.away_score is None):
            raise ValueError("home_score and away_score must be supplied together")
        if self.home_score is not None:
            _total("home_score", self.home_score)
            _total("away_score", self.away_score)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Event:
        if not isinstance(data, dict):
            raise ValueError("event must be an object")
        allowed = {field.name for field in fields(cls)}
        if any(key not in allowed for key in data):
            raise ValueError("event contains unknown fields")
        if not {"id", "at", "kind"}.issubset(data):
            raise ValueError("event requires id, at, and kind")
        return cls(**data)


@dataclass(frozen=True, slots=True)
class Config:
    home: str = "Витим-Телеком"
    away: str = "Соперник"
    delay: float = 10.0
    max_lateness: float = 2.0
    max_clip: float = 5.0

    def __post_init__(self) -> None:
        _label("home", self.home)
        _label("away", self.away)
        for name in ("delay", "max_lateness", "max_clip"):
            object.__setattr__(self, name, _number(name, getattr(self, name), positive=name == "max_clip"))


@dataclass(frozen=True, slots=True)
class Clip:
    event_id: str
    at: float
    duration: float
    text: str
    url: str

    def __post_init__(self) -> None:
        _label("event_id", self.event_id)
        object.__setattr__(self, "at", _number("at", self.at))
        object.__setattr__(self, "duration", _number("duration", self.duration, positive=True))
        _label("text", self.text, limit=2000)
        _label("url", self.url, limit=2048)


def commentary(event: Event, config: Config) -> str:
    """Render only supplied facts; totals are snapshots, never accumulated."""
    if not isinstance(event, Event) or not isinstance(config, Config):
        raise ValueError("commentary requires an Event and Config")
    team = config.home if event.team == "home" else config.away if event.team == "away" else None
    subject = event.player
    if team:
        subject = f"{subject}, «{team}»" if subject else f"«{team}»"
    if event.kind == "score":
        action = {1: "Одно очко", 2: "Два очка", 3: "Три очка"}.get(event.points, "Результативная атака")
        text = f"{subject}: {action.lower()}!" if subject else f"{action}!"
    elif event.kind == "timeout":
        text = f"Тайм-аут у команды «{team}»." if team else "Тайм-аут."
    elif event.kind == "period_end":
        text = "Период завершён."
    else:
        action = {"rebound": "Подбор", "steal": "Перехват", "block": "Блок-шот", "foul": "Зафиксирован фол"}[event.kind]
        text = f"{subject}: {action.lower()}." if subject else f"{action}."
    if event.home_score is not None:
        text += f" Счёт {event.home_score}:{event.away_score}, «{config.home}» — «{config.away}»."
    return text


@dataclass(slots=True)
class _Entry:
    event: Event
    active: bool = False
    queued: bool = False


class Engine:
    """Bounded, thread-safe scheduler; it never preempts already playing audio.

    A popped clip is considered playing for its declared duration. The caller
    must use one audio consumer and the same clock for submit/schedule/pop_due.
    An audio delivery failure should leave a gap, not replay an old clip.
    """

    def __init__(self, config: Config):
        if not isinstance(config, Config):
            raise ValueError("config must be a Config")
        self.config = config
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._queue: list[tuple[float, int, Clip]] = []
        self._sequence = 0
        self._busy_until = 0.0
        self._last_now = 0.0
        self._counts = {name: 0 for name in ("accepted", "dropped", "duplicate", "expired", "unconfirmed", "cancelled", "capacity_dropped", "clip_rejected", "played")}

    def _remember(self, event: Event, *, active: bool = False) -> None:
        self._entries[event.id] = _Entry(event=event, active=active)
        while len(self._entries) > MAX_HISTORY:
            for event_id, entry in self._entries.items():
                if not entry.active:
                    del self._entries[event_id]
                    break

    def _drop(self, entry: _Entry, reason: str) -> None:
        if entry.active:
            entry.active = False
            entry.queued = False
            self._counts["dropped"] += 1
            self._counts[reason] += 1

    def _clean(self, now: float) -> None:
        self._last_now = max(now, self._last_now)
        for entry in self._entries.values():
            if entry.active and now > entry.event.at + self.config.delay + self.config.max_lateness:
                self._drop(entry, "expired")
        self._queue = [item for item in self._queue if (entry := self._entries.get(item[2].event_id)) is not None and entry.active and entry.queued]
        heapq.heapify(self._queue)

    def submit(self, event: Event, now: float) -> str:
        now = _number("now", now)
        if not isinstance(event, Event):
            raise ValueError("submit requires an Event")
        with self._lock:
            self._clean(now)
            old = self._entries.get(event.id)
            if old is not None:
                if old.event != event:
                    raise ValueError("event id already belongs to different event fields")
                self._counts["duplicate"] += 1
                return "duplicate"
            if event.at > now + 0.5:
                raise ValueError("event timestamp is more than 0.5 seconds in the future")
            if not event.confirmed or event.source == "vision":
                self._remember(event)
                self._counts["unconfirmed"] += 1
                self._counts["dropped"] += 1
                return "unconfirmed"
            expired = now > event.at + self.config.delay + self.config.max_lateness
            full = sum(entry.active for entry in self._entries.values()) >= MAX_PENDING
            if expired or full:
                self._remember(event)
                self._counts["expired" if expired else "capacity_dropped"] += 1
                self._counts["dropped"] += 1
                return "expired"
            self._remember(event, active=True)
            self._counts["accepted"] += 1
            return "accepted"

    def schedule(self, clip: Clip, now: float) -> bool:
        """Queue an active event's exact template, or reject it permanently.

        False includes a cancelled/consumed ID, expired readiness, an overlong
        clip, changed text, or a target different from event.at + delay.
        """
        now = _number("now", now)
        if not isinstance(clip, Clip):
            raise ValueError("schedule requires a Clip")
        with self._lock:
            self._clean(now)
            entry = self._entries.get(clip.event_id)
            if entry is None or not entry.active or entry.queued:
                return False
            target = entry.event.at + self.config.delay
            if clip.duration > self.config.max_clip or not math.isclose(clip.at, target, rel_tol=0.0, abs_tol=1e-9) or clip.text != commentary(entry.event, self.config):
                self._drop(entry, "clip_rejected")
                return False
            self._sequence += 1
            entry.queued = True
            heapq.heappush(self._queue, (target, self._sequence, clip))
            return True

    def pop_due(self, now: float) -> Clip | None:
        now = _number("now", now)
        with self._lock:
            self._clean(now)
            if now < self._busy_until or not self._queue or self._queue[0][0] > now:
                return None
            _, _, clip = heapq.heappop(self._queue)
            entry = self._entries[clip.event_id]
            entry.active = False
            entry.queued = False
            self._busy_until = now + clip.duration
            self._counts["played"] += 1
            return clip

    def cancel(self, event_id: str) -> bool:
        """Cancel a queued/pending job; an already popped clip is not stopped."""
        with self._lock:
            entry = self._entries.get(event_id)
            if entry is None or not entry.active:
                return False
            self._drop(entry, "cancelled")
            self._queue = [item for item in self._queue if item[2].event_id != event_id]
            heapq.heapify(self._queue)
            return True

    def is_active(self, event_id: str) -> bool:
        with self._lock:
            entry = self._entries.get(event_id)
            return entry is not None and entry.active

    def status(self) -> dict[str, int | bool]:
        with self._lock:
            active = sum(entry.active for entry in self._entries.values())
            return {
                **self._counts,
                "queue": len(self._queue),
                "pending": active,
                "processing": active - len(self._queue),
                "playing": self._busy_until > self._last_now,
                "history": len(self._entries),
                "capacity": MAX_PENDING,
            }
