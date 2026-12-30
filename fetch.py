"""Writes one forecast file for each place of the app: the Central Weather Administration's township forecast laid over Open-Meteo's.

Each file has the shape of an Open-Meteo reply, with more keys:
  made  when it was written (seconds since 1970)
  based when its Open-Meteo part was fetched
  cwa   true if the forecast of the Central Weather Administration is in it
  from  the first hour that comes from the Central Weather Administration
  was   what was forecast for the hours that now hold what the rain gauges measured
  seen  the hours that hold it
  uv    the highest UV index of each day
  air   what the nearest air quality station of the Ministry of Environment measured last

Usage: CWA_KEY=... MOENV_KEY=... python3 fetch.py <folder with the last files> <folder for the new ones>
While the last files are younger than 80 minutes, only the gauges are read, to stay within Open-Meteo's free limit.
"""
import gzip, json, math, os, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ZONE = timezone(timedelta(hours=8))
CWA = 'https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-D0047-%03d?format=JSON&Authorization='
STATIONS = 'https://opendata.cwa.gov.tw/api/v1/rest/datastore/%s?format=JSON&Authorization='
RADAR = 'https://cwaopendata.s3.ap-northeast-1.amazonaws.com/%s.json'  # the same open data as files, without a key
AIR = 'https://data.moenv.gov.tw/api/v2/aqx_p_432?limit=1000&sort=ImportDate%20desc&format=JSON&api_key='
HOURLY = 'temperature_2m,apparent_temperature,precipitation,precipitation_probability,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m,snowfall,relative_humidity_2m'
WINDS = {'北': 0, '東北': 45, '東': 90, '東南': 135, '南': 180, '西南': 225, '西': 270, '西北': 315}


def get(url, tries=4, headers={}):
    """The JSON behind an address. An error never names the address, because it can hold the key."""
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'Accept-Encoding': 'gzip', **headers}), timeout=60) as reply:
                body = reply.read()
                return json.loads(gzip.decompress(body) if reply.headers.get('Content-Encoding') == 'gzip' else body)
        except urllib.error.HTTPError as error:
            why = f'HTTP {error.code}'
            if error.code == 429:
                why += ' ' + error.read(200).decode(errors='replace')
            if error.code in (400, 401, 403, 404):
                break
        except (OSError, ValueError) as error:
            why = type(error).__name__
        if n < tries - 1:
            print(urllib.parse.urlsplit(url).netloc, why, flush=True)
            time.sleep(15 * (n + 1))
    raise RuntimeError(f'{urllib.parse.urlsplit(url).netloc}: {why}')


# ---------- Open-Meteo ----------

def meteo(host, places, more):
    """One reply for each place."""
    out = []
    for i in range(0, len(places), 50):
        part = places[i:i + 50]
        found = get(f'https://{host}?latitude=%s&longitude=%s&timezone=Asia%%2FTaipei&past_days=1&{more}' % (
            ','.join(str(p['lat']) for p in part), ','.join(str(p['lon']) for p in part)))
        if len(found) != len(part):
            raise RuntimeError('Open-Meteo: wrong number of places')
        out += found
        print(host, len(out), flush=True)
        time.sleep(8)  # 600 calls a minute are allowed, and a place with many values counts as more than one
    return out


def base(places):
    """Open-Meteo's forecast for all places, with fine dust where it can be had."""
    found = meteo('api.open-meteo.com/v1/forecast', places, f'forecast_days=9&hourly={HOURLY}&daily=sunrise,sunset,moonrise,moonset,moon_phase')
    counties = [p for p in places if p.get('county')]  # the model of the dust is so coarse that one point for each county will do
    try:
        air = meteo('air-quality-api.open-meteo.com/v1/air-quality', counties, 'forecast_days=7&hourly=pm2_5,dust')
        dusts = {p['code'][:5]: a['hourly'] for p, a in zip(counties, air)}
    except RuntimeError as error:
        print('no fine dust:', error)
        dusts = {}
    for place, forecast in zip(places, found):
        dust = dusts.get(place['code'][:5])
        if dust and dust['time'][0] == forecast['hourly']['time'][0]:
            forecast['hourly'].update(pm2_5=dust['pm2_5'], dust=dust['dust'])
    return [{'hourly': f['hourly'], 'daily': f['daily']} for f in found]


# ---------- Central Weather Administration ----------

def elements(reply):
    """{township code: {element: its times}}"""
    return {place['Geocode']: {e['ElementName']: e['Time'] for e in place['WeatherElement']}
            for county in reply['records']['Locations'] for place in county['Location']}


def township_forecasts(key):
    """The 3-day and the 1-week forecast of all townships. A county that fails is left out."""
    def load(number):
        begin = time.time()
        try:
            found = elements(get(CWA % number + urllib.parse.quote(key)))
            print(f'F-D0047-{number:03d}: {len(found)} townships, {time.time() - begin:.0f} s', flush=True)
            return found
        except (RuntimeError, KeyError, TypeError) as error:
            print(f'F-D0047-{number:03d} failed:', error if isinstance(error, RuntimeError) else 'unknown shape', flush=True)
            return {}
    near, week = {}, {}
    with ThreadPoolExecutor(8) as pool:
        for n, found in enumerate(pool.map(load, [i + d for i in range(1, 86, 4) for d in (0, 2)])):
            (week if n % 2 else near).update(found)
    return near, week


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None  # "-" and " " stand for no forecast


class Hours:
    """The hours of one place, counted from the first one of its Open-Meteo forecast."""

    def __init__(self, place):
        self.hourly = place['hourly']
        self.start = datetime.fromisoformat(self.hourly['time'][0]).replace(tzinfo=ZONE)
        self.count = len(self.hourly['time'])

    def index(self, text):
        return round((datetime.fromisoformat(text) - self.start).total_seconds() / 3600)

    def spans(self, times):
        """(first hour, last hour, values) of each period. Like Open-Meteo's sums, an hour stands for the 60 minutes before it."""
        for t in times:
            a, b = max(self.index(t['StartTime']) + 1, 0), min(self.index(t['EndTime']), self.count - 1)
            if a <= b:
                yield a, b, t['ElementValue'][0]

    def points(self, times, name):
        """{hour: value} of an element that is given for moments"""
        found = {self.index(t['DataTime']): number(t['ElementValue'][0].get(name)) for t in times}
        return {i: v for i, v in found.items() if v is not None and 0 <= i < self.count}


def between(points):
    """Fills the hours between known ones on a straight line."""
    keys, out = sorted(points), dict(points)
    for a, b in zip(keys, keys[1:]):
        for i in range(a + 1, b):
            out[i] = points[a] + (points[b] - points[a]) * (i - a) / (b - a)
    return out


def clouds(words):
    """The least and the most cloud, in percent, that fit the words. The limits are those of the app's own words."""
    sky = words.split('短暫')[0].split('局部')[0].split('午後')[0].split('陣雨')[0].split('雷')[0]
    for word, low, high in (('晴時多雲', 28, 46), ('多雲時晴', 38, 49), ('多雲時陰', 77, 87), ('陰時多雲', 80, 89),
                            ('晴', 0, 20), ('多雲', 55, 70), ('陰', 92, 100)):
        if word in sky:
            return low, high
    return (80, 100) if any(c in words for c in '雨雪雷') else None


SPOTTY = '短暫', '陣雨', '局部', '零星'


def falling(words):
    """(weather code, least millimetres an hour) of the rain or snow in the words, or None when it stays dry"""
    if '雷' in words:
        return 95, 1.5
    if '雪' in words and '雨' not in words:
        return 73, .7
    if '豪雨' in words:
        return 65, 15
    if '大雨' in words:
        return 65, 8
    if '雨' in words:
        return (61, .4) if any(w in words for w in SPOTTY) else (63, 1)
    return None


def paint(h, a, b, words, short):
    """Gives the hours a to b the weather that the words tell of. The chance of rain must be in `h` already."""
    limits = clouds(words)
    if limits:
        for i in range(a, b + 1):
            h['cloud_cover'][i] = round(min(max(h['cloud_cover'][i] or 0, limits[0]), limits[1]))
    fall = falling(words)
    wet = range(a, b + 1)
    if fall and not short:  # half a day: rain at the hours when Open-Meteo has it, else in the middle
        hours = [i for i in wet if '午後' not in words or 12 < i % 24 <= 19]
        wet = [i for i in hours if (h['precipitation'][i] or 0) >= .1] or hours[len(hours) // 4:len(hours) - len(hours) // 4]
    elif fall and any(w in words for w in SPOTTY):  # rain now and then: only in the hours when Open-Meteo has it too, or when it is likely
        wet = [i for i in wet if (h['precipitation'][i] or 0) >= .1 or (h['precipitation_probability'][i] or 0) >= 50]
    for i in range(a, b + 1):
        if fall and i in wet:
            code, least = fall
            h['precipitation'][i] = round(max(h['precipitation'][i] or 0, least), 1)
            cold = '雪' in words and (h['temperature_2m'][i] or 9) <= 1.5
            h['weather_code'][i] = 73 if cold else 63 if code == 73 else code
            h['snowfall'][i] = max(h['snowfall'][i] or 0, .5) if cold else 0
        else:
            h['precipitation'][i] = h['snowfall'][i] = 0
            cover = h['cloud_cover'][i] or 0
            h['weather_code'][i] = 45 if '霧' in words else 0 if cover < 25 else 2 if cover < 75 else 3


def lay_week(hours, week, after):
    """The half days after the hour `after`: Open-Meteo's curve, moved to the highest and lowest temperature of the official forecast."""
    h, shift = hours.hourly, {}
    for name, value, best in (('最高溫度', 'MaxTemperature', max), ('最低溫度', 'MinTemperature', min)):
        for a, b, v in hours.spans(week.get(name, [])):
            day = 6 < a % 24 <= 18
            known = [i for i in range(a, b + 1) if i > after and h['temperature_2m'][i] is not None]
            if day == (best is max) and len(known) > 6 and number(v.get(value)) is not None:
                i = best(known, key=lambda i: h['temperature_2m'][i])
                shift[i] = number(v[value]) - h['temperature_2m'][i]
    if shift:
        first, last, line = min(shift), max(shift), between(shift)
        for i in range(max(after + 1, 0), hours.count):
            for name in ('temperature_2m', 'apparent_temperature'):
                if h[name][i] is not None:
                    h[name][i] = round(h[name][i] + line.get(min(max(i, first), last)), 1)
    for a, b, v in hours.spans(week.get('風速', [])):
        speed = number(v.get('WindSpeed'))
        if speed is not None:
            for i in range(max(a, after + 1), b + 1):
                h['wind_speed_10m'][i] = round(speed * 3.6, 1)
    for a, b, v in hours.spans(week.get('12小時降雨機率', [])):
        chance = number(v.get('ProbabilityOfPrecipitation'))
        if chance is not None:
            for i in range(max(a, after + 1), b + 1):
                h['precipitation_probability'][i] = round(chance)
    for a, b, v in hours.spans(week.get('平均相對濕度', [])):  # Open-Meteo's curve, moved to the official mean of the half day
        mean, a = number(v.get('RelativeHumidity')), max(a, after + 1)
        known = [i for i in range(a, b + 1) if h['relative_humidity_2m'][i] is not None]
        if mean is not None and known:
            off = mean - sum(h['relative_humidity_2m'][i] for i in known) / len(known)
            for i in known:
                h['relative_humidity_2m'][i] = round(min(max(h['relative_humidity_2m'][i] + off, 0), 100))
    for a, b, v in hours.spans(week.get('天氣現象', [])):
        if b > after:
            paint(h, max(a, after + 1), b, v['Weather'], short=False)


def lay_near(hours, near):
    """The next three days."""
    h = hours.hourly
    for name, value, to in (('溫度', 'Temperature', 'temperature_2m'), ('體感溫度', 'ApparentTemperature', 'apparent_temperature')):
        for i, v in between(hours.points(near.get(name, []), value)).items():
            h[to][i] = round(v, 1)
    for i, v in between(hours.points(near.get('相對濕度', []), 'RelativeHumidity')).items():
        h['relative_humidity_2m'][i] = round(v)
    for i, v in between(hours.points(near.get('風速', []), 'WindSpeed')).items():
        h['wind_speed_10m'][i] = round(v * 3.6, 1)
    for t in near.get('風向', []):
        i, way = hours.index(t['DataTime']), t['ElementValue'][0].get('WindDirection', '').strip('偏風')
        if way in WINDS:
            for j in range(max(i, 0), min(i + 3, hours.count)):
                h['wind_direction_10m'][j] = WINDS[way]
    for a, b, v in hours.spans(near.get('3小時降雨機率', [])):
        chance = number(v.get('ProbabilityOfPrecipitation'))
        if chance is not None:
            h['precipitation_probability'][a:b + 1] = [round(chance)] * (b + 1 - a)
    for a, b, v in hours.spans(near.get('天氣現象', [])):
        paint(h, a, b, v['Weather'], short=True)


def ultraviolet(week, last):
    """{day: the highest UV index of that day}. The forecast drops a day once it has begun, so the last file still knows today."""
    yesterday = (datetime.now(ZONE) - timedelta(days=1)).strftime('%Y-%m-%d')
    found = {day: v for day, v in ((last or {}).get('uv') or {}).items() if day >= yesterday}
    for t in week.get('紫外線指數', []):
        value = number(t['ElementValue'][0].get('UVIndex'))
        if value is not None and value >= 0:
            found[t['StartTime'][:10]] = round(value)
    return found


def lay(place, near, week, last, foggy):
    """Lays the official forecast over Open-Meteo's, and keeps the official hours of the last file that have passed since."""
    hours = Hours(place)
    known = sorted(hours.points(near.get('溫度', []), 'Temperature'))
    if not known or '天氣現象' not in near:
        return
    # The shapes come from the net, so a surprise in one place must not spoil the others: work on a copy.
    copy = Hours({'hourly': {k: list(v) for k, v in place['hourly'].items()}})
    if not foggy:
        copy.hourly['weather_code'] = [3 if c in (45, 48) else c for c in copy.hourly['weather_code']]
    end = max(b for _, b, _ in hours.spans(near['天氣現象']))
    lay_week(copy, week, end)
    lay_near(copy, near)
    first = known[0]
    if last and last.get('cwa'):
        old = last['hourly']
        where = {t: i for i, t in enumerate(old['time'])}
        names = [n for n in HOURLY.split(',') if n in old]
        begin = first
        for i in range(first + 1):  # the hour `first` still holds the weather of the 60 minutes before it
            j = where.get(copy.hourly['time'][i])
            if j is None or copy.hourly['time'][i] < last['from']:
                continue
            begin = min(begin, i)
            for n in names:
                if i < first or n in ('precipitation', 'snowfall', 'weather_code', 'precipitation_probability'):
                    copy.hourly[n][i] = old[n][j]
            fresh = place['hourly']
            if old['time'][j] not in last.get('seen', []) and (old['precipitation'][j] or 0) >= .1 > (fresh['precipitation'][i] or 0) and (old['precipitation_probability'][j] or 0) < 50:
                # unlikely rain that has not come, as Open-Meteo knows by now
                copy.hourly['precipitation'][i] = copy.hourly['snowfall'][i] = 0
                cover = copy.hourly['cloud_cover'][i] or 0
                copy.hourly['weather_code'][i] = 0 if cover < 25 else 2 if cover < 75 else 3
        first = begin
    place['hourly'] = copy.hourly
    place['cwa'] = True
    place['from'] = copy.hourly['time'][first]
    if last and last.get('seen'):
        place['seen'] = last['seen']


# ---------- what the stations measure ----------

def stations(key):
    """The rain gauges, the skies and the thermometers of the stations, as (latitude, longitude, value), without those that have been silent for long"""
    def load(name, silent=2700):
        found = []
        for s in get(STATIONS % name + urllib.parse.quote(key))['records']['Station']:
            try:
                spot = next(c for c in s['GeoInfo']['Coordinates'] if c['CoordinateName'] == 'WGS84')
                if time.time() - datetime.fromisoformat(s['ObsTime']['DateTime']).timestamp() < silent:
                    found.append((float(spot['StationLatitude']), float(spot['StationLongitude']), s.get('RainfallElement') or {**s['WeatherElement'], 'high': s['GeoInfo'].get('StationAltitude')}))
            except (KeyError, StopIteration, TypeError, ValueError):
                continue
        print(f'{name}: {len(found)} stations', flush=True)
        return found
    gauges = []
    for lat, lon, v in load('O-A0002-001'):
        ten, hour = (number(v[k]['Precipitation']) for k in ('Past10Min', 'Past1hr'))
        if ten is not None and hour is not None and min(ten, hour) >= 0:  # negative numbers stand for a fault
            gauges.append((lat, lon, (ten, hour)))
    staffed = load('O-A0003-001')
    warm = []
    for lat, lon, v in staffed + load('O-A0001-001', 5400):  # these report once an hour
        degrees, high = number(v.get('AirTemperature')), number(v['high'])
        if degrees is not None and high is not None and -20 < degrees < 45:
            warm.append((lat, lon, (degrees, high)))
    return gauges, [(lat, lon, v['Weather']) for lat, lon, v in staffed if v['Weather'] != '-99'], list({s[:2]: s for s in reversed(warm)}.values())  # some are in both lists


def degrees_now(place, warm):
    """The temperature at a place, from the three nearest stations at about its height; None when there is none. It falls by 0.6 degrees every 100 metres."""
    high = place.get('alt')
    if high is None:
        return None
    level = [(lat, lon, (lat, lon, degrees + (own - high) * .006)) for lat, lon, (degrees, own) in warm if abs(own - high) < 150]
    near = nearest(place, level, 3, 12)
    if not near:
        return None
    parts = [(1 / max(math.hypot((lat - place['lat']) * 111, (lon - place['lon']) * 111 * math.cos(math.radians(place['lat']))), 1), v) for lat, lon, v in near]
    middle = sorted(v for _, v in parts)[len(parts) // 2]
    parts = [(w, v) for w, v in parts if abs(v - middle) < 3]  # a broken thermometer among three
    return sum(w * v for w, v in parts) / sum(w for w, _ in parts)


def unadjust(forecast, now=None):
    """Gives this hour and those to come the temperatures of the forecast back."""
    h = forecast['hourly']
    for t, values in forecast.pop('unadjusted', {}).items():
        if t >= this_hour(now) and t in h['time']:
            i = h['time'].index(t)
            h['temperature_2m'][i], h['apparent_temperature'][i] = values


def adjust(place, forecast, warm, now=None):
    """Lets the forecast begin at the measured temperature: the difference counts in full this hour and the next, and fades within six hours."""
    h, begin = forecast['hourly'], this_hour(now)
    unadjust(forecast, now)
    measured = degrees_now(place, warm)
    if measured is None or begin not in h['time'] or h['temperature_2m'][h['time'].index(begin)] is None:
        return None
    first = h['time'].index(begin)
    off = max(-6, min(6, measured - h['temperature_2m'][first]))
    kept = {}
    for k, share in enumerate((1, 1, .8, .6, .4, .2)):
        i = first + k
        if i < len(h['time']) and h['temperature_2m'][i] is not None:
            kept[h['time'][i]] = [h['temperature_2m'][i], h['apparent_temperature'][i]]
            for n in ('temperature_2m', 'apparent_temperature'):
                if h[n][i] is not None:
                    h[n][i] = round(h[n][i] + off * share, 1)
    forecast['unadjusted'] = kept
    return off


def nearest(place, found, count, limit):
    """The values of the nearest stations, at most `limit` kilometres away"""
    def far(s):
        return math.hypot((s[0] - place['lat']) * 111, (s[1] - place['lon']) * 111 * math.cos(math.radians(place['lat'])))
    return [s[2] for s in sorted((s for s in found if far(s) <= limit), key=far)[:count]]


def rain_now(gauges, sky):
    """Millimetres an hour that fall now, 0 when it is dry, None when the stations do not tell. A gauge counts steps of half a millimetre, so a drizzle can escape it."""
    seen = any('雨' in w for w in sky)
    if not gauges:
        return .4 if seen else None
    wet = [ten for ten, _ in gauges if ten > 0]
    if gauges[0][0] > 0 or len(wet) > 1:
        return round(min(sum(wet) / len(wet) * 6, max(max(hour for _, hour in gauges) * 2, .5)), 1)
    if seen:
        return .4
    return 0 if len(gauges) > 1 and all(hour == 0 for _, hour in gauges) else None


def radar():
    """What the radar estimates for the past hour and expects for the next one: two functions that give the millimetres at a place, None outside the map"""
    def load(name):
        data = get(RADAR % name, 2)['cwaopendata']['dataset']
        about = data['datasetInfo']['parameterSet']
        west, south, step = (float(about[k]) for k in ('StartPointLongitude', 'StartPointLatitude', 'GridResolution'))
        wide, tall = int(about['GridDimensionX']), int(about['GridDimensionY'])
        values = [float(v) for v in data['contents']['content'].replace('\n', ',').split(',') if v.strip()]
        if len(values) != wide * tall:
            raise ValueError('radar: wrong size')
        if time.time() - datetime.fromisoformat(about['DateTime']).timestamp() > 2700:
            raise ValueError('radar: too old')

        def at(place):
            x, y = round((place['lon'] - west) / step), round((place['lat'] - south) / step)
            return values[y * wide + x] if 0 <= x < wide and 0 <= y < tall else None
        return at
    return load('Observation/O-B0045-001'), load('Forecast/F-B0046-001')


def drizzles(place, maps):
    """True if the radar sees a light rain that fell in the past hour and goes on. Gauges miss it, as they count steps of half a millimetre."""
    past, coming = (at(place) for at in maps)
    return past is not None and coming is not None and past >= .25 and coming >= .2


DRIZZLE = .3  # millimetres an hour; the app calls it rain from 0.2 on
MEASURED = 'precipitation', 'weather_code', 'cloud_cover'


def this_hour(now=None):
    return datetime.fromtimestamp(now or time.time(), ZONE).strftime('%Y-%m-%dT%H:00')


def restore(forecast, now=None):
    """Gives an hour still to come its forecast back."""
    h = forecast['hourly']
    for t, values in forecast.pop('was', {}).items():
        if t > this_hour(now) and t in h['time']:
            for n, v in zip(MEASURED, values):
                h[n][h['time'].index(t)] = v


def measure(place, forecast, gauges, sky, now=None, maps=None):
    """Puts what the stations measure into the hours around now."""
    h = forecast['hourly']
    restore(forecast, now)
    where = {t: i for i, t in enumerate(h['time'])}
    clock, begin = datetime.fromtimestamp(now or time.time(), ZONE), this_hour(now)
    seen = [t for t in forecast.pop('seen', []) if t in where and t <= begin]
    mm = rain_now(nearest(place, gauges, 3, 10), nearest(place, sky, 1, 10))
    told = mm
    if not mm and maps and drizzles(place, maps):
        mm = DRIZZLE
    i = where.get(begin)
    if mm is not None and i is not None and i + 1 < len(h['time']):
        was = {}
        # The app draws a mixture of two hours, so from half past on the hour after the next shows already; it stays dry when it was to rain little.
        dry_on = not mm and clock.minute >= 30 and i + 2 < len(h['time']) and (h['precipitation'][i + 2] or 0) < 1
        # A drizzle is so little that this mixture would soon fall below what the app calls rain, so it needs the hour after the next too.
        wet_on = mm == DRIZZLE and clock.minute >= 30 and i + 2 < len(h['time'])
        for j in (i, i + 1, i + 2) if dry_on or wet_on else (i, i + 1):
            if (h['snowfall'][j] or 0) > 0 or h['temperature_2m'][j] is None or h['temperature_2m'][j] < 2:
                continue  # the gauges do not measure snow
            if mm == DRIZZLE and (told is None or j == i + 2) and (h['precipitation'][j] or 0) >= DRIZZLE:
                continue  # the forecast has rain already, and no gauge speaks against it
            was[h['time'][j]] = [h[n][j] for n in MEASURED]
            seen.append(h['time'][j])
            if mm:
                h['cloud_cover'][j] = max(h['cloud_cover'][j] or 0, 80)
                if h['weather_code'][j] not in (95, 96, 99):
                    h['weather_code'][j] = 51 if mm == DRIZZLE else 61 if mm < 2.5 else 63 if mm < 8 else 65
            elif (h['weather_code'][j] or 0) >= 50:
                cover = h['cloud_cover'][j] or 0
                h['weather_code'][j] = 0 if cover < 25 else 2 if cover < 75 else 3
            h['precipitation'][j] = mm
        if was:
            forecast['was'] = was
    if seen:
        forecast['seen'] = sorted(set(seen))
    return mm


def air_stations(key):
    """The stations for air quality, as (latitude, longitude, {aqi, pm, pm10, site, at})"""
    reply = get(AIR + urllib.parse.quote(key), headers={'User-Agent': 'weather-data/1.0'})  # since 2026-12-30 their site turns Python's own name away (403, error code 1010)
    found = {}
    for s in reply if isinstance(reply, list) else reply['records']:
        try:
            aqi, at = number(s['aqi']), datetime.strptime(s['publishtime'].replace('/', '-')[:16], '%Y-%m-%d %H:%M').replace(tzinfo=ZONE).timestamp()
            if aqi is None or aqi < 0 or not -600 < time.time() - at < 10800:
                continue
            pm = number(s.get('pm2.5_avg'))
            if s['sitename'] not in found or at > found[s['sitename']][2]['at']:
                found[s['sitename']] = float(s['latitude']), float(s['longitude']), {'aqi': round(aqi), 'pm': pm, 'pm10': number(s.get('pm10_avg')), 'site': s['sitename'], 'at': int(at)}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    print(f'air quality: {len(found)} stations', flush=True)
    return list(found.values())


# ---------- all together ----------

def renew(places, lasts, key):
    """New forecasts for all places"""
    near, week = township_forecasts(key)
    if not near:
        sys.exit('No forecast from the Central Weather Administration.')
    laid = 0
    try:
        forecasts = base(places)
    except RuntimeError as error:  # the free limit is per address, and GitHub's machines share theirs
        if not all(lasts) or time.time() - min(f['based'] for f in lasts) > 172800:
            sys.exit(f'No forecast to lay the official one over: {error}')
        print('goes on with the last files:', error)
        forecasts = [{'hourly': {k: list(v) for k, v in f['hourly'].items()}, 'daily': f['daily'], 'based': f['based']} for f in lasts]
    for place, forecast, last in zip(places, forecasts, lasts):
        now = int(time.time())
        forecast.update(key=place['key'], made=now, based=forecast.get('based', now), cwa=False)
        if last and last.get('air'):
            forecast['air'] = last['air']
        try:
            forecast['uv'] = ultraviolet(week.get(place['code'], {}), last)
            lay(forecast, near.get(place['code'], {}), week.get(place['code'], {}), last, place.get('foggy', False))
        except (KeyError, IndexError, TypeError, ValueError) as error:
            print(place['key'], 'keeps Open-Meteo alone:', repr(error))
        laid += forecast['cwa']
    print(f'{laid} of {len(places)} places have the official forecast')
    return forecasts


def main(old, new):
    places = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'places.json')))
    key = os.environ['CWA_KEY'].strip()
    lasts = [read(old, p['key']) for p in places]
    for last in filter(None, lasts):
        restore(last)
        unadjust(last)
    if all(lasts) and time.time() - min(f['made'] for f in lasts) < 4800 and not os.environ.get('RENEW'):
        forecasts = lasts
    else:
        forecasts = renew(places, lasts, key)
    try:
        gauges, sky, warm = stations(key)
        try:
            maps = radar()
        except (RuntimeError, KeyError, TypeError, ValueError) as error:
            print('no radar:', repr(error))
            maps = None
        told = [measure(p, f, gauges, sky, maps=maps) for p, f in zip(places, forecasts)]
        print(f'rain now: {sum(bool(m) for m in told)}, of these drizzle seen by the radar: {told.count(DRIZZLE)}, dry: {told.count(0)}, unknown: {told.count(None)}')
        offs = [o for o in (adjust(p, f, warm) for p, f in zip(places, forecasts)) if o is not None]
        print(f'temperature measured for {len(offs)} places, differs from the forecast by {sum(map(abs, offs)) / max(len(offs), 1):.1f} degrees on average')
    except (RuntimeError, KeyError, TypeError, ValueError) as error:
        print('no measurements:', repr(error))
    for forecast in forecasts:
        if time.time() - forecast.get('air', {}).get('at', 0) > 10800:
            forecast.pop('air', None)
    if os.environ.get('MOENV_KEY', '').strip():
        try:
            air = air_stations(os.environ['MOENV_KEY'].strip())
            for place, forecast in zip(places, forecasts):
                near = nearest(place, air, 1, 25)
                if near:
                    forecast['air'] = near[0]
            print(f"air quality for {sum('air' in f for f in forecasts)} places")
        except (RuntimeError, KeyError, TypeError, ValueError) as error:
            print('no air quality:', repr(error))
    os.makedirs(new, exist_ok=True)
    for place, forecast in zip(places, forecasts):
        write(new, place['key'], forecast)
    write(new, 'counties', [f for p, f in zip(places, forecasts) if p.get('county')])


def read(folder, name):
    try:
        with open(os.path.join(folder, name + '.json')) as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def write(folder, name, value):
    with open(os.path.join(folder, name + '.json'), 'w') as file:
        json.dump(value, file, separators=(',', ':'))


if __name__ == '__main__':
    main(*sys.argv[1:3])
