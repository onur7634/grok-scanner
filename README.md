# grok v55 Telegram tarayıcı

TradingView'deki **grok** indikatörünün (v55, varsayılan ayarlar) 15 dakikalık ALIŞ / SATIŞ sinyallerini
en likit USDT paritelerinde hesaplar ve yeni sinyalleri Telegram botuna gönderir. PC açık olması gerekmez;
GitHub Actions her 15 dakikada bir çalıştırır.

## Dosyalar
- `grok_engine.py` — grok v55 sinyal hesabının Python karşılığı (numpy).
- `scanner.py` — likit pariteleri tarar, son 2 kapanmış 15 dk mumdaki sinyalleri Telegram'a gönderir.
- `parity_luna.py` — LUNAUSDT 15 dk 17.12.2026 20:00 TSİ ALIŞ sinyali ile karşılaştırma.
- `.github/workflows/grok_scan.yml` — GitHub Actions zamanlayıcısı.

## Ayarlar (grok v55 varsayılanları)
4s + 1s trend zorunlu, kalan 4 kuraldan en az 3'ü (useRule3of4), eğilim devamı açık (useBiasFollow),
hazırlık sonrası onay kapalı (usePrepFollow), TP 1,18 / 2,18 / 3,18 ATR, STOP 1,5 ATR,
STOP sonrası aynı yönde 48 mum (12 saat) kilit, hesaplama son 1500 mum (calc_bars_count).
1s ve 4s mumlar 15 dk mumlardan UTC sınırlarına göre üretilir; Pine'daki
request.security(..., [1], lookahead_on) gibi yalnızca kapanmış üst dilim mumları kullanılır.

## Komutlar
```
pip install -r requirements.txt
python scanner.py --sample        # örnek mesaj
python scanner.py --once --dry    # tara, gönderme, mesajları yazdır
python scanner.py --once          # tara ve yeni sinyalleri Telegram'a gönder
```

## Ortam değişkenleri
| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | – | Bot token'ı (yalnızca ortamdan okunur) |
| `TELEGRAM_CHAT_ID` | 791896536 | Hedef sohbet |
| `EXCHANGE` | binance | `binance` (data-api.binance.vision spot) veya `mexc` (vadeli) |
| `TOP_N` | 200 | 24 saatlik hacme göre taranacak parite sayısı |
| `STATE_FILE` | state.json | Gönderilen sinyallerin kaydı |

## Tekrar gönderimi önleme
Bir sinyal `borsa:sembol | sinyal mumu açılışı | yön` anahtarıyla `state.json`'a yazılır ve bir daha gönderilmez.
Yalnızca son 2 kapanmış 15 dk mumdaki sinyaller gönderilir; GitHub zamanlayıcısı birkaç dakika gecikse bile
sinyal kaçmaz, eski sinyaller gönderilmez. GitHub Actions durumu önbellekte (cache) saklar, depoya commit atmaz.

## Kurulum (GitHub)
1. Bu klasörü bir GitHub deposuna yükleyin.
2. Depo ayarları → Secrets and variables → Actions: `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` ekleyin.
3. Actions sekmesinde iş akışını etkinleştirin.

Not: Sinyaller yatırım tavsiyesi değildir.
