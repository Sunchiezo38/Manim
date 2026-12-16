"""Synthetic fixtures only. No transport or real destinations."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from lisikha.route_selection import (
    NoEligibleRoute, PhoneTransferProof, Route, RouteMetrics, StickyRouteSelector, TrafficMode,
)


class RouteTests(TestCase):
    def setUp(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.selector = StickyRouteSelector(b'offline-example')
        routes = [Route('demo', key, TrafficMode.ORDINARY, country, f'192.0.2.{idx}', '0' * 64)
                  for idx, (key, country) in enumerate([('A', 'de'), ('B', 'fi')], 1)]
        self.args = dict(
            account_id='demo', session_id='one', mode=TrafficMode.ORDINARY, network_key='synthetic',
            routes=routes, now=now,
            proofs={r.route_id: PhoneTransferProof(
                'demo', r.route_id, r.mode, 'synthetic', r.config_digest, r.egress_ip,
                2**20, 2**20, 'a' * 64, 'a' * 64, now, True, tunnel_verified=True)
                for r in routes},
            metrics={k: RouteMetrics(k, now, ms, 1, 10, .1, 1, 2, 100)
                     for k, ms in [('A', 25), ('B', 80)]})

    def test_prefer_lower_latency(self):
        self.assertEqual(self.selector.select(**self.args).route_id, 'A')

    def test_skip_overloaded(self):
        readings = self.args['metrics']
        readings['A'] = replace(readings['A'], active_connections=10)
        self.assertEqual(self.selector.select(**self.args).route_id, 'B')

    def test_expired_metrics(self):
        self.args['now'] += timedelta(minutes=2)
        with self.assertRaises(NoEligibleRoute):
            self.selector.select(**self.args)

    def test_missing_proof(self):
        self.args['proofs'].clear()
        with self.assertRaises(NoEligibleRoute):
            self.selector.select(**self.args)

    def test_keep_existing_session_until_release(self):
        first = self.selector.select(**self.args)
        del self.args['metrics']['A']
        self.assertEqual(first, self.selector.select(**self.args))
        self.assertTrue(self.selector.release('demo', 'one'))
        self.assertEqual(self.selector.select(**self.args).route_id, 'B')
