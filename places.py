"""Makes places.json from the app's own files (Shared/Towns.json, web/places.js). Run after places change: python3 places.py <app repo>"""
import json, os, subprocess, sys

app = sys.argv[1]
towns = json.load(open(f'{app}/Shared/Towns.json'))
node = '''const [app] = process.argv.slice(1), {PLACES} = require(app + '/web/places.js'), {W8} = require(app + '/web/weather.js'), towns = require(app + '/Shared/Towns.json');
const foggy = PLACES.filter(W8.foggy).map(p => p.key);
for (const c in towns) for (const t of towns[c]) if (W8.foggy({key: t[0], county: c, town: t[1], scene: t[4]})) foggy.push(t[0]);
console.log(JSON.stringify([PLACES, foggy]))'''
counties, foggy = json.loads(subprocess.check_output(['node', '-e', node, os.path.abspath(app)]))
# The seat of government, where the nearest township by its middle point is another one
SEATS = {'yilan': '宜蘭市', 'yunlin': '斗六市', 'chiayicounty': '太保市'}
out = []
for c in counties:
    rows = towns[c['key']]
    rows = [t for t in rows if t[1] == SEATS.get(c['key'], t[1])]
    near = min(rows, key=lambda t: (t[2] - c['lat']) ** 2 + (t[3] - c['lon']) ** 2)
    print(c['key'], near[1], c.get('town', ''))
    out.append({'key': c['key'], 'code': near[0], 'lat': c['lat'], 'lon': c['lon'], 'county': True})
for rows in towns.values():
    out += [{'key': t[0], 'code': t[0], 'lat': t[2], 'lon': t[3]} for t in rows]
for p in out:
    if p['key'] in foggy:
        p['foggy'] = True  # Open-Meteo's fog is believed only here
json.dump(out, open('places.json', 'w'), separators=(',', ':'))
print(len(out))
