# Changelog

Tüm önemli değişiklikler bu dosyada belgelenir.
Format: [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/)

---

## [1.0.0] - 2026-02-12

### Eklenen
- 🖥 **GUI Arayüzü** — CustomTkinter tabanlı modern koyu temalı masaüstü arayüzü
- 🔬 **NAL Unit Tarama** (v2) — mdat'tan frame sınırlarını byte-byte tespit eden raw stream extraction
- 🎯 **H.264 ve H.265 Desteği** — Her iki codec için Annex B raw stream çıkarma
- ⚡ **FFmpeg Entegrasyonu** — Raw stream → MP4 remux, doğrulama, önizleme
- 📁 **Çoklu Format Desteği** — MP4, MOV, M4V, 3GP
- 🔁 **"Aynı Referansı Kullan" Checkbox** — Toplu onarım için referans videoyu koruma
- 📋 **Detaylı İşlem Günlüğü** — GUI'de gerçek zamanlı log takibi
- ▶ **Önizleme Butonu** — ffplay veya sistem oynatıcısı ile hızlı özinleme
- 📂 **Klasörü Aç Butonu** — Onarılmış dosyanın konumunu Explorer'da açma
- 🔄 **Yeni Onarım Butonu** — Arayüzü sıfırlayıp yeni onarıma başlama
- CLI arayüzü (repair, analyze, compare komutları)
- External/ klasöründen FFmpeg otomatik tespit
- Video analiz modülü (FFprobe tabanlı)
- Referans video işleyici (SPS/PPS, NAL length size çıkarma)
- MP4 konteyner aracı (atom parse, mdat tarama)
- 4 onarım stratejisi (FFmpeg remux, raw stream, codec inject, brute-force)

## [0.1.0] - 2026-02-12 (Geliştirme)

### Eklenen
- İlk geliştirme sürümü
- Temel analiz ve onarım altyapısı
- CLI arayüzü
