"""The real build, preview and display flows must survive a day without odds."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_data
from model_outlook import OUTLOOK, publish_outlook
from odds_budget_v55 import atomic_json
from operations_v55 import publish
from rollover_v26 import is_due
import tomorrow_v24

NOW = datetime(2026, 11, 28, 22, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def fixture(identifier, hours, *, form=7, **fields):
    return {'id': identifier, 'home': 'Home '+identifier, 'away': 'Away', 'league': 'League',
            'status': 'TIMED', 'kickoff': (NOW + hours * HOUR).isoformat(),
            'model': {'sample': [form, 8], 'probabilities': {'H': .55, 'O25': .63}}, **fields}


class ModelOutlookTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def refresh(self, matches, *, at=NOW, day=None, fixtures='ok', sportmonks='ok'):
        snapshot = {'localDate': day or at.astimezone(build_data.OSLO).date().isoformat(), 'matches': matches,
                    'dataStatus': {'fixtures': fixtures, 'odds': 'error', 'sportmonks': {'state': sportmonks}}}
        publish_outlook(self.root, snapshot, at)
        return json.loads((self.root / OUTLOOK).read_text())

    def test_only_usable_models_inside_a_rolling_24_hours(self):
        rows = [fixture('tonight', .5), fixture('tomorrow', 24), fixture('started', 0),
                fixture('later', 24.01), fixture('sparse', 2, form=4), fixture('bad-sample', 4, form=None),
                fixture('cancelled', 2, status='CANCELLED'), fixture('bad-prob', 5, model={'sample': [6, 6],
                        'probabilities': {'H': 1.1, 'B': True}})]
        data = self.refresh(rows)
        self.assertEqual([p['matchId'] for p in data['picks']], ['tonight', 'tomorrow'])
        self.assertTrue(all(p['modelOnly'] and p['market'] == 'O25' and 'price' not in p for p in data['picks']))
        self.assertEqual(data['expiresAt'], (NOW + 24 * HOUR).isoformat())

    def test_partial_history_cannot_wipe_or_extend_a_confirmed_forecast(self):
        keep, moved, cancelled, removed, priced = [fixture(key, 7) for key in ('1', '2', '3', '4', '5')]
        self.refresh([keep, moved, cancelled, removed, priced])
        later = NOW + HOUR
        quote = {'price': 1.7, 'books': 3, 'lastUpdated': later.isoformat()}
        result = self.refresh([dict(keep, model=None), dict(moved, model=None, kickoff=(later+8*HOUR).isoformat()),
                               dict(cancelled, status='POSTPONED'), dict(priced, odds={'H': quote})], at=later)
        self.assertEqual([(p['matchId'], p['analysedAt']) for p in result['picks']], [('1', NOW.isoformat())])
        self.assertEqual(self.refresh([], at=NOW+2*HOUR, fixtures='error'), result)
        self.assertEqual(self.refresh([], at=NOW+7*HOUR, fixtures='error')['picks'], [])

    def test_partial_provider_outages_and_evening_scope(self):
        current = fixture('10', .75)
        future = fixture('15', 5)
        danish = fixture('sm-match:12', 6)
        self.refresh([current, future, danish])
        next_date = '2026-11-29'
        preview = self.refresh([future], at=NOW+.25*HOUR, day=next_date, sportmonks='unavailable')
        self.assertEqual({p['matchId'] for p in preview['picks']}, {'10', '15', 'sm-match:12'})
        # The feed is back and its fixture has disappeared. Only the current
        # evening is outside this preview's authority.
        refreshed = self.refresh([future], at=NOW+.5*HOUR, day=next_date)
        self.assertEqual({p['matchId'] for p in refreshed['picks']}, {'10', '15'})

    def test_journal_and_provider_aliases_block_an_opposing_forecast(self):
        first = fixture('100', 3, home='Olympique Lyonnais')
        second = dict(first, id='odds:101', home='Lyon')
        other = dict(first, id='103', home='Lyon U19')
        self.assertEqual(len(self.refresh([first, second, other])['picks']), 2)
        audit = {'schemaVersion': 34, 'revisions': [{'recordedAt': (NOW-HOUR).isoformat(),
                 'id': 'prior', 'groups': {'safe': [dict(second, matchId='orig', market='U25', price=1.8)]}}]}
        atomic_json(self.root/'state/tip-audit-v34/2026-11-29.json', audit)
        self.assertEqual([p['matchId'] for p in self.refresh([first, second, other])['picks']], ['103'])

    def test_evening_refresh_with_yesterdays_priced_edition(self):
        at = NOW + .03*HOUR
        attempts = {'core': {'targetDate': '2026-11-28', 'providers': {'fixtures': 'ok'}}}
        active = {'editionDate': '2026-11-24'}
        self.assertTrue(is_due(active, None, at, hourly=False, attempts=attempts))
        self.assertFalse(is_due(active, None, at, hourly=False))
        attempts['preview'] = {'targetDate': '2026-11-29', 'checkedAt': (at-.2*HOUR).isoformat()}
        self.assertFalse(is_due(active, None, at, hourly=False, attempts=attempts))

    def test_bad_optional_file_can_be_rebuilt_and_triggers_deployment(self):
        path = self.root/OUTLOOK
        path.parent.mkdir(parents=True)
        path.write_text('{', encoding='utf-8')
        publish(self.root, NOW)
        self.refresh([fixture('one', 2)])
        self.assertTrue(publish(self.root, NOW)['changed'])
        self.assertFalse(publish(self.root, NOW)['changed'])

    def test_preview_crossing_oslo_midnight_with_and_without_prices(self):
        before = datetime.fromisoformat('2026-11-24T22:58:31+00:00')
        after = datetime.fromisoformat('2026-11-24T23:00:41+00:00')
        snapshot = {'generatedAt': before.isoformat(), 'localDate': '2026-11-25',
                    'dataStatus': {'fixtures': 'ok', 'odds': 'empty'}, 'matches': [], 'recommendations': [],
                    'coverage': {'matchedOdds': 0}}
        candidate = self.root/'state/.candidate.json'
        atomic_json(candidate, snapshot)
        log = StringIO()
        with (patch.object(tomorrow_v24, 'datetime', wraps=datetime) as clock,
              patch.object(sys, 'argv', ['tomorrow_v24.py', str(candidate)]), redirect_stdout(log)):
            clock.now.return_value = after
            tomorrow_v24.main()
        self.assertIn('TOMORROW_PREVIEW_SKIPPED=', log.getvalue())
        self.assertFalse(candidate.exists())
        snapshot.update(dataStatus={'fixtures': 'ok', 'odds': 'ok'}, coverage={'matchedOdds': 1})
        dest = self.root/'site/data/tomorrow.json'
        tomorrow_v24.publish_preview(snapshot, after, dest)
        self.assertEqual(json.loads(dest.read_text())['editionDate'], '2026-11-25')
        with self.assertRaises(ValueError):
            tomorrow_v24.validate_preview(snapshot, after + 24 * HOUR)
        with self.assertRaises(ValueError):
            tomorrow_v24.validate_preview(dict(snapshot, generatedAt=after.isoformat()), after)

    def test_default_and_workflow_builds_with_one_credit(self):
        starts = NOW + 12*HOUR
        scheduled = {'id': 125, 'status': 'TIMED', 'utcDate': starts.isoformat(),
                     'competition': {'code': 'PL', 'name': 'Premier League'},
                     'homeTeam': {'id': 1, 'name': 'First'}, 'awayTeam': {'id': 2, 'name': 'Second'}}
        history = [dict(scheduled, id=900+i, utcDate=(NOW - timedelta(days=5*i+1)).isoformat(),
                        status='FINISHED', score={'fullTime': {'home': 3, 'away': 1}, 'duration': 'REGULAR'})
                   for i in range(6)]
        public = self.root/'site/data/today.json'
        atomic_json(public, {'editionDate': '2026-11-24'})
        original = public.read_bytes()

        def feed(url, headers=None):
            if '/competitions/PL/matches?' in url:
                return {'matches': history}
            if url.startswith(build_data.BASE+'/matches?'):
                return {'matches': [scheduled]}
            self.fail('Unexpected provider request')

        for offset, output in [('0', public), ('0', self.root/'state/.candidate.json'),
                               ('1', self.root/'state/.candidate.json')]:
            with self.subTest(offset=offset, output=output.name):
                (self.root/OUTLOOK).unlink(missing_ok=True)
                with (patch.dict(os.environ, {'FOOTBALL_DATA_API_KEY': 'test', 'ODDS_API_KEY': 'test',
                            'ODDS_SPORTS': 'soccer_epl', 'ODDS_TARGET_DAY_OFFSET': offset}, clear=True),
                      patch.object(build_data, 'ROOT', self.root), patch.object(build_data, 'OUT', output),
                      patch.object(build_data, 'datetime', wraps=datetime) as clock,
                      patch.object(build_data.time, 'sleep'), patch.object(build_data, 'fetch_json', side_effect=feed),
                      patch.object(build_data, 'odds_remaining', return_value=1),
                      patch('prediction_sources.urlopen', side_effect=TimeoutError),
                      patch.object(build_data, 'load_edition', return_value=None)):
                    clock.now.return_value = NOW
                    build_data.main()
                self.assertEqual(public.read_bytes(), original)
                self.assertEqual(json.loads((self.root/OUTLOOK).read_text())['picks'][0]['matchId'], '125')
                if output != public:
                    self.assertTrue(json.loads(output.read_text())['waitingForOddsV51'])

    def test_source_error_keeps_public_edition_and_cached_forecast(self):
        existing = self.refresh([fixture('150', 4)])
        public = self.root/'site/data/today.json'
        atomic_json(public, {'editionDate': '2026-11-24'})
        original = public.read_bytes()
        with (patch.dict(os.environ, {'FOOTBALL_DATA_API_KEY': 'test'}, clear=True),
              patch.object(build_data, 'ROOT', self.root), patch.object(build_data, 'OUT', public),
              patch.object(build_data, 'datetime', wraps=datetime) as clock,
              patch.object(build_data, 'fetch_json', return_value={'message': 'temporary error'})):
            clock.now.return_value = NOW + HOUR
            with self.assertRaises(SystemExit):
                build_data.main()
        self.assertEqual(public.read_bytes(), original)
        self.assertEqual(json.loads((self.root/OUTLOOK).read_text()), existing)
