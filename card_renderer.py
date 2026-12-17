#!/usr/bin/env python3
"""grok v55 Telegram sinyal kartı üretici (Pillow + numpy).

Mobil Telegram için "#04 Neon Siber" tasarımlı, Türkçe PNG kart çizer (1080x1320).
ALIŞ (LONG): neon cyan + neon mint · SATIŞ (SHORT): neon magenta + elektrik amber.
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


# ------------------------------------------------------------------ grafik
# ------------------------------------------------------------------ neon yardımcılar
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def neon_background():
    """Çapraz derin indigo gradyan + iki yumuşak neon ışık halesi."""
    a = np.array(hex_rgb("#080716"), dtype=np.float32)
    b = np.array(hex_rgb("#0D0B26"), dtype=np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    t = (xx / (W - 1) * 0.45 + yy / (H - 1) * 0.55)[..., None]
    img = a * (1 - t) + b * t
    for cx, cy, r, col, al in ((170, 140, 320, (0, 240, 255), 0.15), (910, 1160, 370, (0, 255, 163), 0.12)):
        d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r
        m = (np.clip(1.0 - d, 0, 1) ** 2 * al)[..., None]
        img = img * (1 - m) + np.array(col, dtype=np.float32) * m
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def alpha_box(img, box, r, fill_rgba, outline_rgba=None, width=1):
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rounded_rectangle(box, radius=r, fill=fill_rgba, outline=outline_rgba, width=width)
    img.paste(Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB"))


def glow_box(img, box, r, rgb, layers=((10, 10), (6, 18), (3, 30))):
    """Yarı saydam dış halkalarla hafif neon parlama."""
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    x0, y0, x1, y1 = box
    for grow, al in layers:
        od.rounded_rectangle([x0 - grow, y0 - grow, x1 + grow, y1 + grow], radius=r + grow,
                             outline=tuple(rgb) + (al,), width=max(2, grow))
    img.paste(Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB"))


def fit_font(draw, text, max_w, size, min_size=16, bold=True):
    while size > min_size and tw(draw, text, font(size, bold)) > max_w:
        size -= 1
    return font(size, bold)


# ------------------------------------------------------------------ grafik
def draw_chart(img, box, candles, sig, th):
    x0, y0, x1, y1 = box
    up_c, dn_c = th["up"], th["dn"]
    entry_c, tp_c, sl_c = th["entry"], th["tp"], th["sl"]
    grid = "#1C1F4A"
    muted = "#7C85B8"

    pl = x0 + 28
    pt = y0 + 26
    pb = y1 - 58
    pr = x1 - 232

    n = len(candles)
    entry, sl = float(sig["entry"]), float(sig["sl"])
    tp1, tp2, tp3 = float(sig["tp1"]), float(sig["tp2"]), float(sig["tp3"])
    highs = [float(c[2]) for c in candles]
    lows = [float(c[3]) for c in candles]
    pmax = max(highs + [entry, sl, tp1, tp2, tp3])
    pmin = min(lows + [entry, sl, tp1, tp2, tp3])
    span = pmax - pmin or abs(pmax) * 0.01 or 1.0
    pmax += span * 0.07
    pmin -= span * 0.07

    def Y(p):
        return pt + (pmax - p) / (pmax - pmin) * (pb - pt)

    # kâr / risk bölgeleri
    ye, ys_, y3 = Y(entry), Y(sl), Y(tp3)
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rectangle([pl, min(ye, y3), pr, max(ye, y3)], fill=hex_rgb(tp_c) + (24,))
    od.rectangle([pl, min(ye, ys_), pr, max(ye, ys_)], fill=hex_rgb(sl_c) + (28,))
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
            hd.rounded_rectangle([cx - slot * 0.5, pt, cx + slot * 0.5, pb], radius=8,
                                 fill=hex_rgb(th["accent"]) + (40,))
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
        draw.text((x, pb + 16), lab, font=tf, fill="#A5ADD8" if i == n - 1 else muted)
    draw.text((x1 - 28 - tw(draw, "TSİ", tf), pb + 16), "TSİ", font=tf, fill=muted)

    # seviye çizgileri ve sağ etiketler
    levels = [
        ("TP3", tp3, tp_c, False),
        ("TP2", tp2, tp_c, False),
        ("TP1", tp1, tp_c, False),
        ("GİRİŞ", entry, entry_c, True),
        ("STOP", sl, sl_c, False),
    ]
    ys = [Y(p) for _, p, _, _ in levels]
    order = sorted(range(len(levels)), key=lambda k: ys[k])
    pill_h, gap = 42, 10
    lab_y = {k: ys[k] for k in order}
    prev = None
    for k in order:
        if prev is not None and lab_y[k] < lab_y[prev] + pill_h + gap:
            lab_y[k] = lab_y[prev] + pill_h + gap
        prev = k
    if lab_y[order[-1]] + pill_h / 2 > pb + 16:
        shift = lab_y[order[-1]] + pill_h / 2 - (pb + 16)
        for k in order:
            lab_y[k] -= shift
    for idx in range(len(order) - 2, -1, -1):
        k, nxt = order[idx], order[idx + 1]
        if lab_y[k] > lab_y[nxt] - pill_h - gap:
            lab_y[k] = lab_y[nxt] - pill_h - gap
    if lab_y[order[0]] - pill_h / 2 < pt - 14:
        shift = (pt - 14) - (lab_y[order[0]] - pill_h / 2)
        for k in order:
            lab_y[k] += shift

    for k, (name, p, col, strong) in enumerate(levels):
        y = ys[k]
        dashed_hline(draw, pl, pr, y, col, dash=16 if strong else 12, gap=8, width=3 if strong else 2)
        ly = lab_y[k]
        lx0, lx1 = pr + 12, x1 - 22
        draw.line([(pr, y), (pr + 6, y), (lx0, ly)], fill=col, width=2)
        if strong:
            rrect(draw, [lx0, ly - pill_h / 2, lx1, ly + pill_h / 2], 10, fill=col)
            c1 = c2 = "#060714"
        else:
            tint = th["tp_tint"] if col == tp_c else th["sl_tint"]
            rrect(draw, [lx0, ly - pill_h / 2, lx1, ly + pill_h / 2], 10, fill=tint, outline=col, width=2)
            c1, c2 = col, "#FFFFFF"
        draw.text((lx0 + 12, ly), name, font=font(19, True), fill=c1, anchor="lm")
        ps = fmt_price(p)
        draw.text((lx1 - 12, ly), ps, font=fit_font(draw, ps, (lx1 - lx0) - 92, 22, 14), fill=c2, anchor="rm")
    return draw


# ------------------------------------------------------------------ kart
def theme(long_):
    if long_:
        return dict(accent="#00FFA3", accent2="#00F0FF", badge_bg="#062E2A", badge_txt="#00FFA3",
                    up="#00FFA3", dn="#FF2E63", entry="#00F0FF", tp="#00FFA3", sl="#FF2E63",
                    tp_tint="#062A24", sl_tint="#330A1B", entry_tint="#06283A",
                    strip="#00F0FF", panel_line=(0, 240, 255), panel_line2=(0, 255, 163))
    return dict(accent="#FF2E63", accent2="#FFB020", badge_bg="#330A1B", badge_txt="#FF5C85",
                up="#2DD4BF", dn="#FF2E63", entry="#FFB020", tp="#00E5C3", sl="#FF2E63",
                tp_tint="#052B2A", sl_tint="#330A1B", entry_tint="#33240A",
                strip="#FF2E63", panel_line=(255, 46, 99), panel_line2=(255, 176, 32))


def render_card(sig, sym_info, candles, exchange="binance"):
    long_ = sig["side"] == "LONG"
    th = theme(long_)
    img = neon_background()
    draw = ImageDraw.Draw(img)
    M = 40

    # üst neon şerit
    draw.rectangle([0, 0, W, 8], fill=th["strip"])

    # yön rozeti (neon çerçeveli)
    pill_txt = "ALIŞ · LONG" if long_ else "SATIŞ · SHORT"
    pf = font(30, True)
    pw = tw(draw, pill_txt, pf)
    px0, py0 = M, 34
    px1, py1 = px0 + 36 + 30 + pw + 32, py0 + 60
    glow_box(img, [px0, py0, px1, py1], 14, hex_rgb(th["accent"]), ((8, 16), (4, 30)))
    draw = ImageDraw.Draw(img)
    rrect(draw, [px0, py0, px1, py1], 14, fill=th["badge_bg"], outline=th["accent"], width=3)
    tri(draw, px0 + 36 + 12, (py0 + py1) / 2, 24, long_, th["badge_txt"])
    draw.text((px0 + 36 + 30, (py0 + py1) / 2), pill_txt, font=pf, fill=th["badge_txt"], anchor="lm")

    # sağ üst marka
    draw.text((W - M, (py0 + py1) / 2), "GROK V55 // SİBER", font=font(26, True), fill=th["accent2"], anchor="rm")

    # coin adı
    base = sym_info.get("base") or sym_info["symbol"].replace("_USDT", "").replace("USDT", "")
    quote = "/ USDT"
    avail = W - 2 * M
    size = 80
    while size > 40 and tw(draw, base, font(size, True)) + 10 + tw(draw, quote, font(46, True)) > avail:
        size -= 2
    tf_big = font(size, True)
    ty = 118
    draw.text((M, ty), base, font=tf_big, fill="#FFFFFF")
    bw2 = tw(draw, base, tf_big)
    draw.text((M + bw2 + 10, ty + size * 0.2), quote, font=font(int(size * 0.58), True), fill=th["accent2"])

    # borsa / zaman
    ex_label = {"binance": "BINANCE", "mexc": "MEXC VADELİ"}.get(exchange, exchange.upper())
    draw.text((M, 226), f"{ex_label} · 15 DK", font=font(26, True), fill=th["accent"])
    open_t = int(sig["time"])
    t1 = trt(open_t).strftime("%d.%m.%Y · %H:%M") + " TSİ"
    t2 = "Sinyal mumu · Kapanış " + trt(open_t + M15).strftime("%H:%M") + " TSİ"
    draw.text((W - M, 214), t1, font=font(28, True), fill="#E2E8F0", anchor="ra")
    draw.text((W - M, 250), t2, font=font(21), fill="#8E97C9", anchor="ra")

    # grafik paneli
    chart_box = (M, 296, W - M, 800)
    alpha_box(img, chart_box, 22, (14, 16, 44, 205), tuple(th["panel_line"]) + (150,), 2)
    draw = draw_chart(img, chart_box, candles, sig, th)

    # fiyat kutuları
    e = float(sig["entry"])
    pct = lambda x: (x / e - 1) * 100
    cells = [
        ("GİRİŞ", e, None, th["entry"], th["entry_tint"]),
        ("STOP", float(sig["sl"]), pct(float(sig["sl"])), th["sl"], th["sl_tint"]),
        ("TP1", float(sig["tp1"]), pct(float(sig["tp1"])), th["tp"], th["tp_tint"]),
        ("TP2", float(sig["tp2"]), pct(float(sig["tp2"])), th["tp"], th["tp_tint"]),
        ("TP3", float(sig["tp3"]), pct(float(sig["tp3"])), th["tp"], th["tp_tint"]),
    ]
    ly0, ly1, gapx = 822, 982, 14
    cw = (W - 2 * M - 4 * gapx) / 5
    for i, (lab, p, pc, col, tint) in enumerate(cells):
        cx0 = M + i * (cw + gapx)
        cx1 = cx0 + cw
        alpha_box(img, [cx0, ly0, cx1, ly1], 18, hex_rgb(tint) + (215,), hex_rgb(col) + (220,), 2)
        draw = ImageDraw.Draw(img)
        cxm = (cx0 + cx1) / 2
        draw.text((cxm, ly0 + 30), lab, font=font(22, True), fill=col, anchor="mm")
        ps = fmt_price(p)
        draw.text((cxm, ly0 + 84), ps, font=fit_font(draw, ps, cw - 24, 38, 18), fill="#FFFFFF", anchor="mm")
        if pc is None:
            draw.text((cxm, ly0 + 132), "Sinyal kapanışı", font=font(20), fill="#8E97C9", anchor="mm")
        else:
            draw.text((cxm, ly0 + 132), fmt_pct(pc), font=font(24, True), fill=col, anchor="mm")

    # alt panel: sinyal gücü + kurallar
    sy0, sy1 = 1004, 1250
    alpha_box(img, [M, sy0, W - M, sy1], 22, (14, 16, 44, 205), tuple(th["panel_line2"]) + (130,), 2)
    draw = ImageDraw.Draw(img)
    lx = M + 30
    draw.text((lx, sy0 + 22), "SİNYAL GÜCÜ", font=font(22, True), fill=th["accent2"])
    score = max(0, min(100, int(sig.get("score", 0))))
    sf = font(70, True)
    draw.text((lx, sy0 + 58), str(score), font=sf, fill=th["accent"])
    sw = tw(draw, str(score), sf)
    draw.text((lx + sw + 12, sy0 + 100), "/ 100", font=font(28, True), fill="#8E97C9")
    kx = lx + sw + 12 + tw(draw, "/ 100", font(28, True)) + 18
    draw.text((kx, sy0 + 112), f"·  Kural {int(sig.get('rule_count', 0))}/5", font=font(28, True), fill="#CBD5E1", anchor="lm")

    # 10 segmentli neon bar
    filled = min(10, (score + 5) // 10)  # 85 -> 9 segment
    seg_w, seg_gap = 36, 10
    for s in range(10):
        if s < filled:
            col = th["accent"] if s < 8 else th["accent2"]
        else:
            col = "#232652"
        sx = lx + s * (seg_w + seg_gap)
        rrect(draw, [sx, sy0 + 152, sx + seg_w, sy0 + 178], 6, fill=col)

    tnames = {1: ("▲", "YÜKSELİŞ", "#00FFA3"), -1: ("▼", "DÜŞÜŞ", "#FF5C85")}
    for j, (lab, tv) in enumerate((("TREND 4S", sig.get("trend4h")), ("TREND 1S", sig.get("trend1h")))):
        arrow, name, col = tnames.get(tv, ("■", "YATAY", "#8E97C9"))
        yy = sy0 + 194 + j * 32
        draw.text((lx, yy), f"{lab}:", font=font(22, True), fill="#A5ADD8")
        lx2 = lx + tw(draw, f"{lab}:", font(22, True)) + 12
        draw.text((lx2, yy), f"{arrow} {name}", font=font(22, True), fill=col)

    # sağ: 5 kural
    rx = W / 2 + 30
    draw.line([(W / 2, sy0 + 30), (W / 2, sy1 - 30)], fill="#232652", width=2)
    rules = sig.get("rules", {}) or {}
    ry = sy0 + 26
    rh = 40
    for rn in RULE_ORDER:
        ok = bool(rules.get(rn))
        bcol = th["accent"] if ok else "#4F5685"
        btint = "#062A24" if (ok and long_) else "#330A1B" if ok else "#181B40"
        if ok and not long_:
            btint = "#052B2A"
        bcx, bcy = rx + 16, ry + rh / 2
        draw.ellipse([bcx - 16, bcy - 16, bcx + 16, bcy + 16], fill=btint, outline=bcol, width=2)
        if ok:
            check(draw, bcx, bcy, 16, th["accent"] if long_ else "#00E5C3", 3)
        else:
            cross(draw, bcx, bcy, 16, "#6B73A6", 3)
        draw.text((rx + 46, bcy), RULE_LABEL[rn], font=font(26, ok), fill="#FFFFFF" if ok else "#8E97C9", anchor="lm")
        ry += rh

    foot = "grok v55  ·  Mum kapanışında kesinleşmiş sinyal  ·  Yatırım tavsiyesi değildir"
    draw.text((W / 2, 1286), foot, font=font(22), fill="#6E76A8", anchor="mm")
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
        ("SAPIENUSDT", "LONG", dt.datetime(2026, 12, 18, 0, 0, tzinfo=TRT), "neon_long.png"),
        ("ATUSDT", "SHORT", dt.datetime(2026, 12, 17, 21, 45, tzinfo=TRT), "neon_short.png"),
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
