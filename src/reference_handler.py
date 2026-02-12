"""
FixVideo - Referans Video İşleyici

Sağlam referans videodan codec parametrelerini, konteyner yapısını
ve sample table bilgilerini çıkarır.
"""

import struct
import logging
import subprocess
import json
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("fixvideo")


@dataclass
class CodecParams:
    """Video codec'inin yapılandırma parametreleri."""
    codec_name: str = ""
    profile: str = ""
    level: int = 0
    width: int = 0
    height: int = 0
    # H.264 spesifik
    sps_data: bytes = b""       # Sequence Parameter Set
    pps_data: bytes = b""       # Picture Parameter Set
    # H.265 spesifik
    vps_data: bytes = b""       # Video Parameter Set
    # Genel
    extra_data: bytes = b""     # Codec'e özel ekstra veri (avcC / hvcC box)
    pixel_format: str = ""
    time_scale: int = 0
    sample_duration: int = 0
    nal_length_size: int = 4    # NAL unit length prefix boyutu (avcC'den)


@dataclass
class SampleTableInfo:
    """Frame boyut ve zamanlama bilgileri (sample table)."""
    # Frame boyutları listesi
    sample_sizes: list[int] = field(default_factory=list)
    # Her chunk'taki sample sayıları
    samples_per_chunk: list[tuple[int, int, int]] = field(default_factory=list)
    # Chunk offset'leri
    chunk_offsets: list[int] = field(default_factory=list)
    # Sync (keyframe) sample numaraları
    sync_samples: list[int] = field(default_factory=list)
    # Sample duration bilgileri (stts)
    time_to_sample: list[tuple[int, int]] = field(default_factory=list)
    # Toplam sample sayısı
    total_samples: int = 0
    # Ortalama frame boyutu
    average_sample_size: int = 0


@dataclass
class ContainerStructure:
    """MP4 konteyner atom yapısı."""
    atoms: list[dict] = field(default_factory=list)
    moov_offset: int = 0
    moov_size: int = 0
    mdat_offset: int = 0
    mdat_size: int = 0
    # moov atom'unun tam binary içeriği
    moov_data: bytes = b""


class ReferenceHandler:
    """
    Referans (sağlam) videodan yapısal bilgileri çıkarır.
    Bu bilgiler bozuk video onarımında şablon olarak kullanılır.
    """

    def __init__(self, ffprobe_path: str = "ffprobe"):
        self.ffprobe_path = ffprobe_path

    def extract_codec_params(self, file_path: str) -> CodecParams:
        """
        Referans videodan codec parametrelerini (SPS/PPS vb.) çıkarır.
        H.264 ve H.265 destekler.
        """
        params = CodecParams()
        path = Path(file_path)

        if not path.exists():
            raise FileNotFoundError(f"Referans dosya bulunamadı: {file_path}")

        # FFprobe ile temel bilgiler
        probe_data = self._run_ffprobe(file_path)
        if probe_data:
            for stream in probe_data.get("streams", []):
                if stream.get("codec_type") == "video":
                    params.codec_name = stream.get("codec_name", "")
                    params.profile = stream.get("profile", "")
                    params.level = int(stream.get("level", 0))
                    params.width = int(stream.get("width", 0))
                    params.height = int(stream.get("height", 0))
                    params.pixel_format = stream.get("pix_fmt", "")
                    break

        # Binary olarak codec konfigürasyon verisini çıkar
        self._extract_codec_config_binary(file_path, params)

        return params

    def extract_container_structure(self, file_path: str) -> ContainerStructure:
        """
        Referans videonun MP4 atom ağacını çıkarır.
        moov atom'unun tam binary içeriğini de saklar.
        """
        structure = ContainerStructure()
        path = Path(file_path)

        if not path.exists():
            raise FileNotFoundError(f"Referans dosya bulunamadı: {file_path}")

        file_size = path.stat().st_size

        with open(file_path, "rb") as f:
            offset = 0

            while offset < file_size - 8:
                f.seek(offset)
                header = f.read(8)

                if len(header) < 8:
                    break

                atom_size = struct.unpack(">I", header[:4])[0]
                atom_type_bytes = header[4:8]

                try:
                    atom_name = atom_type_bytes.decode("ascii")
                except UnicodeDecodeError:
                    break

                # 64-bit extended size
                actual_size = atom_size
                if atom_size == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    actual_size = struct.unpack(">Q", ext)[0]
                elif atom_size == 0:
                    actual_size = file_size - offset

                atom_info = {
                    "name": atom_name,
                    "offset": offset,
                    "size": actual_size,
                }
                structure.atoms.append(atom_info)

                if atom_name == "moov":
                    structure.moov_offset = offset
                    structure.moov_size = actual_size
                    # moov verisini oku
                    f.seek(offset)
                    structure.moov_data = f.read(actual_size)
                    logger.info(
                        "Referans moov atom bulundu: offset=%d, boyut=%d",
                        offset, actual_size,
                    )

                elif atom_name == "mdat":
                    structure.mdat_offset = offset
                    structure.mdat_size = actual_size
                    logger.info(
                        "Referans mdat atom bulundu: offset=%d, boyut=%d",
                        offset, actual_size,
                    )

                if actual_size < 8:
                    break

                offset += actual_size

        return structure

    def extract_sample_table(self, file_path: str) -> SampleTableInfo:
        """
        Referans videonun sample table bilgilerini çıkarır.
        Bu bilgiler frame boyut ve zamanlama desenini içerir.
        """
        table = SampleTableInfo()
        structure = self.extract_container_structure(file_path)

        if not structure.moov_data:
            logger.warning("Referans videoda moov atom bulunamadı")
            return table

        # moov içinden stbl (sample table box) alt atomlarını parse et
        self._parse_sample_table_from_moov(structure.moov_data, table)

        if table.sample_sizes:
            table.total_samples = len(table.sample_sizes)
            table.average_sample_size = (
                sum(table.sample_sizes) // len(table.sample_sizes)
                if table.sample_sizes
                else 0
            )

        logger.info(
            "Referans sample table: %d frame, ortalama boyut=%d byte",
            table.total_samples,
            table.average_sample_size,
        )

        return table

    def validate_compatibility(
        self, broken_info, reference_info
    ) -> dict:
        """
        Bozuk video ile referans videonun uyumlu olup olmadığını kontrol eder.
        analyzer.VideoInfo nesneleri alır.
        """
        result = {
            "compatible": True,
            "score": 100,
            "issues": [],
        }

        # Codec uyumu (kritik)
        if (
            broken_info.video_codec
            and reference_info.video_codec
            and broken_info.video_codec != reference_info.video_codec
        ):
            result["compatible"] = False
            result["score"] -= 50
            result["issues"].append(
                f"Codec uyumsuz: {broken_info.video_codec} vs "
                f"{reference_info.video_codec}"
            )

        # Çözünürlük uyumu (önemli)
        if (
            broken_info.width
            and reference_info.width
            and (
                broken_info.width != reference_info.width
                or broken_info.height != reference_info.height
            )
        ):
            result["score"] -= 20
            result["issues"].append(
                f"Çözünürlük farklı: {broken_info.width}x{broken_info.height} "
                f"vs {reference_info.width}x{reference_info.height}"
            )

        # FPS uyumu
        if (
            broken_info.fps
            and reference_info.fps
            and abs(broken_info.fps - reference_info.fps) > 0.5
        ):
            result["score"] -= 15
            result["issues"].append(
                f"FPS farklı: {broken_info.fps} vs {reference_info.fps}"
            )

        result["score"] = max(0, result["score"])
        return result

    # ──────────────────── Dahili Yardımcı Metotlar ────────────────────

    def _run_ffprobe(self, file_path: str) -> Optional[dict]:
        """FFprobe ile video bilgisi alır."""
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
            if proc.stdout.strip():
                return json.loads(proc.stdout)
            return None
        except Exception as e:
            logger.error("FFprobe hatası: %s", e)
            return None

    def _extract_codec_config_binary(
        self, file_path: str, params: CodecParams
    ) -> None:
        """
        MP4 dosyasından codec konfigürasyon box'ını (avcC veya hvcC)
        binary olarak çıkarır.
        """
        try:
            structure = self.extract_container_structure(file_path)
            if not structure.moov_data:
                return

            moov = structure.moov_data

            # avcC box'ını ara (H.264)
            avc_marker = b"avcC"
            avc_pos = moov.find(avc_marker)
            if avc_pos >= 0:
                # avcC box boyutunu al (marker'dan 4 byte önce)
                if avc_pos >= 4:
                    box_size = struct.unpack(">I", moov[avc_pos - 4 : avc_pos])[0]
                    start = avc_pos - 4
                    params.extra_data = moov[start : start + box_size]
                    logger.info("H.264 avcC box çıkarıldı (%d byte)", box_size)

                    # SPS ve PPS'i avcC'den çıkar
                    self._parse_avcc(moov[avc_pos + 4 :], params)
                return

            # hvcC box'ını ara (H.265/HEVC)
            hvc_marker = b"hvcC"
            hvc_pos = moov.find(hvc_marker)
            if hvc_pos >= 0:
                if hvc_pos >= 4:
                    box_size = struct.unpack(">I", moov[hvc_pos - 4 : hvc_pos])[0]
                    start = hvc_pos - 4
                    params.extra_data = moov[start : start + box_size]
                    logger.info("H.265 hvcC box çıkarıldı (%d byte)", box_size)
                return

        except Exception as e:
            logger.debug("Codec config çıkarma hatası: %s", e)

    def _parse_avcc(self, data: bytes, params: CodecParams) -> None:
        """avcC box'ından SPS, PPS ve NAL length size'ı çıkarır."""
        try:
            if len(data) < 7:
                return

            # avcC yapısı:
            # byte 0: configurationVersion
            # byte 1: AVCProfileIndication
            # byte 2: profile_compatibility
            # byte 3: AVCLevelIndication
            # byte 4: lengthSizeMinusOne (& 0x03) → NAL length prefix boyutu
            # byte 5: numOfSPS (& 0x1F)

            # NAL length prefix boyutunu çıkar (KRİTİK)
            params.nal_length_size = (data[4] & 0x03) + 1
            logger.info(
                "NAL length prefix boyutu: %d byte", params.nal_length_size
            )

            num_sps = data[5] & 0x1F
            offset = 6

            for _ in range(num_sps):
                if offset + 2 > len(data):
                    break
                sps_length = struct.unpack(">H", data[offset : offset + 2])[0]
                offset += 2
                if offset + sps_length > len(data):
                    break
                params.sps_data = data[offset : offset + sps_length]
                offset += sps_length

            # PPS
            if offset < len(data):
                num_pps = data[offset]
                offset += 1
                for _ in range(num_pps):
                    if offset + 2 > len(data):
                        break
                    pps_length = struct.unpack(">H", data[offset : offset + 2])[0]
                    offset += 2
                    if offset + pps_length > len(data):
                        break
                    params.pps_data = data[offset : offset + pps_length]
                    offset += pps_length

            if params.sps_data:
                logger.info("SPS çıkarıldı (%d byte)", len(params.sps_data))
            if params.pps_data:
                logger.info("PPS çıkarıldı (%d byte)", len(params.pps_data))

        except Exception as e:
            logger.debug("avcC parse hatası: %s", e)

    def _parse_sample_table_from_moov(
        self, moov_data: bytes, table: SampleTableInfo
    ) -> None:
        """moov atom verisinden sample table bilgilerini parse eder."""
        try:
            # stsz (Sample Size Box) — Her frame'in boyutu
            stsz_pos = moov_data.find(b"stsz")
            if stsz_pos >= 0:
                self._parse_stsz(moov_data, stsz_pos, table)

            # stts (Time-to-Sample Box) — Frame zamanlama
            stts_pos = moov_data.find(b"stts")
            if stts_pos >= 0:
                self._parse_stts(moov_data, stts_pos, table)

            # stss (Sync Sample Box) — Keyframe'ler
            stss_pos = moov_data.find(b"stss")
            if stss_pos >= 0:
                self._parse_stss(moov_data, stss_pos, table)

            # stco/co64 (Chunk Offset Box) — Chunk pozisyonları
            stco_pos = moov_data.find(b"stco")
            if stco_pos >= 0:
                self._parse_stco(moov_data, stco_pos, table)
            else:
                co64_pos = moov_data.find(b"co64")
                if co64_pos >= 0:
                    self._parse_co64(moov_data, co64_pos, table)

            # stsc (Sample-to-Chunk Box) — Chunk başına sample sayısı
            stsc_pos = moov_data.find(b"stsc")
            if stsc_pos >= 0:
                self._parse_stsc(moov_data, stsc_pos, table)

        except Exception as e:
            logger.error("Sample table parse hatası: %s", e)

    def _parse_stsz(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """stsz box'ını parse eder (frame boyutları)."""
        # stsz: 4 byte type + 1 byte version + 3 byte flags
        #        + 4 byte sample_size + 4 byte sample_count
        #        + N * 4 byte entry
        offset = pos + 4  # type'ı atla
        if offset + 12 > len(data):
            return

        offset += 4  # version + flags
        sample_size = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4
        sample_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        if sample_size != 0:
            # Tüm sample'lar aynı boyutta
            table.sample_sizes = [sample_size] * sample_count
        else:
            # Her sample farklı boyutta
            for _ in range(sample_count):
                if offset + 4 > len(data):
                    break
                size = struct.unpack(">I", data[offset : offset + 4])[0]
                table.sample_sizes.append(size)
                offset += 4

        logger.info("stsz: %d sample bulundu", len(table.sample_sizes))

    def _parse_stts(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """stts box'ını parse eder (zamanlama bilgileri)."""
        offset = pos + 4 + 4  # type + version/flags
        if offset + 4 > len(data):
            return

        entry_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        for _ in range(entry_count):
            if offset + 8 > len(data):
                break
            count = struct.unpack(">I", data[offset : offset + 4])[0]
            duration = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
            table.time_to_sample.append((count, duration))
            offset += 8

    def _parse_stss(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """stss box'ını parse eder (sync/keyframe numaraları)."""
        offset = pos + 4 + 4
        if offset + 4 > len(data):
            return

        entry_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        for _ in range(entry_count):
            if offset + 4 > len(data):
                break
            sample_num = struct.unpack(">I", data[offset : offset + 4])[0]
            table.sync_samples.append(sample_num)
            offset += 4

    def _parse_stco(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """stco box'ını parse eder (32-bit chunk offset'leri)."""
        offset = pos + 4 + 4
        if offset + 4 > len(data):
            return

        entry_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        for _ in range(entry_count):
            if offset + 4 > len(data):
                break
            chunk_offset = struct.unpack(">I", data[offset : offset + 4])[0]
            table.chunk_offsets.append(chunk_offset)
            offset += 4

    def _parse_co64(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """co64 box'ını parse eder (64-bit chunk offset'leri)."""
        offset = pos + 4 + 4
        if offset + 4 > len(data):
            return

        entry_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        for _ in range(entry_count):
            if offset + 8 > len(data):
                break
            chunk_offset = struct.unpack(">Q", data[offset : offset + 8])[0]
            table.chunk_offsets.append(chunk_offset)
            offset += 8

    def _parse_stsc(
        self, data: bytes, pos: int, table: SampleTableInfo
    ) -> None:
        """stsc box'ını parse eder (sample-to-chunk mapping)."""
        offset = pos + 4 + 4
        if offset + 4 > len(data):
            return

        entry_count = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4

        for _ in range(entry_count):
            if offset + 12 > len(data):
                break
            first_chunk = struct.unpack(">I", data[offset : offset + 4])[0]
            samples_per = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
            desc_index = struct.unpack(">I", data[offset + 8 : offset + 12])[0]
            table.samples_per_chunk.append((first_chunk, samples_per, desc_index))
            offset += 12
