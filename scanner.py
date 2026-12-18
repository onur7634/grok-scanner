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
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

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
BARS = 1500

BINANCE = "https://data-api.binance.vision"
MEXC = "https://contract.mexc.com/api/v1/contract"

STABLES = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "USDE", "USD1", "EUR", "EURI", "AEUR", "PYUSD",
           "RLUSD", "XUSD", "BFUSD", "UST", "USTC", "PAX", "SUSD", "FRAX", "LUSD", "GBP", "TRY", "BRL", "USDS"}
LEV_SUFFIX = ("UP", "DOWN", "BULL", "BEAR")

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
    return [dict(symbol=s, base=ok[s], qv=q) for s, q in rows[:TOP_N]]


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


# ------------------------------------------------------------------ mesaj
EX_LABEL = {"binance": "Binance", "mexc": "MEXC Vadeli"}


def chart_link(sym_info):
    if EXCHANGE == "mexc":
        return f"https://www.tradingview.com/chart/?symbol=MEXC%3A{sym_info['base']}USDT.P"
    return f"https://www.tradingview.com/chart/?symbol=BINANCE%3A{sym_info['symbol']}"


def format_message(sig, sym_info):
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


def format_caption(sig, sym_info):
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


def send_signal(sig, sym_info, klines=None):
    """Önce görsel kartı (sendPhoto) dener; kart üretilemez ya da yüklenemezse eski metin mesajı gönderir."""
    png = build_card(sig, sym_info, klines)
    if png and send_telegram_photo(png, format_caption(sig, sym_info)):
        return True
    return send_telegram(format_message(sig, sym_info))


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
        if sig["score"] < MIN_SCORE:
            durum = f"min puan filtresi (<{MIN_SCORE}), gönderilmez"
        print(f"  - {sym['symbol']} {sig['side']} {trt(sig['time']).strftime('%d.%m %H:%M')} TSİ puan {sig['score']} ({durum})")

    low = [x for x in new if x[2]["score"] < MIN_SCORE]
    new = [x for x in new if x[2]["score"] >= MIN_SCORE]
    for _k, sym, sig in low:
        print(f"  atlandı: {sym['symbol']} {sig['side']} puan {sig['score']} · min puan filtresi (<{MIN_SCORE})")
    print(f"Min puan filtresi: {MIN_SCORE} ve üzeri · filtre nedeniyle atlanan: {len(low)} · gönderilecek: {len(new)}")

    sent_ok = 0
    for key, sym, sig in new:
        msg = format_message(sig, sym)
        if dry:
            print("\n----- (kuru çalışma, gönderilmedi) -----\n" + msg)
            png = build_card(sig, sym, kl_by_key.get(key))
            if png:
                os.makedirs(os.path.join(HERE, "dry_cards"), exist_ok=True)
                cp = os.path.join(HERE, "dry_cards", f"{sym['symbol']}_{sig['side']}_{sig['time']}.png")
                with open(cp, "wb") as f:
                    f.write(png)
                print("[kuru çalışma] kart kaydedildi: " + cp + "\n[açıklama]\n" + format_caption(sig, sym))
            continue
        if send_signal(sig, sym, kl_by_key.get(key)):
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
