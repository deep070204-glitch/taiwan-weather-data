# TEMPORARY: is there humidity for every place? Reads the files of a full run, and asks Open-Meteo for Hong Kong and Macau as the app does
import json, sys, time
import fetch
new, old_names = sys.argv[1], set('time temperature_2m apparent_temperature precipitation precipitation_probability weather_code cloud_cover wind_speed_10m wind_direction_10m snowfall pm2_5 dust'.split())
places = json.load(open('places.json'))
bad, no_cwa = [], 0
for p in places:
    f = json.load(open(f"{new}/{p['key']}.json")); h = f['hourly']; v = h.get('relative_humidity_2m')
    no_cwa += not f.get('cwa')
    if not v or len(v) != len(h['time']) or any(x is None or not 0 <= x <= 100 for x in v[:216]) or set(h) - old_names != {'relative_humidity_2m'}: bad.append(p['key'])
t = json.load(open(f'{new}/taipei.json')); i = t['hourly']['time'].index(t['from'])
print(f"::notice::TAIWAN {len(places)} files, humidity missing or wrong in {len(bad)} {bad[:8]}, without the official forecast {no_cwa}; Taipei from {t['from']}: {t['hourly']['relative_humidity_2m'][i:i+30]}")
out = []
for county, key, name, lat, lon in json.load(open('abroad.json')):
    h = fetch.get(f'https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&hourly={fetch.HOURLY}&daily=sunrise,sunset,moonrise,moonset,moon_phase,uv_index_max&timezone=Asia%2FTaipei&past_days=1&forecast_days=9')['hourly']
    v = h['relative_humidity_2m']; n = sum(x is None for x in v)
    out.append(f"{name} {len(v)}h {n} empty {min(x for x in v if x is not None)}-{max(x for x in v if x is not None)}%"); time.sleep(.3)
print('::notice::ABROAD ' + '; '.join(out))
