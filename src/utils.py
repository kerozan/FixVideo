"""
FixVideo - Yardımcı Araçlar (Utilities)

Loglama kurulumu, FFmpeg kontrolü ve dosya işlemleri.
"""

import os
import sys
import shutil
import hashlib
import logging
import subprocess
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

console = Console()


def setup_logging(level: str = "INFO") -> logging.Logger:
    """
    Proje genelinde loglama kurulumu.
    Rich kütüphanesi ile renkli ve okunabilir log çıktısı sağlar.
    """
    log_level = getattr(logging, level.upper(), logging.INFO)

    logging.basicConfig(
        level=log_level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True)],
    )

    logger = logging.getLogger("fixvideo")
    logger.setLevel(log_level)
    return logger


def get_external_dir() -> Path:
    """Projenin External klasörünü döndürür (FFmpeg/FFprobe burada)."""
    # Bu dosyanın konumu: src/utils.py → proje kökü bir üst dizin
    project_root = Path(__file__).resolve().parent.parent
    return project_root / "External"


def get_ffmpeg_paths() -> tuple[str, str]:
    """
    FFmpeg ve FFprobe yollarını belirler.
    Öncelik sırası:
      1. External/ klasöründeki dosyalar (proje ile birlikte gelen)
      2. Ortam değişkeni (FFMPEG_PATH / FFPROBE_PATH)
      3. Sistem PATH'indeki ffmpeg/ffprobe
    """
    external_dir = get_external_dir()

    # 1) External klasörüne bak
    ffmpeg_ext = external_dir / "ffmpeg.exe"
    ffprobe_ext = external_dir / "ffprobe.exe"

    if ffmpeg_ext.exists():
        ffmpeg_path = str(ffmpeg_ext)
    else:
        ffmpeg_path = os.environ.get("FFMPEG_PATH", "ffmpeg")

    if ffprobe_ext.exists():
        ffprobe_path = str(ffprobe_ext)
    else:
        ffprobe_path = os.environ.get("FFPROBE_PATH", "ffprobe")

    return ffmpeg_path, ffprobe_path


def check_ffmpeg() -> dict:
    """
    FFmpeg ve FFprobe kurulu mu kontrol eder.
    Döndürür: {"ffmpeg": bool, "ffprobe": bool, "ffmpeg_version": str,
               "ffmpeg_path": str, "ffprobe_path": str}
    """
    ffmpeg_path, ffprobe_path = get_ffmpeg_paths()

    result = {
        "ffmpeg": False,
        "ffprobe": False,
        "ffmpeg_version": "",
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_path": ffprobe_path,
    }

    # FFmpeg kontrol
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            result["ffmpeg"] = True
            # İlk satırdan versiyon bilgisi
            first_line = proc.stdout.split("\n")[0]
            result["ffmpeg_version"] = first_line.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # FFprobe kontrol
    try:
        proc = subprocess.run(
            [ffprobe_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            result["ffprobe"] = True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    return result


def format_file_size(size_bytes: int) -> str:
    """Byte değerini okunabilir formata çevirir (KB, MB, GB)."""
    if size_bytes < 0:
        return "Geçersiz boyut"

    units = ["B", "KB", "MB", "GB", "TB"]
    unit_index = 0
    size = float(size_bytes)

    while size >= 1024.0 and unit_index < len(units) - 1:
        size /= 1024.0
        unit_index += 1

    if unit_index == 0:
        return f"{int(size)} {units[unit_index]}"
    return f"{size:.2f} {units[unit_index]}"


def calculate_checksum(file_path: str, algorithm: str = "md5") -> str:
    """
    Dosyanın hash değerini hesaplar (bütünlük kontrolü için).
    Desteklenen algoritmalar: md5, sha1, sha256
    """
    hash_func = hashlib.new(algorithm)
    file_path = Path(file_path)

    if not file_path.exists():
        raise FileNotFoundError(f"Dosya bulunamadı: {file_path}")

    with open(file_path, "rb") as f:
        # Büyük dosyalar için chunk chunk oku
        for chunk in iter(lambda: f.read(8192), b""):
            hash_func.update(chunk)

    return hash_func.hexdigest()


def ensure_output_dir(output_path: str) -> Path:
    """Çıkış dizininin var olduğundan emin olur, yoksa oluşturur."""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    return output


def get_safe_output_path(input_path: str, suffix: str = "_repaired") -> str:
    """
    Çıkış dosyası için güvenli bir yol oluşturur.
    Orijinal dosyanın üzerine yazmaz, sonuna suffix ekler.
    """
    path = Path(input_path)
    stem = path.stem
    ext = path.suffix
    output_name = f"{stem}{suffix}{ext}"
    output_path = path.parent / output_name

    # Eğer bu isimde dosya varsa numara ekle
    counter = 1
    while output_path.exists():
        output_name = f"{stem}{suffix}_{counter}{ext}"
        output_path = path.parent / output_name
        counter += 1

    return str(output_path)


def validate_file_exists(file_path: str) -> Path:
    """Dosyanın var olduğunu doğrular, yoksa hata fırlatır."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Dosya bulunamadı: {file_path}")
    if not path.is_file():
        raise ValueError(f"Belirtilen yol bir dosya değil: {file_path}")
    return path


def get_file_extension(file_path: str) -> str:
    """Dosya uzantısını küçük harfle döndürür (nokta olmadan)."""
    return Path(file_path).suffix.lower().lstrip(".")


# Desteklenen video formatları
SUPPORTED_FORMATS = {"mp4", "mov", "m4v", "3gp"}

# Desteklenen video codec'leri
SUPPORTED_CODECS = {"h264", "hevc", "h265", "mpeg4", "prores"}


def is_supported_format(file_path: str) -> bool:
    """Dosyanın desteklenen bir video formatında olup olmadığını kontrol eder."""
    ext = get_file_extension(file_path)
    return ext in SUPPORTED_FORMATS
