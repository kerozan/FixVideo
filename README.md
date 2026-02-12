# 🎬 Radyo1959 FixVideo — Bozuk Video Onarım Aracı

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/Version-1.0.0-orange)](VERSION)

Bozuk/oynatılamayan video dosyalarını **referans video** kullanarak onaran Python tabanlı masaüstü aracı. [fix.video](https://fix.video) benzeri işlevsellik, tamamen **yerel (offline)** çalışır.

> **Geliştirici:** [Radyo1959 — Kerozan](https://radyo1959.com.tr)

---

## 🔧 Ne İşe Yarar?

Video dosyaları şu durumlarda bozulabilir:
- 🔋 Kayıt sırasında pil bitmesi / cihazın ani kapanması
- 📡 Dosya aktarımının yarıda kalması
- 💾 SD kart / depolama arızası
- 🗑 Silinen dosyanın data-recovery ile kurtarılması

Bu araç, bozuk dosyanın **video verisini** (frame'ler) koruyarak **metadata / konteyner yapısını** (moov atom, index tabloları) referans videodan yeniden oluşturur.

## ✨ Özellikler

- 🖥 **Modern GUI** — CustomTkinter tabanlı koyu temalı arayüz
- 🔬 **NAL Unit Tarama** — Frame sınırlarını byte-byte tespit eder
- 🎯 **H.264 + H.265 Desteği** — Her iki codec için raw stream çıkarma
- ⚡ **FFmpeg Entegrasyonu** — Remux, doğrulama ve önizleme
- 📁 **Çoklu Format** — MP4, MOV, M4V, 3GP
- 🔁 **Toplu Onarım** — "Aynı referansı kullan" checkbox'ı ile hızlı tekrar
- 📋 **Detaylı Loglama** — Adım adım işlem günlüğü

## 📋 Gereksinimler

- **Python 3.10+**
- **FFmpeg** — `External/` klasörüne veya sistem PATH'ine ekleyin

## 🚀 Kurulum

```bash
# Repoyu klonla
git clone https://github.com/kerozan/FixVideo.git
cd FixVideo

# Sanal ortam oluştur ve aktifleştir
python -m venv venv
venv\Scripts\activate          # Windows

# Bağımlılıkları kur
pip install -r requirements.txt
```

### FFmpeg Kurulumu

FFmpeg'i [ffmpeg.org](https://ffmpeg.org/download.html) adresinden indirip `External/` klasörüne koyun:

```
FixVideo/
└── External/
    ├── ffmpeg.exe
    ├── ffprobe.exe
    └── ffplay.exe   (opsiyonel, önizleme için)
```

Veya sistem PATH'ine ekleyerek de kullanabilirsiniz.

## 🎮 Kullanım

### GUI (Varsayılan)
```bash
python main.py
```

### CLI
```bash
# Video onarma
python main.py --cli repair bozuk_video.mp4 --reference referans_video.mp4

# Video analizi
python main.py --cli analyze video.mp4

# İki videoyu karşılaştırma
python main.py --cli compare bozuk.mp4 referans.mp4
```

## 📌 Referans Video Nedir?

Referans video, bozuk video ile **aynı cihaz** ve **aynı ayarlarla** çekilmiş sağlam bir videodur:
- Aynı kamera / telefon
- Aynı çözünürlük ve FPS
- Aynı codec (H.264 / H.265)

## ⚙ Onarım Stratejileri

| # | Strateji | Açıklama |
|---|----------|----------|
| 1 | **FFmpeg Remux** | moov varsa basit yeniden konteyner |
| 2 | **Raw Stream + FFmpeg** | mdat → NAL tarama → Annex B → MP4 *(ana yöntem)* |
| 3 | **Codec Header Enjeksiyonu** | SPS/PPS bilgisini referanstan enjekte |
| 4 | **FFmpeg Brute-Force** | Son çare denemesi |

## 📂 Proje Yapısı

```
FixVideo/
├── main.py                  # Giriş noktası (GUI / CLI)
├── requirements.txt         # Python bağımlılıkları
├── VERSION                  # Sürüm numarası
├── LICENSE                  # MIT Lisansı
├── .gitignore
├── .env.example             # Ortam değişkenleri şablonu
├── External/                # FFmpeg ikili dosyaları (repo dışı)
├── src/
│   ├── __init__.py
│   ├── analyzer.py          # Video analiz modülü (FFprobe)
│   ├── reference_handler.py # Referans video işleyici (SPS/PPS)
│   ├── container.py         # MP4 konteyner aracı (NAL tarama)
│   ├── repair_engine.py     # Onarım motoru (strateji orkestratör)
│   ├── gui.py               # GUI arayüzü (CustomTkinter)
│   ├── cli.py               # CLI arayüzü (Click)
│   └── utils.py             # Yardımcı fonksiyonlar
├── docs/
│   ├── CHANGELOG.md
│   └── TODO.md
└── tests/                   # Test dosyaları
```

## 📄 Lisans

Bu proje [MIT Lisansı](LICENSE) altında lisanslanmıştır.

**© 2026 Radyo1959 — Kerozan**
