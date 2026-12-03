import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


PACKAGE = "com.roblox.client"
PLAY = "https://android.clients.google.com/fdfe/"
ABIS = {
    "arm64-v8a": ["arm64-v8a", "armeabi-v7a", "armeabi"],
    "armeabi-v7a": ["armeabi-v7a", "armeabi"],
    "x86_64": ["x86_64", "x86"],
}
FEATURES = (
    "android.hardware.touchscreen", "android.hardware.touchscreen.multitouch",
    "android.hardware.touchscreen.multitouch.distinct", "android.hardware.wifi",
    "android.hardware.screen.landscape", "android.hardware.screen.portrait",
    "android.hardware.location", "android.hardware.location.gps",
    "android.hardware.camera", "android.hardware.microphone",
    "android.hardware.sensor.accelerometer", "android.hardware.telephony",
)
TEXTURES = ("GL_OES_compressed_ETC1_RGB8_texture", "GL_KHR_texture_compression_astc_ldr")


def varint(value):
    value = int(value)
    if value < 0 or value >= 1 << 64:
        raise ValueError("Invalid protobuf integer")
    output = bytearray()
    while value >= 128:
        output.append((value & 127) | 128)
        value >>= 7
    output.append(value)
    return bytes(output)


def message(*fields):
    output = bytearray()
    for number, value in fields:
        if isinstance(value, int):
            output += varint(number << 3) + varint(value)
        else:
            value = value.encode() if isinstance(value, str) else value
            output += varint((number << 3) | 2) + varint(len(value)) + value
    return bytes(output)


def decode(data):
    offset = 0
    result = {}

    def read_integer():
        nonlocal offset
        value = 0
        for shift in range(0, 70, 7):
            if offset >= len(data):
                raise ValueError("Truncated protobuf integer")
            byte = data[offset]
            offset += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                if value >= 1 << 64:
                    break
                return value
        raise ValueError("Invalid protobuf integer")

    while offset < len(data):
        tag = read_integer()
        number, wire = tag >> 3, tag & 7
        if not number:
            raise ValueError("Invalid protobuf field")
        if wire == 0:
            value = read_integer()
        else:
            size = read_integer() if wire == 2 else {1: 8, 5: 4}.get(wire)
            if size is None or size > len(data) - offset:
                raise ValueError("Invalid protobuf field size")
            value = data[offset:offset + size]
            offset += size
            if wire in (1, 5):
                value = int.from_bytes(value, "little")
        result.setdefault(number, []).append(value)
    return result


def field(data, *numbers, default=None):
    for index, number in enumerate(numbers):
        values = decode(data).get(number, [])
        if not values:
            return default
        data = values[0]
        if index < len(numbers) - 1 and not isinstance(data, bytes):
            raise ValueError("Expected a protobuf message")
    return data


def text(data, *numbers):
    value = field(data, *numbers, default=b"")
    if not isinstance(value, bytes):
        raise ValueError("Expected protobuf text")
    return value.decode("utf-8")


def request(url, body=None, headers=None):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers=headers or {})
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.read(32 * 1024 * 1024 + 1)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"{urllib.parse.urlsplit(url).path}: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise RuntimeError(f"{urllib.parse.urlsplit(url).path}: connection failed") from None
        time.sleep(2 ** attempt)
    raise RuntimeError("Request failed")


def key_values(data):
    return dict(line.split("=", 1) for line in data.decode().splitlines() if "=" in line)


class PlayClient:
    def __init__(self, token):
        token = token.strip()
        values = key_values(token.encode())
        refresh = values.get("Token", token if "\n" not in token and "=" not in token else "")
        if not refresh:
            raise ValueError("PLAY_TOKEN must contain a Play refresh token or token.txt contents")
        body = urllib.parse.urlencode({
            "Token": refresh, "app": "com.android.vending",
            "client_sig": "38918a453d07199354f8b19af05ec6562ced5788",
            "service": "oauth2:https://www.googleapis.com/auth/googleplay",
        }).encode()
        values = key_values(request("https://android.googleapis.com/auth", body))
        self.authorization = values.get("Auth")
        if not self.authorization:
            raise RuntimeError("Google Play authentication failed; renew PLAY_TOKEN")
        self.state = Path(os.environ.get("PLAY_STATE_DIR", str(Path(tempfile.gettempdir()) / "dynphony-play")))
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)

    def device(self, abi):
        destination = self.state / f"{abi}.json"
        if destination.exists():
            value = json.loads(destination.read_text())["id"]
            if isinstance(value, int) and 0 < value < 1 << 64:
                return value
            raise ValueError("Invalid cached Play device")
        small = abi == "armeabi-v7a"
        config = message(
            (1, 3), (2, 2), (3, 2), (4, 2), (5, 1), (6, 1),
            (7, 320 if small else 480), (8, 0x30002),
            *((11, value) for value in ABIS[abi]),
            (12, 720 if small else 1080), (13, 1280 if small else 1920),
            *((15, value) for value in TEXTURES),
            *((26, message((1, value))) for value in FEATURES),
        )
        response = request("https://android.googleapis.com/checkin",
                           message((4, message((1, message((10, 33))))), (14, 3), (18, config)),
                           {"Content-Type": "application/x-protobuffer"})
        device_id = field(response, 7)
        if not isinstance(device_id, int) or device_id <= 0:
            raise RuntimeError("Google did not register the Play device")
        time.sleep(9)
        capabilities = message(
            *((1, message((1, value))) for value in FEATURES),
            *((4, value) for value in TEXTURES),
        )
        sync = message(*((1, message((number, value))) for number, value in (
            (10, capabilities), (15, message(*((4, value) for value in ABIS[abi]))),
            (18, message((1, "am-unknown"))), (19, message((2, 82941300))),
            (21, message((6, 0x30002))),
        )))
        self.api("sync", device_id, body=sync)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps({"id": device_id}))
        temporary.replace(destination)
        return device_id

    def api(self, endpoint, device_id, query=None, body=None, extra=None):
        url = PLAY + endpoint
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {
            "Authorization": f"Bearer {self.authorization}",
            "User-Agent": "Android-Finsky (sdk=33,versionCode=82941300)",
            "X-DFE-Device-ID": f"{device_id:x}",
            "X-DFE-UserLanguages": "en-US", "Accept-Language": "en-US",
            "Content-Type": "application/x-protobuf",
            **(extra or {}),
        }
        response = request(url, body, headers)
        if len(response) > 32 * 1024 * 1024:
            raise RuntimeError("Play response is too large")
        return response

    def details(self, version):
        query = {"doc": PACKAGE}
        if version:
            query["vc"] = version
        response = self.api("details", self.device("arm64-v8a"), query)
        document = field(response, 1, 2, 4)
        if not isinstance(document, bytes):
            raise RuntimeError("Google Play returned no app details")
        app = field(document, 13, 1)
        if not isinstance(app, bytes):
            raise RuntimeError("Google Play returned no Android app details")
        code = field(app, 3)
        name = text(app, 4)
        if not isinstance(code, int) or code <= 0 or not name:
            raise RuntimeError("Google Play returned an invalid version")
        if version and str(code) != version:
            raise RuntimeError("Google Play returned a different version than requested")
        return {
            "version code": str(code), "version name": name,
            "size": f"{field(app, 9, default=0) / 1_000_000:.2f} MB",
            "offered by": text(document, 6), "updated on": text(app, 16),
        }

    def acquire(self, device_id):
        def compressed(data):
            return base64.urlsafe_b64encode(gzip.compress(data)).decode()
        identity = message((3, message((1, str(device_id)),
                           (2, message((1, str(time.time_ns() // 1000)))))))
        header = compressed(message((1, message((1, compressed(identity))))))
        body = message((1, message((1, message((1, PACKAGE), (2, 1), (3, 3))), (2, 1))), (13, 1))
        response = self.api("acquire", device_id, body=body, extra={"X-PS-RH": header})
        if field(response, 1, 94, 1, 2, 147291249) is not None:
            raise RuntimeError("Google Play could not acquire this free app for the account")

    def download(self, version, output, abis):
        output.mkdir(parents=True, exist_ok=True)
        for abi in abis:
            device_id = self.device(abi)
            response = self.api("delivery", device_id, {"doc": PACKAGE, "vc": version})
            delivery = field(response, 1, 21)
            status = field(delivery, 1) if delivery else None
            if status == 3:
                self.acquire(device_id)
                response = self.api("delivery", device_id, {"doc": PACKAGE, "vc": version})
                delivery = field(response, 1, 21)
                status = field(delivery, 1) if delivery else None
            if status != 1:
                raise RuntimeError(f"Play delivery failed for {abi}: status {status}")
            files = field(delivery, 2)
            entries = [("", text(files, 3), text(files, 2))]
            for split in decode(files).get(15, []):
                entries.append((text(split, 1), text(split, 5), text(split, 4)))
            if not entries[0][1]:
                raise RuntimeError("Google Play returned no base APK")
            for config, url, signature in entries:
                if config and (len(config) > 160 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in config)):
                    raise RuntimeError("Invalid Play split name")
                filename = f"{PACKAGE}{'-' + config if config else ''}-{version}.apk"
                download_apk(url, signature, output / filename)


def download_apk(url, signature, destination):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not any(parsed.hostname and parsed.hostname.endswith(suffix)
            for suffix in (".google.com", ".googleapis.com", ".googleusercontent.com", ".gvt1.com", ".gvt2.com")):
        raise RuntimeError("APK delivery URL is outside Google's HTTPS download hosts")
    try:
        expected = base64.b64decode(signature + "=" * (-len(signature) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise RuntimeError("Invalid Play download checksum") from None
    algorithm = {20: "sha1", 32: "sha256"}.get(len(expected))
    if not algorithm:
        raise RuntimeError("Missing or unsupported Play download checksum")
    if destination.exists():
        with destination.open("rb") as stream:
            if hashlib.file_digest(stream, algorithm).digest() == expected:
                print(f"Verified {destination.name}")
                return
    temporary = destination.with_suffix(".apk.part")
    try:
        for attempt in range(3):
            try:
                digest = hashlib.new(algorithm)
                with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as stream:
                    while chunk := response.read(1024 * 1024):
                        stream.write(chunk)
                        digest.update(chunk)
                if digest.digest() != expected:
                    raise RuntimeError("Downloaded APK does not match Google's checksum")
                temporary.replace(destination)
                print(f"Downloaded {destination.name}")
                return
            except (urllib.error.URLError, TimeoutError, ConnectionError, RuntimeError):
                if attempt == 2:
                    raise RuntimeError(f"Could not download and verify {destination.name}") from None
                time.sleep(2 ** attempt)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Download Roblox directly from Google Play")
    parser.add_argument("command", choices=("details", "download"))
    parser.add_argument("--version-code", default="")
    parser.add_argument("--output", type=Path, default=Path.cwd())
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--abi", action="append", choices=ABIS)
    args = parser.parse_args()
    if args.version_code and (not args.version_code.isascii() or not args.version_code.isdecimal() or int(args.version_code) <= 0):
        parser.error("Version code must be a positive integer")
    token = args.token_file.read_text() if args.token_file else os.environ.get("PLAY_TOKEN", "")
    if not token:
        parser.error("Set PLAY_TOKEN or use --token-file")
    client = PlayClient(token)
    details = client.details(args.version_code)
    if args.command == "details":
        print("\n".join(f"{key}: {value}" for key, value in details.items()))
    else:
        client.download(details["version code"], args.output, args.abi or list(ABIS))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Play: {error}", file=sys.stderr)
        sys.exit(1)
