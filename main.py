"""
FixVideo - Giriş Noktası

GUI (varsayılan) veya CLI modunda çalıştırır.
  - GUI:  python main.py
  - CLI:  python main.py --cli repair bozuk.mp4 -r referans.mp4
"""

import sys


def main():
    # --cli argümanı varsa CLI modunda çalıştır
    if "--cli" in sys.argv:
        sys.argv.remove("--cli")
        from src.cli import fixvideo
        fixvideo()
    else:
        from src.gui import run_gui
        run_gui()


if __name__ == "__main__":
    main()
