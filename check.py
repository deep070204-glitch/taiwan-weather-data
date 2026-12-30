"""Compares what the app showed with what the stations of the Central Weather Administration measured afterwards. It only reports; it changes no forecast.

Each run remembers the published forecasts. A measurement is held against the forecasts that were already on the phones at that moment, never against ones it was used for itself.

Usage: python3 check.py <published forecasts> <when they were published, seconds since 1970> <last report> <folder for the new one>
Writes state.json (what the next run needs), README.md (the report) and, only when something is badly wrong, notice.md.
"""
import json, os, sys, time
from datetime import datetime

import fetch
from fetch import ZONE, number, nearest

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = 300          # seconds until a new file has reached the phones
WET = .2             # millimetres an hour from which the app says rain
OFF = 3              # degrees that count as wrong
RAIN_RUN = 6         # so many measurements in a row with wrong rain (about an hour and a half) are worth a notice
HEAT_RUN = 3         # the same for the temperature (most stations report once an hour)
QUIET = 86400        # seconds between two notices
AIR_OLD = 8100       # seconds after which the newest air quality reading is too old; normally it is at most two hours old
DAYS = 14            # days that the report remembers
MISSED, FALSE, HEAT = 'missed', 'false', 'heat'


# ---------- what the app showed ----------

def snapshot(at, published):
    """The hours of a forecast that matter until the next files come: [temperatures, millimetres, snow falls], from the hour of publishing on"""
    h = published['hourly']
    begin = fetch.this_hour(at)
    if begin not in h['time']:
        return None
    i = h['time'].index(begin)
    return [h[n][i:i + 8] for n in ('temperature_2m', 'precipitation', 'snowfall')]


def shown(snap, start, moment):
    """(temperature, millimetres an hour) in the app at a moment, worked out like W8.day in the app's weather.js; None for what cannot be told"""
    x = (moment - start) / 3600

    def line(values, x):
        i = int(x)
        if x < 0 or i + 1 >= len(values) or values[i] is None or values[i + 1] is None:
            return None
        return values[i] + (values[i + 1] - values[i]) * (x - i)
    degrees, rain, snow = snap
    snowing = any(snow[max(int(x), 0):int(x) + 3])
    return line(degrees, x), None if snowing else line(rain, x + .5)  # an hour's rain stands for the 60 minutes before it


# ---------- what was measured ----------

def readings(name):
    """[(latitude, longitude, time, values)] of the stations, from the files that need no key"""
    out = []
    for s in fetch.get(fetch.RADAR % ('Observation/' + name), 3)['cwaopendata']['dataset']['Station']:
        try:
            spot = next(c for c in s['GeoInfo']['Coordinates'] if c['CoordinateName'] == 'WGS84')
            out.append((float(spot['StationLatitude']), float(spot['StationLongitude']), datetime.fromisoformat(s['ObsTime']['DateTime']).timestamp(),
                        s.get('RainfallElement') or {**s['WeatherElement'], 'high': s['GeoInfo'].get('StationAltitude')}))
        except (KeyError, StopIteration, TypeError, ValueError):
            continue
    return out


def measurements():
    gauges, warm, sky = [], {}, []
    for lat, lon, at, v in readings('O-A0002-001'):
        ten, hour = (number(v[k]['Precipitation']) for k in ('Past10Min', 'Past1hr'))
        if ten is not None and hour is not None and min(ten, hour) >= 0:
            gauges.append((lat, lon, (at, ten, hour)))
    for name in ('O-A0001-001', 'O-A0003-001'):  # a station in both counts with the second, which comes more often
        for lat, lon, at, v in readings(name):
            degrees, high = number(v.get('AirTemperature')), number(v['high'])
            if degrees is not None and high is not None and -20 < degrees < 45:
                warm[lat, lon] = (lat, lon, (at, degrees, high))
            if v.get('Weather') not in (None, '-99'):
                sky.append((lat, lon, v['Weather']))
    try:
        past = fetch.radar()[0]
    except (RuntimeError, KeyError, TypeError, ValueError) as error:
        print('no radar:', repr(error))
        past = None
    return gauges, list(warm.values()), sky, past


def rain_truth(place, gauges, sky, past):
    """(time, True for rain, False for dry), or None when it is not certain. One gauge alone proves nothing, as it may be broken."""
    if not nearest(place, gauges, 1, 5):
        return None
    near = nearest(place, gauges, 3, 10)
    at, ten, hour = near[0]
    rainy = any('雨' in w for w in nearest(place, sky, 1, 10))
    if ten > 0 and (rainy or any(h > 0 for _, _, h in near[1:])):
        return at, True
    seen = past(place) if past else None
    if len(near) > 1 and not rainy and all(h == 0 for _, _, h in near) and seen is not None and seen < .1:
        return at, False
    return None


def heat_truth(place, warm):
    """(time, degrees at the height of the place) of the nearest station, or None. A station that disagrees with both of its neighbours is left out."""
    high = place.get('alt')
    if high is None:
        return None
    level = [(lat, lon, (at, degrees + (own - high) * .006)) for lat, lon, (at, degrees, own) in warm if abs(own - high) < 150]
    if not nearest(place, level, 1, 5):
        return None
    near = nearest(place, level, 3, 15)
    if len(near) == 3 and all(abs(near[0][1] - d) > OFF for _, d in near[1:]):
        return None
    return near[0]


def without_station(warm):
    """How far the way the app works out a temperature is off at the stations themselves, when each is left out in turn: what to expect where there is no station"""
    offs = []
    level = [(lat, lon, (degrees, high)) for lat, lon, (_, degrees, high) in warm]
    for i, (lat, lon, (degrees, high)) in enumerate(level):
        if high < 500:
            found = fetch.degrees_now({'lat': lat, 'lon': lon, 'alt': high}, level[:i] + level[i + 1:])
            if found is not None:
                offs.append(abs(found - degrees))
    return offs


# ---------- comparing ----------

EMPTY = {'files': [], 'last': {}, 'runs': {}, 'days': {}, 'broad': 0, 'notice': 0, 'air': 0}
COUNTS = 'wet', MISSED, 'dry', FALSE, 'heats', 'sum', HEAT  # what is counted for each place and day


def in_force(files, moment):
    """The newest forecasts that were on the phones at a moment"""
    found = [f for f in files if f['at'] + CACHE <= moment]
    return max(found, key=lambda f: f['at']) if found else None


def compare(state, places, truths, now):
    """Counts right and wrong. `truths`: {key: (rain, heat)}. Gives the wrong ones of this run back, with what was shown and what was measured."""
    wrong, total = [], dict.fromkeys(COUNTS, 0)
    day = state['days'].setdefault(datetime.fromtimestamp(now, ZONE).strftime('%Y-%m-%d'), {})
    for place in places:
        key = place['key']
        last, runs = state['last'].setdefault(key, [0, 0]), state['runs'].setdefault(key, {})
        for kind, truth in enumerate(truths[key]):
            if truth is None:
                for n in (HEAT,) if kind else (MISSED, FALSE):
                    runs.pop(n, None)
                continue
            if truth[0] <= last[kind]:
                continue  # counted already
            file = in_force(state['files'], truth[0])
            snap = file and file['places'].get(key)
            value = shown(snap, file['start'], truth[0])[1 - kind] if snap else None
            if value is None:
                continue
            if last[kind] and truth[0] - last[kind] > 9000:
                for n in (HEAT,) if kind else (MISSED, FALSE):
                    runs.pop(n, None)  # too long ago to be one run
            last[kind] = truth[0]
            count = day.setdefault(key, [0] * len(COUNTS))

            def add(name, by=1):
                count[COUNTS.index(name)] = round(count[COUNTS.index(name)] + by, 2)
                total[name] += by
            if kind:
                add('heats'), add('sum', abs(value - truth[1]))
                bad = {HEAT: abs(value - truth[1]) >= OFF}
            else:
                add('wet' if truth[1] else 'dry')
                bad = {MISSED: truth[1] and value < WET, FALSE: not truth[1] and value >= WET}
            for name, is_bad in bad.items():
                if is_bad:
                    add(name)
                    runs[name] = runs.get(name, 0) + 1
                    wrong.append((key, name, runs[name], round(value, 1), round(truth[1], 1), truth[0]))
                else:
                    runs.pop(name, None)
        if not runs:
            del state['runs'][key]
    return wrong, total


def share(part, whole):
    return part / whole if whole else 0


def broken(total):
    """What is wrong all over the country. On the day this was made, up to 29% of the rain and 12% of the dry places were wrong for a moment, as showers come and go, and the temperature was off by 1.4 degrees at most."""
    out = []
    if total['wet'] >= 20 and share(total[MISSED], total['wet']) > .45:
        out.append(f"正在下雨的 {total['wet']} 區，有 {total[MISSED]} 區 App 顯示沒雨")
    if total['dry'] >= 40 and share(total[FALSE], total['dry']) > .25:
        out.append(f"沒下雨的 {total['dry']} 區，有 {total[FALSE]} 區 App 顯示下雨")
    if total['heats'] >= 40 and (share(total['sum'], total['heats']) > 2 or share(total[HEAT], total['heats']) > .2):
        out.append(f"比對的 {total['heats']} 區，溫度平均差 {total['sum'] / total['heats']:.1f} 度，{total[HEAT]} 區差 {OFF} 度以上")
    return out


# ---------- words ----------

def clock(at, form='%m/%d %H:%M'):
    return datetime.fromtimestamp(at, ZONE).strftime(form)


def tell(names, item):
    key, name, run, value, truth, at = item
    if name == HEAT:
        return f'- **{names[key]}**：App 顯示 {value} 度，測站量到 {truth} 度，差 {abs(value - truth):.1f} 度（{clock(at)}，連續 {run} 次）'
    said = 'App 顯示沒雨，實際在下雨' if name == MISSED else 'App 顯示下雨，實際沒雨'
    return f'- **{names[key]}**：{said}（{clock(at)}，連續 {run} 次）'


def total_of(days):
    out = {}
    for places in days:
        for key, count in places.items():
            out[key] = [a + b for a, b in zip(out.get(key, [0] * len(COUNTS)), count)]
    return out


def report(state, names, wrong, now, air):
    def row(label, days):
        c = dict(zip(COUNTS, map(sum, zip(*total_of(days).values())))) if any(days) else dict.fromkeys(COUNTS, 0)

        def right(whole, bad):
            return f'{100 * (1 - share(c[bad], c[whole])):.0f}%（{c[whole]:.0f} 次）' if c[whole] else '還沒有'
        heat = f"{c['sum'] / c['heats']:.1f} 度（{c['heats']:.0f} 次）" if c['heats'] else '還沒有'
        return f"| {label} | {right('wet', MISSED)} | {right('dry', FALSE)} | {heat} | {right('heats', HEAT)} |"
    dates = sorted(state['days'])
    week = total_of(state['days'][d] for d in dates[-7:])
    lines = ['# 天氣準確度檢查', '', f'最後檢查：{clock(now)}。把 App 當時顯示的「現在」天氣，跟之後中央氣象署測站實際量到的比對。', '',
             f'| | 下雨時 App 也說下雨 | 沒雨時 App 也說沒雨 | 溫度平均差 | 溫度差不到 {OFF} 度 |', '|---|---|---|---|---|',
             row('今天', [state['days'][dates[-1]]] if dates else []), row('最近 7 天', [state['days'][d] for d in dates[-7:]]), '']
    if state.get('alone'):
        lines += [f"沒有測站的地方，溫度是從附近測站推算的。輪流遮住每一站來試，推算平均差 {state['alone']:.1f} 度。", '']
    lines += [air or '空氣品質的實測資料正常。', '']
    bad = []
    for key, c in week.items():
        wet, missed, dry, false, heats, total, hot = c
        if missed + false >= 5 and share(missed + false, wet + dry) > .15:
            bad.append((missed + false, f'- **{names[key]}**：下雨比對 {wet + dry:.0f} 次，漏報 {missed:.0f} 次、誤報 {false:.0f} 次'))
        if hot >= 3 and share(hot, heats) > .15:
            bad.append((hot, f'- **{names[key]}**：溫度比對 {heats:.0f} 次，{hot:.0f} 次差 {OFF} 度以上，平均差 {total / heats:.1f} 度'))
    lines += ['## 最近 7 天常常不準的地方', ''] + ([t for _, t in sorted(bad, key=lambda b: -b[0])[:20]] or ['目前沒有。']) + ['']
    lines += ['## 這次檢查不符的地方', ''] + ([tell(names, w) for w in sorted(wrong, key=lambda w: -w[2])[:30]] or ['沒有。']) + ['']
    lines += ['---', '', '陣雨剛開始或剛停的幾分鐘內不符是正常的，所以只有連續不準，或全台大範圍不準，才會發通知，而且一天最多一次。',
              '只比對 5 公里內有測站的地方，而且只算能確定有雨或沒雨的時候。', '', '資料來源：[中央氣象署](https://opendata.cwa.gov.tw/)開放資料。']
    return '\n'.join(lines) + '\n'


def air_missing(airs, at):
    """What is wrong with the measured air quality in the published files, or None. `airs`: the key `air` of every place, None where it has none."""
    found = [a['at'] for a in airs if a]
    if len(found) < len(airs) / 2:  # normally 370 of 390 places have a station near
        return f'空氣品質沒有實測：{len(airs)} 個地點只有 {len(found)} 個有測站資料。App 顯示的 PM2.5 是推估值，PM10 空白。'
    if at - max(found) > AIR_OLD:
        return f'空氣品質的實測已經 {(at - max(found)) / 3600:.1f} 小時沒有更新，最後一次是 {clock(max(found))}。'


def notice(state, names, wrong, total, age, now):
    """The words of a notice, or None. Everywhere wrong must be seen twice in a row, one place for longer."""
    everywhere = broken(total)
    if any(total[n] for n in ('wet', 'dry', 'heats')):  # a run without a new measurement says nothing
        state['broad'] = state['broad'] + 1 if everywhere else 0
    lines = []
    if age > 5400:
        lines += [f'天氣資料已經 {age / 3600:.1f} 小時沒有更新，App 顯示的可能是舊的。', '']
    if state['broad'] >= 2:
        lines += ['全台大範圍不準：', ''] + [f'- {t}' for t in everywhere] + ['']
        shown_wrong = sorted(wrong, key=lambda w: -w[2])[:15]
    else:
        shown_wrong = sorted((w for w in wrong if w[2] >= (HEAT_RUN if w[1] == HEAT else RAIN_RUN)), key=lambda w: -w[2])[:15]
    if shown_wrong:
        lines += ['不準的地方：', ''] + [tell(names, w) for w in shown_wrong] + ['']
    if not lines or now - state['notice'] < QUIET:
        return None
    state['notice'] = now
    return '\n'.join(lines)


def main(published, at, old, new):
    places = json.load(open(os.path.join(HERE, 'places.json')))
    names = json.load(open(os.path.join(HERE, 'names.json')))
    now, at = time.time(), int(at)
    state = {**json.loads(json.dumps(EMPTY)), **(fetch.read(old, 'state') or {})}
    files = {p['key']: fetch.read(published, p['key']) for p in places}
    if all(f['at'] != at for f in state['files']):
        snaps = {k: snapshot(at, f) for k, f in files.items() if f}
        state['files'].append({'at': at, 'start': at - at % 3600, 'places': {k: s for k, s in snaps.items() if s}})
    state['files'] = sorted((f for f in state['files'] if f['at'] > now - 7200 or f['at'] == at), key=lambda f: f['at'])
    try:
        gauges, warm, sky, past = measurements()
    except (RuntimeError, KeyError, TypeError, ValueError) as error:
        print('no measurements:', repr(error))
        gauges, warm, sky, past = [], [], [], None
    wrong, total = compare(state, places, {p['key']: (rain_truth(p, gauges, sky, past), heat_truth(p, warm)) for p in places}, now)
    alone = without_station(warm)
    if alone:
        state['alone'] = round(sum(alone) / len(alone), 2)
    for day in sorted(state['days'])[:-DAYS]:
        del state['days'][day]
    print('compared:', {k: round(v, 1) for k, v in total.items()}, 'files:', len(state['files']))
    os.makedirs(new, exist_ok=True)
    text = notice(state, names, wrong, total, now - at, now)
    air = air_missing([f and f.get('air') for f in files.values()], at)
    print('air quality:', air or 'measured')
    if air and now - state['air'] >= QUIET:  # counts by itself, so that another notice of the day cannot hide it
        state['air'] = now
        text = '\n\n'.join(filter(None, (air, text)))
    if text:
        open(os.path.join(new, 'notice.md'), 'w').write(text)
    open(os.path.join(new, 'README.md'), 'w').write(report(state, names, wrong, now, air))
    fetch.write(new, 'state', state)


if __name__ == '__main__':
    main(*sys.argv[1:5])
