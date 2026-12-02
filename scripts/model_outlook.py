"""Publish form forecasts for upcoming fixtures without a usable bookmaker price."""
from datetime import timedelta

from final_selection_v40 import OSLO, dt, fixture_key, market_identity, market_label, quote
from odds_budget_v55 import atomic_json
from quality_monitor_v42 import read_json
from result_sources_v51 import fixture_identity
from publication_policy_v53 import publication_locks
from prediction_sources import backed_predictions

MARKETS = ('H', 'B', 'U', 'O25', 'U25')
WINDOW = timedelta(hours=24)
OUTLOOK = 'site/data/model-outlook.json'


def read_outlook(root):
    data = read_json(root / OUTLOOK)
    return data if isinstance(data, dict) and isinstance(data.get('picks'), list) else {}


def model_pick(match, key, now, *, backed=None):
    model = match.get('model')
    if not isinstance(model, dict):
        return None
    sample = model.get('sample')
    if not isinstance(sample, (list, tuple)) or len(sample) != 2 or not all(
            type(count) is int and count >= 5 for count in sample):
        return None
    probabilities = model.get('probabilities')
    if not isinstance(probabilities, dict):
        return None
    choices = []
    for market in MARKETS:
        probability = probabilities.get(market)
        if type(probability) in (float, int) and 0.5 < probability <= 1:
            choices.append((probability, market))
    if not choices:
        return None
    tags = {}
    probability, market = max(choices)
    if backed:
        market, probability, prediction = backed
        tags = {'predictionSources': [prediction['source']], 'predictionSourceUrl': prediction['url']}
    return {
        **tags,
        'fixtureKey': fixture_key(match), 'publicationKey': key, 'matchId': str(match['id']),
        'home': match['home'], 'away': match['away'], 'league': match.get('league') or 'Fotball',
        'kickoff': match['kickoff'], 'market': market, 'label': market_label(market),
        'probability': round(probability, 4), 'modelOnly': True, 'analysedAt': now.isoformat(),
    }


def feed_unavailable(match_id, status):
    if match_id.startswith('sm-match:'):
        return (status.get('sportmonks') or {}).get('state') == 'unavailable'
    if match_id.startswith(('odds:', 'apf:')):
        return False  # A changed discovery list does not reconfirm this fixture.
    return status.get('fixtures') == 'error'


def publish_outlook(root, snapshot, now):
    """Reconcile the dates covered by this analysis with still-valid earlier forecasts."""
    old = read_outlook(root)
    last_update = dt(old.get('generatedAt'))
    if last_update and last_update > now:
        return

    locks = publication_locks(root, now)
    blocked = set(locks)
    observed_keys, observed_ids, missing_form = set(), set(), set()
    ranked = []
    for match in snapshot.get('matches') or []:
        if not isinstance(match, dict) or not match.get('id'):
            continue
        key, start = fixture_identity(match), dt(match.get('kickoff'))
        observed_ids.add(str(match['id']))
        if not key or not start:
            continue
        observed_keys.add(key)
        if match.get('status') not in ('SCHEDULED', 'TIMED') or not now < start <= now + WINDOW:
            blocked.add(key)
            continue
        odds = match.get('odds') or {}
        backed = next((p for p in backed_predictions(match, now) if p[1] > .5), None)
        if not isinstance(odds, dict) or (not backed and any(
                market_identity(code) and quote(value, now, min_books=1) for code, value in odds.items())):
            blocked.add(key)
            continue
        pick = model_pick(match, key, now, backed=backed)
        if pick:
            ranked.append(pick)
        elif match.get('model') is None:
            missing_form.add((key, start))

    # A shortened history fetch can temporarily omit the model for a match
    # whose teams and kickoff the fixture feed still confirms.
    status = snapshot.get('dataStatus') or {}
    target = snapshot.get('localDate') or now.astimezone(OSLO).date().isoformat()
    expiry = dt(old.get('expiresAt'))
    previous = {}
    if expiry and expiry > now:
        for pick in old['picks']:
            if not isinstance(pick, dict) or pick.get('modelOnly') is not True:
                continue
            key, start = fixture_identity(pick), dt(pick.get('kickoff'))
            analysed = dt(pick.get('analysedAt')) or last_update
            probability, mid = pick.get('probability'), str(pick.get('matchId') or '')
            if (not key or not mid or key in blocked or not start or not analysed
                    or not (analysed <= now < start <= min(expiry, analysed + WINDOW))
                    or type(probability) not in (int, float) or not 0.5 < probability <= 1
                    or pick.get('market') not in MARKETS or pick.get('price') is not None):
                continue
            outside_preview = start.astimezone(OSLO).date().isoformat() < target
            absent = mid not in observed_ids and key not in observed_keys
            if (key, start) in missing_form or (absent and (outside_preview or feed_unavailable(mid, status))):
                previous[key] = dict(pick, publicationKey=key, analysedAt=analysed.isoformat())

    def order(pick):
        return -bool(pick.get('predictionSources')), -pick['probability'], dt(pick['kickoff']), pick['publicationKey'], pick['matchId']

    chosen = {}
    for pick in sorted(ranked, key=order):
        key = pick['publicationKey']
        if key not in blocked:
            chosen.setdefault(key, pick)
    picks = sorted((previous | chosen).values(), key=order)
    # An outage alone cannot make an older forecast look newly analysed.
    if old and old['picks'] == picks:
        return
    if not old and not picks and status.get('fixtures') != 'ok':
        return
    atomic_json(root / OUTLOOK, {
        'generatedAt': now.isoformat(), 'expiresAt': (now + WINDOW).isoformat(), 'picks': picks,
    })
