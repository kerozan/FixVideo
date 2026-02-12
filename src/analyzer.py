"""
FixVideo - Video Analiz Modülü

Bozuk ve referans videoları FFprobe ile analiz eder,
bozukluk türünü tespit eder.
"""

import json
import struct
import subprocess
import logging
from pathlib import Path
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional

logger = logging.getLogger("fixvideo")


class CorruptionType(Enum):
    """Tespit edilebilen bozukluk türleri."""
    NONE = auto()                   # Bozukluk yok
    MISSING_MOOV = auto()           # moov atom eksik
    CORRUPT_INDEX = auto()          # Index/sample tablosu bozuk
    TRUNCATED = auto()              # Dosya kesilmiş
    CORRUPT_CODEC_HEADER = auto()   # SPS/PPS bilgisi hasarlı
    UNREADABLE = auto()             # FFprobe okuyamıyor
    UNKNOWN = auto()                # Bilinmeyen bozukluk


@dataclass
class VideoInfo:
    """Bir video dosyasının temel bilgilerini tutar."""
    file_path: str = ""
    file_size: int = 0
    # Video stream bilgileri
    video_codec: str = ""
    video_codec_long: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_bitrate: int = 0
    duration: float = 0.0
    total_frames: int = 0
    pixel_format: str = ""
    profile: str = ""
    level: str = ""
    # Ses stream bilgileri
    audio_codec: str = ""
    audio_sample_rate: int = 0
    audio_channels: int = 0
    audio_bitrate: int = 0
    # Konteyner bilgileri
    container_format: str = ""
    has_moov: bool = False
    has_mdat: bool = False
    # Bozukluk durumu
    is_corrupt: bool = False
    corruption_types: list = field(default_factory=list)
    corruption_details: str = ""
    # Ham FFprobe çıktısı
    raw_probe: dict = field(default_factory=dict)


class VideoAnalyzer:
    """
    FFprobe kullanarak video dosyalarını analiz eder.
    Bozukluk türünü tespit eder ve detaylı rapor üretir.
    """

    def __init__(self, ffprobe_path: str = "ffprobe"):
        self.ffprobe_path = ffprobe_path

    def get_video_info(self, file_path: str) -> VideoInfo:
        """
        Video dosyasının tüm bilgilerini FFprobe ile çeker.
        Bozuk dosyalar için kısmi bilgi döndürebilir.
        """
        info = VideoInfo(file_path=file_path)
        path = Path(file_path)

        if not path.exists():
            raise FileNotFoundError(f"Dosya bulunamadı: {file_path}")

        info.file_size = path.stat().st_size

        # FFprobe ile detaylı bilgi al
        probe_data = self._run_ffprobe(file_path)

        if probe_data is None:
            info.is_corrupt = True
            info.corruption_types.append(CorruptionType.UNREADABLE)
            info.corruption_details = "FFprobe dosyayı okuyamadı"
            # moov/mdat kontrolünü binary olarak yap
            self._check_atoms_binary(info)
            return info

        info.raw_probe = probe_data

        # Format bilgileri
        fmt = probe_data.get("format", {})
        info.container_format = fmt.get("format_name", "")
        info.duration = float(fmt.get("duration", 0))

        # Stream'leri işle
        for stream in probe_data.get("streams", []):
            codec_type = stream.get("codec_type", "")

            if codec_type == "video":
                info.video_codec = stream.get("codec_name", "")
                info.video_codec_long = stream.get("codec_long_name", "")
                info.width = int(stream.get("width", 0))
                info.height = int(stream.get("height", 0))
                info.pixel_format = stream.get("pix_fmt", "")
                info.profile = stream.get("profile", "")
                info.level = str(stream.get("level", ""))
                info.video_bitrate = int(stream.get("bit_rate", 0))

                # FPS hesapla
                fps_str = stream.get("r_frame_rate", "0/1")
                info.fps = self._parse_fraction(fps_str)

                # Toplam frame sayısı
                nb_frames = stream.get("nb_frames", "0")
                info.total_frames = int(nb_frames) if nb_frames != "N/A" else 0

            elif codec_type == "audio":
                info.audio_codec = stream.get("codec_name", "")
                info.audio_sample_rate = int(stream.get("sample_rate", 0))
                info.audio_channels = int(stream.get("channels", 0))
                info.audio_bitrate = int(stream.get("bit_rate", 0))

        # Atom kontrolü (binary)
        self._check_atoms_binary(info)

        return info

    def detect_corruption(self, file_path: str) -> list[CorruptionType]:
        """
        Video dosyasındaki bozukluk türlerini tespit eder.
        Birden fazla bozukluk aynı anda olabilir.
        """
        info = self.get_video_info(file_path)
        corruptions = []

        # 1) FFprobe okuyamıyorsa → ciddi bozukluk
        if CorruptionType.UNREADABLE in info.corruption_types:
            corruptions.append(CorruptionType.UNREADABLE)

        # 2) moov atom eksik mi?
        if not info.has_moov and info.has_mdat:
            corruptions.append(CorruptionType.MISSING_MOOV)

        # 3) Truncated (kesilmiş) dosya kontrolü
        if self._check_truncated(file_path, info):
            corruptions.append(CorruptionType.TRUNCATED)

        # 4) Index bozukluğu (FFprobe okuyabiliyor ama frame sayısı 0)
        if info.raw_probe and info.total_frames == 0 and info.duration > 0:
            corruptions.append(CorruptionType.CORRUPT_INDEX)

        # 5) Codec header hasarı (FFprobe okuyabiliyor ama codec tanımlayamıyor)
        if info.raw_probe and not info.video_codec and info.has_mdat:
            corruptions.append(CorruptionType.CORRUPT_CODEC_HEADER)

        if not corruptions and not info.is_corrupt:
            corruptions.append(CorruptionType.NONE)

        info.corruption_types = corruptions
        info.is_corrupt = CorruptionType.NONE not in corruptions

        return corruptions

    def compare_with_reference(
        self, broken_info: VideoInfo, reference_info: VideoInfo
    ) -> dict:
        """
        Bozuk video ile referans videoyu karşılaştırır.
        Uyumluluk raporu döndürür.
        """
        report = {
            "compatible": True,
            "warnings": [],
            "errors": [],
            "details": {},
        }

        # Codec kontrolü
        if reference_info.video_codec and broken_info.video_codec:
            if broken_info.video_codec != reference_info.video_codec:
                report["compatible"] = False
                report["errors"].append(
                    f"Codec uyumsuz: Bozuk={broken_info.video_codec}, "
                    f"Referans={reference_info.video_codec}"
                )
        report["details"]["codec_match"] = (
            broken_info.video_codec == reference_info.video_codec
        )

        # Çözünürlük kontrolü
        if reference_info.width and broken_info.width:
            if (
                broken_info.width != reference_info.width
                or broken_info.height != reference_info.height
            ):
                report["warnings"].append(
                    f"Çözünürlük farklı: Bozuk={broken_info.width}x{broken_info.height}, "
                    f"Referans={reference_info.width}x{reference_info.height}"
                )
        report["details"]["resolution_match"] = (
            broken_info.width == reference_info.width
            and broken_info.height == reference_info.height
        )

        # FPS kontrolü
        if reference_info.fps and broken_info.fps:
            if abs(broken_info.fps - reference_info.fps) > 0.5:
                report["warnings"].append(
                    f"FPS farklı: Bozuk={broken_info.fps}, "
                    f"Referans={reference_info.fps}"
                )
        report["details"]["fps_match"] = (
            abs(broken_info.fps - reference_info.fps) < 0.5
            if broken_info.fps and reference_info.fps
            else False
        )

        # Ses codec kontrolü
        if reference_info.audio_codec and broken_info.audio_codec:
            if broken_info.audio_codec != reference_info.audio_codec:
                report["warnings"].append(
                    f"Ses codec farklı: Bozuk={broken_info.audio_codec}, "
                    f"Referans={reference_info.audio_codec}"
                )
        report["details"]["audio_match"] = (
            broken_info.audio_codec == reference_info.audio_codec
        )

        return report

    # ──────────────────── Dahili Yardımcı Metotlar ────────────────────

    def _run_ffprobe(self, file_path: str) -> Optional[dict]:
        """FFprobe komutunu çalıştırır, JSON çıktısı döndürür."""
        try:
            cmd = [
                self.ffprobe_path,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                file_path,
            ]
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30
            )

            if proc.returncode != 0:
                logger.warning(
                    "FFprobe hata döndürdü (return code: %d): %s",
                    proc.returncode,
                    proc.stderr[:200],
                )
                # Yine de çıktıyı parse etmeyi dene
                if proc.stdout.strip():
                    return json.loads(proc.stdout)
                return None

            return json.loads(proc.stdout)

        except json.JSONDecodeError as e:
            logger.error("FFprobe çıktısı JSON olarak okunamadı: %s", e)
            return None
        except subprocess.TimeoutExpired:
            logger.error("FFprobe zaman aşımına uğradı: %s", file_path)
            return None
        except FileNotFoundError:
            logger.error(
                "FFprobe bulunamadı! Lütfen FFmpeg'in kurulu olduğundan emin olun."
            )
            return None

    def _check_atoms_binary(self, info: VideoInfo) -> None:
        """MP4/MOV dosyasında moov ve mdat atomlarını binary olarak arar."""
        try:
            with open(info.file_path, "rb") as f:
                file_size = info.file_size
                offset = 0

                while offset < file_size - 8:
                    f.seek(offset)
                    header = f.read(8)

                    if len(header) < 8:
                        break

                    atom_size = struct.unpack(">I", header[:4])[0]
                    atom_type = header[4:8]

                    try:
                        atom_name = atom_type.decode("ascii")
                    except UnicodeDecodeError:
                        break

                    if atom_name == "moov":
                        info.has_moov = True
                    elif atom_name == "mdat":
                        info.has_mdat = True

                    # Atom boyutu 0 veya 1 ise özel durumlar
                    if atom_size == 0:
                        # Dosyanın sonuna kadar giden atom
                        break
                    elif atom_size == 1:
                        # 64-bit extended size
                        ext_header = f.read(8)
                        if len(ext_header) < 8:
                            break
                        atom_size = struct.unpack(">Q", ext_header)[0]

                    if atom_size < 8:
                        break

                    offset += atom_size

        except Exception as e:
            logger.debug("Binary atom tarama hatası: %s", e)

    def _check_truncated(self, file_path: str, info: VideoInfo) -> bool:
        """Dosyanın kesilip kesilmediğini kontrol eder."""
        try:
            with open(file_path, "rb") as f:
                file_size = info.file_size

                # Çok küçük dosyalar muhtemelen kesilmiş
                if file_size < 1024:
                    return True

                # Son atom'un dosya sonuna kadar uzanıp uzanmadığını kontrol et
                offset = 0
                last_atom_end = 0

                while offset < file_size - 8:
                    f.seek(offset)
                    header = f.read(8)

                    if len(header) < 8:
                        break

                    atom_size = struct.unpack(">I", header[:4])[0]
                    atom_type = header[4:8]

                    if atom_size == 0:
                        last_atom_end = file_size
                        break
                    elif atom_size == 1:
                        ext = f.read(8)
                        if len(ext) < 8:
                            return True
                        atom_size = struct.unpack(">Q", ext)[0]

                    if atom_size < 8:
                        return True

                    last_atom_end = offset + atom_size
                    offset += atom_size

                # Son atom dosya boyutunu aşıyorsa → kesilmiş
                if last_atom_end > file_size:
                    return True

                return False

        except Exception as e:
            logger.debug("Truncated kontrol hatası: %s", e)
            return False

    @staticmethod
    def _parse_fraction(fraction_str: str) -> float:
        """'30000/1001' gibi FFprobe fps değerini float'a çevirir."""
        try:
            parts = fraction_str.split("/")
            if len(parts) == 2:
                num = float(parts[0])
                den = float(parts[1])
                return round(num / den, 3) if den != 0 else 0.0
            return float(fraction_str)
        except (ValueError, ZeroDivisionError):
            return 0.0
