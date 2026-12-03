# android-runner

Automatically downloads Roblox Android APKs from Google Play and publishes them to GitHub Releases.

Checks hourly. Set the `PLAY_TOKEN` Actions secret to your Play `token.txt` contents. Leave the workflow version code blank for the latest release, or enter an exact historical code.

Run locally with Python 3.11+ and Node.js 24+: `python play.py download --token-file /path/to/token.txt --version-code 22294`, then `python metadata.py --version-code 22294`. The downloader and APK reader use Python's standard library; no external Play tool or apktool is needed. Downloads are checked against Google's checksums, and `manifest.json` includes SHA-256 hashes for every APK.
