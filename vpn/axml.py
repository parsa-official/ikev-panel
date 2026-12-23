"""Read the few facts the panel needs from an APK's binary AndroidManifest.xml: package name, version name and code,
and whether it is a split APK (a piece that does not install on its own). Pure Python, no Android tools."""
from __future__ import annotations

import struct
import zipfile

_RES_STRING_POOL = 0x0001
_RES_XML = 0x0003
_RES_XML_RESOURCE_MAP = 0x0180
_RES_XML_START_ELEMENT = 0x0102
_UTF8 = 0x100
_NO_INDEX = 0xFFFFFFFF
_TYPE_STRING, _TYPE_INT_DEC, _TYPE_INT_HEX, _TYPE_BOOL = 0x03, 0x10, 0x11, 0x12

# android:versionCode / versionName / isSplitRequired / requiredSplitTypes, for manifests whose names are stripped
_ATTR_IDS = {0x0101021B: "versionCode", 0x0101021C: "versionName", 0x01010591: "isSplitRequired",
             0x0101064E: "requiredSplitTypes"}


class ManifestError(ValueError):
    pass


def _strings(data, off):
    _type, header, _size, count, _styles, flags, start, _sstart = struct.unpack_from("<HHIIIIII", data, off)
    offsets = struct.unpack_from("<%dI" % count, data, off + header)
    base = off + start
    utf8 = bool(flags & _UTF8)
    out = []
    for o in offsets:
        p = base + o
        if utf8:
            n = data[p]
            p += 2 if n & 0x80 else 1  # length in characters (skipped)
            n = data[p]
            if n & 0x80:
                n = ((n & 0x7F) << 8) | data[p + 1]
                p += 1
            p += 1
            out.append(data[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", data, p)[0]
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p + 2)[0]
                p += 2
            p += 2
            out.append(data[p:p + n * 2].decode("utf-16-le", "replace"))
    return out


def parse_manifest(data):
    """{"package", "version_name", "version_code", "split"} from the binary manifest bytes. Raises ManifestError."""
    try:
        typ, header, _size = struct.unpack_from("<HHI", data, 0)
        if typ != _RES_XML:
            raise ManifestError("not a binary XML file")
        strings, resmap = [], []
        off = header
        while off + 8 <= len(data):
            typ, hsize, size = struct.unpack_from("<HHI", data, off)
            if size < 8:
                break
            if typ == _RES_STRING_POOL:
                strings = _strings(data, off)
            elif typ == _RES_XML_RESOURCE_MAP:
                resmap = list(struct.unpack_from("<%dI" % ((size - hsize) // 4), data, off + hsize))
            elif typ == _RES_XML_START_ELEMENT:
                body = off + hsize
                _ns, name, astart, asize, count = struct.unpack_from("<IIHHH", data, body)
                if strings[name] == "manifest":
                    return _manifest_attrs(data, body + astart, asize, count, strings, resmap)
            off += size
    except (struct.error, IndexError) as exc:
        raise ManifestError("damaged manifest: %s" % exc)
    raise ManifestError("no <manifest> element")


def _manifest_attrs(data, off, asize, count, strings, resmap):
    info = {"package": "", "version_name": "", "version_code": None, "split": ""}
    flags = {}
    for i in range(count):
        _ns, name, raw, _vsize, _res0, vtype, value = struct.unpack_from("<IIIHBBI", data, off + i * asize)
        key = strings[name] if name < len(strings) else ""
        if name < len(resmap) and resmap[name] in _ATTR_IDS:
            key = _ATTR_IDS[resmap[name]]
        text = strings[raw] if raw != _NO_INDEX else (strings[value] if vtype == _TYPE_STRING else None)
        if key == "package":
            info["package"] = text or ""
        elif key == "versionName":
            info["version_name"] = text if text is not None else str(value)
        elif key == "versionCode":
            info["version_code"] = int(text) if text and text.isdigit() else value
        elif key == "split":
            info["split"] = text or ""
        elif key in ("isSplitRequired", "requiredSplitTypes"):
            flags[key] = (vtype == _TYPE_BOOL and value != 0) or (vtype == _TYPE_STRING and bool(text))
    if flags.get("isSplitRequired") or flags.get("requiredSplitTypes"):
        info["split"] = info["split"] or "base (needs split APKs)"
    return info


def read_apk(path):
    """parse_manifest() of an APK file. Raises ManifestError (also for a file that is not a zip / has no manifest)."""
    try:
        with zipfile.ZipFile(path) as z:
            data = z.read("AndroidManifest.xml")
    except (zipfile.BadZipFile, KeyError, OSError, ValueError):
        raise ManifestError("not an APK (no AndroidManifest.xml)")
    return parse_manifest(data)
