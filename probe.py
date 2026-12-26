import subprocess;subprocess.run('git fetch -q --depth 1 origin data',shell=True)
import os,json,statistics as st,fetch as f
g,sky,warm=f.stations(os.environ['CWA_KEY'].strip());print(len(warm),'thermometers')
P=json.load(open('places.json'));A=[];B=[];n=0;names={'63000040':'中山區','kaohsiung':'','taichung':'','hualien':'','tainan':'','taipei':'','63000100':'','lienchiang':'','10008130':'','10015110':''}
for p in P:
    x=json.loads(subprocess.run(['git','show',f'FETCH_HEAD:{p["key"]}.json'],capture_output=True).stdout);h=x['hourly'];i=h['time'].index(f.this_hour());v=h['temperature_2m'][i]
    level=[s for s in warm if abs(s[2][1]-p['alt'])<150]
    near=f.nearest(p,[(a,b,(a,b,c)) for a,b,c in level],1,12)
    if near:
        o=near[0];rest=[s for s in warm if (s[0],s[1])!=o[:2]];q=dict(p,lat=o[0],lon=o[1],alt=o[2][1]);e=f.degrees_now(q,rest)
        if e is not None: A.append(abs(e-o[2][0]));B.append(abs(v+(p['alt']-o[2][1])*.006-o[2][0]))
    off=f.adjust(p,x,warm)
    n+=off is not None
    if p['key'] in names or off is not None and abs(off)>3.2: print(p['key'],p['alt'],'forecast',v,'now',h['temperature_2m'][i:i+7],'feels',h['apparent_temperature'][i])
print(n,'places; at a station left out: stations miss by',round(st.mean(A),2),'forecast by',round(st.mean(B),2),len(A),'over 2:',sum(a>=2 for a in A),sum(b>=2 for b in B))
