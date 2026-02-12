"""
FixVideo - Görsel Arayüz (GUI)

CustomTkinter ile modern, koyu temalı masaüstü arayüzü.
"""

import os
import subprocess
import threading
import logging
from pathlib import Path
from tkinter import filedialog, StringVar

import customtkinter as ctk

from src.analyzer import VideoAnalyzer, CorruptionType
from src.repair_engine import RepairEngine, RepairStatus
from src.utils import (
    setup_logging,
    check_ffmpeg,
    format_file_size,
    get_ffmpeg_paths,
    get_safe_output_path,
    get_external_dir,
    is_supported_format,
    SUPPORTED_FORMATS,
)

logger = logging.getLogger("fixvideo")

# ── Tema Ayarları ──
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Renkler
COLOR_BG = "#1a1a2e"
COLOR_CARD = "#16213e"
COLOR_ACCENT = "#0f3460"
COLOR_HIGHLIGHT = "#e94560"
COLOR_SUCCESS = "#00b894"
COLOR_WARNING = "#fdcb6e"
COLOR_ERROR = "#d63031"
COLOR_TEXT = "#dfe6e9"
COLOR_TEXT_DIM = "#636e72"
COLOR_BORDER = "#2d3436"

# Video dosya filtresi
VIDEO_FILETYPES = [
    ("Video Dosyaları", "*.mp4 *.mov *.m4v *.3gp"),
    ("MP4 Dosyaları", "*.mp4"),
    ("MOV Dosyaları", "*.mov"),
    ("Tüm Dosyalar", "*.*"),
]


class FixVideoApp(ctk.CTk):
    """Ana uygulama penceresi."""

    def __init__(self):
        super().__init__()

        # Pencere ayarları
        self.title("🎬 FixVideo — Bozuk Video Onarım Aracı")
        self.geometry("920x780")
        self.minsize(820, 700)
        self.configure(fg_color=COLOR_BG)

        # Değişkenler
        self.broken_path_var = StringVar(value="")
        self.reference_path_var = StringVar(value="")
        self.output_path_var = StringVar(value="")
        self.keep_reference_var = ctk.BooleanVar(value=False)
        self.is_repairing = False
        self.repaired_output_path = ""

        # FFmpeg yollarını al
        self.ffmpeg_path, self.ffprobe_path = get_ffmpeg_paths()

        # Arayüz oluştur
        self._build_ui()

        # FFmpeg kontrolü
        self.after(500, self._check_ffmpeg_status)

    # ══════════════════════════════════════════════════════════════
    #                        ARAYÜZ OLUŞTURMA
    # ══════════════════════════════════════════════════════════════

    def _build_ui(self):
        """Ana arayüzü oluşturur."""
        # ScrollableFrame — her şey buraya yerleşecek
        self.scroll_frame = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_button_color=COLOR_ACCENT,
            scrollbar_button_hover_color=COLOR_HIGHLIGHT,
        )
        self.scroll_frame.pack(fill="both", expand=True, padx=20, pady=20)

        # ── Başlık ──
        self._build_header()

        # ── FFmpeg durum çubuğu ──
        self._build_ffmpeg_status()

        # ── Dosya seçim alanları ──
        self._build_file_selectors()

        # ── Onarım butonu ──
        self._build_repair_button()

        # ── İlerleme alanı ──
        self._build_progress_area()

        # ── Sonuç paneli (başlangıçta gizli) ──
        self._build_result_panel()

        # ── Log alanı ──
        self._build_log_area()

    def _build_header(self):
        """Başlık bölümü."""
        header_frame = ctk.CTkFrame(self.scroll_frame, fg_color="transparent")
        header_frame.pack(fill="x", pady=(0, 12))

        title_label = ctk.CTkLabel(
            header_frame,
            text="🎬 FixVideo",
            font=ctk.CTkFont(size=28, weight="bold"),
            text_color=COLOR_TEXT,
        )
        title_label.pack(anchor="w")

        subtitle_label = ctk.CTkLabel(
            header_frame,
            text="Bozuk video dosyalarını referans video ile onarın",
            font=ctk.CTkFont(size=13),
            text_color=COLOR_TEXT_DIM,
        )
        subtitle_label.pack(anchor="w")

    def _build_ffmpeg_status(self):
        """FFmpeg durum göstergesi."""
        self.ffmpeg_frame = ctk.CTkFrame(
            self.scroll_frame,
            fg_color=COLOR_CARD,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_BORDER,
        )
        self.ffmpeg_frame.pack(fill="x", pady=(0, 12))

        self.ffmpeg_label = ctk.CTkLabel(
            self.ffmpeg_frame,
            text="⏳ FFmpeg kontrol ediliyor...",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_DIM,
        )
        self.ffmpeg_label.pack(padx=15, pady=8)

    def _build_file_selectors(self):
        """Dosya seçim kartları."""
        # ── Bozuk Video ──
        broken_card = self._create_file_card(
            title="📁  Bozuk Video",
            description="Onarılacak bozuk/oynatılamayan video dosyasını seçin",
            path_var=self.broken_path_var,
            command=self._select_broken_video,
            icon_color=COLOR_HIGHLIGHT,
        )
        broken_card.pack(fill="x", pady=(0, 8))

        # ── Referans Video ──
        reference_card = self._create_file_card(
            title="📁  Referans Video",
            description="Aynı cihaz ve ayarlarla çekilmiş sağlam bir video seçin",
            path_var=self.reference_path_var,
            command=self._select_reference_video,
            icon_color="#0984e3",
        )
        reference_card.pack(fill="x", pady=(0, 8))

        # ── Çıkış Dosyası (opsiyonel) ──
        output_card = self._create_file_card(
            title="💾  Çıkış Dosyası (Opsiyonel)",
            description="Boşsa bozuk videonun yanına otomatik oluşturulur",
            path_var=self.output_path_var,
            command=self._select_output_path,
            icon_color=COLOR_SUCCESS,
            is_save=True,
        )
        output_card.pack(fill="x", pady=(0, 6))

        # ── "Aynı referansı kullan" checkbox ──
        self.keep_ref_checkbox = ctk.CTkCheckBox(
            self.scroll_frame,
            text="🔁 Aynı referans videoyu sonraki onarımlarda da kullan",
            variable=self.keep_reference_var,
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_HIGHLIGHT,
            corner_radius=5,
        )
        self.keep_ref_checkbox.pack(fill="x", pady=(0, 12), padx=4)

    def _create_file_card(
        self, title, description, path_var, command, icon_color, is_save=False
    ):
        """Dosya seçim kartı oluşturur."""
        card = ctk.CTkFrame(
            self.scroll_frame,
            fg_color=COLOR_CARD,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_BORDER,
        )

        # Sol taraf — başlık ve açıklama
        left_frame = ctk.CTkFrame(card, fg_color="transparent")
        left_frame.pack(side="left", fill="both", expand=True, padx=12, pady=10)

        title_label = ctk.CTkLabel(
            left_frame,
            text=title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=COLOR_TEXT,
            anchor="w",
        )
        title_label.pack(anchor="w")

        desc_label = ctk.CTkLabel(
            left_frame,
            text=description,
            font=ctk.CTkFont(size=11),
            text_color=COLOR_TEXT_DIM,
            anchor="w",
        )
        desc_label.pack(anchor="w", pady=(1, 3))

        path_label = ctk.CTkLabel(
            left_frame,
            textvariable=path_var,
            font=ctk.CTkFont(size=11),
            text_color="#74b9ff",
            anchor="w",
            wraplength=550,
        )
        path_label.pack(anchor="w")

        # Sağ taraf — buton
        btn_text = "Kaydet..." if is_save else "Seç..."
        select_btn = ctk.CTkButton(
            card,
            text=btn_text,
            command=command,
            width=80,
            height=34,
            corner_radius=8,
            fg_color=icon_color,
            hover_color=COLOR_ACCENT,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        select_btn.pack(side="right", padx=12, pady=10)

        return card

    def _build_repair_button(self):
        """Onarım başlat butonu."""
        self.repair_btn = ctk.CTkButton(
            self.scroll_frame,
            text="🔧  ONARIMI BAŞLAT",
            command=self._start_repair,
            height=48,
            corner_radius=10,
            fg_color=COLOR_HIGHLIGHT,
            hover_color="#c0392b",
            font=ctk.CTkFont(size=16, weight="bold"),
        )
        self.repair_btn.pack(fill="x", pady=(0, 12))

    def _build_progress_area(self):
        """İlerleme çubuğu ve durum."""
        self.progress_frame = ctk.CTkFrame(
            self.scroll_frame,
            fg_color=COLOR_CARD,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_BORDER,
        )
        self.progress_frame.pack(fill="x", pady=(0, 8))

        self.status_label = ctk.CTkLabel(
            self.progress_frame,
            text="Hazır — Dosyaları seçip onarımı başlatın",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_DIM,
        )
        self.status_label.pack(padx=15, pady=(8, 4))

        self.progress_bar = ctk.CTkProgressBar(
            self.progress_frame,
            height=6,
            corner_radius=3,
            progress_color=COLOR_HIGHLIGHT,
        )
        self.progress_bar.pack(fill="x", padx=15, pady=(0, 8))
        self.progress_bar.set(0)

    def _build_result_panel(self):
        """
        Onarım sonuç paneli — başlangıçta gizli.
        Başarılı onarım sonrası preview/kaydet/klasör aç butonları gösterir.
        """
        self.result_frame = ctk.CTkFrame(
            self.scroll_frame,
            fg_color=COLOR_CARD,
            corner_radius=10,
            border_width=2,
            border_color=COLOR_SUCCESS,
        )
        # Başlangıçta pack etmiyoruz — gizli

        # Sonuç başlığı
        self.result_title = ctk.CTkLabel(
            self.result_frame,
            text="",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COLOR_SUCCESS,
        )
        self.result_title.pack(padx=15, pady=(12, 4), anchor="w")

        # Sonuç detayları
        self.result_detail = ctk.CTkLabel(
            self.result_frame,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT,
            wraplength=700,
            justify="left",
        )
        self.result_detail.pack(padx=15, pady=(0, 8), anchor="w")

        # Buton çubuğu
        btn_bar = ctk.CTkFrame(self.result_frame, fg_color="transparent")
        btn_bar.pack(fill="x", padx=15, pady=(0, 12))

        self.preview_btn = ctk.CTkButton(
            btn_bar,
            text="▶  Önizleme",
            command=self._preview_video,
            width=140,
            height=38,
            corner_radius=8,
            fg_color="#6c5ce7",
            hover_color="#5f3dc4",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.preview_btn.pack(side="left", padx=(0, 8))

        self.open_folder_btn = ctk.CTkButton(
            btn_bar,
            text="📂  Klasörü Aç",
            command=self._open_output_folder,
            width=140,
            height=38,
            corner_radius=8,
            fg_color="#0984e3",
            hover_color="#0652DD",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.open_folder_btn.pack(side="left", padx=(0, 8))

        self.new_repair_btn = ctk.CTkButton(
            btn_bar,
            text="🔄  Yeni Onarım",
            command=self._reset_for_new_repair,
            width=140,
            height=38,
            corner_radius=8,
            fg_color=COLOR_ACCENT,
            hover_color="#2d3436",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.new_repair_btn.pack(side="left")

    def _build_log_area(self):
        """İşlem günlüğü log alanı."""
        log_frame = ctk.CTkFrame(
            self.scroll_frame,
            fg_color=COLOR_CARD,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_BORDER,
        )
        log_frame.pack(fill="both", expand=True, pady=(0, 0))

        log_header = ctk.CTkLabel(
            log_frame,
            text="📋 İşlem Günlüğü",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLOR_TEXT_DIM,
            anchor="w",
        )
        log_header.pack(padx=15, pady=(8, 4), anchor="w")

        self.log_textbox = ctk.CTkTextbox(
            log_frame,
            height=150,
            corner_radius=6,
            fg_color="#0d1117",
            text_color="#c9d1d9",
            font=ctk.CTkFont(family="Consolas", size=11),
            border_width=1,
            border_color=COLOR_BORDER,
        )
        self.log_textbox.pack(fill="both", expand=True, padx=15, pady=(0, 12))

    # ══════════════════════════════════════════════════════════════
    #                        DOSYA SEÇİM
    # ══════════════════════════════════════════════════════════════

    def _select_broken_video(self):
        """Bozuk video dosyası seçme dialogu."""
        path = filedialog.askopenfilename(
            title="Bozuk Video Dosyasını Seçin",
            filetypes=VIDEO_FILETYPES,
        )
        if path:
            self.broken_path_var.set(path)
            self._log(f"Bozuk video seçildi: {Path(path).name}")

    def _select_reference_video(self):
        """Referans video dosyası seçme dialogu."""
        path = filedialog.askopenfilename(
            title="Referans Video Dosyasını Seçin",
            filetypes=VIDEO_FILETYPES,
        )
        if path:
            self.reference_path_var.set(path)
            self._log(f"Referans video seçildi: {Path(path).name}")

    def _select_output_path(self):
        """Çıkış dosyası kaydetme dialogu."""
        path = filedialog.asksaveasfilename(
            title="Çıkış Dosyasını Kaydedin",
            defaultextension=".mp4",
            filetypes=VIDEO_FILETYPES,
        )
        if path:
            self.output_path_var.set(path)
            self._log(f"Çıkış dosyası: {Path(path).name}")

    # ══════════════════════════════════════════════════════════════
    #                        ONARIM İŞLEMİ
    # ══════════════════════════════════════════════════════════════

    def _start_repair(self):
        """Onarım işlemini başlatır (ayrı thread'de)."""
        if self.is_repairing:
            return

        # Validasyon
        broken_path = self.broken_path_var.get().strip()
        reference_path = self.reference_path_var.get().strip()

        if not broken_path:
            self._show_error("Lütfen bozuk video dosyasını seçin!")
            return
        if not reference_path:
            self._show_error("Lütfen referans video dosyasını seçin!")
            return
        if not Path(broken_path).exists():
            self._show_error("Bozuk video dosyası bulunamadı!")
            return
        if not Path(reference_path).exists():
            self._show_error("Referans video dosyası bulunamadı!")
            return
        if not is_supported_format(broken_path):
            exts = ", ".join(f".{e}" for e in SUPPORTED_FORMATS)
            self._show_error(f"Desteklenmeyen format! Desteklenen: {exts}")
            return

        # Sonuç panelini gizle (önceki onarımdan kaldı ise)
        self.result_frame.pack_forget()

        # UI güncelle
        self.is_repairing = True
        self.repair_btn.configure(
            text="⏳  ONARIM DEVAM EDİYOR...",
            state="disabled",
            fg_color=COLOR_ACCENT,
        )
        self.progress_bar.set(0)
        self.log_textbox.delete("1.0", "end")

        # Ayrı thread'de onarımı başlat
        thread = threading.Thread(
            target=self._run_repair,
            args=(broken_path, reference_path),
            daemon=True,
        )
        thread.start()

    def _run_repair(self, broken_path: str, reference_path: str):
        """Onarım işlemini arka planda çalıştırır."""
        try:
            output_path = self.output_path_var.get().strip()
            if not output_path:
                output_path = get_safe_output_path(broken_path)

            self._update_status("Bozuk video analiz ediliyor...", 0.1)
            self._log(f"Bozuk video: {Path(broken_path).name}")
            self._log(f"Referans: {Path(reference_path).name}")
            self._log(f"Çıkış: {Path(output_path).name}")
            self._log("-" * 50)

            # Analiz
            self._update_status("Bozukluk türü tespit ediliyor...", 0.2)
            analyzer = VideoAnalyzer(self.ffprobe_path)
            broken_info = analyzer.get_video_info(broken_path)
            corruptions = analyzer.detect_corruption(broken_path)

            self._log(f"Dosya boyutu: {format_file_size(broken_info.file_size)}")
            self._log(f"moov atom: {'Var' if broken_info.has_moov else 'YOK'}")
            self._log(f"mdat atom: {'Var' if broken_info.has_mdat else 'YOK'}")

            for ct in corruptions:
                desc = self._corruption_description(ct)
                self._log(f"Tespit: {desc}")

            if CorruptionType.NONE in corruptions:
                self._update_status("Video zaten sağlam!", 1.0)
                self._log("\n✅ Bozukluk tespit edilmedi, video sağlam.")
                self._finish_repair(True, "Video zaten sağlam, onarıma gerek yok!")
                return

            # Referans analizi
            self._update_status("Referans video analiz ediliyor...", 0.35)
            ref_info = analyzer.get_video_info(reference_path)
            self._log(
                f"Referans: {ref_info.video_codec} "
                f"{ref_info.width}x{ref_info.height} "
                f"{ref_info.fps:.1f}fps"
            )

            # Uyumluluk
            self._update_status("Uyumluluk kontrol ediliyor...", 0.45)
            compat = analyzer.compare_with_reference(broken_info, ref_info)
            if not compat["compatible"]:
                errors = "; ".join(compat.get("errors", []))
                self._log(f"\n❌ Uyumsuzluk: {errors}")
                self._finish_repair(False, f"Referans uyumsuz: {errors}")
                return

            for w in compat.get("warnings", []):
                self._log(f"⚠ Uyarı: {w}")

            # Onarım
            self._update_status("Onarım stratejisi uygulanıyor...", 0.6)
            self._log("-" * 50)

            engine = RepairEngine(self.ffmpeg_path, self.ffprobe_path)
            result = engine.repair(broken_path, reference_path, output_path)

            self._update_status("Sonuç doğrulanıyor...", 0.9)

            if result.status == RepairStatus.SUCCESS:
                out_size = 0
                if result.output_path and Path(result.output_path).exists():
                    out_size = Path(result.output_path).stat().st_size
                self._log(f"\n✅ ONARIM BAŞARILI!")
                self._log(f"Strateji: {result.repair_strategy}")
                self._log(f"Çıkış: {result.output_path}")
                self._log(f"Boyut: {format_file_size(out_size)}")
                self._log(f"Mesaj: {result.message}")
                detail = (
                    f"Strateji: {result.repair_strategy}\n"
                    f"Boyut: {format_file_size(out_size)}\n"
                    f"Dosya: {Path(result.output_path).name}"
                )
                self._finish_repair(
                    True, result.message, result.output_path, detail
                )

            elif result.status == RepairStatus.PARTIAL:
                self._log(f"\n⚠ KISMİ ONARIM")
                self._log(f"Mesaj: {result.message}")
                detail = f"Dosya: {Path(result.output_path).name}" if result.output_path else ""
                self._finish_repair(
                    True, f"Kısmi onarım: {result.message}",
                    result.output_path, detail
                )

            else:
                self._log(f"\n❌ ONARIM BAŞARISIZ")
                self._log(f"Mesaj: {result.message}")
                self._finish_repair(False, result.message)

        except Exception as e:
            logger.error("Onarım hatası: %s", e, exc_info=True)
            self._log(f"\n❌ Beklenmeyen hata: {e}")
            self._finish_repair(False, f"Hata: {e}")

    # ══════════════════════════════════════════════════════════════
    #                     SONUÇ İŞLEMLERİ
    # ══════════════════════════════════════════════════════════════

    def _preview_video(self):
        """Onarılmış videoyu ffplay veya varsayılan oynatıcı ile önizler."""
        if not self.repaired_output_path or not Path(self.repaired_output_path).exists():
            self._show_error("Önizlenecek dosya bulunamadı!")
            return

        # Önce ffplay dene (External/ klasöründe var olabilir)
        ffplay_path = get_external_dir() / "ffplay.exe"
        if ffplay_path.exists():
            self._log(f"▶ Önizleme başlatılıyor (ffplay)...")
            subprocess.Popen(
                [str(ffplay_path), "-autoexit", self.repaired_output_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            # Varsayılan sistem oynatıcısıyla aç
            self._log(f"▶ Varsayılan oynatıcı ile açılıyor...")
            os.startfile(self.repaired_output_path)

    def _open_output_folder(self):
        """Çıkış dosyasının bulunduğu klasörü açar ve dosyayı seçer."""
        if not self.repaired_output_path:
            return

        output_path = Path(self.repaired_output_path)
        if output_path.exists():
            # Windows: Explorer'da dosyayı seç
            subprocess.Popen(
                ["explorer", "/select,", str(output_path)]
            )
        elif output_path.parent.exists():
            os.startfile(str(output_path.parent))

    def _reset_for_new_repair(self):
        """Arayüzü yeni onarım için sıfırlar."""
        self.broken_path_var.set("")
        self.output_path_var.set("")
        self.repaired_output_path = ""

        # Checkbox işaretli değilse referans da sıfırlanır
        if not self.keep_reference_var.get():
            self.reference_path_var.set("")

        self.progress_bar.set(0)
        self.status_label.configure(
            text="Hazır — Dosyaları seçip onarımı başlatın",
            text_color=COLOR_TEXT_DIM,
        )
        self.result_frame.pack_forget()
        self.log_textbox.delete("1.0", "end")

        ref_msg = ""
        if self.keep_reference_var.get() and self.reference_path_var.get():
            ref_name = Path(self.reference_path_var.get()).name
            ref_msg = f" (Referans: {ref_name})"
        self._log(f"Yeni onarım için hazır.{ref_msg}")

    # ══════════════════════════════════════════════════════════════
    #                        YARDIMCI METOTLAR
    # ══════════════════════════════════════════════════════════════

    def _check_ffmpeg_status(self):
        """FFmpeg kurulumunu kontrol eder."""
        ff = check_ffmpeg()
        if ff["ffmpeg"] and ff["ffprobe"]:
            version = ff["ffmpeg_version"]
            source = "External/" if "External" in ff["ffmpeg_path"] else "Sistem"
            self.ffmpeg_label.configure(
                text=f"✅ FFmpeg hazır ({source})  •  {version}",
                text_color=COLOR_SUCCESS,
            )
        else:
            self.ffmpeg_label.configure(
                text="❌ FFmpeg bulunamadı! External/ klasörüne veya PATH'e ekleyin.",
                text_color=COLOR_ERROR,
            )

    def _update_status(self, text: str, progress: float):
        """Durum ve ilerleme çubuğunu günceller (thread-safe)."""
        def _update():
            self.status_label.configure(text=text, text_color=COLOR_TEXT)
            self.progress_bar.set(progress)
        self.after(0, _update)

    def _log(self, message: str):
        """Log alanına mesaj ekler (thread-safe)."""
        def _append():
            self.log_textbox.insert("end", message + "\n")
            self.log_textbox.see("end")
        self.after(0, _append)

    def _show_error(self, message: str):
        """Hata mesajı gösterir."""
        self.status_label.configure(text=f"⚠ {message}", text_color=COLOR_ERROR)
        self._log(f"⚠ HATA: {message}")

    def _finish_repair(
        self, success: bool, message: str,
        output_path: str = "", detail: str = ""
    ):
        """Onarım bittiğinde UI'ı günceller ve sonuç panelini gösterir."""
        def _update():
            self.is_repairing = False
            self.repair_btn.configure(
                text="🔧  ONARIMI BAŞLAT",
                state="normal",
                fg_color=COLOR_HIGHLIGHT,
            )

            if success:
                self.progress_bar.set(1.0)
                self.status_label.configure(
                    text=f"✅ {message}",
                    text_color=COLOR_SUCCESS,
                )
                self.repaired_output_path = output_path

                if output_path and Path(output_path).exists():
                    self.output_path_var.set(output_path)
                    # Sonuç panelini göster
                    self.result_title.configure(text=f"✅ Onarım Başarılı!")
                    self.result_detail.configure(text=detail or message)
                    self.result_frame.configure(border_color=COLOR_SUCCESS)
                    # Log alanının hemen üstüne yerleştir
                    self.result_frame.pack(
                        fill="x", pady=(0, 8),
                        before=self.log_textbox.master,
                    )
            else:
                self.progress_bar.set(0)
                self.status_label.configure(
                    text=f"❌ {message}",
                    text_color=COLOR_ERROR,
                )
                # Başarısız da olsa sonuç paneli göster
                self.result_title.configure(
                    text="❌ Onarım Başarısız",
                    text_color=COLOR_ERROR,
                )
                self.result_detail.configure(text=message)
                self.result_frame.configure(border_color=COLOR_ERROR)
                self.preview_btn.configure(state="disabled")
                self.open_folder_btn.configure(state="disabled")
                self.result_frame.pack(
                    fill="x", pady=(0, 8),
                    before=self.log_textbox.master,
                )

        self.after(0, _update)

    @staticmethod
    def _corruption_description(corruption_type: CorruptionType) -> str:
        """Bozukluk türünü Türkçe açıklamaya çevirir."""
        descriptions = {
            CorruptionType.NONE: "Bozukluk yok",
            CorruptionType.MISSING_MOOV: "moov atom eksik (metadata kayıp)",
            CorruptionType.CORRUPT_INDEX: "Index/sample tablosu bozuk",
            CorruptionType.TRUNCATED: "Dosya kesilmiş (truncated)",
            CorruptionType.CORRUPT_CODEC_HEADER: "Codec başlık bilgisi hasarlı",
            CorruptionType.UNREADABLE: "Dosya okunamıyor (ciddi hasar)",
            CorruptionType.UNKNOWN: "Bilinmeyen bozukluk",
        }
        return descriptions.get(corruption_type, corruption_type.name)


def run_gui():
    """GUI uygulamasını başlatır."""
    setup_logging("INFO")
    app = FixVideoApp()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
