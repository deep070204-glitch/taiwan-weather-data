import subprocess;subprocess.run('git fetch -q --depth 1 origin data',shell=True)
import os,json,math,urllib.parse,statistics as st
import fetch as f
from datetime import datetime
key=os.environ['CWA_KEY'].strip();S={}
for n in ('O-A0001-001','O-A0003-001'):
    R=f.get(f.STATIONS%n+urllib.parse.quote(key))['records']['Station'];print(n,len(R))
    if n=='O-A0001-001': print(json.dumps(R[0],ensure_ascii=False)[:1500])
    for s in R:
        c=next(c for c in s['GeoInfo']['Coordinates'] if c['CoordinateName']=='WGS84');t=f.number(s['WeatherElement'].get('AirTemperature'))
        if t is None or t<-40: continue
        S[s['StationId']]=(float(c['StationLatitude']),float(c['StationLongitude']),t,float(s['GeoInfo'].get('StationAltitude') or 0),s['StationName'],s['ObsTime']['DateTime'][11:16],n[4:7],s['WeatherElement'].get('WindSpeed'),s['WeatherElement'].get('RelativeHumidity'))
print(len(S))
far=lambda a,b,s:math.hypot((s[0]-a)*111,(s[1]-b)*111*math.cos(math.radians(a)))
P=json.load(open('places.json'));E={}
import urllib.request
for i in range(0,len(P),100):
    b=P[i:i+100]
    try: E.update(zip([p['key'] for p in b],json.load(urllib.request.urlopen('https://api.open-meteo.com/v1/elevation?latitude='+','.join(str(p['lat']) for p in b)+'&longitude='+','.join(str(p['lon']) for p in b),timeout=15))['elevation']))
    except Exception as e: print('elevation',e)
print('ELEV',json.dumps({k:round(v) for k,v in E.items()}))
z=(25.0685,121.5335)
for s in sorted(S.values(),key=lambda s:far(*z,s))[:12]: print(round(far(*z,s),1),s)
import urllib.request
D=[]
for p in P:
    try: x=json.loads(subprocess.run(['git','show',f'FETCH_HEAD:{p["key"]}.json'],capture_output=True).stdout)
    except Exception: continue
    h=x['hourly'];v=h['temperature_2m'][h['time'].index(f.this_hour())]
    n=[s for s in S.values() if far(p['lat'],p['lon'],s)<12 and abs(s[3]-E.get(p['key'],0))<150];n.sort(key=lambda s:far(p['lat'],p['lon'],s));n=n[:3]
    if not n: print('none',p['key'],E.get(p['key']));continue
    m=n[0][2]+(n[0][3]-E.get(p['key'],0))*.006
    D.append((v-m,p['key'],v,[(s[4],s[2],s[3]) for s in n],E.get(p['key'])))
e=[d[0] for d in D];print(len(e),'bias',st.mean(e),'mean abs',st.mean(map(abs,e)),'over 2:',sum(abs(x)>=2 for x in e))
for d in sorted(D,key=lambda d:-abs(d[0]))[:25]: print(round(d[0],1),*d[1:])
