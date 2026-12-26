import json, os, urllib.parse, traceback, time
from fetch import get, CWA
def show(name, f):
    t=time.time()
    try: print('==', name, json.dumps(f(), ensure_ascii=False)[:2500], round(time.time()-t,1), 's')
    except Exception as e: print('==', name, 'failed', type(e).__name__, str(e)[:200])
KEY=urllib.parse.quote(os.environ['CWA_KEY'].strip())
def uv():
    w=get(CWA%67+KEY,1)['records']['Locations'][0]['Location'][0]
    return [w['LocationName'],[e['ElementName'] for e in w['WeatherElement']],[e for e in w['WeatherElement'] if '紫外' in e['ElementName']]]
show('uv',uv)
link=[]
def meta():
    r=get('https://data.gov.tw/api/v2/rest/dataset/40448',1); 
    s=[]
    def walk(x,path=''):
        if isinstance(x,dict): [walk(v,path+'/'+k) for k,v in x.items()]
        elif isinstance(x,list): [walk(v,path+f'/{i}') for i,v in enumerate(x)]
        elif isinstance(x,str) and 'aqx_p_432' in x: s.append(path); link.append(x)
    walk(r); return [list(r), s]
show('meta',meta)
def air():
    u=next(x for x in link if 'json' in x.lower()).replace(' ','%20')
    r=get(u,1); r=r if isinstance(r,list) else r['records']; return [len(r), r[:2], sorted({x['status'] for x in r})]
show('air',air)
