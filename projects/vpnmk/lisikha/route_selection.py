"""Explicit-mode, data-gated reference policy for NEW connections.

This module does not control Happ or Xray itself. An authenticated collector must
validate transfer evidence, and a connection broker must apply each decision.
Bindings remain stable until the broker reports that the connection has closed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import hashlib
import hmac
import ipaddress
import json
import math
import re
from threading import RLock
from typing import Iterable, Mapping


class TrafficMode(str, Enum):
    ORDINARY = 'ordinary'
    BYPASS = 'bypass'


COUNTRIES = frozenset({'de', 'fi', 'nl'})
SHA256 = re.compile(r'[0-9a-f]{64}')


@dataclass(frozen=True)
class Route:
    account_id: str
    route_id: str
    mode: TrafficMode
    country: str
    egress_ip: str
    config_digest: str
    enabled: bool = True

    def __post_init__(self):
        if (not self.account_id or not self.route_id or self.country not in COUNTRIES
                or not isinstance(self.mode, TrafficMode) or not SHA256.fullmatch(self.config_digest)):
            raise ValueError('invalid_route_identity')
        # This offline example accepts documentation addresses only.
        if ipaddress.ip_address(self.egress_ip) not in ipaddress.ip_network('192.0.2.0/24'):
            raise ValueError('use_test_net_1_in_demo')


@dataclass(frozen=True)
class PhoneTransferProof:
    account_id: str
    route_id: str
    mode: TrafficMode
    network_key: str
    config_digest: str
    egress_ip: str
    expected_bytes: int
    received_bytes: int
    expected_sha256: str
    received_sha256: str
    completed_at: datetime
    complete: bool
    source: str = 'phone'
    tunnel_verified: bool = False


@dataclass(frozen=True)
class RouteMetrics:
    route_id: str
    measured_at: datetime
    latency_ms: float
    active_connections: int
    connection_capacity: int
    server_load_fraction: float
    rx_bps: float
    tx_bps: float
    link_capacity_bps: float

    @property
    def connection_fraction(self) -> float:
        return self.active_connections / self.connection_capacity

    @property
    def bandwidth_fraction(self) -> float:
        # Directional link capacity: RX and TX are independently measured.
        return max(self.rx_bps, self.tx_bps) / self.link_capacity_bps


@dataclass(frozen=True)
class SelectionPolicy:
    proof_ttl_seconds: float = 3600
    metrics_ttl_seconds: float = 30
    minimum_verified_bytes: int = 1_048_576
    near_latency_ms: float = 20
    near_latency_ratio: float = .15
    overload_fraction: float = .98
    maximum_bindings: int = 10_000

    def __post_init__(self):
        values = (self.proof_ttl_seconds, self.metrics_ttl_seconds, self.near_latency_ms,
                  self.near_latency_ratio, self.overload_fraction)
        if (not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in values)
                or type(self.minimum_verified_bytes) is not int or type(self.maximum_bindings) is not int
                or self.proof_ttl_seconds <= 0 or self.metrics_ttl_seconds <= 0
                or self.minimum_verified_bytes <= 0 or self.near_latency_ms < 0
                or self.near_latency_ratio < 0 or not 0 < self.overload_fraction <= 1
                or self.maximum_bindings < 1):
            raise ValueError('invalid_selection_policy')


@dataclass(frozen=True)
class SelectedRoute:
    account_id: str
    route_id: str
    mode: TrafficMode
    country: str
    config_digest: str
    selected_at: datetime
    manual: bool
    phone_transfer_verified: bool


class NoEligibleRoute(RuntimeError):
    """Never silently change the requested mode or manual country."""


class BoundSessionMismatch(RuntimeError):
    pass


def _fresh(at: datetime, now: datetime, maximum_age: float) -> bool:
    if not isinstance(at, datetime) or not isinstance(now, datetime) or at.tzinfo is None or now.tzinfo is None:
        return False
    age = (now - at).total_seconds()
    return 0 <= age <= maximum_age


def phone_verified(route: Route, proof: PhoneTransferProof | None, network_key: str,
                   now: datetime, policy: SelectionPolicy) -> bool:
    if proof is None:
        return False
    return bool(
        proof.source == 'phone' and proof.tunnel_verified is True and proof.complete is True
        and proof.account_id == route.account_id and proof.route_id == route.route_id
        and proof.mode == route.mode and proof.network_key == network_key
        and proof.config_digest == route.config_digest and proof.egress_ip == route.egress_ip
        and type(proof.expected_bytes) is int and type(proof.received_bytes) is int
        and proof.received_bytes == proof.expected_bytes >= policy.minimum_verified_bytes
        and isinstance(proof.expected_sha256, str) and isinstance(proof.received_sha256, str)
        and SHA256.fullmatch(proof.expected_sha256) and SHA256.fullmatch(proof.received_sha256)
        and hmac.compare_digest(proof.received_sha256, proof.expected_sha256)
        and _fresh(proof.completed_at, now, policy.proof_ttl_seconds))


def _valid_metrics(value: RouteMetrics | None, route_id: str,
                   now: datetime, policy: SelectionPolicy) -> bool:
    if value is None or value.route_id != route_id:
        return False
    numbers = (value.latency_ms, value.server_load_fraction, value.rx_bps,
               value.tx_bps, value.link_capacity_bps)
    return bool(
        all(isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x) and x >= 0 for x in numbers)
        and value.link_capacity_bps > 0
        and type(value.active_connections) is int and value.active_connections >= 0
        and type(value.connection_capacity) is int and value.connection_capacity > 0
        and _fresh(value.measured_at, now, policy.metrics_ttl_seconds))


class StickyRouteSelector:
    """Reference new-flow broker; no DNS, service, or routing-table mutation.

    Metrics are observed inputs, never estimated from interface type or a tariff.
    Existing sessions are not moved when metrics, quota, or health changes.
    """
    def __init__(self, seed: bytes, policy: SelectionPolicy | None = None):
        if not isinstance(seed, bytes) or not seed:
            raise ValueError('selection_seed_required')
        self._seed = seed
        self.policy = policy or SelectionPolicy()
        self._bindings: dict[tuple[str, str], SelectedRoute] = {}
        self._lock = RLock()

    def select(self, *, account_id: str, session_id: str, mode: TrafficMode,
               network_key: str, routes: Iterable[Route],
               proofs: Mapping[str, PhoneTransferProof], metrics: Mapping[str, RouteMetrics],
               now: datetime, country: str | None = None) -> SelectedRoute:
        if (not account_id or not session_id or len(session_id) > 128 or not network_key
                or not isinstance(mode, TrafficMode) or not isinstance(now, datetime) or now.tzinfo is None
                or country is not None and country not in COUNTRIES):
            raise ValueError('explicit_mode_and_connection_context_required')
        key = (account_id, session_id)
        with self._lock:
            bound = self._bindings.get(key)
            if bound:
                if bound.mode != mode or country is not None and bound.country != country:
                    raise BoundSessionMismatch('close_existing_connection_before_changing_its_mode_or_country')
                return bound
            if len(self._bindings) >= self.policy.maximum_bindings:
                raise NoEligibleRoute('active_binding_capacity_reached')
            pool = sorted((r for r in routes if r.account_id == account_id
                           and r.mode == mode and r.enabled
                           and (country is None or r.country == country)), key=lambda r: r.route_id)
            if len({r.route_id for r in pool}) != len(pool):
                raise ValueError('duplicate_route_identity')
            if not pool:
                raise NoEligibleRoute('requested_mode_or_country_unavailable')
            if country is not None:
                # Manual profiles remain usable even when telemetry is absent.
                # They never masquerade as an automatic or verified route.
                if len(pool) != 1:
                    raise ValueError('manual_country_requires_one_unambiguous_route')
                chosen = pool[0]
            else:
                eligible: list[Route] = []
                for route in pool:
                    metric = metrics.get(route.route_id)
                    if not phone_verified(route, proofs.get(route.route_id), network_key, now, self.policy):
                        continue
                    if not _valid_metrics(metric, route.route_id, now, self.policy):
                        continue
                    if max(metric.server_load_fraction, metric.connection_fraction,
                           metric.bandwidth_fraction) >= self.policy.overload_fraction:
                        continue
                    eligible.append(route)
                if not eligible:
                    raise NoEligibleRoute('no_phone_data_verified_route_with_fresh_capacity_metrics')
                fastest = min(metrics[r.route_id].latency_ms for r in eligible)
                band = max(self.policy.near_latency_ms, fastest * self.policy.near_latency_ratio)
                near = [r for r in eligible if metrics[r.route_id].latency_ms <= fastest + band]

                def rank(route: Route) -> float:
                    metric = metrics[route.route_id]
                    pressure = (.3 * metric.server_load_fraction
                                + .3 * metric.connection_fraction + .4 * metric.bandwidth_fraction)
                    weight = max(.001, (1 - min(1., pressure)) ** 2)
                    raw = json.dumps([account_id, session_id, mode.value, route.route_id], separators=(',', ':')).encode()
                    number = int.from_bytes(hmac.new(self._seed, raw, hashlib.sha256).digest(), 'big')
                    uniform = (number + 1) / (2 ** 256 + 1)
                    return -math.log(uniform) / weight

                chosen = min(near, key=lambda r: (rank(r), r.route_id))
            decision = SelectedRoute(account_id, chosen.route_id, chosen.mode, chosen.country,
                chosen.config_digest, now, country is not None,
                phone_verified(chosen, proofs.get(chosen.route_id), network_key, now, self.policy))
            self._bindings[key] = decision
            return decision

    def release(self, account_id: str, session_id: str) -> bool:
        with self._lock:
            return self._bindings.pop((account_id, session_id), None) is not None
