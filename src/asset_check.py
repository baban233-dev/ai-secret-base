"""Pre-intake check for image assets (2026-12-08 review, item 6).

Local only. Reports: format, dimensions, aspect ratio, alpha presence,
corner colours and the most common colour (background estimate).
Pixel sampling uses PIL when available, otherwise an ffmpeg binary
(system or ~/apps/jellyfin-ffmpeg) decoding a downscaled PPM; if neither
is available the pixel fields are null and `notes` says so.

CLI: python3 asset_check.py <image> [out.json]
"""
import json
import os
import struct
import subprocess
import sys
from collections import Counter
from datetime import datetime


def _header_info(path):
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
    info = {"format": None, "width": None, "height": None, "has_alpha": None}
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        info["format"] = "PNG"
        w, h = struct.unpack(">II", head[16:24])
        info["width"], info["height"] = w, h
        color_type = head[25]
        info["has_alpha"] = color_type in (4, 6) or b"tRNS" in head
    elif head.startswith(b"\xff\xd8"):
        info["format"] = "JPEG"
        info["has_alpha"] = False
        # walk segments for a SOF marker
        with open(path, "rb") as f:
            data = f.read()
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                info["width"], info["height"] = w, h
                break
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seglen
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        info["format"] = "GIF"
        w, h = struct.unpack("<HH", head[6:10])
        info["width"], info["height"] = w, h
        info["has_alpha"] = b"\x21\xf9" in head  # graphic control (approx)
    elif head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        info["format"] = "WEBP"
    return info


def _pixels_via_ffmpeg(path, size=48):
    candidates = ["ffmpeg", os.path.expanduser("~/apps/jellyfin-ffmpeg/ffmpeg")]
    ff = None
    for c in candidates:
        try:
            r = subprocess.run([c, "-version"], capture_output=True, timeout=10)
            if r.returncode == 0:
                ff = c
                break
        except Exception:
            continue
    if not ff:
        return None
    try:
        r = subprocess.run(
            [ff, "-v", "error", "-i", path, "-vf", "scale=%d:%d" % (size, size),
             "-f", "image2pipe", "-vcodec", "ppm", "-"],
            capture_output=True, timeout=30)
        data = r.stdout
        if not data.startswith(b"P6"):
            return None
        # parse PPM header (P6 <w> <h> <max> \n)
        idx, fields = 0, []
        while len(fields) < 3:
            while data[idx:idx + 1].isspace():
                idx += 1
            start = idx
            while not data[idx:idx + 1].isspace():
                idx += 1
            fields.append(data[start:idx])
        idx += 1
        w, h = int(fields[1]), int(fields[2])
        px = data[idx:idx + w * h * 3]
        if len(px) < w * h * 3:
            return None
        def rgb(i):
            return tuple(px[i * 3:i * 3 + 3])
        corners = [rgb(0), rgb(w - 1), rgb((h - 1) * w), rgb(h * w - 1)]
        counts = Counter()
        for i in range(w * h):
            counts[rgb(i)] += 1
        most, cnt = counts.most_common(1)[0]
        return {"corners": ["#%02x%02x%02x" % c for c in corners],
                "most_common_color": "#%02x%02x%02x" % most,
                "most_common_ratio": round(cnt / float(w * h), 3),
                "sampled": "%dx%d" % (w, h)}
    except Exception:
        return None


def _pixels_via_pil(path, size=48):
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        im = Image.open(path).convert("RGB")
        im = im.resize((size, size))
        w, h = im.size
        px = list(im.getdata())
        def hx(c):
            return "#%02x%02x%02x" % c
        corners = [px[0], px[w - 1], px[(h - 1) * w], px[-1]]
        most, cnt = Counter(px).most_common(1)[0]
        return {"corners": [hx(c) for c in corners],
                "most_common_color": hx(most),
                "most_common_ratio": round(cnt / float(w * h), 3),
                "sampled": "%dx%d" % (w, h)}
    except Exception:
        return None


def check_image(path):
    info = _header_info(path)
    info["file"] = os.path.basename(path)
    info["bytes"] = os.path.getsize(path)
    if info["width"] and info["height"]:
        info["aspect"] = round(info["width"] / float(info["height"]), 3)
        info["orientation"] = ("landscape" if info["width"] > info["height"]
                               else "portrait" if info["height"] > info["width"] else "square")
    pix = _pixels_via_pil(path) or _pixels_via_ffmpeg(path)
    notes = []
    if pix:
        info.update(pix)
    else:
        info["corners"] = None
        info["most_common_color"] = None
        notes.append("ピクセルサンプリング不可（PIL/ffmpegなし）: 色情報は未測定")
    if info["format"] == "JPEG":
        notes.append("JPEGは透過なし: 背景色がそのまま矩形として描かれる")
    if info["has_alpha"] is False:
        notes.append("透過なし")
    if info.get("orientation") == "landscape":
        notes.append("横長")
    mc = info.get("most_common_color")
    if mc and info.get("most_common_ratio", 0) >= 0.25:
        notes.append("最頻色 %s が全体の %.0f%% = 背景色の可能性が高い"
                     % (mc, info["most_common_ratio"] * 100))
    corners = info.get("corners") or []
    if mc and corners and all(c == mc for c in corners):
        notes.append("四隅すべて最頻色と一致 = 一様な背景")
    info["notes"] = notes
    info["checked_at"] = datetime.now().isoformat(timespec="seconds")
    return info


def record_asset_check(artifact_dir, filename):
    """Run the check on an asset inside an artifact dir and persist the
    result as asset_check.json in that dir. Returns the info dict."""
    path = os.path.join(artifact_dir, filename)
    if not os.path.exists(path):
        return None
    info = check_image(path)
    out = os.path.join(artifact_dir, "asset_check.json")
    data = {}
    if os.path.exists(out):
        try:
            data = json.load(open(out, encoding="utf-8"))
        except Exception:
            data = {}
    data[filename] = info
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return info


if __name__ == "__main__":
    res = check_image(sys.argv[1])
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
