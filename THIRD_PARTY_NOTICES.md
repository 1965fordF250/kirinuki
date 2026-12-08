# Third-party software

The Windows and macOS downloads of Kirinuki include:

## FFmpeg

- Website: https://ffmpeg.org
- License: GPL-3.0 (these builds are configured with `--enable-gpl --enable-version3`).
  The license text is in the `licenses` folder next to the app (Windows) or in
  `Kirinuki.app/Contents/Resources/licenses` (macOS).
- Builds: Windows by Gyan Doshi (https://www.gyan.dev/ffmpeg/builds/), macOS by
  Martin Riedl (https://ffmpeg.martin-riedl.de). Exact versions and download addresses
  are in `VERSIONS.txt` in the same `licenses` folder and in `packaging/tools.json`.
- Source code: the exact FFmpeg source is attached to every release on GitHub
  (`ffmpeg-<version>.tar.xz`).

## Python and NumPy

The app is a Python program packaged with PyInstaller. It includes the Python runtime
(PSF License) and NumPy (BSD-3-Clause).
