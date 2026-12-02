import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from build_data import club_identity
from final_selection_v40 import OSLO, finalize
from model_outlook import model_pick
from prediction_sources import backed_predictions, parse_vitibet, vitibet_predictions


NOW = datetime.fromisoformat('2026-12-02T18:00:00+00:00')
START = NOW + timedelta(hours=2)
DAY = NOW.astimezone(OSLO).date()


def page(tip='1'):
    probabilities = ''.join(
        f'<div class="prob-head">{key}</div><div class="prob-val">{value}%</div>'
        for key, value in [('1', 66), ('X', 19), ('2', 15)])
    return f'''
      <div class="livescore-matches" data-date="{DAY}">
        <a class="livescore-match-row" data-status="scheduled" data-fid="42">
          <span class="local-time" data-time="{START.isoformat()}">21:00</span>
          <span class="livescore-team-name">Chelsea</span>
          <span class="livescore-team-name">Crystal Palace FC</span>
          {probabilities}
          <span class="tip-indicator-circle">{tip}</span>
          <span class="tip-indicator-circle">{tip}</span>
        </a>
      </div>'''


def fixtures():
    return [{'id': 123, 'status': 'TIMED', 'utcDate': START.isoformat(),
             'homeTeam': {'name': 'Chelsea FC'}, 'awayTeam': {'name': 'Crystal Palace FC'}}]


class PredictionSourcesTests(unittest.TestCase):
    def collect(self, matches, *, fetch=None):
        return vitibet_predictions(matches, NOW, DAY, oslo=OSLO, team_key=club_identity,
                                  fetch=fetch or (lambda day: parse_vitibet(page(), day)))

    def test_exact_fixture_only_and_outage(self):
        linked, report = self.collect(fixtures())
        self.assertEqual(linked['123'][0]['probabilities'], {'H': .66})
        self.assertEqual(report['matched'], 1)
        self.assertFalse(parse_vitibet(page('1X'), DAY))
        with self.assertRaises(ValueError):
            parse_vitibet(page(), DAY + timedelta(days=1))
        duplicate = dict(fixtures()[0], id=124)
        self.assertFalse(self.collect(fixtures() + [duplicate])[0])
        moved = dict(fixtures()[0], utcDate=(START + timedelta(minutes=5)).isoformat())
        self.assertFalse(self.collect([moved])[0])

        def unavailable(day):
            raise TimeoutError()
        linked, report = self.collect(fixtures(), fetch=unavailable)
        self.assertFalse(linked)
        self.assertEqual(report['state'], 'error')

    def test_source_candidate_checks_form_and_real_price(self):
        predictions = self.collect(fixtures())[0]['123']
        odds = {market: dict(price=price, books=4, lastUpdated=NOW.isoformat())
                for market, price in [('H', 1.65), ('U', 4), ('B', 6)]}
        model = {'sample': [8, 8], 'effectiveSample': [6, 6],
                 'probabilities': {'H': .69, 'U': .17, 'B': .14}}
        match = {'id': '123', 'home': 'Chelsea', 'away': 'Crystal Palace',
                 'kickoff': START.isoformat(), 'status': 'TIMED', 'odds': odds,
                 'model': model, 'predictions': predictions}

        def selection(m):
            return finalize({'matches': [m], 'localDate': DAY.isoformat()}, NOW)

        pick = selection(match)['safeBets'][0]
        self.assertEqual((pick['market'], pick['price'], pick['probability']), ('H', 1.65, .66))
        self.assertEqual(pick['predictionSources'], ['Vitibet'])
        self.assertFalse(selection(dict(match, odds={}))['safeBets'])
        too_short = {**odds, 'H': {**odds['H'], 'price': 1.24}}
        self.assertFalse(any(p.get('predictionSources') for p in
                             selection(dict(match, odds=too_short))['safeBets']))
        self.assertFalse(list(backed_predictions(dict(match, model=dict(model, sample=[4, 8])), NOW)))
        self.assertFalse(list(backed_predictions(dict(match, model=dict(
            model, probabilities={'H': .26, 'U': .30, 'B': .44})), NOW)))
        forecast = model_pick(match, 'fixture', NOW, backed=next(backed_predictions(match, NOW)))
        self.assertEqual(forecast['predictionSources'], ['Vitibet'])
        self.assertNotIn('price', forecast)
