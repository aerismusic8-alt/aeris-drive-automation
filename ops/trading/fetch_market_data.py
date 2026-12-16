import urllib.request, re, json, datetime, concurrent.futures, time, pickle
from pathlib import Path

CACHE = Path(__file__).resolve().parent / "cache"

def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date().isoformat()

def fetch_symbol(sym, years=5):
    for host in ('query1','query2'):
        u=f'https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?range={years}y&interval=1d'
        req=urllib.request.Request(u, headers={'User-Agent':'Mozilla/5.0'})
        try:
            d=json.load(urllib.request.urlopen(req, timeout=15))['chart']['result'][0]
            q=d['indicators']['quote'][0]
            adj=d['indicators'].get('adjclose',[{}])[0].get('adjclose')
            if not adj: return None
            rows=[]
            for i,t in enumerate(d['timestamp']):
                if None in (q['open'][i],q['high'][i],q['low'][i],q['close'][i],adj[i],q['volume'][i]): continue
                f=adj[i]/q['close'][i]
                rows.append([iso(t),q['open'][i]*f,q['high'][i]*f,q['low'][i]*f,adj[i],q['volume'][i]])
            now=datetime.datetime.now(datetime.timezone.utc)
            if rows and rows[-1][0]==now.date().isoformat() and now.hour<21:
                rows=rows[:-1]
            return rows
        except Exception:
            time.sleep(0.2)
    return None

def sp500():
    u='https://en.wikipedia.org/wiki/List_of_S%26P_500_companies'
    req=urllib.request.Request(u, headers={'User-Agent':'Mozilla/5.0'})
    s=urllib.request.urlopen(req, timeout=25).read().decode('utf-8','ignore')
    m=re.search(r'<tbody[^>]*id="mwIg"[^>]*>(.*?)</tbody>', s, re.S)
    items=[]; seen=set()
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', m.group(1), re.S):
        cells=re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)
        if len(cells)<3: continue
        sym=re.sub('<[^>]+>','',cells[0]).strip(); sec=re.sub('<[^>]+>','',cells[2]).strip()
        if sym and sec and sym not in seen:
            seen.add(sym); items.append((sym,sec))
    return items

def sp400():
    u='https://en.wikipedia.org/wiki/List_of_S%26P_400_companies'
    req=urllib.request.Request(u, headers={'User-Agent':'Mozilla/5.0'})
    s=urllib.request.urlopen(req, timeout=25).read().decode('utf-8','ignore')
    m=re.search(r'<table[^>]*id="constituents"[^>]*>(.*?)</table>', s, re.S)
    if not m: return []
    items=[]; seen=set()
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', m.group(1), re.S):
        cells=re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S)
        if len(cells)<3: continue
        sym=re.sub('<[^>]+>','',cells[0]).strip(); sec=re.sub('<[^>]+>','',cells[2]).strip()
        if sym and sec and sym not in seen:
            seen.add(sym); items.append((sym,sec))
    return items

def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    items=sp500()
    out={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for i,(item,rows) in enumerate(zip(items, ex.map(lambda x: fetch_symbol(x[0]), items))):
            if rows and len(rows)>=260:
                out[item[0]]=(item[1], rows)
            if (i+1)%100==0: print('fetched',i+1,len(out),flush=True)
    pickle.dump(out, open(CACHE/'sp500_5y.pkl','wb'))
    mid=sp400(); midout={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for i,(item,rows) in enumerate(zip(mid, ex.map(lambda x: fetch_symbol(x[0], years=1), mid))):
            if rows and len(rows)>=210:
                midout[item[0]]=(item[1], rows)
            if (i+1)%100==0: print('mid fetched',i+1,len(midout),flush=True)
    pickle.dump(midout, open(CACHE/'sp400_1y.pkl','wb'))
    spy=fetch_symbol('SPY')
    pickle.dump(spy, open(CACHE/'spy_5y.pkl','wb'))
    print('saved', len(out), 'S&P400', len(midout), 'SPY rows', len(spy))

if __name__=='__main__':
    main()
