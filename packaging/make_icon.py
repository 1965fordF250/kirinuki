"""Write the app icon (icon.png / icon.ico / icon.icns) into the given folder.

    python packaging/make_icon.py build
Needs Pillow (in requirements-build.txt).  The drawing lives in packaging/logo.py,
which also prints the SVG used in src/kirinuki/web/index.html.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logo  # noqa: E402


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    img = logo.draw(1024)
    img.save(os.path.join(out_dir, "icon.png"))
    img.save(os.path.join(out_dir, "icon.ico"),
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.save(os.path.join(out_dir, "icon.icns"))
    print("icons written to", out_dir)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "build")
