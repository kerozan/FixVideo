"""
FixVideo - MP4 Konteyner Aracı

MP4/MOV dosyalarının binary yapısını okur, yazar ve yeniden oluşturur.
NAL unit taraması ve yeni konteyner inşası yapar.
"""

import struct
import logging
from pathlib import Path
from dataclasses import dataclass, field

logger = logging.getLogger("fixvideo")


@dataclass
class AtomNode:
    """Tek bir MP4 atom'unu temsil eder."""
    name: str
    offset: int
    size: int
    header_size: int = 8  # Normal: 8 byte, extended: 16 byte
    children: list = field(default_factory=list)
    data: bytes = b""


# --- Konteyner atom'ları (child'ları olan atom'lar) ---
CONTAINER_ATOMS = {
    "moov", "trak", "mdia", "minf", "stbl", "udta", "edts",
    "dinf", "mvex", "moof", "traf", "sinf", "schi",
}


class MP4Container:
    """
    MP4/MOV dosyasının binary yapısını okur ve yeniden oluşturur.
    moov atom yeniden inşası için gerekli araçları sağlar.
    """

    def parse_atoms(self, file_path: str) -> list[AtomNode]:
        """
        MP4 dosyasının en üst düzey atom ağacını çıkarır.
        Konteyner atom'ların child'larını da recursive olarak parse eder.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Dosya bulunamadı: {file_path}")

        file_size = path.stat().st_size

        with open(file_path, "rb") as f:
            return self._parse_atoms_recursive(f, 0, file_size)

    def find_mdat(self, file_path: str) -> tuple[int, int, bytes]:
        """
        MP4 dosyasında mdat atom'unu bulur.
        Döndürür: (offset, boyut, ilk 1MB veri)
        Tam veriyi belleğe yüklemez (büyük dosyalar için).
        """
        path = Path(file_path)
        file_size = path.stat().st_size

        with open(file_path, "rb") as f:
            offset = 0

            while offset < file_size - 8:
                f.seek(offset)
                header = f.read(8)

                if len(header) < 8:
                    break

                atom_size = struct.unpack(">I", header[:4])[0]
                atom_type = header[4:8]

                actual_size = atom_size
                if atom_size == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    actual_size = struct.unpack(">Q", ext)[0]
                elif atom_size == 0:
                    actual_size = file_size - offset

                try:
                    atom_name = atom_type.decode("ascii")
                except UnicodeDecodeError:
                    break

                if atom_name == "mdat":
                    # İlk 1MB'ı oku (analiz için)
                    header_len = 16 if atom_size == 1 else 8
                    data_offset = offset + header_len
                    data_size = actual_size - header_len
                    f.seek(data_offset)
                    preview = f.read(min(1024 * 1024, data_size))

                    logger.info(
                        "mdat bulundu: offset=%d, veri boyutu=%d byte",
                        offset, data_size,
                    )
                    return offset, actual_size, preview

                if actual_size < 8:
                    break
                offset += actual_size

        logger.warning("mdat atom bulunamadı!")
        return -1, 0, b""

    def build_moov(
        self,
        codec_params,
        sample_sizes: list[int],
        time_to_sample: list[tuple[int, int]],
        sync_samples: list[int],
        mdat_offset: int,
        time_scale: int = 90000,
        duration_per_frame: int = 3000,
    ) -> bytes:
        """
        Referans bilgileri kullanarak yeni bir moov atom oluşturur.
        Bu, onarımın en kritik kısmıdır.
        """
        total_samples = len(sample_sizes)

        if total_samples == 0:
            logger.error("Sample listesi boş, moov oluşturulamıyor!")
            return b""

        # Toplam süre
        total_duration = total_samples * duration_per_frame

        # moov atom yapısı: moov > trak > mdia > minf > stbl
        # Alt atom'ları oluştur (içten dışa doğru)

        # ── stbl (Sample Table) ──
        stsz_box = self._build_stsz(sample_sizes)
        stts_box = self._build_stts(time_to_sample or [(total_samples, duration_per_frame)])
        stss_box = self._build_stss(sync_samples) if sync_samples else b""

        # Chunk offset'lerini hesapla (tüm sample'lar tek chunk'ta)
        mdat_header_size = 8
        stco_box = self._build_stco([mdat_offset + mdat_header_size])
        stsc_box = self._build_stsc([(1, total_samples, 1)])

        # stsd (Sample Description) — codec konfigürasyonu
        stsd_box = self._build_stsd(codec_params)

        # stbl = stsd + stts + stss + stsc + stsz + stco
        stbl_content = stsd_box + stts_box + stss_box + stsc_box + stsz_box + stco_box
        stbl_box = self._wrap_atom(b"stbl", stbl_content)

        # ── dinf (Data Information) ──
        dref_entry = self._wrap_atom(b"url ", b"\x00\x00\x00\x01")  # self-contained
        dref_content = struct.pack(">I", 0) + struct.pack(">I", 1) + dref_entry  # version/flags + entry_count + entry
        dref_box = self._wrap_atom(b"dref", dref_content)
        dinf_box = self._wrap_atom(b"dinf", dref_box)

        # ── vmhd (Video Media Header) ──
        vmhd_data = struct.pack(">I", 1) + b"\x00" * 8  # version+flags + graphicsmode + opcolor
        vmhd_box = self._wrap_atom(b"vmhd", vmhd_data)

        # ── minf = vmhd + dinf + stbl ──
        minf_box = self._wrap_atom(b"minf", vmhd_box + dinf_box + stbl_box)

        # ── hdlr (Handler Reference — video) ──
        hdlr_data = (
            b"\x00" * 4        # version + flags
            + b"\x00" * 4      # pre_defined
            + b"vide"          # handler_type
            + b"\x00" * 12     # reserved
            + b"VideoHandler\x00"  # name
        )
        hdlr_box = self._wrap_atom(b"hdlr", hdlr_data)

        # ── mdhd (Media Header) ──
        mdhd_data = struct.pack(">I", 0)  # version + flags
        mdhd_data += struct.pack(">I", 0)  # creation_time
        mdhd_data += struct.pack(">I", 0)  # modification_time
        mdhd_data += struct.pack(">I", time_scale)   # timescale
        mdhd_data += struct.pack(">I", total_duration)  # duration
        mdhd_data += struct.pack(">H", 0x55C4)  # language (undetermined)
        mdhd_data += struct.pack(">H", 0)  # pre_defined
        mdhd_box = self._wrap_atom(b"mdhd", mdhd_data)

        # ── mdia = mdhd + hdlr + minf ──
        mdia_box = self._wrap_atom(b"mdia", mdhd_box + hdlr_box + minf_box)

        # ── tkhd (Track Header) ──
        tkhd_data = struct.pack(">I", 0x00000003)  # version=0, flags=3 (enabled+in_movie)
        tkhd_data += struct.pack(">I", 0)  # creation_time
        tkhd_data += struct.pack(">I", 0)  # modification_time
        tkhd_data += struct.pack(">I", 1)  # track_ID
        tkhd_data += struct.pack(">I", 0)  # reserved
        tkhd_data += struct.pack(">I", total_duration)  # duration
        tkhd_data += b"\x00" * 8   # reserved
        tkhd_data += struct.pack(">H", 0)  # layer
        tkhd_data += struct.pack(">H", 0)  # alternate_group
        tkhd_data += struct.pack(">H", 0)  # volume
        tkhd_data += struct.pack(">H", 0)  # reserved
        # Birim matris (3x3, fixed-point 16.16)
        tkhd_data += struct.pack(">9I",
            0x00010000, 0, 0,
            0, 0x00010000, 0,
            0, 0, 0x40000000,
        )
        tkhd_data += struct.pack(">I", codec_params.width << 16 if codec_params.width else 1920 << 16)
        tkhd_data += struct.pack(">I", codec_params.height << 16 if codec_params.height else 1080 << 16)
        tkhd_box = self._wrap_atom(b"tkhd", tkhd_data)

        # ── trak = tkhd + mdia ──
        trak_box = self._wrap_atom(b"trak", tkhd_box + mdia_box)

        # ── mvhd (Movie Header) ──
        mvhd_data = struct.pack(">I", 0)  # version + flags
        mvhd_data += struct.pack(">I", 0)  # creation_time
        mvhd_data += struct.pack(">I", 0)  # modification_time
        mvhd_data += struct.pack(">I", time_scale)  # timescale
        mvhd_data += struct.pack(">I", total_duration)  # duration
        mvhd_data += struct.pack(">I", 0x00010000)  # rate (1.0)
        mvhd_data += struct.pack(">H", 0x0100)  # volume (1.0)
        mvhd_data += b"\x00" * 10  # reserved
        # Birim matris
        mvhd_data += struct.pack(">9I",
            0x00010000, 0, 0,
            0, 0x00010000, 0,
            0, 0, 0x40000000,
        )
        mvhd_data += b"\x00" * 24  # pre_defined
        mvhd_data += struct.pack(">I", 2)  # next_track_ID
        mvhd_box = self._wrap_atom(b"mvhd", mvhd_data)

        # ── moov = mvhd + trak ──
        moov_box = self._wrap_atom(b"moov", mvhd_box + trak_box)

        logger.info(
            "moov atom oluşturuldu: %d byte, %d sample",
            len(moov_box), total_samples,
        )

        return moov_box

    def write_container(
        self, output_path: str, moov_data: bytes, mdat_source: str
    ) -> bool:
        """
        Yeni MP4 dosyası yazar: ftyp + moov + mdat
        mdat verisini kaynak dosyadan streaming olarak kopyalar.
        """
        try:
            # Kaynak dosyadan mdat atom'unu bul
            mdat_offset, mdat_size, _ = self.find_mdat(mdat_source)
            if mdat_offset < 0:
                logger.error("Kaynak dosyada mdat bulunamadı!")
                return False

            # ftyp atom oluştur
            ftyp_box = self._build_ftyp()

            # moov'daki chunk offset'lerini güncelle
            # ftyp + moov'dan sonra mdat gelecek
            new_mdat_offset = len(ftyp_box) + len(moov_data)
            moov_data = self._update_chunk_offsets(moov_data, new_mdat_offset + 8)

            with open(output_path, "wb") as out_f:
                # 1) ftyp yaz
                out_f.write(ftyp_box)

                # 2) moov yaz
                out_f.write(moov_data)

                # 3) mdat'ı kaynak dosyadan kopyala (streaming)
                with open(mdat_source, "rb") as src_f:
                    src_f.seek(mdat_offset)

                    # mdat atom'u chunk chunk kopyala
                    remaining = mdat_size
                    chunk_size = 1024 * 1024  # 1MB chunk'lar

                    while remaining > 0:
                        read_size = min(chunk_size, remaining)
                        data = src_f.read(read_size)
                        if not data:
                            break
                        out_f.write(data)
                        remaining -= len(data)

            output_size = Path(output_path).stat().st_size
            logger.info(
                "Yeni konteyner yazıldı: %s (%d byte)", output_path, output_size
            )
            return True

        except Exception as e:
            logger.error("Konteyner yazma hatası: %s", e)
            return False

    # ──────────────────── Raw Stream Çıkarma ────────────────────

    # Geçerli H.264 NAL tipleri (video ile ilgili olanlar)
    VALID_H264_NAL_TYPES = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}

    # Geçerli H.265 NAL tipleri
    VALID_H265_NAL_TYPES = set(range(0, 48))

    # Annex B start code
    ANNEXB_START_CODE = b"\x00\x00\x00\x01"

    def extract_raw_h264_stream(
        self,
        file_path: str,
        mdat_offset: int,
        mdat_size: int,
        output_h264_path: str,
        sps_data: bytes = b"",
        pps_data: bytes = b"",
        nal_length_size: int = 4,
    ) -> dict:
        """
        mdat'taki length-prefixed H.264 NAL unit'lerini Annex B formatına
        çevirip ham .h264 stream dosyasına yazar.

        Bu yaklaşım frame sınırlarını doğrudan çözer çünkü:
        - Her NAL unit'in boyutu length prefix'ten okunur
        - Geçersiz veri (ses chunk'ları vb.) atlanır
        - FFmpeg sonuçta doğru moov atom'u oluşturur

        Args:
            file_path: Bozuk MP4 dosyası
            mdat_offset: mdat atom'un dosyadaki offset'i
            mdat_size: mdat atom boyutu
            output_h264_path: Çıkış .h264 dosya yolu
            sps_data: Referanstan alınan SPS verisi
            pps_data: Referanstan alınan PPS verisi
            nal_length_size: NAL length prefix boyutu (genelde 4)

        Returns:
            dict: {nal_count, keyframe_count, bytes_written, skipped_bytes}
        """
        stats = {
            "nal_count": 0,
            "keyframe_count": 0,
            "bytes_written": 0,
            "skipped_bytes": 0,
        }

        mdat_header_size = 8
        if mdat_size > 0xFFFFFFFF:
            mdat_header_size = 16  # 64-bit extended size

        data_start = mdat_offset + mdat_header_size
        data_end = mdat_offset + mdat_size

        logger.info(
            "Raw H.264 stream çıkarma: veri aralığı=%d-%d (%d byte)",
            data_start, data_end, data_end - data_start,
        )

        try:
            with open(output_h264_path, "wb") as out_f, \
                 open(file_path, "rb") as src_f:

                # Önce SPS ve PPS yaz (çok kritik — dekoder buna ihtiyaç duyar)
                if sps_data:
                    out_f.write(self.ANNEXB_START_CODE)
                    out_f.write(sps_data)
                    stats["bytes_written"] += 4 + len(sps_data)
                    logger.info("SPS enjekte edildi (%d byte)", len(sps_data))

                if pps_data:
                    out_f.write(self.ANNEXB_START_CODE)
                    out_f.write(pps_data)
                    stats["bytes_written"] += 4 + len(pps_data)
                    logger.info("PPS enjekte edildi (%d byte)", len(pps_data))

                # mdat verisini tara
                pos = data_start
                consecutive_failures = 0
                max_consecutive_failures = 100  # Çok fazla hata → dur

                while pos + nal_length_size < data_end:
                    src_f.seek(pos)

                    # NAL length prefix'i oku
                    length_bytes = src_f.read(nal_length_size)
                    if len(length_bytes) < nal_length_size:
                        break

                    nal_length = int.from_bytes(length_bytes, "big")

                    # ── Doğrulama ──
                    # NAL length makul mü?
                    if (
                        nal_length <= 0
                        or nal_length > 20 * 1024 * 1024  # 20MB üstü makul değil
                        or pos + nal_length_size + nal_length > data_end
                    ):
                        # Geçersiz → 1 byte atla ve tekrar dene
                        # Bu genelde ses chunk'ı veya bozulmuş veriye denk gelir
                        pos += 1
                        stats["skipped_bytes"] += 1
                        consecutive_failures += 1
                        if consecutive_failures > max_consecutive_failures:
                            # Çok fazla hata → daha agresif atla
                            pos = self._search_next_valid_nal(
                                src_f, pos, data_end, nal_length_size,
                            )
                            if pos < 0:
                                break
                            consecutive_failures = 0
                        continue

                    # NAL header byte'ını oku
                    nal_header = src_f.read(1)
                    if not nal_header:
                        break

                    # H.264 NAL doğrulama
                    forbidden_bit = (nal_header[0] >> 7) & 1
                    nal_type = nal_header[0] & 0x1F

                    if forbidden_bit != 0 or nal_type not in self.VALID_H264_NAL_TYPES:
                        # Geçersiz NAL → 1 byte atla
                        pos += 1
                        stats["skipped_bytes"] += 1
                        consecutive_failures += 1
                        if consecutive_failures > max_consecutive_failures:
                            pos = self._search_next_valid_nal(
                                src_f, pos, data_end, nal_length_size,
                            )
                            if pos < 0:
                                break
                            consecutive_failures = 0
                        continue

                    # ── Geçerli NAL unit bulundu ──
                    consecutive_failures = 0

                    # SPS/PPS bulduysa da yaz (dosya içindeki güncel SPS/PPS)
                    # Ama zaten referansınkini baştaa yazdık, tekrar yazalım ki
                    # stream tutarlı kalsın
                    # IDR frame öncesi SPS+PPS tekrar enjekte etmeye gerek yok,
                    # başta bir kez yazmak yeterli.

                    # NAL verisini oku
                    src_f.seek(pos + nal_length_size)
                    nal_data = src_f.read(nal_length)
                    if len(nal_data) < nal_length:
                        break

                    # Annex B formatında yaz:  00 00 00 01 + NAL data
                    out_f.write(self.ANNEXB_START_CODE)
                    out_f.write(nal_data)

                    stats["nal_count"] += 1
                    stats["bytes_written"] += 4 + nal_length

                    if nal_type == 5:  # IDR = keyframe
                        stats["keyframe_count"] += 1

                    # Sonraki NAL'a geç
                    pos += nal_length_size + nal_length

            logger.info(
                "Raw stream çıkarma: %d NAL, %d keyframe, %d byte yazıldı, "
                "%d byte atlandı",
                stats["nal_count"],
                stats["keyframe_count"],
                stats["bytes_written"],
                stats["skipped_bytes"],
            )

        except Exception as e:
            logger.error("Raw stream çıkarma hatası: %s", e)

        return stats

    def _search_next_valid_nal(
        self, f, current_pos: int, data_end: int,
        nal_length_size: int, search_range: int = 256 * 1024,
    ) -> int:
        """
        Geçerli konumdan itibaren bir sonraki geçerli NAL unit'i arar.
        Ses chunk'larını veya bozuk veriyi atlamak için kullanılır.

        256KB içinde geçerli bir NAL bulamazsa -1 döner.
        """
        end = min(current_pos + search_range, data_end - nal_length_size - 1)

        f.seek(current_pos)
        search_data = f.read(end - current_pos)

        for offset in range(0, len(search_data) - nal_length_size - 1):
            # Length prefix'i oku
            chunk = search_data[offset : offset + nal_length_size]
            nal_length = int.from_bytes(chunk, "big")

            # Makul boyut mu?
            if nal_length <= 0 or nal_length > 5 * 1024 * 1024:
                continue

            # NAL header kontrol
            if offset + nal_length_size < len(search_data):
                header_byte = search_data[offset + nal_length_size]
                forbidden_bit = (header_byte >> 7) & 1
                nal_type = header_byte & 0x1F

                if forbidden_bit == 0 and nal_type in self.VALID_H264_NAL_TYPES:
                    # Ek doğrulama: bu NAL'dan sonraki NAL da geçerli mi?
                    next_pos = offset + nal_length_size + nal_length
                    if next_pos + nal_length_size + 1 < len(search_data):
                        next_chunk = search_data[
                            next_pos : next_pos + nal_length_size
                        ]
                        next_length = int.from_bytes(next_chunk, "big")
                        next_header = search_data[next_pos + nal_length_size]
                        next_type = next_header & 0x1F
                        next_forbidden = (next_header >> 7) & 1

                        if (
                            0 < next_length < 5 * 1024 * 1024
                            and next_forbidden == 0
                            and next_type in self.VALID_H264_NAL_TYPES
                        ):
                            # Art arda iki geçerli NAL → pozisyon doğru
                            found_pos = current_pos + offset
                            logger.info(
                                "Sonraki geçerli NAL bulundu: +%d byte (type=%d)",
                                offset, nal_type,
                            )
                            return found_pos

        logger.warning(
            "256KB içinde geçerli NAL bulunamadı (pos=%d)", current_pos
        )
        return -1

    def extract_raw_h265_stream(
        self,
        file_path: str,
        mdat_offset: int,
        mdat_size: int,
        output_h265_path: str,
        nal_length_size: int = 4,
        extra_data: bytes = b"",
    ) -> dict:
        """
        H.265/HEVC için raw stream çıkarma.
        H.264 ile benzer mantık, farklı NAL type aralığı.
        """
        stats = {"nal_count": 0, "keyframe_count": 0, "bytes_written": 0, "skipped_bytes": 0}

        mdat_header_size = 8
        data_start = mdat_offset + mdat_header_size
        data_end = mdat_offset + mdat_size

        try:
            with open(output_h265_path, "wb") as out_f, \
                 open(file_path, "rb") as src_f:

                pos = data_start
                consecutive_failures = 0

                while pos + nal_length_size < data_end:
                    src_f.seek(pos)
                    length_bytes = src_f.read(nal_length_size)
                    if len(length_bytes) < nal_length_size:
                        break

                    nal_length = int.from_bytes(length_bytes, "big")

                    if nal_length <= 0 or nal_length > 20 * 1024 * 1024 or \
                       pos + nal_length_size + nal_length > data_end:
                        pos += 1
                        stats["skipped_bytes"] += 1
                        consecutive_failures += 1
                        if consecutive_failures > 100:
                            pos = self._search_next_valid_nal(
                                src_f, pos, data_end, nal_length_size,
                            )
                            if pos < 0:
                                break
                            consecutive_failures = 0
                        continue

                    nal_header = src_f.read(2)  # HEVC NAL header = 2 byte
                    if len(nal_header) < 2:
                        break

                    nal_type = (nal_header[0] >> 1) & 0x3F

                    if nal_type > 47:
                        pos += 1
                        stats["skipped_bytes"] += 1
                        consecutive_failures += 1
                        continue

                    consecutive_failures = 0

                    src_f.seek(pos + nal_length_size)
                    nal_data = src_f.read(nal_length)
                    if len(nal_data) < nal_length:
                        break

                    out_f.write(self.ANNEXB_START_CODE)
                    out_f.write(nal_data)

                    stats["nal_count"] += 1
                    stats["bytes_written"] += 4 + nal_length

                    # HEVC IDR: type 19 (IDR_W_RADL) veya 20 (IDR_N_LP)
                    if nal_type in (19, 20):
                        stats["keyframe_count"] += 1

                    pos += nal_length_size + nal_length

        except Exception as e:
            logger.error("H.265 raw stream çıkarma hatası: %s", e)

        return stats

    # ──────────────────── Dahili Box Oluşturma ────────────────────

    def _wrap_atom(self, atom_type: bytes, content: bytes) -> bytes:
        """Bir atom'u header + content olarak paketler."""
        size = 8 + len(content)
        return struct.pack(">I", size) + atom_type + content

    def _build_ftyp(self) -> bytes:
        """ftyp (File Type) box oluşturur."""
        content = b"isom"          # major_brand
        content += struct.pack(">I", 512)  # minor_version
        content += b"isom" + b"iso2" + b"mp41"  # compatible_brands
        return self._wrap_atom(b"ftyp", content)

    def _build_stsz(self, sample_sizes: list[int]) -> bytes:
        """stsz (Sample Size) box oluşturur."""
        content = struct.pack(">I", 0)  # version + flags
        content += struct.pack(">I", 0)  # sample_size (0 = variable)
        content += struct.pack(">I", len(sample_sizes))
        for size in sample_sizes:
            content += struct.pack(">I", size)
        return self._wrap_atom(b"stsz", content)

    def _build_stts(self, entries: list[tuple[int, int]]) -> bytes:
        """stts (Time-to-Sample) box oluşturur."""
        content = struct.pack(">I", 0)  # version + flags
        content += struct.pack(">I", len(entries))
        for count, duration in entries:
            content += struct.pack(">I", count)
            content += struct.pack(">I", duration)
        return self._wrap_atom(b"stts", content)

    def _build_stss(self, sync_samples: list[int]) -> bytes:
        """stss (Sync Sample) box oluşturur."""
        content = struct.pack(">I", 0)  # version + flags
        content += struct.pack(">I", len(sync_samples))
        for sample_num in sync_samples:
            content += struct.pack(">I", sample_num)
        return self._wrap_atom(b"stss", content)

    def _build_stsc(self, entries: list[tuple[int, int, int]]) -> bytes:
        """stsc (Sample-to-Chunk) box oluşturur."""
        content = struct.pack(">I", 0)
        content += struct.pack(">I", len(entries))
        for first_chunk, samples, desc_idx in entries:
            content += struct.pack(">I", first_chunk)
            content += struct.pack(">I", samples)
            content += struct.pack(">I", desc_idx)
        return self._wrap_atom(b"stsc", content)

    def _build_stco(self, offsets: list[int]) -> bytes:
        """stco (Chunk Offset) box oluşturur."""
        content = struct.pack(">I", 0)
        content += struct.pack(">I", len(offsets))
        for offset in offsets:
            content += struct.pack(">I", offset)
        return self._wrap_atom(b"stco", content)

    def _build_stsd(self, codec_params) -> bytes:
        """
        stsd (Sample Description) box oluşturur.
        H.264 (avc1) veya H.265 (hvc1) codec tanımı içerir.
        """
        content = struct.pack(">I", 0)  # version + flags
        content += struct.pack(">I", 1)  # entry_count

        # Video sample entry
        width = codec_params.width if codec_params.width else 1920
        height = codec_params.height if codec_params.height else 1080

        if codec_params.codec_name in ("h264", "avc1"):
            entry_type = b"avc1"
        elif codec_params.codec_name in ("hevc", "h265", "hvc1"):
            entry_type = b"hvc1"
        else:
            entry_type = b"avc1"  # Varsayılan

        # Visual sample entry yapısı
        entry = b"\x00" * 6                     # reserved
        entry += struct.pack(">H", 1)           # data_reference_index
        entry += struct.pack(">H", 0)           # pre_defined
        entry += struct.pack(">H", 0)           # reserved
        entry += b"\x00" * 12                    # pre_defined
        entry += struct.pack(">H", width)        # width
        entry += struct.pack(">H", height)       # height
        entry += struct.pack(">I", 0x00480000)   # horizresolution (72 dpi)
        entry += struct.pack(">I", 0x00480000)   # vertresolution (72 dpi)
        entry += struct.pack(">I", 0)            # reserved
        entry += struct.pack(">H", 1)            # frame_count
        entry += b"\x00" * 32                    # compressorname
        entry += struct.pack(">H", 0x0018)       # depth (24-bit)
        entry += struct.pack(">h", -1)           # pre_defined

        # avcC veya hvcC box ekle (codec config)
        if codec_params.extra_data:
            entry += codec_params.extra_data
        else:
            # Minimal avcC
            avcc = self._build_minimal_avcc(codec_params)
            entry += avcc

        # entry'yi atom olarak paketle
        entry_box = self._wrap_atom(entry_type, entry)
        content += entry_box

        return self._wrap_atom(b"stsd", content)

    def _build_minimal_avcc(self, codec_params) -> bytes:
        """SPS/PPS verisi yoksa minimal bir avcC box oluşturur."""
        if codec_params.sps_data and codec_params.pps_data:
            avcc_content = bytes([1])  # configurationVersion
            avcc_content += codec_params.sps_data[:3] if len(codec_params.sps_data) >= 3 else b"\x64\x00\x1f"
            avcc_content += bytes([0xFF])  # lengthSizeMinusOne = 3
            avcc_content += bytes([0xE1])  # numOfSPS = 1
            avcc_content += struct.pack(">H", len(codec_params.sps_data))
            avcc_content += codec_params.sps_data
            avcc_content += bytes([1])  # numOfPPS
            avcc_content += struct.pack(">H", len(codec_params.pps_data))
            avcc_content += codec_params.pps_data
        else:
            # Çok minimal bir varsayılan (Main Profile, Level 3.1)
            avcc_content = bytes([
                1,           # configurationVersion
                0x64, 0x00, 0x1F,  # profile, compat, level
                0xFF,        # lengthSizeMinusOne
                0xE1,        # numOfSPS = 1
                0x00, 0x04,  # sps_length = 4
                0x67, 0x64, 0x00, 0x1F,  # minimal SPS
                0x01,        # numOfPPS = 1
                0x00, 0x02,  # pps_length = 2
                0x68, 0xCE,  # minimal PPS
            ])

        return self._wrap_atom(b"avcC", avcc_content)

    def _update_chunk_offsets(self, moov_data: bytes, new_mdat_data_offset: int) -> bytes:
        """moov içindeki stco chunk offset'lerini günceller."""
        moov_bytes = bytearray(moov_data)

        # stco box'ları bul ve offset'leri güncelle
        pos = 0
        while pos < len(moov_bytes) - 8:
            if moov_bytes[pos + 4 : pos + 8] == b"stco":
                # stco header: 4 size + 4 type + 4 version/flags + 4 entry_count
                box_size = struct.unpack(">I", moov_bytes[pos : pos + 4])[0]
                entry_start = pos + 8 + 4 + 4  # type + ver/flags + count
                entry_count = struct.unpack(
                    ">I", moov_bytes[pos + 8 + 4 : pos + 8 + 4 + 4]
                )[0]

                for i in range(entry_count):
                    entry_offset = entry_start + i * 4
                    if entry_offset + 4 <= len(moov_bytes):
                        struct.pack_into(
                            ">I", moov_bytes, entry_offset, new_mdat_data_offset
                        )

                pos += box_size
            else:
                pos += 1

        return bytes(moov_bytes)

    def _parse_atoms_recursive(
        self, f, start: int, end: int, depth: int = 0
    ) -> list[AtomNode]:
        """Atom'ları recursive olarak parse eder."""
        atoms = []
        offset = start

        while offset < end - 8:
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

            header_size = 8
            actual_size = atom_size

            if atom_size == 1:
                ext = f.read(8)
                if len(ext) < 8:
                    break
                actual_size = struct.unpack(">Q", ext)[0]
                header_size = 16
            elif atom_size == 0:
                actual_size = end - offset

            if actual_size < 8:
                break

            node = AtomNode(
                name=atom_name,
                offset=offset,
                size=actual_size,
                header_size=header_size,
            )

            # Konteyner atom'ları recursive parse
            if atom_name in CONTAINER_ATOMS:
                child_start = offset + header_size
                child_end = offset + actual_size
                node.children = self._parse_atoms_recursive(
                    f, child_start, child_end, depth + 1
                )

            atoms.append(node)
            offset += actual_size

        return atoms
