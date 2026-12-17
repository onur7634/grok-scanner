#!/usr/bin/env python3
"""grok v55 Telegram sinyal kartı üretici (Pillow + numpy).

Mobil Telegram için "#08 Cam Efekti" tasarımlı, Türkçe PNG kart çizer (1080x1320).
ALIŞ (LONG): zümrüt/turkuaz cam · SATIŞ (SHORT): kızıl/gül/şarap cam.
Yalnızca Pillow ve numpy kullanır; yazı tipleri fonts/ klasöründe paketlidir
(DejaVu Sans, GitHub Actions ubuntu-latest üzerinde birebir aynı çizim).

Kullanım:
  from card_renderer import render_card, render_card_bytes
  img = render_card(sig, sym_info, candles, exchange="binance")
"""
import datetime as dt
import io
import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")
TRT = dt.timezone(dt.timedelta(hours=3))
M15 = 15 * 60 * 1000

W, H = 1080, 1320

# ------------------------------------------------------------------ palet
BG = "#0B101B"
SURFACE = "#131A29"
SURFACE2 = "#0F1624"
BORDER = "#222D42"
GRID = "#1C2638"
WHITE = "#F8FAFC"
MUTED = "#94A3B8"
DIM = "#64748B"
GOLD = "#F59E0B"
BLUE = "#60A5FA"
BLUE_TINT = "#14213A"
GREEN = "#10B981"
GREEN_TINT = "#0D2E25"
RED = "#EF4444"
RED_TINT = "#31141B"
CANDLE_UP = "#22C55E"
CANDLE_DN = "#EF4444"

RULE_ORDER = ["4s+1s trend", "Piyasa yapısı", "Likidite süpürmesi", "Hacim ve momentum", "Mum kapanışı"]
RULE_LABEL = {
    "4s+1s trend": "4s ve 1s Trend",
    "Piyasa yapısı": "Piyasa Yapısı",
    "Likidite süpürmesi": "Likidite Süpürmesi",
    "Hacim ve momentum": "Hacim ve Momentum",
    "Mum kapanışı": "Mum Kapanışı",
}

_font_cache = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _font_cache:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        path = os.path.join(FONT_DIR, name)
        if not os.path.exists(path):
            for alt in (f"/usr/share/fonts/truetype/dejavu/{name}", f"/usr/share/fonts/truetype/liberation/LiberationSans{'-Bold' if bold else '-Regular'}.ttf"):
                if os.path.exists(alt):
                    path = alt
                    break
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


# ------------------------------------------------------------------ biçim
def fmt_price(x):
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
        d = min(12, max(6, -int(math.floor(math.log10(ax))) + 4))
    s = f"{x:,.{d}f}"
    if "." in s:
        s = s.rstrip("0")
        if len(s.split(".")[1]) < 2:
            s = s.split(".")[0] + "." + (s.split(".")[1] + "00")[:2]
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(p):
    return ("+" if p >= 0 else "−") + f"{abs(p):.2f}".replace(".", ",") + "%"


def trt(ms):
    return dt.datetime.fromtimestamp(ms / 1000, TRT)


def tw(draw, text, f):
    return draw.textlength(text, font=f)


def spaced(draw, xy, text, f, fill, spacing=3, anchor_right=None):
    """Harf aralıklı (letter-spacing) büyük harf etiket."""
    widths = [tw(draw, ch, f) for ch in text]
    total = sum(widths) + spacing * (len(text) - 1)
    x, y = xy
    if anchor_right is not None:
        x = anchor_right - total
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=f, fill=fill)
        x += w + spacing
    return total


def tri(draw, cx, cy, size, up, fill):
    if up:
        pts = [(cx, cy - size * 0.6), (cx - size * 0.62, cy + size * 0.45), (cx + size * 0.62, cy + size * 0.45)]
    else:
        pts = [(cx, cy + size * 0.6), (cx - size * 0.62, cy - size * 0.45), (cx + size * 0.62, cy - size * 0.45)]
    draw.polygon(pts, fill=fill)


def check(draw, cx, cy, s, color, w=4):
    draw.line([(cx - s * 0.5, cy + s * 0.02), (cx - s * 0.15, cy + s * 0.38), (cx + s * 0.55, cy - s * 0.38)],
              fill=color, width=w, joint="curve")


def cross(draw, cx, cy, s, color, w=4):
    draw.line([(cx - s * 0.4, cy - s * 0.4), (cx + s * 0.4, cy + s * 0.4)], fill=color, width=w)
    draw.line([(cx - s * 0.4, cy + s * 0.4), (cx + s * 0.4, cy - s * 0.4)], fill=color, width=w)


def dashed_hline(draw, x0, x1, y, color, dash=14, gap=10, width=2):
    x = x0
    while x < x1:
        draw.line([(x, y), (min(x + dash, x1), y)], fill=color, width=width)
        x += dash + gap


def rrect(draw, box, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def alpha_box(img, box, r, fill_rgba, outline_rgba=None, width=1):
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rounded_rectangle(box, radius=r, fill=fill_rgba, outline=outline_rgba, width=width)
    img.paste(Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB"))


def fit_font(draw, text, max_w, size, min_size=16, bold=True):
    while size > min_size and tw(draw, text, font(size, bold)) > max_w:
        size -= 1
    return font(size, bold)


# ------------------------------------------------------------------ grafik yardımcıları
# ------------------------------------------------------------------ cam (glassmorphism) yardımcılar
def gradient_bg(c1, c2):
    """Çapraz derin gradyan (design_08 ile aynı)."""
    a = np.array(hex_rgb(c1), dtype=np.float32)
    b = np.array(hex_rgb(c2), dtype=np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    t = (xx / (W - 1) * 0.45 + yy / (H - 1) * 0.55)[..., None]
    return Image.fromarray(np.clip(a * (1 - t) + b * t, 0, 255).astype(np.uint8), "RGB")


def add_orb(img, cx, cy, r, rgb, alpha):
    """Yumuşak radyal ortam ışığı."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r
    m = (np.clip(1.0 - d, 0, 1) ** 2 * alpha)[..., None]
    base = np.array(img, dtype=np.float32)
    out = base * (1 - m) + np.array(rgb, dtype=np.float32) * m
    img.paste(Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB"))


def cam_background(long_):
    if long_:
        img = gradient_bg("#062B31", "#121030")
        orbs = ((216, 264, 384, (20, 184, 166), 0.30),
                (888, 672, 408, (56, 189, 248), 0.24),
                (432, 1152, 360, (16, 185, 129), 0.22))
    else:
        img = gradient_bg("#2E0F1E", "#160E2C")
        orbs = ((216, 264, 384, (244, 63, 94), 0.26),
                (888, 672, 408, (251, 113, 133), 0.18),
                (432, 1152, 360, (190, 24, 93), 0.22))
    for o in orbs:
        add_orb(img, *o)
    return img


def glass(img, box, r=26, a=26, outline=(255, 255, 255, 62), width=2):
    """Yarı saydam beyaz cam panel + ince parlak kenarlık."""
    alpha_box(img, box, r, (255, 255, 255, a), outline, width)


def fmt_rr(entry, sl, tp3):
    risk = abs(entry - sl)
    if risk <= 0:
        return "-"
    return "1:" + f"{abs(tp3 - entry) / risk:.2f}".replace(".", ",")


# ------------------------------------------------------------------ grafik
def draw_chart(img, box, candles, sig, th):
    x0, y0, x1, y1 = box
    up_c, dn_c = th["up"], th["dn"]
    entry_c, tp_c, sl_c = th["entry"], th["tp"], th["sl"]
    grid = th["grid"]
    muted = "#94A3B8"

    pl = x0 + 20
    pt = y0 + 22
    pb = y1 - 52
    pr = x1 - 262

    n = len(candles)
    entry, sl = float(sig["entry"]), float(sig["sl"])
    tp1, tp2, tp3 = float(sig["tp1"]), float(sig["tp2"]), float(sig["tp3"])
    highs = [float(c[2]) for c in candles]
    lows = [float(c[3]) for c in candles]
    pmax = max(highs + [entry, sl, tp1, tp2, tp3])
    pmin = min(lows + [entry, sl, tp1, tp2, tp3])
    span = pmax - pmin or abs(pmax) * 0.01 or 1.0
    pmax += span * 0.08
    pmin -= span * 0.08

    def Y(p):
        return pt + (pmax - p) / (pmax - pmin) * (pb - pt)

    # kâr / risk bölgeleri (hafif)
    ye, ys_, y3 = Y(entry), Y(sl), Y(tp3)
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rectangle([pl, min(ye, y3), pr, max(ye, y3)], fill=hex_rgb(tp_c) + (26,))
    od.rectangle([pl, min(ye, ys_), pr, max(ye, ys_)], fill=hex_rgb(sl_c) + (30,))
    img.paste(Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB"))
    draw = ImageDraw.Draw(img)

    for k in range(5):
        y = pt + (pb - pt) * k / 4
        draw.line([(pl, y), (pr, y)], fill=grid, width=1)

    slot = (pr - pl) / max(n, 1)
    bw = max(6, min(20, slot * 0.62))
    sig_t = int(sig["time"])
    for i, c in enumerate(candles):
        t, o, h, l, cl = int(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4])
        cx = pl + slot * (i + 0.5)
        col = up_c if cl >= o else dn_c
        if t == sig_t:
            hl = Image.new("RGBA", img.size, (0, 0, 0, 0))
            hd = ImageDraw.Draw(hl)
            hd.rounded_rectangle([cx - slot * 0.55, pt, cx + slot * 0.55, pb], radius=8,
                                 fill=hex_rgb(tp_c) + (36,))
            img.paste(Image.alpha_composite(img.convert("RGBA"), hl).convert("RGB"))
            draw = ImageDraw.Draw(img)
        draw.line([(cx, Y(h)), (cx, Y(l))], fill=col, width=2)
        top, bot = Y(max(o, cl)), Y(min(o, cl))
        if bot - top < 2:
            bot = top + 2
        draw.rectangle([cx - bw / 2, top, cx + bw / 2, bot], fill=col)

    # zaman ekseni
    tf = font(20)
    for i in sorted(set([0, n // 3, 2 * n // 3, n - 1])):
        if i >= n:
            continue
        lab = trt(int(candles[i][0])).strftime("%H:%M")
        cx = pl + slot * (i + 0.5)
        w = tw(draw, lab, tf)
        x = max(pl, min(cx - w / 2, pr - w))
        draw.text((x, pb + 14), lab, font=tf, fill="#CBD5E1" if i == n - 1 else muted)
    draw.text((x1 - 24 - tw(draw, "TSİ", tf), pb + 14), "TSİ", font=tf, fill=muted)

    # seviye çizgileri ve sağ fiyat etiketleri (çakışmasız)
    levels = [
        ("TP3", tp3, tp_c, False),
        ("TP2", tp2, tp_c, False),
        ("TP1", tp1, tp_c, False),
        ("GİRİŞ", entry, entry_c, True),
        ("STOP", sl, sl_c, False),
    ]
    ys = [Y(p) for _, p, _, _ in levels]
    order = sorted(range(len(levels)), key=lambda k: ys[k])
    pill_h, gap = 40, 8
    lab_y = {k: ys[k] for k in order}
    prev = None
    for k in order:
        if prev is not None and lab_y[k] < lab_y[prev] + pill_h + gap:
            lab_y[k] = lab_y[prev] + pill_h + gap
        prev = k
    if lab_y[order[-1]] + pill_h / 2 > pb + 14:
        shift = lab_y[order[-1]] + pill_h / 2 - (pb + 14)
        for k in order:
            lab_y[k] -= shift
    for idx in range(len(order) - 2, -1, -1):
        k, nxt = order[idx], order[idx + 1]
        if lab_y[k] > lab_y[nxt] - pill_h - gap:
            lab_y[k] = lab_y[nxt] - pill_h - gap
    if lab_y[order[0]] - pill_h / 2 < pt - 12:
        shift = (pt - 12) - (lab_y[order[0]] - pill_h / 2)
        for k in order:
            lab_y[k] += shift

    for k, (name, p, col, strong) in enumerate(levels):
        y = ys[k]
        dashed_hline(draw, pl, pr, y, col, dash=15 if strong else 12, gap=8, width=3 if strong else 2)
        ly = lab_y[k]
        lx0, lx1 = pr + 12, x1 - 22
        draw.line([(pr, y), (pr + 6, y), (lx0, ly)], fill=col, width=2)
        if strong:
            rrect(draw, [lx0, ly - pill_h / 2, lx1, ly + pill_h / 2], 9, fill=col)
            c1 = c2 = th["entry_txt"]
        else:
            tint = th["tp_tint"] if col == tp_c else th["sl_tint"]
            rrect(draw, [lx0, ly - pill_h / 2, lx1, ly + pill_h / 2], 9, fill=tint, outline=col, width=2)
            c1, c2 = col, "#FFFFFF"
        draw.text((lx0 + 12, ly), name, font=font(19, True), fill=c1, anchor="lm")
        ps = fmt_price(p)
        draw.text((lx1 - 12, ly), ps, font=fit_font(draw, ps, (lx1 - lx0) - 96, 22, 14), fill=c2, anchor="rm")
    return draw


# ------------------------------------------------------------------ kart
def theme(long_):
    if long_:
        return dict(badge_bg=(16, 185, 129, 210), badge_line=(167, 243, 208, 180), badge_txt="#042117",
                    sub="#99F6E4", up="#2DD4BF", dn="#FB7185",
                    entry="#38BDF8", tp="#2DD4BF", sl="#FB7185",
                    tp_tint="#0D3B38", sl_tint="#421928", entry_txt="#061522",
                    grid="#244354", trend_up="#2DD4BF", ok="#2DD4BF", ok_bg="#0D3B38",
                    bad="#64748B", bad_bg="#1D2C44", score_lab="#99F6E4")
    return dict(badge_bg=(225, 29, 72, 215), badge_line=(254, 205, 211, 180), badge_txt="#FFFFFF",
                sub="#FECDD3", up="#2DD4BF", dn="#FB7185",
                entry="#FBBF24", tp="#2DD4BF", sl="#FB7185",
                tp_tint="#0D3B38", sl_tint="#421928", entry_txt="#2A1700",
                grid="#4A2A40", trend_up="#2DD4BF", ok="#FB7185", ok_bg="#421928",
                bad="#8A7480", bad_bg="#2E2236", score_lab="#FECDD3")


def render_card(sig, sym_info, candles, exchange="binance"):
    long_ = sig["side"] == "LONG"
    th = theme(long_)
    img = cam_background(long_)
    M = 38

    # ---- cam başlık
    glass(img, [M, 34, W - M, 248], 29, 28)
    draw = ImageDraw.Draw(img)
    pill_txt = "ALIŞ · LONG" if long_ else "SATIŞ · SHORT"
    pf = font(27, True)
    pw = tw(draw, pill_txt, pf)
    bx0, by0 = M + 26, 58
    bx1, by1 = bx0 + 28 + 22 + 12 + pw + 28, by0 + 54
    alpha_box(img, [bx0, by0, bx1, by1], 27, th["badge_bg"], th["badge_line"], 2)
    draw = ImageDraw.Draw(img)
    tri(draw, bx0 + 28 + 11, (by0 + by1) / 2, 22, long_, th["badge_txt"])
    draw.text((bx0 + 28 + 22 + 12, (by0 + by1) / 2), pill_txt, font=pf, fill=th["badge_txt"], anchor="lm")
    draw.text((W - M - 29, (by0 + by1) / 2), "grok v55", font=font(27, True), fill="#FDE68A", anchor="rm")

    base = sym_info.get("base") or sym_info["symbol"].replace("_USDT", "").replace("USDT", "")
    pair = f"{base} / USDT"
    draw.text((M + 26, 126), pair, font=fit_font(draw, pair, W - 2 * M - 52, 62, 34), fill="#FFFFFF")
    ex_label = {"binance": "BINANCE", "mexc": "MEXC VADELİ"}.get(exchange, exchange.upper())
    draw.text((M + 26, 206), f"{ex_label} · 15 DK", font=font(23, True), fill=th["sub"])
    t1 = trt(int(sig["time"])).strftime("%d.%m.%Y · %H:%M") + " TSİ"
    draw.text((W - M - 29, 218), t1, font=font(24, True), fill="#E2E8F0", anchor="rm")

    # ---- cam grafik
    chart_box = (M, 268, W - M, 748)
    glass(img, chart_box, 29, 24)
    draw = draw_chart(img, chart_box, candles, sig, th)

    # ---- 5 cam fiyat kutusu
    e = float(sig["entry"])
    pct = lambda x: (x / e - 1) * 100
    cells = [
        ("GİRİŞ", e, None, th["entry"]),
        ("STOP", float(sig["sl"]), pct(float(sig["sl"])), th["sl"]),
        ("TP1", float(sig["tp1"]), pct(float(sig["tp1"])), th["tp"]),
        ("TP2", float(sig["tp2"]), pct(float(sig["tp2"])), th["tp"]),
        ("TP3", float(sig["tp3"]), pct(float(sig["tp3"])), th["tp"]),
    ]
    ly0, ly1, gapx = 770, 932, 12
    cw = (W - 2 * M - 4 * gapx) / 5
    for i, (lab, p, pc, col) in enumerate(cells):
        cx0 = M + i * (cw + gapx)
        cx1 = cx0 + cw
        glass(img, [cx0, ly0, cx1, ly1], 22, 30 if i == 0 else 22)
        draw = ImageDraw.Draw(img)
        cxm = (cx0 + cx1) / 2
        draw.text((cxm, ly0 + 30), lab, font=font(22, True), fill=col, anchor="mm")
        ps = fmt_price(p)
        draw.text((cxm, ly0 + 82), ps, font=fit_font(draw, ps, cw - 22, 34, 18), fill="#FFFFFF", anchor="mm")
        if pc is None:
            draw.text((cxm, ly0 + 130), "Sinyal kapanışı", font=font(19), fill="#CBD5E1", anchor="mm")
        else:
            draw.text((cxm, ly0 + 130), fmt_pct(pc), font=font(23, True), fill=col, anchor="mm")

    # ---- alt cam panel: sinyal puanı + kurallar
    sy0, sy1 = 954, 1252
    glass(img, [M, sy0, W - M, sy1], 29, 24)
    draw = ImageDraw.Draw(img)
    lx = M + 31
    draw.text((lx, sy0 + 26), "SİNYAL PUANI", font=font(21, True), fill=th["score_lab"])
    score = max(0, min(100, int(sig.get("score", 0))))
    sf = font(72, True)
    draw.text((lx, sy0 + 62), str(score), font=sf, fill="#FFFFFF")
    sw = tw(draw, str(score), sf)
    draw.text((lx + sw + 14, sy0 + 104), "/ 100", font=font(30, True), fill="#94A3B8")
    rr = fmt_rr(e, float(sig["sl"]), float(sig["tp3"]))
    draw.text((lx, sy0 + 164), f"Kural: {int(sig.get('rule_count', 0))} / 5   ·   R:R {rr}",
              font=font(25, True), fill="#FDE68A")

    tnames = {1: ("▲", "Yükseliş", th["trend_up"]), -1: ("▼", "Düşüş", "#FB7185")}
    for j, (lab, tv) in enumerate((("Trend 4s", sig.get("trend4h")), ("Trend 1s", sig.get("trend1h")))):
        arrow, name, col = tnames.get(tv, ("■", "Yatay", "#94A3B8"))
        yy = sy0 + 214 + j * 38
        draw.text((lx, yy), f"{lab}:", font=font(23, True), fill=col)
        lx2 = lx + tw(draw, f"{lab}:", font(23, True)) + 12
        if arrow == "■":
            draw.rectangle([lx2 + 2, yy + 9, lx2 + 18, yy + 25], fill=col)
        else:
            tri(draw, lx2 + 10, yy + 17, 18, tv == 1, col)
        draw.text((lx2 + 28, yy), name, font=font(23, True), fill=col)

    # sağ: 5 kural
    rx = W / 2 + 29
    rules = sig.get("rules", {}) or {}
    rh = 48
    ry = sy0 + 30
    for rn in RULE_ORDER:
        ok = bool(rules.get(rn))
        bcol = th["ok"] if ok else th["bad"]
        bcx, bcy = rx + 15, ry + rh / 2
        draw.ellipse([bcx - 15, bcy - 15, bcx + 15, bcy + 15], fill=th["ok_bg"] if ok else th["bad_bg"],
                     outline=bcol, width=2)
        if ok:
            check(draw, bcx, bcy, 15, th["ok"], 3)
        else:
            cross(draw, bcx, bcy, 15, th["bad"], 3)
        draw.text((rx + 44, bcy), RULE_LABEL[rn], font=font(25, ok), fill="#FFFFFF" if ok else "#94A3B8", anchor="lm")
        ry += rh

    foot = "grok v55  ·  Mum kapanışında kesinleşmiş sinyal  ·  Yatırım tavsiyesi değildir"
    draw.text((W / 2, 1288), foot, font=font(22), fill="#94A3B8", anchor="mm")
    return img


def render_card_bytes(sig, sym_info, candles, exchange="binance"):
    img = render_card(sig, sym_info, candles, exchange)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ------------------------------------------------------------------ örnek üretim
def fetch_candles_until(symbol, signal_open_ms, n=32, exchange="binance"):
    """Sinyal mumuna kadar (sinyal mumu dahil) son n adet 15dk mumu getirir."""
    import requests
    end = int(signal_open_ms) + M15 - 1
    if exchange == "mexc":
        r = requests.get(f"https://contract.mexc.com/api/v1/contract/kline/{symbol}",
                         params=dict(interval="Min15", start=end // 1000 - (n + 3) * 900, end=end // 1000), timeout=15)
        d = r.json().get("data") or {}
        rows = [[int(t) * 1000, d["open"][i], d["high"][i], d["low"][i], d["close"][i], d["vol"][i]]
                for i, t in enumerate(d.get("time") or [])]
        rows.sort(key=lambda x: x[0])
    else:
        r = requests.get("https://data-api.binance.vision/api/v3/klines",
                         params=dict(symbol=symbol, interval="15m", limit=n + 2, endTime=end), timeout=15)
        rows = r.json()
    rows = [x for x in rows if int(x[0]) <= int(signal_open_ms)]
    return rows[-n:]


if __name__ == "__main__":
    import sys
    import time
    sys.path.insert(0, HERE)
    from scanner import klines_binance, server_now_ms
    from grok_engine import analyze_symbol

    out_dir = os.path.join(HERE, "samples")
    os.makedirs(out_dir, exist_ok=True)
    now = server_now_ms()
    targets = [
        ("SAPIENUSDT", "LONG", dt.datetime(2026, 12, 18, 0, 0, tzinfo=TRT), "cam_long.png"),
        ("ATUSDT", "SHORT", dt.datetime(2026, 12, 17, 21, 45, tzinfo=TRT), "cam_short.png"),
    ]
    for sym, side, when, fname in targets:
        want = int(when.timestamp() * 1000)
        k = klines_binance(sym, now)
        R = analyze_symbol(k, recent_bars=len(k))
        sig = next(s for s in R["signals"] if s["time"] == want and s["side"] == side)
        candles = [r for r in k if int(r[0]) <= want][-32:]
        base = sym.replace("USDT", "")
        t0 = time.perf_counter()
        img = render_card(sig, dict(symbol=sym, base=base), candles, "binance")
        t1 = time.perf_counter()
        img.save(os.path.join(out_dir, fname), optimize=True)
        print(f"{fname}: {sym} {side} {trt(want):%d.%m.%Y %H:%M} TSİ · mum {len(candles)} · çizim {(t1 - t0) * 1000:.0f} ms")
