"""Read public pre-match picks and attach them only to confirmed fixtures."""

import re
from collections import defaultdict
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlencode
from urllib.request import Request, urlopen

VITIBET = 'https://www.vitibet.com/index.php'
MARKETS = {'1': 'H', 'X': 'U', '2': 'B'}
WINDOW = timedelta(hours=24)
STATUS = ('SCHEDULED', 'TIMED')


class VitibetPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.date = None
        self.rows = []
        self.row = None
        self.field = None

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        classes = set((data.get('class') or '').split())
        if tag == 'div' and 'livescore-matches' in classes:
            self.date = data.get('data-date')
        if tag == 'a' and 'livescore-match-row' in classes:
            self.row = defaultdict(list, {
                'id': data.get('data-fid'), 'status': data.get('data-status'),
            })
        if self.row is not None:
            if 'local-time' in classes:
                self.row['kickoff'] = data.get('data-time')
            fields = classes & {'livescore-team-name', 'prob-head', 'prob-val', 'tip-indicator-circle'}
            if fields and tag in ('div', 'span'):
                self.field = (tag, fields.pop(), [])

    def handle_data(self, data):
        if self.field:
            self.field[2].append(data)

    def handle_endtag(self, tag):
        if self.field and self.field[0] == tag:
            _, name, parts = self.field
            self.row[name].append(''.join(parts).strip())
            self.field = None
        if tag == 'a' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
            self.field = None


def parse_vitibet(html, day):
    page = VitibetPage()
    page.feed(html)
    page.close()
    if page.date != day.isoformat():
        raise ValueError('Vitibet returned a different day or unknown layout')
    picks = []
    for row in page.rows:
        if row['status'] != 'scheduled' or not re.fullmatch(r'\d+', row['id'] or ''):
            continue
        teams = row['livescore-team-name']
        tips = set(row['tip-indicator-circle'])
        values = [int(s[:-1]) for s in row['prob-val'] if re.fullmatch(r'\d{1,3}%', s)]
        headers = [name for name in row['prob-head'] if name != 'INDEX']
        if len(teams) != 2 or not all(teams) or len(tips) != 1 or len(values) != 3 or headers != list(MARKETS):
            continue
        market = MARKETS.get(next(iter(tips)))
        if not market or not all(0 <= n <= 100 for n in values) or not 99 <= sum(values) <= 101:
            continue
        try:
            kickoff = datetime.fromisoformat(row['kickoff'])
        except (KeyError, TypeError, ValueError):
            continue
        if kickoff.utcoffset() is None:
            continue
        probability = dict(zip(MARKETS.values(), values))[market] / 100
        if probability <= 0:
            continue
        picks.append((kickoff, *teams, {
            'source': 'Vitibet', 'entry': 'web', 'market': market,
            'probabilities': {market: probability},
            'url': VITIBET + '?' + urlencode({'clanek': 'match-detail', 'sekce': 'fotbal',
                                             'lang': 'en', 'fixture_id': row['id']}),
        }))
    return picks


def fetch_vitibet(day):
    query = urlencode({'clanek': 'quicktips', 'lang': 'en', 'sekce': 'fotbal', 'date': day.isoformat()})
    request = Request(VITIBET + '?' + query, headers={'User-Agent': 'OddsGeneratoren3000/1.0'})
    limit = 3_000_000
    with urlopen(request, timeout=12) as response:
        payload = response.read(limit + 1)
        if len(payload) > limit:
            raise ValueError('Vitibet response exceeds size limit')
        return parse_vitibet(payload.decode(response.headers.get_content_charset() or 'utf-8'), day)


def vitibet_predictions(fixtures, now, day, *, oslo, team_key, fetch=fetch_vitibet):
    """Join a single exact kickoff and ordered pair of clubs, or discard the tip."""
    index = defaultdict(set)
    for match in fixtures:
        if not match.get('id') or match.get('status') not in STATUS:
            continue
        try:
            start = datetime.fromisoformat(match['utcDate'])
        except (KeyError, ValueError, TypeError):
            continue
        if start.tzinfo is None or not now < start <= now + WINDOW:
            continue
        for home in team_names(match.get('homeTeam') or {}, team_key):
            for away in team_names(match.get('awayTeam') or {}, team_key):
                index[start, home, away].add(str(match['id']))

    linked = defaultdict(list)
    days = {start.astimezone(oslo).date() for start, _, _ in index}
    report = {'state': 'no_fixtures', 'read': 0, 'matched': 0, 'failedDates': []}
    for date in sorted(days & {day, day + timedelta(days=1)}):
        try:
            picks = fetch(date)
        except (OSError, ValueError, LookupError):
            report['failedDates'].append(date.isoformat())
            continue
        report['state'] = 'empty'
        report['read'] += len(picks)
        for start, home, away, prediction in picks:
            ids = index.get((start, team_key(home), team_key(away)), ())
            if len(ids) == 1:
                linked[next(iter(ids))].append(dict(prediction, observedAt=now.isoformat()))
    # Identical rows can occur more than once across listings. Conflicts are ambiguous.
    result = {}
    for match_id, predictions in linked.items():
        if all(p == predictions[0] for p in predictions):
            result[match_id] = predictions[:1]
    report['matched'] = len(result)
    if result:
        report['state'] = 'ok'
    elif report['failedDates'] and report['state'] == 'no_fixtures':
        report['state'] = 'error'
    return result, report


def team_names(team, team_key):
    return {key for field in ('name', 'shortName') if (key := team_key(team.get(field)))}


def backed_predictions(match, now):
    """Yield an explicit source pick that agrees with the verified form model."""
    model = match.get('model') or {}
    sample = model.get('sample') or []
    if len(sample) != 2 or not all(type(count) is int and count >= 5 for count in sample):
        return
    effective = model.get('effectiveSample')
    if effective is not None and (not isinstance(effective, (list, tuple)) or len(effective) != 2
                                  or not all(type(count) in (int, float) and count >= 4 for count in effective)):
        return
    probabilities = model.get('probabilities') or {}
    leader = max(MARKETS.values(), key=lambda code: probabilities.get(code) or 0)
    try:
        kickoff = datetime.fromisoformat(match['kickoff'])
    except (KeyError, TypeError, ValueError):
        return
    for prediction in match.get('predictions') or []:
        if prediction.get('entry') != 'web' or prediction.get('market') != leader:
            continue
        try:
            observed = datetime.fromisoformat(prediction['observedAt'])
            source = prediction['probabilities'][leader]
            local = probabilities[leader]
            if not now - WINDOW <= observed <= now < kickoff or abs(source - local) > .15:
                continue
            if 0 < source <= 1 and 0 < local <= 1:
                yield leader, min(source, local), prediction
        except (KeyError, ValueError, TypeError):
            continue
