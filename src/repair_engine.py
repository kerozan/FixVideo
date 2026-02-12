"""
FixVideo - Onarım Motoru (v2)

Bozuk video dosyalarını referans video kullanarak onaran
ana orkestratör modül.

v2 farkı: mdat'tan gerçek NAL unit'leri tarayıp Annex B raw stream
oluşturur ve FFmpeg'e teslim eder. Bu sayede frame sınırları
doğru belirlenir ve onarılan video oynatılabilir olur.
"""

import os
import struct
import subprocess
import logging
from pathlib import Path
from dataclasses import dataclass
from enum import Enum, auto

from src.analyzer import VideoAnalyzer, VideoInfo, CorruptionType
from src.reference_handler import ReferenceHandler
from src.container import MP4Container
from src.utils import (
    get_safe_output_path,
    format_file_size,
    validate_file_exists,
    is_supported_format,
    get_ffmpeg_paths,
)

logger = logging.getLogger("fixvideo")


class RepairStatus(Enum):
    """Onarım sonucu durumları."""
    SUCCESS = auto()
    PARTIAL = auto()       # Kısmen onarıldı
    FAILED = auto()
    UNSUPPORTED = auto()   # Desteklenmeyen format/bozukluk


@dataclass
class RepairResult:
    """Onarım işleminin sonucunu tutar."""
    status: RepairStatus
    output_path: str = ""
    message: str = ""
    corruption_types: list = None
    repair_strategy: str = ""
    details: dict = None

    def __post_init__(self):
        if self.corruption_types is None:
            self.corruption_types = []
        if self.details is None:
            self.details = {}


class RepairEngine:
    """
    Bozuk video onarım motoru (v2).

    Ana strateji: mdat → raw stream (Annex B) → FFmpeg remux
    Bu sayede NAL unit'ler gerçek boyutlarıyla okunur ve
    FFmpeg doğru moov atom oluşturur.
    """

    def __init__(
        self,
        ffmpeg_path: str = "",
        ffprobe_path: str = "",
    ):
        # External/ klasörünü öncelikli kullan
        if not ffmpeg_path or not ffprobe_path:
            auto_ffmpeg, auto_ffprobe = get_ffmpeg_paths()
            ffmpeg_path = ffmpeg_path or auto_ffmpeg
            ffprobe_path = ffprobe_path or auto_ffprobe

        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.analyzer = VideoAnalyzer(ffprobe_path)
        self.reference_handler = ReferenceHandler(ffprobe_path)
        self.container = MP4Container()

    def repair(
        self,
        broken_path: str,
        reference_path: str,
        output_path: str = "",
    ) -> RepairResult:
        """
        Ana onarım fonksiyonu.
        Bozuk videoyu analiz eder, referansla karşılaştırır ve onarır.
        """
        # ── Dosya kontrolleri ──
        try:
            validate_file_exists(broken_path)
            validate_file_exists(reference_path)
        except (FileNotFoundError, ValueError) as e:
            return RepairResult(
                status=RepairStatus.FAILED,
                message=str(e),
            )

        # Format kontrolü
        if not is_supported_format(broken_path):
            return RepairResult(
                status=RepairStatus.UNSUPPORTED,
                message="Desteklenmeyen dosya formatı. Desteklenen: MP4, MOV, M4V, 3GP",
            )

        # Çıkış yolu
        if not output_path:
            output_path = get_safe_output_path(broken_path)

        logger.info("=" * 60)
        logger.info("ONARIM BAŞLANIYOR")
        logger.info("Bozuk video : %s", broken_path)
        logger.info("Referans     : %s", reference_path)
        logger.info("Çıkış        : %s", output_path)
        logger.info("=" * 60)

        # ── Adım 1: Bozuk videoyu analiz et ──
        logger.info("[Adım 1/5] Bozuk video analiz ediliyor...")
        broken_info = self.analyzer.get_video_info(broken_path)
        corruptions = self.analyzer.detect_corruption(broken_path)

        logger.info(
            "  Dosya boyutu: %s", format_file_size(broken_info.file_size)
        )
        logger.info(
            "  moov: %s, mdat: %s",
            "Var" if broken_info.has_moov else "YOK",
            "Var" if broken_info.has_mdat else "YOK",
        )
        for ct in corruptions:
            logger.info("  Tespit: %s", ct.name)

        if CorruptionType.NONE in corruptions:
            return RepairResult(
                status=RepairStatus.SUCCESS,
                message="Video zaten sağlam, onarıma gerek yok!",
                corruption_types=corruptions,
            )

        # ── Adım 2: Referans videoyu analiz et ──
        logger.info("[Adım 2/5] Referans video analiz ediliyor...")
        reference_info = self.analyzer.get_video_info(reference_path)

        logger.info(
            "  Codec: %s, %dx%d, %.2f fps",
            reference_info.video_codec,
            reference_info.width,
            reference_info.height,
            reference_info.fps,
        )

        # ── Adım 3: Uyumluluk kontrolü ──
        logger.info("[Adım 3/5] Uyumluluk kontrol ediliyor...")
        compatibility = self.analyzer.compare_with_reference(
            broken_info, reference_info
        )

        for warning in compatibility.get("warnings", []):
            logger.warning("  UYARI: %s", warning)
        for error in compatibility.get("errors", []):
            logger.error("  HATA: %s", error)

        if not compatibility["compatible"]:
            return RepairResult(
                status=RepairStatus.FAILED,
                message="Referans video uyumsuz: " + "; ".join(
                    compatibility.get("errors", [])
                ),
                corruption_types=corruptions,
            )

        # ── Adım 4: Onarım stratejileri ──
        logger.info("[Adım 4/5] Onarım stratejileri deneniyor...")
        result = self._apply_repair_strategies(
            broken_path, reference_path, output_path,
            broken_info, reference_info, corruptions,
        )

        # ── Adım 5: Sonuç doğrulama ──
        if result.status in (RepairStatus.SUCCESS, RepairStatus.PARTIAL):
            logger.info("[Adım 5/5] Sonuç doğrulanıyor...")
            verification = self._verify_output(output_path)
            result.details["verification"] = verification

            if verification["playable"]:
                logger.info("✅ Onarım BAŞARILI! Video oynatılabilir.")
            else:
                logger.warning(
                    "⚠ Video oluşturuldu ancak tam doğrulama yapılamadı."
                )
                result.status = RepairStatus.PARTIAL

        return result

    # ──────────────────── Onarım Stratejileri ────────────────────

    def _apply_repair_strategies(
        self,
        broken_path: str,
        reference_path: str,
        output_path: str,
        broken_info: VideoInfo,
        reference_info: VideoInfo,
        corruptions: list[CorruptionType],
    ) -> RepairResult:
        """
        Sıralı onarım stratejileri dener.
        Her strateji başarılı olursa hemen döner, olmazsa sıradakine geçer.
        """

        # ══════════════════════════════════════════════════════════
        # STRATEJİ 1: FFmpeg Basit Remux (moov varsa, hafif bozukluk)
        # ══════════════════════════════════════════════════════════
        if broken_info.has_moov and CorruptionType.CORRUPT_INDEX in corruptions:
            logger.info("  → Strateji 1: FFmpeg basit remux")
            result = self._repair_with_ffmpeg(broken_path, output_path)
            if result.status == RepairStatus.SUCCESS:
                result.repair_strategy = "ffmpeg_remux"
                return result
            logger.info("  FFmpeg basit remux başarısız, devam ediliyor...")

        # ══════════════════════════════════════════════════════════
        # STRATEJİ 2: Raw Stream Extraction + FFmpeg Remux
        # (moov eksik/bozuk, truncated, veya okunamayan dosyalar)
        # Bu, FIX.VIDEO mantığına en yakın yöntem:
        #   1) mdat'tan NAL unit'leri oku (length-prefix → Annex B)
        #   2) Referanstan SPS/PPS enjekte et
        #   3) FFmpeg raw H.264 stream'i MP4'e çevirsin
        # ══════════════════════════════════════════════════════════
        if (
            CorruptionType.MISSING_MOOV in corruptions
            or CorruptionType.UNREADABLE in corruptions
            or CorruptionType.TRUNCATED in corruptions
            or CorruptionType.CORRUPT_CODEC_HEADER in corruptions
        ):
            logger.info("  → Strateji 2: Raw stream extraction + FFmpeg remux")
            result = self._repair_raw_stream(
                broken_path, reference_path, output_path, reference_info,
            )
            if result.status in (RepairStatus.SUCCESS, RepairStatus.PARTIAL):
                result.repair_strategy = "raw_stream_ffmpeg"
                return result
            logger.info("  Raw stream yöntemi başarısız, devam ediliyor...")

        # ══════════════════════════════════════════════════════════
        # STRATEJİ 3: Codec Header Enjeksiyonu (moov var ama avcC bozuk)
        # ══════════════════════════════════════════════════════════
        if broken_info.has_moov and CorruptionType.CORRUPT_CODEC_HEADER in corruptions:
            logger.info("  → Strateji 3: Codec header enjeksiyonu")
            result = self._inject_codec_params(
                broken_path, reference_path, output_path, reference_info,
            )
            if result.status in (RepairStatus.SUCCESS, RepairStatus.PARTIAL):
                result.repair_strategy = "codec_inject"
                return result

        # ══════════════════════════════════════════════════════════
        # STRATEJİ 4: Son çare — FFmpeg brute-force
        # ══════════════════════════════════════════════════════════
        logger.info("  → Son çare: FFmpeg brute-force onarım")
        result = self._repair_with_ffmpeg(broken_path, output_path)
        if result.status == RepairStatus.SUCCESS:
            result.repair_strategy = "ffmpeg_fallback"
            return result

        return RepairResult(
            status=RepairStatus.FAILED,
            message="Tüm onarım stratejileri başarısız oldu.",
            corruption_types=corruptions,
        )

    # ────────── Ana Strateji: Raw Stream Extraction ──────────

    def _repair_raw_stream(
        self,
        broken_path: str,
        reference_path: str,
        output_path: str,
        reference_info: VideoInfo,
    ) -> RepairResult:
        """
        FIX.VIDEO benzeri onarım:
        1) Referanstan SPS/PPS ve NAL length size çıkar
        2) Bozuk dosyanın mdat'ından NAL unit'leri okuyup Annex B yaz
        3) FFmpeg ile raw stream'i MP4'e çevir

        Bu yöntem çalışır çünkü:
        - Frame boyutları tahmin değil, gerçek length-prefix'ten okunur
        - Ses chunk'ları ve bozuk veri otomatik atlanır
        - FFmpeg'in H.264 parser'ı frame sınırlarını doğru belirler
        - FFmpeg doğru moov atom oluşturur (stbl, stts, stss...)
        """
        try:
            # 1) Referanstan codec bilgilerini çıkar
            codec_params = self.reference_handler.extract_codec_params(
                reference_path
            )
            logger.info(
                "  Codec: %s, SPS: %d byte, PPS: %d byte, NAL prefix: %d byte",
                codec_params.codec_name,
                len(codec_params.sps_data),
                len(codec_params.pps_data),
                codec_params.nal_length_size,
            )

            if not codec_params.sps_data or not codec_params.pps_data:
                logger.warning("  SPS/PPS referanstan çıkarılamadı!")
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="Referanstan SPS/PPS codec bilgisi çıkarılamadı.",
                )

            # 2) Bozuk dosyada mdat'ı bul
            mdat_offset, mdat_size, _ = self.container.find_mdat(broken_path)
            if mdat_offset < 0:
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="Bozuk dosyada mdat (video verisi) bulunamadı!",
                )

            logger.info(
                "  mdat: offset=%d, boyut=%s",
                mdat_offset, format_file_size(mdat_size),
            )

            # 3) mdat → raw stream dönüşümü
            is_hevc = codec_params.codec_name in ("hevc", "h265", "hvc1")
            raw_ext = ".h265" if is_hevc else ".h264"
            temp_raw_path = output_path + raw_ext

            logger.info("  Raw %s stream çıkarılıyor...", "H.265" if is_hevc else "H.264")

            if is_hevc:
                stats = self.container.extract_raw_h265_stream(
                    file_path=broken_path,
                    mdat_offset=mdat_offset,
                    mdat_size=mdat_size,
                    output_h265_path=temp_raw_path,
                    nal_length_size=codec_params.nal_length_size,
                )
            else:
                stats = self.container.extract_raw_h264_stream(
                    file_path=broken_path,
                    mdat_offset=mdat_offset,
                    mdat_size=mdat_size,
                    output_h264_path=temp_raw_path,
                    sps_data=codec_params.sps_data,
                    pps_data=codec_params.pps_data,
                    nal_length_size=codec_params.nal_length_size,
                )

            if stats["nal_count"] == 0:
                self._cleanup_temp(temp_raw_path)
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="mdat'ta geçerli video NAL unit bulunamadı!",
                )

            logger.info(
                "  %d NAL bulundu (%d keyframe), %s yazıldı, %s atlandı",
                stats["nal_count"],
                stats["keyframe_count"],
                format_file_size(stats["bytes_written"]),
                format_file_size(stats["skipped_bytes"]),
            )

            if stats["keyframe_count"] == 0:
                logger.warning("  ⚠ Hiç keyframe bulunamadı! Kısmi onarım olabilir.")

            # 4) FFmpeg ile raw stream → MP4
            logger.info("  FFmpeg ile MP4'e çevriliyor...")
            ffmpeg_success = self._ffmpeg_raw_to_mp4(
                raw_path=temp_raw_path,
                output_path=output_path,
                codec_name=codec_params.codec_name,
                fps=reference_info.fps if reference_info.fps > 0 else 30.0,
            )

            # Temp dosyayı temizle
            self._cleanup_temp(temp_raw_path)

            if ffmpeg_success:
                output_size = Path(output_path).stat().st_size
                status = RepairStatus.SUCCESS
                if stats["keyframe_count"] == 0:
                    status = RepairStatus.PARTIAL

                return RepairResult(
                    status=status,
                    output_path=output_path,
                    message=(
                        f"Raw stream yöntemiyle onarıldı: "
                        f"{stats['nal_count']} NAL, "
                        f"{stats['keyframe_count']} keyframe"
                    ),
                    details={
                        "nal_count": stats["nal_count"],
                        "keyframe_count": stats["keyframe_count"],
                        "bytes_written": stats["bytes_written"],
                        "skipped_bytes": stats["skipped_bytes"],
                        "output_size": output_size,
                    },
                )
            else:
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="FFmpeg raw stream → MP4 dönüştürme başarısız.",
                )

        except Exception as e:
            logger.error("Raw stream onarım hatası: %s", e, exc_info=True)
            return RepairResult(
                status=RepairStatus.FAILED,
                message=f"Raw stream onarım hatası: {e}",
            )

    def _ffmpeg_raw_to_mp4(
        self,
        raw_path: str,
        output_path: str,
        codec_name: str,
        fps: float = 30.0,
    ) -> bool:
        """
        Ham H.264/H.265 stream'i FFmpeg ile MP4'e çevirir.
        FFmpeg kendi parser'ı ile frame sınırlarını belirleyip
        doğru moov atom oluşturur.
        """
        try:
            # Input format belirleme
            if codec_name in ("hevc", "h265", "hvc1"):
                input_format = "hevc"
            else:
                input_format = "h264"

            cmd = [
                self.ffmpeg_path,
                "-y",
                "-f", input_format,        # Input formatı: raw H.264/H.265
                "-r", str(fps),             # Frame rate (referanstan)
                "-i", raw_path,             # Ham stream girişi
                "-c:v", "copy",             # Tekrar encode etme, sadece kopyala
                "-movflags", "+faststart",  # moov'u başa al (hızlı oynatma)
                output_path,
            ]

            logger.info("  FFmpeg komutu: %s", " ".join(cmd))

            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=600,  # 10 dakika timeout
            )

            if proc.returncode == 0 and Path(output_path).exists():
                output_size = Path(output_path).stat().st_size
                if output_size > 1024:
                    logger.info(
                        "  FFmpeg başarılı! Çıkış: %s",
                        format_file_size(output_size),
                    )
                    return True

            logger.warning(
                "  FFmpeg hata: %s",
                proc.stderr[-500:] if proc.stderr else "?"
            )
            return False

        except subprocess.TimeoutExpired:
            logger.error("  FFmpeg zaman aşımı (10 dakika)")
            return False
        except FileNotFoundError:
            logger.error("  FFmpeg bulunamadı!")
            return False

    # ────────── Eski Stratejiler (yedek olarak korunuyor) ──────────

    def _repair_with_ffmpeg(
        self, broken_path: str, output_path: str
    ) -> RepairResult:
        """FFmpeg ile basit yeniden konteyner (remux) onarımı."""
        try:
            cmd = [
                self.ffmpeg_path,
                "-y",
                "-err_detect", "ignore_err",
                "-i", broken_path,
                "-c", "copy",
                "-movflags", "+faststart",
                output_path,
            ]

            logger.info("  FFmpeg basit remux çalıştırılıyor...")
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=300
            )

            if proc.returncode == 0 and Path(output_path).exists():
                output_size = Path(output_path).stat().st_size
                if output_size > 1024:
                    logger.info(
                        "  FFmpeg başarılı! Çıkış: %s",
                        format_file_size(output_size),
                    )
                    return RepairResult(
                        status=RepairStatus.SUCCESS,
                        output_path=output_path,
                        message="FFmpeg ile başarıyla onarıldı.",
                    )

            logger.warning(
                "  FFmpeg hata: %s", proc.stderr[-300:] if proc.stderr else "?"
            )
            return RepairResult(
                status=RepairStatus.FAILED,
                message=f"FFmpeg hatası: {proc.stderr[-200:] if proc.stderr else 'Bilinmeyen hata'}",
            )

        except subprocess.TimeoutExpired:
            return RepairResult(
                status=RepairStatus.FAILED,
                message="FFmpeg zaman aşımına uğradı (5 dakika)",
            )
        except FileNotFoundError:
            return RepairResult(
                status=RepairStatus.FAILED,
                message="FFmpeg bulunamadı! External/ klasörüne veya PATH'e ekleyin.",
            )

    def _inject_codec_params(
        self,
        broken_path: str,
        reference_path: str,
        output_path: str,
        reference_info: VideoInfo,
    ) -> RepairResult:
        """
        Referanstan codec konfigürasyon verisini (SPS/PPS)
        bozuk dosyaya enjekte eder.
        """
        try:
            codec_params = self.reference_handler.extract_codec_params(
                reference_path
            )

            if not codec_params.extra_data:
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="Referanstan codec parametreleri çıkarılamadı.",
                )

            # Bozuk dosyanın moov'unu oku ve codec config'i değiştir
            broken_structure = self.reference_handler.extract_container_structure(
                broken_path
            )

            if not broken_structure.moov_data:
                # moov yoksa raw stream yöntemine geç
                return self._repair_raw_stream(
                    broken_path, reference_path, output_path, reference_info
                )

            # moov içinde avcC/hvcC box'ını referansınkiyle değiştir
            moov_bytes = bytearray(broken_structure.moov_data)
            replaced = False

            for marker in [b"avcC", b"hvcC"]:
                pos = moov_bytes.find(marker)
                if pos >= 4:
                    old_size = struct.unpack(">I", bytes(moov_bytes[pos - 4 : pos]))[0]
                    new_config = codec_params.extra_data
                    # Eski config'i yenisiyle değiştir
                    moov_bytes[pos - 4 : pos - 4 + old_size] = new_config
                    replaced = True
                    logger.info(
                        "  %s box değiştirildi: %d → %d byte",
                        marker.decode(), old_size, len(new_config),
                    )
                    break

            if not replaced:
                return RepairResult(
                    status=RepairStatus.FAILED,
                    message="Bozuk dosyada codec config box bulunamadı.",
                )

            # moov boyutunu güncelle
            new_moov_size = len(moov_bytes)
            struct.pack_into(">I", moov_bytes, 0, new_moov_size)

            # Yeni dosya yaz
            success = self.container.write_container(
                output_path, bytes(moov_bytes), broken_path
            )

            if success:
                return RepairResult(
                    status=RepairStatus.SUCCESS,
                    output_path=output_path,
                    message="Codec parametreleri referanstan enjekte edildi.",
                )

            return RepairResult(
                status=RepairStatus.FAILED,
                message="Codec enjeksiyon sonrası dosya yazma hatası.",
            )

        except Exception as e:
            return RepairResult(
                status=RepairStatus.FAILED,
                message=f"Codec enjeksiyon hatası: {e}",
            )

    # ──────────────────── Yardımcı Metotlar ────────────────────

    def _verify_output(self, output_path: str) -> dict:
        """Onarılmış çıkış dosyasını FFprobe ile doğrular."""
        result = {
            "playable": False,
            "duration": 0,
            "video_codec": "",
            "resolution": "",
        }

        try:
            output_info = self.analyzer.get_video_info(output_path)

            if output_info.video_codec:
                result["playable"] = True
                result["video_codec"] = output_info.video_codec
                result["duration"] = output_info.duration
                result["resolution"] = f"{output_info.width}x{output_info.height}"
        except Exception as e:
            logger.debug("Doğrulama hatası: %s", e)

        return result

    @staticmethod
    def _cleanup_temp(path: str):
        """Geçici dosyayı temizler."""
        try:
            if path and Path(path).exists():
                os.remove(path)
        except OSError:
            pass
