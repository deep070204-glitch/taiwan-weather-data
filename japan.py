"""Writes japan-<city>.json for the islands of Japan: what the Japan Meteorological Agency has published, passed on unchanged.

In Japan a forecast of one's own needs a permit, and a value that was corrected, mixed with others or filled in between counts as one's own
(https://www.jma.go.jp/jma/kishou/minkan/q_a_m.html). So nothing is computed here: a value that the agency does not give stays null.
The app shows Apple's weather first. These files are for phones that cannot have it.

  issued  when the agency published the three-hour forecast
  made    when this file was written (seconds since 1970)
  now     what the station measured last
  steps   the three-hour forecast: the weather and wind of the three hours, and the temperature at their beginning
  chances the chance of rain, for six hours each
  days    one entry a day; `trust` is the agency's own grade (A to C)

Usage: python3 japan.py <folder with the last files> <folder for the new ones>
"""
import json, os, re, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

ZONE = timezone(timedelta(hours=9))
SITE = 'https://www.jma.go.jp/bosai/'
# office, area of the forecasts, station
CITIES = {'tokyo': ('130000', '130010', '44132'), 'osaka': ('270000', '270000', '62078'), 'kyoto': ('260000', '260010', '61286'),
          'sapporo': ('016000', '016010', '14163'), 'naha': ('471000', '471010', '91197')}
OLDEST = 15 * 3600  # it is published at 5, 11 and 17 o'clock, so 12 hours lie between the last one and the first of the next day
# The words of the three-hour forecast: what the island draws, and the words in the languages of the app
WORDS = {'晴れ': ('clear', '晴', 'Clear'), 'くもり': ('cloudy', '陰', 'Cloudy'), '雨': ('rain', '雨', 'Rain'),
         '雪': ('snow', '雪', 'Snow'), '雨または雪': ('sleet', '雨或雪', 'Rain or snow')}
# The codes of the daily forecast, after the table on the agency's own page (bosai/forecast, TELOPS): what the island draws, and the words
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'japan-codes.json'), encoding='utf-8') as table:
    CODES = {code: (kind, zh, en) for code, (kind, ja, zh, en) in json.load(table).items()}


def get(path):
    with urllib.request.urlopen(urllib.request.Request(SITE + path, headers={'User-Agent': 'weather-data/1.0'}), timeout=30) as reply:
        return reply.read().decode()


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def told(table, name):
    kind, zh, en = table.get(name, (None, None, None))
    return {'kind': kind, 'zh': zh, 'en': en}


def area(series, *codes):
    """The area with the first of these codes that the forecast has"""
    found = {a['area']['code']: a for a in series['areas']}
    return next(found[c] for c in codes if c in found)


def steps(near):
    """The three-hour forecast, and the highest and lowest temperature of its days"""
    a, p = near['areaTimeSeries'], near['pointTimeSeries']
    if not len(a['timeDefines']) == len(a['weather']) == len(a['wind']) or not len(p['timeDefines']) == len(p['temperature']):
        raise ValueError('three-hour forecast: wrong length')
    degrees = {t['dateTime']: number(v) for t, v in zip(p['timeDefines'], p['temperature'])}
    found = []
    for t, weather, wind in zip(a['timeDefines'], a['weather'], a['wind']):
        if t['duration'] != 'PT3H':
            raise ValueError('three-hour forecast: another duration')
        speeds = [float(v) for v in wind['range'].split()]  # metres a second, lowest and highest
        found.append({'at': t['dateTime'][:16], 'hours': 3, 'ja': weather, **told(WORDS, weather), 'temp': degrees.get(t['dateTime']),
                      'wind': speeds or None, 'dir': wind['direction']})
    ends = {}
    for name, key in (('maxTemperature', 'high'), ('minTemperature', 'low')):
        for t, v in zip(p['timeDefines'], p[name]):
            if number(v) is not None:
                ends.setdefault(t['dateTime'][:10], {}).setdefault(key, number(v))
    return found, ends


def days(short, week, ends, code, office, station):
    """One entry a day: the newer short forecast first, then the weekly one. Each value comes whole from one of them.
    The weekly one of Hokkaido and Okinawa is for a wider area, which has the code of the office."""
    out = {}
    def put(date, **values):
        day = out.setdefault(date, dict.fromkeys(('code', 'kind', 'zh', 'en', 'high', 'low', 'pop', 'trust')))
        for k, v in values.items():
            if day[k] is None and v not in (None, ''):
                day[k] = v
    series = short['timeSeries'][0]
    for t, c in zip(series['timeDefines'], area(series, code)['weatherCodes']):
        put(t[:10], code=c, **told(CODES, c))
    for date, v in ends.items():
        if date in out:
            put(date, **v)
    series, warm = week['timeSeries'][:2]
    a, s = area(series, code, office), area(warm, station)
    for i, t in enumerate(series['timeDefines']):
        new = t[:10] not in out
        put(t[:10], pop=number(a['pops'][i]), trust=a['reliabilities'][i])
        if new:
            put(t[:10], code=a['weatherCodes'][i], **told(CODES, a['weatherCodes'][i]))
    for i, t in enumerate(warm['timeDefines']):
        put(t[:10], high=number(s['tempsMax'][i]), low=number(s['tempsMin'][i]))
    return [{'date': d, **out[d]} for d in sorted(out)]


def measured(station, at):
    """What the station measured. Each value comes with a mark, and only 0 stands for a good one."""
    def good(name):
        v = station.get(name)
        return v[0] if v and v[1] == 0 else None
    return {'at': at[:16], 'temp': good('temp'), 'hum': good('humidity'), 'wind': good('wind'), 'dir': good('windDirection'), 'rain': good('precipitation1h')}


def build(key, near, forecast, station, at, now):
    """One file"""
    office, code, number_ = CITIES[key]
    if near['firstAreaCode'] != code:
        raise ValueError('another area')
    if now - datetime.fromisoformat(near['reportDateTime']).timestamp() > OLDEST:
        raise ValueError('too old')
    short, week = forecast
    found, ends = steps(near)
    rain = short['timeSeries'][1]
    return {'key': key, 'source': 'jma', 'zone': 9, 'made': int(now), 'issued': near['reportDateTime'],
            'now': measured(station, at) if station else None, 'steps': found,
            'chances': [{'at': t[:16], 'hours': 6, 'pop': number(v)} for t, v in zip(rain['timeDefines'], area(rain, code)['pops'])],
            'days': days(short, week, ends, code, office, number_),
            'week_area': area(week['timeSeries'][0], code, office)['area'].get('name'),
            'credit': {'text': '出典：気象庁ホームページ', 'url': 'https://www.jma.go.jp/bosai/forecast/'}}


def main(old, new):
    now, stations, at = time.time(), {}, ''
    try:
        at = get('amedas/data/latest_time.txt').strip()
        if now - datetime.fromisoformat(at).timestamp() < 3600:
            stations = json.loads(get(f"amedas/data/map/{re.sub('[^0-9]', '', at[:19])}.json"))
    except (OSError, ValueError) as error:
        print('Japan, no measurements:', repr(error))
    os.makedirs(new, exist_ok=True)
    for key, (office, code, station) in CITIES.items():
        name = f'japan-{key}.json'
        try:
            file = build(key, json.loads(get(f'jmatile/data/wdist/VPFD/{code}.json')), json.loads(get(f'forecast/data/forecast/{office}.json')),
                         stations.get(station), at, now)
            text = json.dumps(file, ensure_ascii=False, separators=(',', ':'))
            strange = {s['ja'] for s in file['steps'] if not s['kind']} | {d['code'] for d in file['days'] if not d['kind']}
            print(key, file['issued'], f"{len(file['steps'])} steps, {len(file['days'])} days", f'without words: {sorted(strange)}' if strange else '')
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, StopIteration) as error:
            print('Japan,', key, 'keeps the last file:', repr(error))
            try:
                with open(os.path.join(old, name), encoding='utf-8') as last:
                    text = last.read()  # the app looks at `issued` itself
            except OSError:
                continue
        with open(os.path.join(new, name), 'w', encoding='utf-8') as out:
            out.write(text)


if __name__ == '__main__':
    main(*sys.argv[1:3])
