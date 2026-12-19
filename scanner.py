#!/usr/bin/env python3
"""grok v55 Telegram tarayıcı.

Tüm likit USDT paritelerinde grok v55 kurallarını (grok_engine.py) hesaplar ve
son 2 kapanmış 15dk mumda çıkan ALIŞ/SATIŞ sinyallerini Telegram'a (@onur7788_bot) gönderir.

Kullanım:
  python3 scanner.py --once            # tek tarama, yeni sinyalleri Telegram'a gönderir (GitHub Actions)
  python3 scanner.py --once --dry      # tek tarama, göndermez, mesajları ekrana yazar
  python3 scanner.py --sample          # örnek Türkçe mesajı yazdırır
Ortam değişkenleri:
  EXCHANGE=binance|mexc   (varsayılan binance, data-api.binance.vision spot)
  TOP_N=200               (24 saatlik hacme göre en likit parite sayısı)
  TELEGRAM_BOT_TOKEN      (yalnızca ortamdan okunur, asla yazdırılmaz)
  TELEGRAM_CHAT_ID        (varsayılan 791896536)
  STATE_FILE=state.json
  MIN_SCORE=80            (bu puanın altındaki sinyaller gönderilmez)
  MIN_VOL_MULT=1.5        (sinyal mumu hacmi >= 1.5 x son 20 mum hacim ortalaması, sinyal mumu dahil)
  MIN_ATR_PCT=0.6         (sinyal ATR / giriş fiyatı x 100 >= %0.6)
  LIVE_GUARD=1            (göndermeden hemen önce: sinyalden sonra STOP veya TP1 vurulduysa gönderilmez)
  MAX_SL_PROGRESS=0.5     (göndermeden hemen önce: güncel fiyat girişten stopa giden yolun %50 veya fazlasını
                           kat ettiyse gönderilmez; 0 = kapalı)
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import requests

from grok_engine import analyze_symbol, M15, RULE_NAMES

TRT = dt.timezone(dt.timedelta(hours=3))
HERE = os.path.dirname(os.path.abspath(__file__))
EXCHANGE = os.environ.get("EXCHANGE", "binance").strip().lower()
TOP_N = int(os.environ.get("TOP_N", "200"))
RECENT_BARS = int(os.environ.get("RECENT_BARS", "2"))
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(HERE, "state.json"))
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "791896536")
WORKERS = int(os.environ.get("WORKERS", "24"))
MIN_SCORE = int(os.environ.get("MIN_SCORE", "80"))  # bu puanın altındaki sinyaller Telegram'a gönderilmez
MIN_VOL_MULT = float(os.environ.get("MIN_VOL_MULT", "1.5"))  # sinyal mumu hacmi / 20 mum ort. (sinyal mumu dahil)
MIN_ATR_PCT = float(os.environ.get("MIN_ATR_PCT", "0.6"))  # ATR / giriş * 100
LIVE_GUARD = os.environ.get("LIVE_GUARD", "1").strip().lower() not in ("0", "false", "no", "off")
MAX_SL_PROGRESS = float(os.environ.get("MAX_SL_PROGRESS", "0.5"))  # güncel fiyat girişten stopa giden yolun bu oranına ulaştıysa gönderilmez (0 = kapalı)
VOL_LEN = 20
BARS = 1500

BINANCE = "https://data-api.binance.vision"
MEXC = "https://contract.mexc.com/api/v1/contract"

STABLES = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "USDE", "USD1", "EUR", "EURI", "AEUR", "PYUSD",
           "RLUSD", "XUSD", "BFUSD", "UST", "USTC", "PAX", "SUSD", "FRAX", "LUSD", "GBP", "TRY", "BRL", "USDS"}
LEV_SUFFIX = ("UP", "DOWN", "BULL", "BEAR")
LAST_FILTER = {}

S = requests.Session()
S.headers.update({"User-Agent": "grok-telegram-scanner/1.0"})


def get_json(url, params=None, tries=4, timeout=15):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, params=params, timeout=timeout)
            if r.status_code in (418, 429):
                time.sleep(2 + 3 * i)
                last = f"HTTP {r.status_code}"
                continue
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"
                time.sleep(1 + i)
                continue
            return r.json()
        except Exception as e:  # ağ hatası
            last = type(e).__name__
            time.sleep(1 + i)
    raise RuntimeError(f"veri alınamadı: {url.split('?')[0]} ({last})")


def trt(ms):
    return dt.datetime.fromtimestamp(ms / 1000, TRT)


def fmt_price(x):
    """TradingView benzeri gösterim: fiyata göre ondalık sayısı, virgüllü Türkçe biçim."""
    if x is None:
        return "-"
    ax = abs(x)
    if ax >= 1000:
        d = 2
    elif ax >= 100:
        d = 3
    elif ax >= 1:
        d = 4
    elif ax >= 0.1:
        d = 5
    elif ax >= 0.001:
        d = 6
    elif ax == 0:
        return "0"
    else:
        # en az 5 anlamlı basamak
        d = min(12, max(6, -int(math.floor(math.log10(ax))) + 4))
    s = f"{x:,.{d}f}"
    if "." in s:
        s = s.rstrip("0")
        if len(s.split(".")[1]) < 2:
            s = s.split(".")[0] + "." + (s.split(".")[1] + "00")[:2]
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(p):
    return ("+" if p >= 0 else "-") + f"{abs(p):.2f}".replace(".", ",") + "%"


# ------------------------------------------------------------------ sembol listeleri
def _skip_base(base):
    if base in STABLES:
        return True
    for suf in LEV_SUFFIX:
        if base.endswith(suf) and len(base) > len(suf) + 1:
            return True
    return False


def liquid_symbols_binance():
    info = get_json(f"{BINANCE}/api/v3/exchangeInfo")
    ok = {}
    for s in info["symbols"]:
        if s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING" and s.get("isSpotTradingAllowed", True) \
                and not _skip_base(s.get("baseAsset", "")):
            ok[s["symbol"]] = s.get("baseAsset")
    tick = get_json(f"{BINANCE}/api/v3/ticker/24hr")
    rows = [(x["symbol"], float(x.get("quoteVolume", 0) or 0)) for x in tick if x["symbol"] in ok]
    rows.sort(key=lambda r: -r[1])
    excl, src = non_crypto_exclusion()
    raw_top = [s for s, _q in rows[:TOP_N]]
    kept = [(s, q) for s, q in rows if s not in excl]
    removed_all = [s for s, _q in rows if s in excl]
    removed_top = [s for s in raw_top if s in excl]
    out = [dict(symbol=s, base=ok[s], qv=q) for s, q in kept[:TOP_N]]
    LAST_FILTER.update(source=src, removed_all=len(removed_all), removed_top=len(removed_top),
                       removed_top_syms=removed_top, returned=len(out),
                       leak=[d["symbol"] for d in out if d["symbol"] in excl])
    print(f"Kripto dışı parite filtresi: kaynak = {src} · hariç listesi {len(excl)} sembol · "
          f"listeden çıkarılan {len(removed_all)} (filtresiz ilk {TOP_N} içinde {len(removed_top)})")
    if removed_top:
        print("  Çıkarılanlar: " + ", ".join(removed_top))
    print(f"  Gerçek kripto parite: {len(out)}" + ("" if len(out) >= TOP_N else f" (UYARI: {TOP_N} altında)"))
    return out


def liquid_symbols_mexc():
    det = get_json(f"{MEXC}/detail")["data"]
    live = {x["symbol"]: x for x in det if x.get("quoteCoin") == "USDT" and x.get("futureType") == 1 and x.get("state") == 0}
    tick = get_json(f"{MEXC}/ticker")["data"]
    rows = []
    for x in tick:
        sym = x.get("symbol", "")
        if sym not in live:
            continue
        base = sym.replace("_USDT", "")
        if _skip_base(base):
            continue
        rows.append((sym, float(x.get("amount24", 0) or 0), base))
    rows.sort(key=lambda r: -r[1])
    return [dict(symbol=s, base=b, qv=q) for s, q, b in rows[:TOP_N]]


# ------------------------------------------------------------------ yalnızca gerçek kripto
# Binance ürün etiketleri: bStocks = tokenize hisse, stablecoin = stabil varlık, tCommodities = altın vb.
PRODUCTS_URL = "https://www.binance.com/bapi/asset/v2/public/asset-service/product/get-products?includeEtf=true"
NON_CRYPTO_TAGS = {"bStocks", "stablecoin", "tCommodities"}
WRAPPED_PEGS = {"WBETHUSDT", "WBTCUSDT", "BETHUSDT", "BNSOLUSDT", "STETHUSDT"}

# Yedek liste: 18.12.2026 canlı get-products yanıtından (GitHub Actions'ta www.binance.com 451 dönerse kullanılır)
FALLBACK_BSTOCKS = {
    "AAOIBUSDT", "AAPLBUSDT", "ADBEBUSDT", "AGPUBUSDT", "ALABBUSDT", "AMATBUSDT", "AMCBUSDT", "AMDBUSDT",
    "AMZNBUSDT", "ANTBUSDT", "APPBUSDT", "ARMBUSDT", "ARTYBUSDT", "ASMLBUSDT", "ASTSBUSDT", "AVGOBUSDT",
    "AXTIBUSDT", "BABABUSDT", "BBBUSDT", "BEBUSDT", "BMNRBUSDT", "BNCBUSDT", "BOTBUSDT", "BRKBBUSDT",
    "BSPBUSDT", "BYDBUSDT", "CBRSBUSDT", "COHRBUSDT", "COINBUSDT", "COSTBUSDT", "CRCLBUSDT", "CRDOBUSDT",
    "CRMBUSDT", "CRWDBUSDT", "CRWVBUSDT", "CYPHBUSDT", "DELLBUSDT", "DJTBUSDT", "DRAMBUSDT", "EWJBUSDT",
    "EWTBUSDT", "EWYBUSDT", "EWZBUSDT", "EWZSBUSDT", "FLNCBUSDT", "FRHCBUSDT", "FWDIBUSDT", "GEVBUSDT",
    "GIGADEVBUSDT", "GLWBUSDT", "GMEBUSDT", "GOOGLBUSDT", "GPROBUSDT", "GSBUSDT", "HIMSBUSDT", "HOODBUSDT",
    "HPEBUSDT", "IBITBUSDT", "IBMBUSDT", "IGVBUSDT", "INTCBUSDT", "INTWBUSDT", "IRENBUSDT", "IWMBUSDT",
    "JPMBUSDT", "KORUBUSDT", "KSTRBUSDT", "LITEBUSDT", "LLYBUSDT", "MDBBUSDT", "MELIBUSDT", "METABUSDT",
    "MINIMAXBUSDT", "MRNABUSDT", "MRVLBUSDT", "MSFTBUSDT", "MSTRBUSDT", "MUBUSDT", "MUUBUSDT", "MVLLBUSDT",
    "NBISBUSDT", "NFLXBUSDT", "NOKBUSDT", "NUBUSDT", "NVDABUSDT", "ORCLBUSDT", "PDDBUSDT", "PENGBUSDT",
    "PLTRBUSDT", "POPMARTBUSDT", "PYPLBUSDT", "QCOMBUSDT", "QNTBUSDT", "QQQBUSDT", "RDDTBUSDT", "RKLBBUSDT",
    "SECZBUSDT", "SHAZBUSDT", "SKDDBUSDT", "SKHYBUSDT", "SKUUBUSDT", "SMCIBUSDT", "SMHBUSDT", "SNDKBUSDT",
    "SNXXBUSDT", "SOXLBUSDT", "SOXSBUSDT", "SOXXBUSDT", "SPCXBUSDT", "SPYBUSDT", "SQQQBUSDT", "STXBUSDT",
    "TENCENTBUSDT", "TMFBUSDT", "TQQQBUSDT", "TSLABUSDT", "TSMBUSDT", "TTWOBUSDT", "USARBUSDT", "USDEBUSDT",
    "UVXYBUSDT", "VSTBUSDT", "WDCBUSDT", "WENBUSDT", "XIAOMIBUSDT", "ZHIPUBUSDT", "ZHONGJIBUSDT", "ZMBUSDT",
}
FALLBACK_STABLES = {
    "BFUSDUSDT", "EURIUSDT", "FDUSDUSDT", "KGSTUSDT", "RLUSDUSDT", "RWUSDUSDT", "TUSDUSDT", "USD1USDT",
    "USDCUSDT", "USDEUSDT", "USDSUSDT", "UUSDT", "XUSDUSDT",
}
FALLBACK_COMMODITIES = {"PAXGUSDT", "XAUTUSDT"}
FALLBACK_NON_CRYPTO = FALLBACK_BSTOCKS | FALLBACK_STABLES | FALLBACK_COMMODITIES | WRAPPED_PEGS


def fetch_live_non_crypto(timeout=8):
    """Canlı Binance ürün etiketlerinden kripto dışı USDT pariteleri. Hata/451 olursa None döner."""
    try:
        r = S.get(PRODUCTS_URL, timeout=timeout)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        data = r.json().get("data") or []
        if not data:
            return None, "boş yanıt"
        live = {p["s"] for p in data if p.get("q") == "USDT" and set(p.get("tags") or []) & NON_CRYPTO_TAGS}
        if not any("bStocks" in (p.get("tags") or []) for p in data):
            return None, "bStocks etiketi yok"
        return live | WRAPPED_PEGS, "ok"
    except Exception as e:
        return None, type(e).__name__


def non_crypto_exclusion():
    """Her zaman yedek liste; canlı etiketler alınabilirse onunla birleştirilir."""
    live, why = fetch_live_non_crypto()
    if live is None:
        return set(FALLBACK_NON_CRYPTO), f"yalnızca yedek liste (canlı etiket alınamadı: {why})"
    return set(FALLBACK_NON_CRYPTO) | live, "canlı Binance etiketleri + yedek liste"


# ------------------------------------------------------------------ mumlar
def klines_binance(sym, now_ms):
    out = []
    end = None
    while len(out) < BARS + 1:
        p = dict(symbol=sym, interval="15m", limit=1000)
        if end is not None:
            p["endTime"] = end
        k = get_json(f"{BINANCE}/api/v3/klines", p)
        if not k:
            break
        out = k + out
        end = int(k[0][0]) - 1
        if len(k) < 1000:
            break
    # sadece kapanmış mumlar
    closed = [r for r in out if int(r[6]) < now_ms]
    return closed[-BARS:]


def klines_mexc(sym, now_ms):
    end_s = now_ms // 1000
    start_s = end_s - (BARS + 5) * 900
    d = get_json(f"{MEXC}/kline/{sym}", dict(interval="Min15", start=start_s, end=end_s))
    dd = d.get("data") or {}
    ts = dd.get("time") or []
    rows = []
    for i, t in enumerate(ts):
        ot = int(t) * 1000
        ct = ot + M15 - 1
        if ct >= now_ms:
            continue
        rows.append([ot, dd["open"][i], dd["high"][i], dd["low"][i], dd["close"][i], dd["vol"][i], ct])
    rows.sort(key=lambda r: r[0])
    return rows[-BARS:]


def server_now_ms():
    try:
        if EXCHANGE == "mexc":
            return int(time.time() * 1000)
        return int(get_json(f"{BINANCE}/api/v3/time")["serverTime"])
    except Exception:
        return int(time.time() * 1000)


# ------------------------------------------------------------------ kalite filtreleri
def _num_tr(x, d=2):
    return f"{x:.{d}f}".replace(".", ",")


def signal_index(kl, sig):
    """Sinyal mumunun kapanmış mum listesindeki indeksini döner (zamana göre doğrulanır)."""
    if not kl:
        return None
    i = sig.get("index")
    want = int(sig["time"])
    if isinstance(i, int) and 0 <= i < len(kl) and int(kl[i][0]) == want:
        return i
    for j in range(len(kl) - 1, -1, -1):
        if int(kl[j][0]) == want:
            return j
    return None


def signal_vol_ratio(kl, sig):
    """Backtest ile aynı tanım: v[i] / mean(v[i-19:i+1]) (sinyal mumu dahil 20 mum ortalaması)."""
    i = signal_index(kl, sig)
    if i is None or i < VOL_LEN - 1:
        return None
    v = np.array([float(r[5]) for r in kl[i - VOL_LEN + 1:i + 1]])
    avg = float(np.mean(v))
    if not avg > 0:
        return None
    return float(kl[i][5]) / avg


def signal_atr_pct(sig):
    try:
        return float(sig["atr"]) / float(sig["entry"]) * 100
    except Exception:
        return None


def quality_reasons(sig, kl):
    """Sinyalin uymadığı kalite kurallarının nedenlerini döner (boş liste = geçer)."""
    reasons = []
    if sig["score"] < MIN_SCORE:
        reasons.append(f"puan < {MIN_SCORE} (puan {sig['score']})")
    vr = signal_vol_ratio(kl, sig)
    sig["_vol_ratio"] = vr
    if vr is None:
        reasons.append(f"hacim < {MIN_VOL_MULT}x (hacim oranı hesaplanamadı)")
    elif vr < MIN_VOL_MULT:
        reasons.append(f"hacim < {MIN_VOL_MULT}x (hacim {_num_tr(vr, 3)}x)")
    ap = signal_atr_pct(sig)
    sig["_atr_pct"] = ap
    if ap is None:
        reasons.append(f"ATR < %{MIN_ATR_PCT} (ATR hesaplanamadı)")
    elif ap < MIN_ATR_PCT:
        reasons.append(f"ATR < %{MIN_ATR_PCT} (ATR %{_num_tr(ap, 3)})")
    return reasons


# ------------------------------------------------------------------ canlı fiyat ve tazelik koruması
def recent_klines_with_open(sym, start_open_ms, now_ms):
    """start_open_ms'ten itibaren 15dk mumlar; ŞU AN AÇIK (kapanmamış) mum dahil.
    Binance biçimi: [open_time, open, high, low, close, volume, close_time]."""
    if EXCHANGE == "mexc":
        d = get_json(f"{MEXC}/kline/{sym}", dict(interval="Min15", start=start_open_ms // 1000, end=now_ms // 1000 + 60))
        dd = d.get("data") or {}
        rows = []
        for j, t in enumerate(dd.get("time") or []):
            ot = int(t) * 1000
            rows.append([ot, dd["open"][j], dd["high"][j], dd["low"][j], dd["close"][j], dd["vol"][j], ot + M15 - 1])
        rows.sort(key=lambda r: r[0])
        return [r for r in rows if r[0] >= start_open_ms]
    k = get_json(f"{BINANCE}/api/v3/klines", dict(symbol=sym, interval="15m", startTime=int(start_open_ms), limit=100))
    return [r for r in k if int(r[0]) >= start_open_ms]


def live_check(sym_info, sig, now_ms=None):
    """Sinyal mumundan SONRAKİ mumlara (açık mum dahil) bakar.
    Döner: dict(ok, reason, live_price, diff_pct, delay_min, error)."""
    if now_ms is None:
        now_ms = server_now_ms()
    close_t = int(sig["time"]) + M15
    delay_min = max(0, int((now_ms - close_t) // 60000))
    out = dict(ok=True, reason=None, live_price=None, diff_pct=None, delay_min=delay_min, error=None)
    try:
        rows = recent_klines_with_open(sym_info["symbol"], int(sig["time"]), now_ms)
        if not rows:
            raise RuntimeError("boş veri")
    except Exception as e:
        out["error"] = type(e).__name__
        if LIVE_GUARD:
            out.update(ok=False, reason=f"canlı koruma: güncel veri alınamadı ({type(e).__name__}), gönderilmedi")
        return out
    post = [r for r in rows if int(r[0]) > int(sig["time"])]
    live = float(rows[-1][4])
    out["live_price"] = live
    out["diff_pct"] = (live / float(sig["entry"]) - 1) * 100
    if not LIVE_GUARD:
        return out
    long_ = sig["side"] == "LONG"
    sl, tp1 = float(sig["sl"]), float(sig["tp1"])
    hit_sl = any((float(r[3]) <= sl) if long_ else (float(r[2]) >= sl) for r in post)
    hit_tp = any((float(r[2]) >= tp1) if long_ else (float(r[3]) <= tp1) for r in post)
    if hit_sl:
        out.update(ok=False, reason="canlı koruma: STOP zaten vuruldu")
    elif hit_tp:
        out.update(ok=False, reason="canlı koruma: TP1 zaten vuruldu")
    else:
        # güncel fiyat (yalnızca live_price) girişten stopa giden yolun ne kadarını kat etti?
        entry = float(sig["entry"])
        dist = (entry - sl) if long_ else (sl - entry)
        if dist > 0:
            sl_prog = ((entry - live) / dist) if long_ else ((live - entry) / dist)
            out["sl_prog"] = sl_prog
            if MAX_SL_PROGRESS > 0 and sl_prog >= MAX_SL_PROGRESS:
                pct = int(math.floor(sl_prog * 100 + 0.5))
                out.update(ok=False, reason=f"canlı koruma: stopa çok yakın (%{pct})")
    return out


def live_line(live):
    if not live or live.get("live_price") is None:
        return None
    return (f"Güncel fiyat: {fmt_price(live['live_price'])} ({fmt_pct(live['diff_pct'])})"
            f" · Kapanıştan beri: {live['delay_min']} dk")


# ------------------------------------------------------------------ mesaj
EX_LABEL = {"binance": "Binance", "mexc": "MEXC Vadeli"}


def chart_link(sym_info):
    if EXCHANGE == "mexc":
        return f"https://www.tradingview.com/chart/?symbol=MEXC%3A{sym_info['base']}USDT.P"
    return f"https://www.tradingview.com/chart/?symbol=BINANCE%3A{sym_info['symbol']}"


def format_message(sig, sym_info, live=None):
    long_ = sig["side"] == "LONG"
    head = "🟢 grok ALIŞ (LONG)" if long_ else "🔴 grok SATIŞ (SHORT)"
    name = sym_info["base"] + "/USDT"
    open_t = sig["time"]
    close_t = open_t + M15
    e = sig["entry"]
    pct = lambda x: (x / e - 1) * 100
    rules = sig["rules"]
    lines = [
        f"{head}",
        f"Coin: {name} · {EX_LABEL.get(EXCHANGE, EXCHANGE)} · 15 dk",
        f"Sinyal mumu: {trt(open_t).strftime('%d.%m.%Y %H:%M')} TSİ (kapanış {trt(close_t).strftime('%H:%M')} TSİ)",
        "",
        f"Giriş: {fmt_price(e)}",
        f"Stop: {fmt_price(sig['sl'])} ({fmt_pct(pct(sig['sl']))})",
        f"TP1: {fmt_price(sig['tp1'])} ({fmt_pct(pct(sig['tp1']))})",
        f"TP2: {fmt_price(sig['tp2'])} ({fmt_pct(pct(sig['tp2']))})",
        f"TP3: {fmt_price(sig['tp3'])} ({fmt_pct(pct(sig['tp3']))})",
    ]
    ll = live_line(live)
    if ll:
        lines.append(ll)
    lines += [
        "",
        f"Sinyal puanı: {sig['score']}/100 · Kural: {sig['rule_count']}/5",
    ]
    for rn in RULE_NAMES:
        lines.append(f"{'✓' if rules.get(rn) else '✗'} {rn}")
    t4 = {1: "Yükseliş", -1: "Düşüş"}.get(sig["trend4h"], "Yatay")
    t1 = {1: "Yükseliş", -1: "Düşüş"}.get(sig["trend1h"], "Yatay")
    lines.append(f"Trend 4s: {t4} · Trend 1s: {t1}")
    lines.append("")
    lines.append(f"Grafik: {chart_link(sym_info)}")
    lines.append("grok v55 · mum kapanışında kesinleşmiş sinyal · yatırım tavsiyesi değildir")
    return "\n".join(lines)


SAMPLE = dict(time=int(dt.datetime(2026, 12, 17, 20, 0, tzinfo=TRT).timestamp() * 1000), side="LONG",
              entry=0.02705, sl=0.0268602, tp1=0.0271993, tp2=0.0273258, tp3=0.0274524, score=85,
              rules={"4s+1s trend": True, "Piyasa yapısı": True, "Likidite süpürmesi": False,
                     "Hacim ve momentum": True, "Mum kapanışı": True},
              rule_count=4, trend4h=1, trend1h=1)


def format_caption(sig, sym_info, live=None):
    """Görsel kartın altına yazılan kısa Türkçe açıklama (Telegram sınırı 1024 karakter)."""
    long_ = sig["side"] == "LONG"
    head = "🟢 grok ALIŞ (LONG)" if long_ else "🔴 grok SATIŞ (SHORT)"
    e = sig["entry"]
    pct = lambda x: (x / e - 1) * 100
    open_t = sig["time"]
    lines = [
        f"{head} · {sym_info['base']}/USDT",
        f"{EX_LABEL.get(EXCHANGE, EXCHANGE)} · 15 dk · {trt(open_t).strftime('%d.%m.%Y %H:%M')} TSİ (kapanış {trt(open_t + M15).strftime('%H:%M')} TSİ)",
        f"Giriş: {fmt_price(e)}",
        f"Stop: {fmt_price(sig['sl'])} ({fmt_pct(pct(sig['sl']))})",
        f"TP1: {fmt_price(sig['tp1'])} ({fmt_pct(pct(sig['tp1']))}) · TP2: {fmt_price(sig['tp2'])} ({fmt_pct(pct(sig['tp2']))}) · TP3: {fmt_price(sig['tp3'])} ({fmt_pct(pct(sig['tp3']))})",
    ]
    ll = live_line(live)
    if ll:
        lines.append(ll)
    lines += [
        f"Grafik: {chart_link(sym_info)}",
    ]
    return "\n".join(lines)[:1024]


def build_card(sig, sym_info, klines=None, n_bars=32):
    """Sinyal kartını PNG baytı olarak üretir. Hata olursa None döner (metin mesaja düşülür)."""
    try:
        from card_renderer import render_card_bytes
        want = int(sig["time"])
        if klines:
            candles = [r for r in klines if int(r[0]) <= want][-n_bars:]
        else:
            from card_renderer import fetch_candles_until
            candles = fetch_candles_until(sym_info["symbol"], want, n_bars, EXCHANGE)
        if len(candles) < 2:
            return None
        return render_card_bytes(sig, sym_info, candles, EXCHANGE)
    except Exception as e:
        print(f"UYARI: sinyal kartı üretilemedi ({type(e).__name__}), metin mesaj gönderilecek.", file=sys.stderr)
        return None


def send_telegram_photo(png_bytes, caption):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not tok:
        print("HATA: TELEGRAM_BOT_TOKEN tanımlı değil, görsel gönderilmedi.", file=sys.stderr)
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendPhoto",
                          data=dict(chat_id=CHAT_ID, caption=caption),
                          files={"photo": ("grok_sinyal.png", png_bytes, "image/png")}, timeout=40)
        ok = r.status_code == 200 and r.json().get("ok")
        if not ok:
            print(f"UYARI: Telegram görsel gönderimi başarısız (HTTP {r.status_code}), metin mesaj denenecek.", file=sys.stderr)
        return bool(ok)
    except Exception as e:
        print(f"UYARI: Telegram görsel gönderimi başarısız ({type(e).__name__}), metin mesaj denenecek.", file=sys.stderr)
        return False


def send_signal(sig, sym_info, klines=None, live=None):
    """Önce görsel kartı (sendPhoto) dener; kart üretilemez ya da yüklenemezse eski metin mesajı gönderir."""
    png = build_card(sig, sym_info, klines)
    if png and send_telegram_photo(png, format_caption(sig, sym_info, live)):
        return True
    return send_telegram(format_message(sig, sym_info, live))


# ------------------------------------------------------------------ durum (tekrar gönderimi önleme)
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict) or "sent" not in st:
            return {"sent": {}}
        return st
    except Exception:
        return {"sent": {}}


def save_state(st, now_ms):
    # 3 günden eski kayıtları temizle
    cutoff = now_ms - 3 * 24 * 3600 * 1000
    st["sent"] = {k: v for k, v in st["sent"].items() if v >= cutoff}
    st["updated"] = trt(now_ms).strftime("%d.%m.%Y %H:%M TSİ")
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def send_telegram(text):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not tok:
        print("HATA: TELEGRAM_BOT_TOKEN tanımlı değil, mesaj gönderilmedi.", file=sys.stderr)
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          data=dict(chat_id=CHAT_ID, text=text, disable_web_page_preview=True), timeout=20)
        ok = r.status_code == 200 and r.json().get("ok")
        if not ok:
            print(f"HATA: Telegram gönderimi başarısız (HTTP {r.status_code}).", file=sys.stderr)
        return bool(ok)
    except Exception as e:
        print(f"HATA: Telegram gönderimi başarısız ({type(e).__name__}).", file=sys.stderr)
        return False


# ------------------------------------------------------------------ tarama
def scan_one(sym_info, now_ms, last_closed_open):
    kl = klines_binance(sym_info["symbol"], now_ms) if EXCHANGE != "mexc" else klines_mexc(sym_info["symbol"], now_ms)
    if len(kl) < 200:
        return dict(sym=sym_info, error="yetersiz veri", recent=[], stale=False)
    res = analyze_symbol(kl, recent_bars=RECENT_BARS)
    last_open = int(kl[-1][0])
    # verisi güncel değilse (son kapanmış mum eksikse) eski sinyal göndermemek için atla
    stale = last_open < last_closed_open - (RECENT_BARS - 1) * M15
    return dict(sym=sym_info, error=None, recent=res["recent"], stale=stale, last_open=last_open, n=len(kl),
                kl=kl if res["recent"] else None)


def run(dry=False):
    t0 = time.time()
    now_ms = server_now_ms()
    # son kapanmış 15dk mumun açılış zamanı
    last_closed_open = (now_ms // M15) * M15 - M15
    syms = liquid_symbols_mexc() if EXCHANGE == "mexc" else liquid_symbols_binance()
    t_list = time.time()
    results, errors = [], []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(scan_one, s, now_ms, last_closed_open): s for s in syms}
        for f in as_completed(futs):
            s = futs[f]
            try:
                results.append(f.result())
            except Exception as e:
                errors.append((s["symbol"], type(e).__name__))
    elapsed = time.time() - t0

    found = []
    for r in results:
        if r.get("error") or r.get("stale"):
            continue
        for sig in r["recent"]:
            found.append((r["sym"], sig, r.get("kl")))
    found.sort(key=lambda x: (x[1]["time"], x[0]["symbol"]))
    kl_by_key = {}

    st = load_state()
    new = []
    for sym, sig, kl in found:
        key = f"{EXCHANGE}:{sym['symbol']}|{sig['time']}|{sig['side']}"
        if key in st["sent"]:
            continue
        new.append((key, sym, sig))
        kl_by_key[key] = kl

    print(f"grok v55 tarama · {EX_LABEL.get(EXCHANGE, EXCHANGE)} · {trt(now_ms).strftime('%d.%m.%Y %H:%M:%S')} TSİ")
    print(f"Son kapanmış 15 dk mum: {trt(last_closed_open).strftime('%d.%m %H:%M')} TSİ · kontrol edilen mumlar: son {RECENT_BARS} kapanmış mum")
    stale_n = sum(1 for r in results if r.get("stale"))
    short_n = sum(1 for r in results if r.get("error"))
    print(f"Taranan likit parite: {len(syms)} · başarılı: {len(results) - short_n} · veri hatası: {len(errors) + short_n} · güncel olmayan: {stale_n}")
    print(f"Süre: {elapsed:.1f} sn (sembol listesi {t_list - t0:.1f} sn)")
    if errors:
        print("Hatalı semboller: " + ", ".join(f"{s} ({e})" for s, e in errors[:20]))
    print(f"Son {RECENT_BARS} mumda bulunan sinyal: {len(found)} · daha önce gönderilmemiş: {len(new)}")
    for sym, sig, _kl in found:
        key = f"{EXCHANGE}:{sym['symbol']}|{sig['time']}|{sig['side']}"
        durum = "yeni" if any(k == key for k, _, _ in new) else "daha önce gönderildi"
        if quality_reasons(dict(sig), kl):
            durum = "kalite filtresi, gönderilmez"
        print(f"  - {sym['symbol']} {sig['side']} {trt(sig['time']).strftime('%d.%m %H:%M')} TSİ puan {sig['score']} ({durum})")

    # --- kalite filtreleri: puan >= MIN_SCORE, hacim >= MIN_VOL_MULT x, ATR >= %MIN_ATR_PCT
    passed, skipped = [], {"puan": 0, "hacim": 0, "atr": 0}
    for key, sym, sig in new:
        reasons = quality_reasons(sig, kl_by_key.get(key))
        if reasons:
            if any(r.startswith("puan") for r in reasons):
                skipped["puan"] += 1
            if any(r.startswith("hacim") for r in reasons):
                skipped["hacim"] += 1
            if any(r.startswith("ATR") for r in reasons):
                skipped["atr"] += 1
            print(f"  atlandı: {sym['symbol']} {sig['side']} · " + " · ".join(reasons))
        else:
            passed.append((key, sym, sig))
    print(f"Kalite filtreleri: puan >= {MIN_SCORE} · hacim >= {MIN_VOL_MULT}x (20 mum ort.) · ATR >= %{MIN_ATR_PCT}")
    print(f"  yeni sinyal: {len(new)} · puan nedeniyle atlanan: {skipped['puan']} · hacim nedeniyle atlanan: {skipped['hacim']}"
          f" · ATR nedeniyle atlanan: {skipped['atr']} · kaliteyi geçen: {len(passed)}")

    # --- canlı fiyat ve tazelik koruması: göndermeden hemen önce
    live_by_key = {}
    guarded = []
    live_skip = {"stop": 0, "tp1": 0, "yakin": 0, "veri": 0}
    for key, sym, sig in passed:
        lv = live_check(sym, sig)
        live_by_key[key] = lv
        lp = fmt_price(lv["live_price"]) if lv["live_price"] is not None else "-"
        if not lv["ok"]:
            if "STOP" in lv["reason"]:
                live_skip["stop"] += 1
            elif "TP1" in lv["reason"]:
                live_skip["tp1"] += 1
            elif "yakın" in lv["reason"]:
                live_skip["yakin"] += 1
            else:
                live_skip["veri"] += 1
            print(f"  atlandı: {sym['symbol']} {sig['side']} · {lv['reason']} · güncel fiyat {lp} · kapanıştan beri {lv['delay_min']} dk")
            continue
        guarded.append((key, sym, sig))
    print(f"Canlı koruma: {'açık' if LIVE_GUARD else 'kapalı'} · STOP vurulmuş: {live_skip['stop']} · TP1 vurulmuş: {live_skip['tp1']}"
          f" · stopa çok yakın (>= %{int(round(MAX_SL_PROGRESS * 100))}): {live_skip['yakin']}"
          f" · veri alınamayan: {live_skip['veri']} · gönderilecek: {len(guarded)}")
    new = guarded

    sent_ok = 0
    for key, sym, sig in new:
        lv = live_by_key.get(key)
        msg = format_message(sig, sym, lv)
        if dry:
            print("\n----- (kuru çalışma, gönderilmedi) -----\n" + msg)
            png = build_card(sig, sym, kl_by_key.get(key))
            if png:
                os.makedirs(os.path.join(HERE, "dry_cards"), exist_ok=True)
                cp = os.path.join(HERE, "dry_cards", f"{sym['symbol']}_{sig['side']}_{sig['time']}.png")
                with open(cp, "wb") as f:
                    f.write(png)
                print("[kuru çalışma] kart kaydedildi: " + cp + "\n[açıklama]\n" + format_caption(sig, sym, lv))
            continue
        if send_signal(sig, sym, kl_by_key.get(key), lv):
            st["sent"][key] = int(now_ms)
            sent_ok += 1
    if not dry:
        save_state(st, now_ms)
        print(f"Telegram'a gönderilen: {sent_ok}/{len(new)}")
    elif new:
        print("\n(kuru çalışmada state.json güncellenmez)")
    return 0


def main():
    ap = argparse.ArgumentParser(description="grok v55 Telegram tarayıcı")
    ap.add_argument("--once", action="store_true", help="tek tarama yap ve çık")
    ap.add_argument("--dry", action="store_true", help="Telegram'a gönderme, mesajları yazdır")
    ap.add_argument("--sample", action="store_true", help="örnek Türkçe mesajı yazdır")
    a = ap.parse_args()
    if a.sample:
        print(format_message(SAMPLE, dict(symbol="LUNAUSDT", base="LUNA")))
        return 0
    if not a.once:
        ap.print_help()
        return 0
    return run(dry=a.dry)


if __name__ == "__main__":
    sys.exit(main())
