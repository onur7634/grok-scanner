import requests, time, datetime as dt
from grok_engine import compute, M15
TRT = dt.timezone(dt.timedelta(hours=3))
def fmt(ms): return dt.datetime.fromtimestamp(ms/1000, TRT).strftime('%d.%m %H:%M')
def fetch(sym, end=None, total=1500):
    out = []
    while len(out) < total:
        p = dict(symbol=sym, interval='15m', limit=1000)
        if end: p['endTime'] = end
        k = requests.get('https://data-api.binance.vision/api/v3/klines', params=p, timeout=20).json()
        if not k: break
        out = k + out
        end = k[0][0] - 1
        if len(k) < 1000: break
    now = int(time.time()*1000)
    return [r for r in out if r[6] < now][-total:]
k = fetch('LUNAUSDT')
print('bars', len(k), fmt(k[0][0]), '->', fmt(k[-1][0]))
R = compute(k)
for s in R['signals'][-12:]:
    print(fmt(s['time']), s['side'], 'entry', s['entry'], 'sl', round(s['sl'],7), 'tp1', round(s['tp1'],7), 'tp2', round(s['tp2'],7), 'tp3', round(s['tp3'],7), 'score', s['score'], f"{s['rule_count']}/5", {a:b for a,b in s['rules'].items()}, s['paths'])
