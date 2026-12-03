import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import zipfile


PACKAGE = "com.roblox.client"


def chunks(data, start=0, end=None):
    end = len(data) if end is None else end
    while start < end:
        if start + 8 > end:
            raise ValueError("Truncated Android resource header")
        kind, header, size = struct.unpack_from("<HHI", data, start)
        if header < 8 or size < header or start + size > end:
            raise ValueError("Invalid Android resource size")
        yield kind, header, start, start + size
        start += size


def string_pool(data, start, end):
    count, _, flags, strings_start = struct.unpack_from("<IIII", data, start + 8)
    header = struct.unpack_from("<H", data, start + 2)[0]
    if count > (end - start - header) // 4:
        raise ValueError("Invalid Android string count")
    utf8 = bool(flags & 0x100)

    def length(offset):
        width = 1 if utf8 else 2
        if offset + width > end:
            raise ValueError("Truncated Android string")
        value = int.from_bytes(data[offset:offset + width], "little")
        offset += width
        mask = 0x80 if utf8 else 0x8000
        if value & mask:
            if offset + width > end:
                raise ValueError("Truncated Android string length")
            value = ((value & (mask - 1)) << (width * 8)) | int.from_bytes(data[offset:offset + width], "little")
            offset += width
        return value, offset

    result = []
    for index in range(count):
        relative = struct.unpack_from("<I", data, start + header + index * 4)[0]
        offset = start + strings_start + relative
        if offset < start + header or offset >= end:
            raise ValueError("Invalid Android string offset")
        size, offset = length(offset)
        if utf8:
            size, offset = length(offset)
        else:
            size *= 2
        if offset + size > end:
            raise ValueError("Truncated Android string data")
        result.append(data[offset:offset + size].decode("utf-8" if utf8 else "utf-16-le"))
    return result


def manifest(data):
    root = next(chunks(data))
    if root[0] != 3:
        raise ValueError("APK manifest is not Android binary XML")
    strings = []
    elements = {}
    for kind, header, start, end in chunks(data, root[1], root[3]):
        if kind == 1:
            strings = string_pool(data, start, end)
        elif kind == 0x102:
            extension = start + header
            name = strings[struct.unpack_from("<I", data, extension + 4)[0]]
            attribute_start, attribute_size, count = struct.unpack_from("<HHH", data, extension + 8)
            offset = extension + attribute_start
            if attribute_size < 20 or offset + count * attribute_size > end:
                raise ValueError("Invalid Android manifest attributes")
            attributes = {}
            for index in range(count):
                position = offset + index * attribute_size
                _, key, raw = struct.unpack_from("<III", data, position)
                value_type = data[position + 15]
                value = struct.unpack_from("<I", data, position + 16)[0]
                if raw != 0xffffffff:
                    value = strings[raw]
                elif value_type == 3:
                    value = strings[value]
                attributes[strings[key]] = value
            elements.setdefault(name, attributes)
    if "manifest" not in elements:
        raise ValueError("APK has no manifest element")
    return elements


def resource_paths(data, resource_id):
    root = next(chunks(data))
    if root[0] != 2:
        raise ValueError("Invalid Android resource table")
    strings = []
    candidates = []
    for kind, header, start, end in chunks(data, root[1], root[3]):
        if kind == 1:
            strings = string_pool(data, start, end)
        if kind != 0x200:
            continue
        package_id = struct.unpack_from("<I", data, start + 8)[0]
        type_offset = struct.unpack_from("<I", data, start + 284)[0] if header >= 288 else 0
        if package_id != resource_id >> 24:
            continue
        for entry_kind, entry_header, position, limit in chunks(data, start + header, end):
            if entry_kind != 0x201 or data[position + 8] + type_offset != (resource_id >> 16) & 255:
                continue
            flags = data[position + 9]
            count, entries_start = struct.unpack_from("<II", data, position + 12)
            index = resource_id & 65535
            offsets = position + entry_header
            if flags & 1:
                if offsets + count * 4 > limit:
                    raise ValueError("Invalid sparse resource offsets")
                entries = dict(struct.unpack_from("<HH", data, offsets + i * 4) for i in range(count))
                relative = entries.get(index, 0xffff) * 4
                if index not in entries:
                    continue
            else:
                width = 2 if flags & 2 else 4
                if index >= count or offsets + count * width > limit:
                    continue
                relative = int.from_bytes(data[offsets + index * width:offsets + (index + 1) * width], "little")
                if relative == (1 << (width * 8)) - 1:
                    continue
                relative *= 4 if width == 2 else 1
            entry = position + entries_start + relative
            if entry + 8 > limit:
                raise ValueError("Invalid Android resource entry")
            size, entry_flags = struct.unpack_from("<HH", data, entry)
            if entry_flags & 1 or entry_flags & 8:
                continue
            value = entry + size
            if value + 8 > limit:
                raise ValueError("Invalid Android resource value")
            if data[value + 3] == 3:
                candidates.append(strings[struct.unpack_from("<I", data, value + 4)[0]])
    return sorted(set(candidates), key=lambda name: (Path(name).suffix not in (".png", ".webp"), name))


def read_entry(archive, name, maximum=32 * 1024 * 1024):
    info = archive.getinfo(name)
    if info.file_size > maximum:
        raise ValueError(f"APK entry exceeds size limit: {name}")
    return archive.read(info)


def inspect_apk(filename):
    with zipfile.ZipFile(filename) as archive:
        elements = manifest(read_entry(archive, "AndroidManifest.xml"))
        app = elements["manifest"]
        if app.get("package") != PACKAGE:
            raise ValueError(f"Unexpected package in {filename.name}")
        result = {
            "package": app["package"], "versionCode": str(app.get("versionCode", "")),
            "versionName": str(app.get("versionName", "")), "split": app.get("split", ""),
        }
        if not result["split"]:
            sdk = elements.get("uses-sdk", {})
            result.update(minSdk=str(sdk.get("minSdkVersion", "")), targetSdk=str(sdk.get("targetSdkVersion", "")))
            result.update(icon="", iconMd5="")
            icon_id = elements.get("application", {}).get("icon")
            if isinstance(icon_id, int) and "resources.arsc" in archive.namelist():
                for candidate in resource_paths(read_entry(archive, "resources.arsc", 128 * 1024 * 1024), icon_id):
                    if candidate in archive.namelist():
                        result["icon"] = "/" + candidate
                        result["iconMd5"] = hashlib.md5(read_entry(archive, candidate), usedforsecurity=False).hexdigest()
                        break
        return result


def generate(directory, code, updated_on):
    if not code.isascii() or not code.isdecimal() or int(code) <= 0:
        raise ValueError("VERSION_CODE must be a positive integer")
    base = directory / f"{PACKAGE}-{code}.apk"
    result = inspect_apk(base)
    if result["versionCode"] != code or result["split"] or not result["versionName"]:
        raise ValueError("Base APK version does not match the requested version")
    result.pop("split")
    architectures = set()
    files = []
    for filename in sorted(directory.glob(f"{PACKAGE}*-{code}.apk")):
        if filename != base:
            split = inspect_apk(filename)
            if split["versionCode"] != code or not split["split"]:
                raise ValueError(f"Split version does not match: {filename.name}")
            abi = split["split"].removeprefix("config.")
            abi = {"arm64_v8a": "arm64-v8a", "armeabi_v7a": "armeabi-v7a"}.get(abi, abi)
            if abi in ("arm64-v8a", "armeabi-v7a", "x86_64", "x86"):
                architectures.add(abi)
        with filename.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        files.append({"name": filename.name, "size": filename.stat().st_size, "sha256": checksum})
    result = {"apk": base.name, **result, "updatedOn": updated_on, "architectures": sorted(architectures), "files": files}
    temporary = directory / "manifest.json.tmp"
    temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temporary.replace(directory / "manifest.json")
    print(f"Created manifest.json for {result['versionName']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read APK metadata without external tools")
    parser.add_argument("--directory", type=Path, default=Path.cwd())
    parser.add_argument("--version-code", default=os.environ.get("VERSION_CODE", ""))
    parser.add_argument("--updated-on", default=os.environ.get("UPDATED_ON", ""))
    args = parser.parse_args()
    try:
        generate(args.directory, args.version_code, args.updated_on)
    except (OSError, ValueError, IndexError, struct.error, zipfile.BadZipFile, KeyError) as error:
        print(f"Metadata: {error}", file=sys.stderr)
        sys.exit(1)
