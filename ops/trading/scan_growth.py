import pickle, json, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"

def rsi2(cl):
    if len(cl)<4: return 50.0
    ch=[cl[-2]-cl[-3], cl[-1]-cl[-2]]
    ag=sum(max(x,0) for x in ch)/2; al=sum(max(-x,0) for x in ch)/2
    return 100.0 if al==0 else 100-100/(1+ag/al)

def feat(rows):
    cl=[r[4] for r in rows]; hi=[r[2] for r in rows]; lo=[r[3] for r in rows]; vo=[r[5] for r in rows]
    if len(cl)<210: return None
    c=cl[-1]; sma=lambda n: sum(cl[-n:])/n
    s50,s150,s200=sma(50),sma(150),sma(200); s200p=sum(cl[-220:-20])/200
    h52=max(hi[-252:]); l52=min(lo[-252:]); h20=max(hi[-21:-1])
    trs=[max(hi[j]-lo[j],abs(hi[j]-cl[j-1]),abs(lo[j]-cl[j-1])) for j in range(-14,0)]
    atr=sum(trs)/14; avgv=sum(vo[-20:])/20; relv=(sum(vo[-5:])/5)/avgv if avgv else 0
    return dict(close=round(c,2),sma50=round(s50,2),sma150=round(s150,2),sma200=round(s200,2),
        sma200_prev20=s200p,h52=round(h52,2),h20=round(h20,2),atr=round(atr,2),relvol=round(relv,2),
        avgdv=avgv*c,mom1=c/cl[-22]-1,mom3=c/cl[-64]-1,mom6=c/cl[-127]-1,rsi2=rsi2(cl),
        stop=round(c-2.5*atr,2),stop_pct=(c-2.5*atr)/c-1)

def scan_file(path):
    d=pickle.load(open(path,'rb')); out=[]
    for sym,(sec,rows) in d.items():
        f=feat(rows)
        if not f: continue
        f['symbol']=sym; f['sector']=sec; f['date']=rows[-1][0]
        out.append(f)
    return out

def aplus(f):
    return (f['close']<=75 and f['close']>f['sma50']>f['sma150']>f['sma200']
        and f['sma200']>f['sma200_prev20'] and f['close']>=0.92*f['h52']
        and f['mom1']>0 and f['mom6']>0 and f['relvol']>=1.2
        and f['close']>f['h20']*1.001 and f['stop_pct']>-0.07 and f['avgdv']>20e6)

def watch(f):
    return (f['close']<=75 and f['close']>f['sma50']>f['sma150']>f['sma200']
        and f['sma200']>f['sma200_prev20'] and f['close']>=0.92*f['h52']
        and f['mom1']>0 and f['mom6']>0 and f['relvol']>=1.0
        and f['stop_pct']>-0.075 and f['avgdv']>15e6)

def pack(f):
    return {k:round(v,2) if isinstance(v,float) else v for k,v in f.items() if k not in ('sma200_prev20',)}

def build_scan():
    data=scan_file(CACHE/'sp500_5y.pkl')+scan_file(CACHE/'sp400_1y.pkl')
    latest=max(x['date'] for x in data)
    data=[x for x in data if x['date']==latest]
    ap=sorted([x for x in data if aplus(x)], key=lambda f: f['relvol']+f['mom1'], reverse=True)
    wl=sorted([x for x in data if watch(x)], key=lambda f: f['mom1']+0.1*f['relvol'], reverse=True)
    return {
        'scan_time':datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        'latest_date':latest,'universe':len(data),'a_plus_count':len(ap),'watch_count':len(wl),
        'a_plus':[pack(x) for x in ap[:10]],'watchlist':[pack(x) for x in wl[:15]],
    }

def render(res):
    latest=res['latest_date']; ap=res['a_plus']; wl=res['watchlist']
    lines=[f"# Growth scan — {latest}",f"",f"Universe: {res['universe']} names (S&P 500 + S&P 400)","",f"## A+ setups: {len(ap)}"]
    if not ap: lines.append("None. Cash is a position.")
    for f in ap[:10]: lines.append(f"- **{f['symbol']}** ({f['sector']}): px {f['close']}, 1M {f['mom1']*100:.1f}%, relvol {f['relvol']}, stop {f['stop_pct']*100:.1f}%")
    lines += ["",f"## Watchlist: {len(wl)}"]
    for f in wl[:15]: lines.append(f"- {f['symbol']} ({f['sector']}): px {f['close']}, 1M {f['mom1']*100:.1f}%, relvol {f['relvol']}, stop {f['stop_pct']*100:.1f}%")
    return '\n'.join(lines)+'\n'

def main():
    res=build_scan()
    json.dump(res,open(HERE/'scan.json','w'),indent=2)
    md=render(res)
    open(HERE/'scan.md','w').write(md)
    print('A+',res['a_plus_count'],'watch',res['watch_count'],'latest',res['latest_date'])
    print('\n'.join(md.splitlines()[:20]))

if __name__=='__main__':
    main()
