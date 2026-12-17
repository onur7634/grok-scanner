"""grok v55 (TradingView Pine) sinyal hesabının birebir Python karşılığı.

Kaynak: /workspace/quantum-elite-sniper/grok.pine (v55, varsayılan ayarlar).
Sadece numpy kullanır. 15dk mumlardan 1s/4s mumları UTC sınırlarına göre üretir
(Binance/MEXC 1s ve 4s mumları UTC'ye hizalıdır) ve Pine'daki
request.security(..., expr[1], lookahead_on) davranışını taklit eder:
15dk mum, içinde bulunduğu 1s/4s mumdan bir ÖNCEKİ kapanmış üst dilim mumunu görür.
"""
import math
import numpy as np

# ---------------------------------------------------------------- ayarlar (v55 varsayılanları)
P = dict(
    emaFastLen=21, emaSlowLen=50, htfEmaLen=50,
    swingLen=5, liqLookback=20, sweepWindow=5,
    rsiLen=14, rsiLongMin=50.0, rsiLongMax=75.0, rsiShortMin=25.0, rsiShortMax=50.0,
    adxLen=14, adxMin=20.0, volLen=20, volMult=1.0,
    wHigh=20, wMid=15, wStruct=20, wLiq=15, wMom=15, wVol=10, wCandle=5,
    minScore=85, reqHtf=True, altSignals=True, reqSweep=False, reqVol=True,
    maxExtAtr=2.5, reqMom=True, reqStruct=False, minAtrPct=0.30, strongVolMult=1.2,
    pullbackLb=0, reqDiDir=True, stopBlock=True, stopCooldown=48,
    useChop=True, chopMax=61.8, useH1Dir=True, useWall=True, wallAtr=0.8,
    useRule3of4=True,
    useCont=True, contExtAtr=3.5, contVolMult=1.2, contBrkBars=10,
    useRev=True, revVolMult=2.0, revAdxMin=35.0, revChopMax=50.0, revExtAtr=4.5, revBars=2,
    useSteady=True, steadyAdxMin=14.0, steadyVolMult=0.7, steadyChopMax=55.0, steadyExtAtr=2.5, steadyWinBars=10,
    usePeakShort=True, peakExtAtr=4.0, peakRsiMin=75.0, peakVolMult=2.0,
    usePrepFollow=False, prepFollowBars=6,
    useBiasFollow=True, biasAdxMin=25.0, biasVolMult=1.2, biasExtAtr=1.5, biasBrkBars=10, biasRsiMax=78.0,
    atrLen=14, slMult=1.50, tp1Mult=1.18, tp2Mult=2.18, tp3Mult=3.18,
    calcBars=1500,
)

M15 = 15 * 60 * 1000
H1 = 60 * 60 * 1000
H4 = 4 * H1

RULE_NAMES = ["4s+1s trend", "Piyasa yapısı", "Likidite süpürmesi", "Hacim ve momentum", "Mum kapanışı"]


# ---------------------------------------------------------------- Pine yardımcıları
def _nan(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def ema(x, n):
    out = np.full(len(x), np.nan)
    a = 2.0 / (n + 1)
    s = 0.0
    cnt = 0
    v = np.nan
    for i in range(len(x)):
        if np.isnan(v):
            if np.isnan(x[i]):
                continue
            s += x[i]
            cnt += 1
            if cnt == n:
                v = s / n
                out[i] = v
        else:
            if np.isnan(x[i]):
                out[i] = v
                continue
            v = a * x[i] + (1 - a) * v
            out[i] = v
    return out


def rma(x, n):
    out = np.full(len(x), np.nan)
    a = 1.0 / n
    s = 0.0
    cnt = 0
    v = np.nan
    for i in range(len(x)):
        if np.isnan(v):
            if np.isnan(x[i]):
                continue
            s += x[i]
            cnt += 1
            if cnt == n:
                v = s / n
                out[i] = v
        else:
            if np.isnan(x[i]):
                out[i] = v
                continue
            v = a * x[i] + (1 - a) * v
            out[i] = v
    return out


def sma(x, n):
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        if not np.isnan(w).any():
            out[i] = w.mean()
    return out


def shift(x, k=1, fill=np.nan):
    x = np.asarray(x)
    y = np.empty(len(x), dtype=float)
    y[:k] = fill
    y[k:] = x[:-k]
    return y


def roll(x, n, fn):
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = fn(x[i - n + 1:i + 1])
    return out


def barssince(ev):
    """ta.barssince: son gerçekleşmeden bu yana bar; hiç olmadıysa NaN."""
    out = np.full(len(ev), np.nan)
    last = -1
    for i in range(len(ev)):
        if ev[i]:
            last = i
        if last >= 0:
            out[i] = i - last
    return out


def pine_round(x):
    return math.floor(x + 0.5)


# ---------------------------------------------------------------- üst zaman dilimi
def resample(t, o, h, l, c, period):
    """15dk mumları UTC hizalı üst dilim mumlarına toplar. Döner: açılış zamanı dizileri."""
    key = (t // period) * period
    idx = np.nonzero(np.r_[True, key[1:] != key[:-1]])[0]
    ends = np.r_[idx[1:], len(t)]
    T = key[idx]
    O = o[idx]
    H = np.array([h[a:b].max() for a, b in zip(idx, ends)])
    L = np.array([l[a:b].min() for a, b in zip(idx, ends)])
    C = c[ends - 1]
    return T, O, H, L, C


def htf_values(t15, T, series_list, period):
    """Her 15dk mum için, onu içeren üst dilim mumundan bir önceki üst dilim mumunun değerini verir."""
    pos = {int(x): k for k, x in enumerate(T)}
    prev_open = (t15 // period) * period  # lookahead_on: içinde bulunulan HTF mumu; [1] ifadenin içinde
    outs = [np.zeros(len(t15)) for _ in series_list]
    for i, po in enumerate(prev_open):
        k = pos.get(int(po))
        if k is None:
            continue
        for s, out in zip(series_list, outs):
            val = s[k]
            out[i] = 0.0 if np.isnan(val) else val
    return outs


def htf_trend_and_dir(T, O, C, n):
    e = ema(C, n)
    ep = shift(e)
    tr = np.zeros(len(C))
    for k in range(len(C)):
        if np.isnan(e[k]) or np.isnan(ep[k]):
            tr[k] = np.nan  # nz(...,0) -> 0
        elif C[k] > e[k] and e[k] > ep[k]:
            tr[k] = 1
        elif C[k] < e[k] and e[k] < ep[k]:
            tr[k] = -1
    tr_prev = shift(tr)  # t[1]
    d = np.sign(C - O)
    d_prev = shift(d)
    return tr_prev, d_prev


# ---------------------------------------------------------------- ana hesap
def compute(klines, params=None):
    """klines: Binance biçimi liste [open_time, open, high, low, close, volume, close_time, ...],
    SADECE kapanmış 15dk mumlar, eskiden yeniye sıralı.
    Döner: dict (diziler + sinyal listesi)."""
    p = dict(P)
    if params:
        p.update(params)
    a = np.asarray([[float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])] for r in klines])
    if len(a) > p["calcBars"]:
        a = a[-p["calcBars"]:]
    t = a[:, 0].astype(np.int64)
    o, h, l, c, v = a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5]
    n = len(c)
    if n < 120:
        return None

    eF = ema(c, p["emaFastLen"])
    eS = ema(c, p["emaSlowLen"])

    # RSI
    ch = np.r_[np.nan, np.diff(c)]
    up = np.where(np.isnan(ch), np.nan, np.maximum(ch, 0))
    dn = np.where(np.isnan(ch), np.nan, np.maximum(-ch, 0))
    ru = rma(up, p["rsiLen"])
    rd = rma(dn, p["rsiLen"])
    rsi = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(ru[i]) or np.isnan(rd[i]):
            continue
        rsi[i] = 100.0 if rd[i] == 0 else 0.0 if ru[i] == 0 else 100 - 100 / (1 + ru[i] / rd[i])

    # TR
    pc = shift(c)
    tr_true = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    tr_true[0] = h[0] - l[0]
    atr = rma(tr_true, p["atrLen"])

    # DMI / ADX
    L_ = p["adxLen"]
    trn = tr_true.copy()
    trn[0] = np.nan  # ta.tr (handle_na=false)
    upm = h - shift(h)
    dnm = shift(l) - l
    pdm = np.where((upm > dnm) & (upm > 0), upm, 0.0)
    mdm = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    pdm[0] = np.nan
    mdm[0] = np.nan
    trur = rma(trn, L_)
    with np.errstate(invalid="ignore", divide="ignore"):
        dip = 100 * rma(pdm, L_) / trur
        dim = 100 * rma(mdm, L_) / trur
    # fixnan
    for arr in (dip, dim):
        last = np.nan
        for i in range(n):
            if np.isnan(arr[i]):
                arr[i] = last
            else:
                last = arr[i]
    dx = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(dip[i]) or np.isnan(dim[i]):
            continue
        s = dip[i] + dim[i]
        dx[i] = abs(dip[i] - dim[i]) / (1 if s == 0 else s)
    adx = 100 * rma(dx, L_)

    volAvg = sma(v, p["volLen"])

    # Üst zaman dilimleri
    T4, O4, H4_, L4_, C4 = resample(t, o, h, l, c, H4)
    T1, O1, H1_, L1_, C1 = resample(t, o, h, l, c, H1)
    tr4_prev, _ = htf_trend_and_dir(T4, O4, C4, p["htfEmaLen"])
    tr1_prev, d1_prev = htf_trend_and_dir(T1, O1, C1, p["htfEmaLen"])
    (trendHigh,) = htf_values(t, T4, [tr4_prev], H4)
    trendMid, h1PrevDir = htf_values(t, T1, [tr1_prev, d1_prev], H1)

    # Piyasa yapısı
    sw = p["swingLen"]
    lastPH = np.full(n, np.nan); prevPH = np.full(n, np.nan)
    lastPL = np.full(n, np.nan); prevPL = np.full(n, np.nan)
    msDir = np.zeros(n, dtype=int)
    bosUp = np.zeros(n, dtype=bool); bosDn = np.zeros(n, dtype=bool)
    lph = pph = lpl = ppl = np.nan
    ms = 0
    for i in range(n):
        if i >= 2 * sw:
            ci = i - sw
            val = h[ci]
            ok = all(h[j] < val for j in range(ci - sw, ci)) and all(h[j] < val for j in range(ci + 1, i + 1))
            if ok:
                pph = lph
                lph = val
            val = l[ci]
            ok = all(l[j] > val for j in range(ci - sw, ci)) and all(l[j] > val for j in range(ci + 1, i + 1))
            if ok:
                ppl = lpl
                lpl = val
        lastPH[i] = lph; prevPH[i] = pph; lastPL[i] = lpl; prevPL[i] = ppl
        if i > 0:
            # ta.crossover(close, lastPH): close > lastPH and close[1] <= lastPH[1]
            bu = (not np.isnan(lph)) and (not np.isnan(lastPH[i - 1])) and c[i] > lph and c[i - 1] <= lastPH[i - 1]
            bd = (not np.isnan(lpl)) and (not np.isnan(lastPL[i - 1])) and c[i] < lpl and c[i - 1] >= lastPL[i - 1]
            bosUp[i] = bu
            bosDn[i] = bd
            if bu:
                ms = 1
            if bd:
                ms = -1
        msDir[i] = ms

    lo20 = roll(l, 20, np.min)
    hi20 = roll(h, 20, np.max)
    refLow = shift(roll(l, p["liqLookback"], np.min))
    refHigh = shift(roll(h, p["liqLookback"], np.max))

    # CHOP
    chopLen = 14
    chop = np.full(n, np.nan)
    hh14 = roll(h, chopLen, np.max)
    ll14 = roll(l, chopLen, np.min)
    for i in range(chopLen - 1, n):
        ssum = tr_true[i - chopLen + 1:i + 1].sum()
        rng = hh14[i] - ll14[i]
        if rng > 0:
            chop[i] = 100.0 * math.log10(ssum / rng) / math.log10(chopLen)

    wallHi = shift(hi20)
    wallLo = shift(lo20)
    biasHiN = shift(roll(h, p["biasBrkBars"], np.max))
    biasLoN = shift(roll(l, p["biasBrkBars"], np.min))

    # bar bazlı koşullar
    longAny = np.zeros(n, dtype=bool)
    shortAny = np.zeros(n, dtype=bool)
    info = [None] * n
    brkUpNow = np.zeros(n, dtype=bool)
    brkDnNow = np.zeros(n, dtype=bool)
    for i in range(n):
        if i > 0 and not np.isnan(wallHi[i]):
            prev_ok = (not np.isnan(wallHi[i - 1])) and c[i - 1] > wallHi[i - 1]
            brkUpNow[i] = c[i] > wallHi[i] and not prev_ok
        if i > 0 and not np.isnan(wallLo[i]):
            prev_ok = (not np.isnan(wallLo[i - 1])) and c[i - 1] < wallLo[i - 1]
            brkDnNow[i] = c[i] < wallLo[i] and not prev_ok

    bUb = barssince(brkUpNow); bDb = barssince(brkDnNow)
    boUb = barssince(bosUp); boDb = barssince(bosDn)

    # süpürme
    swBn = np.zeros(n, dtype=bool); swSn = np.zeros(n, dtype=bool)
    for i in range(n):
        swBn[i] = ((not np.isnan(lastPL[i])) and l[i] < lastPL[i] and c[i] > lastPL[i]) or \
                  ((not np.isnan(refLow[i])) and l[i] < refLow[i] and c[i] > refLow[i])
        swSn[i] = ((not np.isnan(lastPH[i])) and h[i] > lastPH[i] and c[i] < lastPH[i]) or \
                  ((not np.isnan(refHigh[i])) and h[i] > refHigh[i] and c[i] < refHigh[i])
    bsB = barssince(swBn); bsS = barssince(swSn)

    def le(x, lim):
        return (not np.isnan(x)) and x <= lim

    peakRaw = np.zeros(n, dtype=bool)
    wTotal = max(p["wHigh"] + p["wMid"] + p["wStruct"] + p["wLiq"] + p["wMom"] + p["wVol"] + p["wCandle"], 1)

    for i in range(n):
        tH, tM = trendHigh[i], trendMid[i]
        structBull = msDir[i] == 1 or (msDir[i] == 0 and not np.isnan(prevPH[i]) and not np.isnan(prevPL[i]) and lastPH[i] > prevPH[i] and lastPL[i] > prevPL[i])
        structBear = msDir[i] == -1 or (msDir[i] == 0 and not np.isnan(prevPH[i]) and not np.isnan(prevPL[i]) and lastPH[i] < prevPH[i] and lastPL[i] < prevPL[i])
        sweepBull = (100000 if np.isnan(bsB[i]) else bsB[i]) <= p["sweepWindow"]
        sweepBear = (100000 if np.isnan(bsS[i]) else bsS[i]) <= p["sweepWindow"]
        r, ax = rsi[i], adx[i]
        momBull = (not np.isnan(r)) and p["rsiLongMin"] <= r <= p["rsiLongMax"] and ax >= p["adxMin"] and dip[i] > dim[i]
        momBear = (not np.isnan(r)) and p["rsiShortMin"] <= r <= p["rsiShortMax"] and ax >= p["adxMin"] and dim[i] > dip[i]
        volUp = (not np.isnan(volAvg[i])) and v[i] > volAvg[i] * p["volMult"]
        candleBull = (not np.isnan(eF[i])) and c[i] > o[i] and c[i] > eF[i]
        candleBear = (not np.isnan(eF[i])) and c[i] < o[i] and c[i] < eF[i]
        scoreLong = (p["wHigh"] if tH == 1 else 0) + (p["wMid"] if tM == 1 else 0) + (p["wStruct"] if structBull else 0) + \
            (p["wLiq"] if sweepBull else 0) + (p["wMom"] if momBull else 0) + (p["wVol"] if volUp else 0) + (p["wCandle"] if candleBull else 0)
        scoreShort = (p["wHigh"] if tH == -1 else 0) + (p["wMid"] if tM == -1 else 0) + (p["wStruct"] if structBear else 0) + \
            (p["wLiq"] if sweepBear else 0) + (p["wMom"] if momBear else 0) + (p["wVol"] if volUp else 0) + (p["wCandle"] if candleBear else 0)
        pctLong = pine_round(scoreLong * 100.0 / wTotal)
        pctShort = pine_round(scoreShort * 100.0 / wTotal)

        htfLongOk = (not p["reqHtf"]) or (tH == 1 and tM == 1)
        htfShortOk = (not p["reqHtf"]) or (tH == -1 and tM == -1)
        A = atr[i]
        atrOk = (not np.isnan(A)) and A / c[i] * 100.0 >= p["minAtrPct"]
        extLongOk = p["maxExtAtr"] <= 0 or (not np.isnan(lo20[i]) and (c[i] - lo20[i]) <= p["maxExtAtr"] * A)
        extShortOk = p["maxExtAtr"] <= 0 or (not np.isnan(hi20[i]) and (hi20[i] - c[i]) <= p["maxExtAtr"] * A)
        strongVolOk = p["strongVolMult"] <= 0 or ((not np.isnan(volAvg[i])) and v[i] >= volAvg[i] * p["strongVolMult"])
        pbLongOk = p["pullbackLb"] <= 0 or (i >= p["pullbackLb"] and c[i] <= c[i - p["pullbackLb"]])
        pbShortOk = p["pullbackLb"] <= 0 or (i >= p["pullbackLb"] and c[i] >= c[i - p["pullbackLb"]])
        diLongOk = (not p["reqDiDir"]) or dip[i] > dim[i]
        diShortOk = (not p["reqDiDir"]) or dim[i] > dip[i]
        chopOk = (not p["useChop"]) or ((not np.isnan(chop[i])) and chop[i] <= p["chopMax"])
        h1LongOk = (not p["useH1Dir"]) or h1PrevDir[i] == 1
        h1ShortOk = (not p["useH1Dir"]) or h1PrevDir[i] == -1
        wH, wL = wallHi[i], wallLo[i]
        wallLongOk = (not p["useWall"]) or np.isnan(wH) or wH <= c[i] or (wH - c[i]) >= p["wallAtr"] * A
        wallShortOk = (not p["useWall"]) or np.isnan(wL) or wL >= c[i] or (c[i] - wL) >= p["wallAtr"] * A
        rngL = (c[i] - l[i]) < p["slMult"] * A
        rngS = (h[i] - c[i]) < p["slMult"] * A

        longCondBase = htfLongOk and pctLong >= p["minScore"] and candleBull and atrOk and \
            ((not p["reqSweep"]) or sweepBull) and ((not p["reqVol"]) or volUp) and ((not p["reqMom"]) or momBull) and \
            ((not p["reqStruct"]) or structBull) and extLongOk and rngL and strongVolOk and pbLongOk and diLongOk and chopOk and h1LongOk and wallLongOk
        shortCondBase = htfShortOk and pctShort >= p["minScore"] and candleBear and atrOk and \
            ((not p["reqSweep"]) or sweepBear) and ((not p["reqVol"]) or volUp) and ((not p["reqMom"]) or momBear) and \
            ((not p["reqStruct"]) or structBear) and extShortOk and rngS and strongVolOk and pbShortOk and diShortOk and chopOk and h1ShortOk and wallShortOk
        cntL = int(structBull) + int(sweepBull) + int(volUp and momBull) + int(candleBull)
        cntS = int(structBear) + int(sweepBear) + int(volUp and momBear) + int(candleBear)
        rule3L = p["useRule3of4"] and tH == 1 and tM == 1 and cntL >= 3 and atrOk and rngL
        rule3S = p["useRule3of4"] and tH == -1 and tM == -1 and cntS >= 3 and atrOk and rngS
        longCond = longCondBase or rule3L
        shortCond = shortCondBase or rule3S

        brkUpRecent = le(bUb[i], p["contBrkBars"])
        brkDnRecent = le(bDb[i], p["contBrkBars"])
        contBase = p["useCont"] and atrOk and ax >= p["adxMin"] and chopOk and (not np.isnan(volAvg[i])) and v[i] >= volAvg[i] * p["contVolMult"]
        contLong = contBase and tH == 1 and tM == 1 and eF[i] > eS[i] and dip[i] > dim[i] and h1LongOk and candleBull and rngL and wallLongOk and \
            (not np.isnan(lo20[i])) and (c[i] - lo20[i]) <= p["contExtAtr"] * A and brkUpRecent
        contShort = contBase and tH == -1 and tM == -1 and eF[i] < eS[i] and dim[i] > dip[i] and h1ShortOk and candleBear and rngS and wallShortOk and \
            (not np.isnan(hi20[i])) and (hi20[i] - c[i]) <= p["contExtAtr"] * A and brkDnRecent

        revUpRecent = le(bUb[i], p["revBars"]) or le(boUb[i], p["revBars"])
        revDnRecent = le(bDb[i], p["revBars"]) or le(boDb[i], p["revBars"])
        revBase = p["useRev"] and atrOk and ax >= p["revAdxMin"] and ((not p["useChop"]) or ((not np.isnan(chop[i])) and chop[i] <= p["revChopMax"])) and \
            (not np.isnan(volAvg[i])) and v[i] >= volAvg[i] * p["revVolMult"]
        revLong = revBase and tH != 1 and dip[i] > dim[i] and h1LongOk and candleBull and rngL and wallLongOk and \
            (not np.isnan(lo20[i])) and (c[i] - lo20[i]) <= p["revExtAtr"] * A and revUpRecent
        revShort = revBase and tH != -1 and dim[i] > dip[i] and h1ShortOk and candleBear and rngS and wallShortOk and \
            (not np.isnan(hi20[i])) and (hi20[i] - c[i]) <= p["revExtAtr"] * A and revDnRecent

        stUp = le(bUb[i], p["steadyWinBars"]) or le(boUb[i], p["steadyWinBars"])
        stDn = le(bDb[i], p["steadyWinBars"]) or le(boDb[i], p["steadyWinBars"])
        stBase = p["useSteady"] and atrOk and ax >= p["steadyAdxMin"] and ((not p["useChop"]) or ((not np.isnan(chop[i])) and chop[i] <= p["steadyChopMax"])) and \
            (not np.isnan(volAvg[i])) and v[i] >= volAvg[i] * p["steadyVolMult"]
        steadyLong = stBase and tH == 1 and tM == 1 and eF[i] > eS[i] and candleBull and dip[i] > dim[i] and (not np.isnan(r)) and 50.0 <= r <= 72.0 and \
            h1LongOk and rngL and wallLongOk and (not np.isnan(lo20[i])) and (c[i] - lo20[i]) <= p["steadyExtAtr"] * A and stUp
        steadyShort = stBase and tH == -1 and tM == -1 and eF[i] < eS[i] and candleBear and dim[i] > dip[i] and (not np.isnan(r)) and 28.0 <= r <= 50.0 and \
            h1ShortOk and rngS and wallShortOk and (not np.isnan(hi20[i])) and (hi20[i] - c[i]) <= p["steadyExtAtr"] * A and stDn

        biasBase = p["useBiasFollow"] and atrOk and ax >= p["biasAdxMin"] and chopOk and (not np.isnan(volAvg[i])) and v[i] >= volAvg[i] * p["biasVolMult"]
        biasLong = biasBase and tH == 1 and tM == 1 and eF[i] > eS[i] and dip[i] > dim[i] and candleBull and (not np.isnan(r)) and 50.0 <= r <= p["biasRsiMax"] and \
            (c[i] - eF[i]) <= p["biasExtAtr"] * A and rngL and wallLongOk and h1PrevDir[i] != -1 and (not np.isnan(biasHiN[i])) and c[i] > biasHiN[i]
        biasShort = biasBase and tH == -1 and tM == -1 and eF[i] < eS[i] and dim[i] > dip[i] and candleBear and (not np.isnan(r)) and (100.0 - p["biasRsiMax"]) <= r <= 50.0 and \
            (eF[i] - c[i]) <= p["biasExtAtr"] * A and rngS and wallShortOk and h1PrevDir[i] != 1 and (not np.isnan(biasLoN[i])) and c[i] < biasLoN[i]

        # usePrepFollow=False -> prepFollow her zaman false (v55 ayarı)
        longAny[i] = bool(longCond or contLong or revLong or steadyLong or biasLong)
        if i > 0:
            peakRaw[i] = p["usePeakShort"] and atrOk and (not np.isnan(volAvg[i])) and (not np.isnan(eF[i])) and \
                (h[i] - eF[i]) / A >= p["peakExtAtr"] and (not np.isnan(r)) and r >= p["peakRsiMin"] and v[i] >= volAvg[i] * p["peakVolMult"] and \
                c[i] < o[i] and c[i] < o[i - 1] and o[i] >= c[i - 1]
        peakShort = peakRaw[i] and not (peakRaw[i - 1] if i > 0 else False)
        shortAny[i] = bool(shortCond or contShort or revShort or steadyShort or biasShort or peakShort)

        paths_l = [nm for nm, fl in (("taban", longCondBase), ("4/5 kural", rule3L and not longCondBase), ("trend devamı", contLong),
                                     ("15dk dönüş", revLong), ("düzenli trend", steadyLong), ("eğilim devamı", biasLong)) if fl]
        paths_s = [nm for nm, fl in (("taban", shortCondBase), ("4/5 kural", rule3S and not shortCondBase), ("trend devamı", contShort),
                                     ("15dk dönüş", revShort), ("düzenli trend", steadyShort), ("eğilim devamı", biasShort), ("tepe dönüş", peakShort)) if fl]
        info[i] = dict(
            tH=int(tH), tM=int(tM), structBull=bool(structBull), structBear=bool(structBear),
            sweepBull=bool(sweepBull), sweepBear=bool(sweepBear), volUp=bool(volUp),
            momBull=bool(momBull), momBear=bool(momBear), candleBull=bool(candleBull), candleBear=bool(candleBear),
            pctLong=int(pctLong), pctShort=int(pctShort), atr=float(A), rsi=float(r), adx=float(ax),
            rule3L=bool(rule3L), rule3S=bool(rule3S), longCondBase=bool(longCondBase), shortCondBase=bool(shortCondBase),
            paths_l=paths_l, paths_s=paths_s,
        )

    # durum makinesi
    signals = []
    tradeActive = False; tradeDir = 0; entryBar = -1
    slPx = tp3Px = np.nan
    stopDir = 0; stopBar = -1
    for i in range(n):
        prevLA = longAny[i - 1] if i > 0 else False
        prevSA = shortAny[i - 1] if i > 0 else False
        stopLock = p["stopBlock"] and stopDir != 0 and (p["stopCooldown"] <= 0 or i - stopBar <= p["stopCooldown"])
        ls = longAny[i] and not prevLA and ((not p["altSignals"]) or not (tradeActive and tradeDir == 1)) and not (stopLock and stopDir == 1)
        ss = shortAny[i] and not prevSA and ((not p["altSignals"]) or not (tradeActive and tradeDir == -1)) and not (stopLock and stopDir == -1)
        if ls and ss:
            ss = False
        # aktif işlem takibi (sinyal barından sonraki barlarda)
        if tradeActive and i > entryBar:
            if tradeDir == 1:
                if l[i] <= slPx or h[i] >= tp3Px:
                    tradeActive = False
                    if l[i] <= slPx:
                        stopDir = 1; stopBar = i
            else:
                if h[i] >= slPx or l[i] <= tp3Px:
                    tradeActive = False
                    if h[i] >= slPx:
                        stopDir = -1; stopBar = i
        if ls or ss:
            d = 1 if ls else -1
            stopDir = 0
            tradeDir = d
            tradeActive = True
            entryBar = i
            A = atr[i]
            slPx = c[i] - d * p["slMult"] * A
            tp3Px = c[i] + d * p["tp3Mult"] * A
            I = info[i]
            if d == 1:
                rules = [I["tH"] == 1 and I["tM"] == 1, I["structBull"], I["sweepBull"], I["volUp"] and I["momBull"],
                         I["candleBull"] or not (I["rule3L"] and not I["longCondBase"])]
                score = I["pctLong"]
                paths = I["paths_l"]
            else:
                rules = [I["tH"] == -1 and I["tM"] == -1, I["structBear"], I["sweepBear"], I["volUp"] and I["momBear"],
                         I["candleBear"] or not (I["rule3S"] and not I["shortCondBase"])]
                score = I["pctShort"]
                paths = I["paths_s"]
            rules = [bool(x) for x in rules]
            signals.append(dict(
                index=i, time=int(t[i]), side="LONG" if d == 1 else "SHORT",
                entry=float(c[i]), sl=float(c[i] - d * p["slMult"] * A),
                tp1=float(c[i] + d * p["tp1Mult"] * A), tp2=float(c[i] + d * p["tp2Mult"] * A), tp3=float(c[i] + d * p["tp3Mult"] * A),
                score=int(score), rules=dict(zip(RULE_NAMES, rules)), rule_count=sum(rules),
                paths=paths, trend4h=I["tH"], trend1h=I["tM"], rsi=I["rsi"], adx=I["adx"], atr=float(A),
            ))
    return dict(t=t, o=o, h=h, l=l, c=c, v=v, signals=signals, n=n,
                trade_active=tradeActive, trade_dir=tradeDir, entry_bar=entryBar)


def analyze_symbol(klines, recent_bars=2, params=None):
    """Son 'recent_bars' kapanmış 15dk mumda çıkan sinyalleri ve en son kapanmış mumun bilgisini döner."""
    R = compute(klines, params)
    if R is None:
        return dict(signals=[], recent=[], last_bar_time=None)
    n = R["n"]
    recent = [s for s in R["signals"] if s["index"] >= n - recent_bars]
    return dict(signals=R["signals"], recent=recent, last_bar_time=int(R["t"][-1]), result=R)
