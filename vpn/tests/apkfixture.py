"""Small fake APKs for tests: a zip with a real BINARY AndroidManifest.xml (package, versionName, versionCode and the
split markers) and a dummy classes.dex. Never the real app files."""
import io
import struct
import zipfile

ANDROID_NS = "http://schemas.android.com/apk/res/android"
_ATTR_IDS = {"versionCode": 0x0101021B, "versionName": 0x0101021C, "isSplitRequired": 0x01010591}
_STRING, _INT, _BOOL = 0x03, 0x10, 0x12


def _pool(strings):
    data = b""
    offsets = []
    for s in strings:
        offsets.append(len(data))
        enc = s.encode("utf-16-le")
        data += struct.pack("<H", len(s)) + enc + b"\x00\x00"
    while len(data) % 4:
        data += b"\x00"
    header = 28
    start = header + 4 * len(strings)
    body = struct.pack("<%dI" % len(strings), *offsets) + data
    return struct.pack("<HHIIIIII", 0x0001, header, header + len(body), len(strings), 0, 0, start, 0) + body


def manifest_xml(package, version_name="1.0", version_code=1, split=None, split_required=False):
    # names with a resource id must come first (the resource map lines up with the first strings)
    attrs = [("versionCode", _INT, version_code), ("versionName", _STRING, version_name)]
    if split_required:
        attrs.append(("isSplitRequired", _BOOL, 1))
    attrs.append(("package", _STRING, package))
    if split:
        attrs.append(("split", _STRING, split))
    strings = [a[0] for a in attrs] + ["manifest", ANDROID_NS]
    for _name, kind, value in attrs:
        if kind == _STRING and value not in strings:
            strings.append(value)
    idx = strings.index
    resmap_ids = [_ATTR_IDS[a[0]] for a in attrs if a[0] in _ATTR_IDS]
    resmap = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(resmap_ids)) + struct.pack("<%dI" % len(resmap_ids), *resmap_ids)
    body = b""
    for name, kind, value in attrs:
        ns = 0xFFFFFFFF if name in ("package", "split") else idx(ANDROID_NS)
        raw = idx(value) if kind == _STRING else 0xFFFFFFFF
        data = idx(value) if kind == _STRING else (0xFFFFFFFF if kind == _BOOL and value else int(value))
        body += struct.pack("<IIIHBBI", ns, idx(name), raw, 8, 0, kind, data)
    elem = struct.pack("<IIHHHHHH", 0xFFFFFFFF, idx("manifest"), 20, 20, len(attrs), 0, 0, 0) + body
    start = struct.pack("<HHIII", 0x0102, 16, 16 + len(elem), 1, 0xFFFFFFFF) + elem
    pool = _pool(strings)
    content = pool + resmap + start
    return struct.pack("<HHI", 0x0003, 8, 8 + len(content)) + content


def apk_bytes(package="org.strongswan.android", version_name="2.7.0", version_code=101, manifest=True, split=None,
              split_required=False, extra=b""):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if manifest:
            z.writestr("AndroidManifest.xml", manifest_xml(package, version_name, version_code, split, split_required))
        z.writestr("classes.dex", b"dex\n035\x00" + extra)
    return buf.getvalue()


def bundle_bytes():
    """An .apks / .xapk style bundle: a zip of split APKs, no manifest of its own."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("base.apk", apk_bytes())
        z.writestr("split_config.arm64_v8a.apk", apk_bytes(split="config.arm64_v8a"))
    return buf.getvalue()
