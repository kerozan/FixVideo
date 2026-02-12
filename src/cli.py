"""
FixVideo - CLI Arayüzü

Komut satırı arayüzü: repair, analyze, compare komutları.
"""

import sys
import click
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

from src.analyzer import VideoAnalyzer, CorruptionType
from src.repair_engine import RepairEngine, RepairStatus
from src.utils import (
    setup_logging,
    check_ffmpeg,
    format_file_size,
    is_supported_format,
)

console = Console()


def print_banner():
    """Program başlık banner'ını gösterir."""
    banner = """
[bold cyan]╔══════════════════════════════════════════╗
║         🎬 FixVideo v0.1.0              ║
║     Bozuk Video Onarım Aracı           ║
╚══════════════════════════════════════════╝[/bold cyan]
"""
    console.print(banner)


@click.group()
@click.option(
    "--verbose", "-v",
    is_flag=True,
    help="Detaylı log çıktısı göster.",
)
def cli(verbose):
    """🎬 FixVideo - Bozuk video dosyalarını referans video ile onarır."""
    log_level = "DEBUG" if verbose else "INFO"
    setup_logging(log_level)


@cli.command()
@click.argument("broken_video", type=click.Path(exists=True))
@click.option(
    "--reference", "-r",
    required=True,
    type=click.Path(exists=True),
    help="Referans (sağlam) video dosyası.",
)
@click.option(
    "--output", "-o",
    default="",
    type=click.Path(),
    help="Çıkış dosyası yolu (varsayılan: otomatik).",
)
def repair(broken_video, reference, output):
    """Bozuk videoyu referans video kullanarak onarır.

    BROKEN_VIDEO: Onarılacak bozuk video dosyasının yolu.
    """
    print_banner()

    # FFmpeg kontrolü
    ff = check_ffmpeg()
    if not ff["ffmpeg"] or not ff["ffprobe"]:
        console.print(
            "[bold red]HATA:[/bold red] FFmpeg veya FFprobe bulunamadı!\n"
            "Lütfen FFmpeg'i kurun: https://ffmpeg.org/download.html",
        )
        sys.exit(1)

    # Format kontrolü
    if not is_supported_format(broken_video):
        console.print(
            "[bold red]HATA:[/bold red] Desteklenmeyen format.\n"
            "Desteklenen: MP4, MOV, M4V, 3GP",
        )
        sys.exit(1)

    # Onarım
    engine = RepairEngine()

    with Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Onarım işlemi devam ediyor...", total=None)

        result = engine.repair(broken_video, reference, output)

        progress.update(task, completed=True)

    # Sonuç
    console.print()
    if result.status == RepairStatus.SUCCESS:
        console.print(Panel(
            f"[bold green]✅ ONARIM BAŞARILI![/bold green]\n\n"
            f"Çıkış: [cyan]{result.output_path}[/cyan]\n"
            f"Mesaj: {result.message}\n"
            f"Strateji: {result.repair_strategy}",
            title="Sonuç",
            border_style="green",
        ))
    elif result.status == RepairStatus.PARTIAL:
        console.print(Panel(
            f"[bold yellow]⚠ KISMİ ONARIM[/bold yellow]\n\n"
            f"Çıkış: [cyan]{result.output_path}[/cyan]\n"
            f"Mesaj: {result.message}",
            title="Sonuç",
            border_style="yellow",
        ))
    else:
        console.print(Panel(
            f"[bold red]❌ ONARIM BAŞARISIZ[/bold red]\n\n"
            f"Mesaj: {result.message}",
            title="Sonuç",
            border_style="red",
        ))
        sys.exit(1)


@cli.command()
@click.argument("video", type=click.Path(exists=True))
def analyze(video):
    """Bir video dosyasını analiz eder ve detaylı rapor gösterir.

    VIDEO: Analiz edilecek video dosyasının yolu.
    """
    print_banner()

    # FFmpeg kontrolü
    ff = check_ffmpeg()
    if not ff["ffprobe"]:
        console.print("[bold red]HATA:[/bold red] FFprobe bulunamadı!")
        sys.exit(1)

    analyzer = VideoAnalyzer()
    info = analyzer.get_video_info(video)
    corruptions = analyzer.detect_corruption(video)

    # Bilgi tablosu
    table = Table(title=f"📋 Video Analiz Raporu", show_header=False)
    table.add_column("Özellik", style="cyan", width=20)
    table.add_column("Değer", style="white")

    table.add_row("Dosya", str(Path(video).name))
    table.add_row("Boyut", format_file_size(info.file_size))
    table.add_row("Format", info.container_format or "Bilinmiyor")
    table.add_row("", "")  # Boşluk

    table.add_row("[bold]Video[/bold]", "")
    table.add_row("  Codec", info.video_codec or "Bilinmiyor")
    table.add_row("  Çözünürlük", f"{info.width}x{info.height}" if info.width else "Bilinmiyor")
    table.add_row("  FPS", f"{info.fps:.2f}" if info.fps else "Bilinmiyor")
    table.add_row("  Süre", f"{info.duration:.2f} sn" if info.duration else "Bilinmiyor")
    table.add_row("  Frame Sayısı", str(info.total_frames) if info.total_frames else "Bilinmiyor")
    table.add_row("  Profil", info.profile or "Bilinmiyor")
    table.add_row("", "")

    table.add_row("[bold]Ses[/bold]", "")
    table.add_row("  Codec", info.audio_codec or "Yok")
    table.add_row("  Örnekleme", f"{info.audio_sample_rate} Hz" if info.audio_sample_rate else "Bilinmiyor")
    table.add_row("  Kanal", str(info.audio_channels) if info.audio_channels else "Bilinmiyor")
    table.add_row("", "")

    table.add_row("[bold]Konteyner[/bold]", "")
    table.add_row("  moov atom", "[green]Var[/green]" if info.has_moov else "[red]YOK[/red]")
    table.add_row("  mdat atom", "[green]Var[/green]" if info.has_mdat else "[red]YOK[/red]")

    console.print(table)
    console.print()

    # Bozukluk raporu
    if CorruptionType.NONE in corruptions:
        console.print("[bold green]✅ Video sağlam görünüyor.[/bold green]")
    else:
        console.print("[bold red]⚠ Bozukluk tespit edildi:[/bold red]")
        for ct in corruptions:
            descriptions = {
                CorruptionType.MISSING_MOOV: "moov atom eksik (metadata kayıp)",
                CorruptionType.CORRUPT_INDEX: "Index/sample tablosu bozuk",
                CorruptionType.TRUNCATED: "Dosya kesilmiş (truncated)",
                CorruptionType.CORRUPT_CODEC_HEADER: "Codec başlık bilgisi hasarlı",
                CorruptionType.UNREADABLE: "Dosya okunamıyor (ciddi hasar)",
                CorruptionType.UNKNOWN: "Bilinmeyen bozukluk",
            }
            desc = descriptions.get(ct, ct.name)
            console.print(f"  [red]•[/red] {desc}")


@cli.command()
@click.argument("broken_video", type=click.Path(exists=True))
@click.argument("reference_video", type=click.Path(exists=True))
def compare(broken_video, reference_video):
    """İki video dosyasını karşılaştırır ve uyumluluk raporu gösterir.

    BROKEN_VIDEO: Bozuk video dosyası.
    REFERENCE_VIDEO: Referans (sağlam) video dosyası.
    """
    print_banner()

    ff = check_ffmpeg()
    if not ff["ffprobe"]:
        console.print("[bold red]HATA:[/bold red] FFprobe bulunamadı!")
        sys.exit(1)

    analyzer = VideoAnalyzer()

    console.print("[bold]Bozuk video analiz ediliyor...[/bold]")
    broken_info = analyzer.get_video_info(broken_video)

    console.print("[bold]Referans video analiz ediliyor...[/bold]")
    ref_info = analyzer.get_video_info(reference_video)

    report = analyzer.compare_with_reference(broken_info, ref_info)

    # Karşılaştırma tablosu
    table = Table(title="🔍 Video Karşılaştırma")
    table.add_column("Özellik", style="cyan")
    table.add_column("Bozuk Video", style="white")
    table.add_column("Referans Video", style="white")
    table.add_column("Uyum", style="white")

    def match_icon(match):
        return "[green]✅[/green]" if match else "[red]❌[/red]"

    table.add_row(
        "Codec",
        broken_info.video_codec or "?",
        ref_info.video_codec or "?",
        match_icon(report["details"].get("codec_match", False)),
    )
    table.add_row(
        "Çözünürlük",
        f"{broken_info.width}x{broken_info.height}" if broken_info.width else "?",
        f"{ref_info.width}x{ref_info.height}" if ref_info.width else "?",
        match_icon(report["details"].get("resolution_match", False)),
    )
    table.add_row(
        "FPS",
        f"{broken_info.fps:.2f}" if broken_info.fps else "?",
        f"{ref_info.fps:.2f}" if ref_info.fps else "?",
        match_icon(report["details"].get("fps_match", False)),
    )
    table.add_row(
        "Ses Codec",
        broken_info.audio_codec or "?",
        ref_info.audio_codec or "?",
        match_icon(report["details"].get("audio_match", False)),
    )

    console.print(table)
    console.print()

    if report["compatible"]:
        console.print("[bold green]✅ Videolar uyumlu! Onarım denenebilir.[/bold green]")
    else:
        console.print("[bold red]❌ Videolar uyumsuz! Onarım başarısız olabilir.[/bold red]")

    for warning in report.get("warnings", []):
        console.print(f"  [yellow]⚠ {warning}[/yellow]")
    for error in report.get("errors", []):
        console.print(f"  [red]✖ {error}[/red]")


if __name__ == "__main__":
    cli()
