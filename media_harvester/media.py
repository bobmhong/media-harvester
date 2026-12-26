"""Best-effort enrichment. A codec failure never prevents byte-level inventory."""

import io
import json
import logging
import math
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
else:
    try:
        from pillow_heif import register_heif_opener
    except ImportError:
        pass
    else:
        register_heif_opener()

EXTENSIONS = {
    "image": "jpg jpeg jpe jfif heic heif hif avif png gif webp tif tiff bmp ico svg "
    "dng raw cr2 cr3 nef nrw raf arw orf rw2 pef srw psd jxl",
    "video": "mov mp4 m4v mpg mpeg avi webm mkv mts m2ts 3gp 3g2 wmv flv vob dv ogv",
    "audio": "mp3 m4a m4b aac flac wav wave aif aiff ogg oga opus wma alac amr caf",
}
KINDS = {"." + ext: kind for kind, group in EXTENSIONS.items() for ext in group.split()}
FFPROBE = shutil.which("ffprobe")


def normalized_stem(filename):
    stem = unicodedata.normalize("NFC", Path(filename).stem).casefold()
    stem = re.sub(r"^(copy of |copy - )", "", stem)
    # Preserve camera sequence numbers. Strip common export and edit suffixes.
    return re.sub(
        r"(?:[ _-]*(?:\(\d+\)|copy(?: \d+)?|edited|edit|scaled|resized|\d+x\d+))+$", "", stem
    ).strip(" _-")


def labels(filename, width, height):
    name = filename.casefold().replace("_", " ")
    if name.startswith(("screenshot", "screen shot", "screen capture", "screen recording")):
        yield "screen-capture"
    if re.match(r"^(?:img|dscf?|pxl|vid|mvimg)[ -]?\d", name):
        yield "camera-name"
    if re.search(r"\b(?:thumb|thumbnail|preview)\b", name):
        yield "thumbnail-name"
    if width and height and max(width, height) <= 640:
        yield "small-image"


def image_info(stream):
    with Image.open(stream) as raw:
        exif = raw.getexif()
        captured = exif.get(36867) or exif.get_ifd(34665).get(36867) or exif.get(306)
        width, height = raw.size
        if exif.get(274) in (5, 6, 7, 8):
            width, height = height, width
        raw.draft("RGB", (128, 128))
        image = ImageOps.exif_transpose(raw).convert("RGB")
        small = image.resize((9, 8), Image.Resampling.LANCZOS).convert("L")
        pixels = small.tobytes()
        value = 0
        for y in range(8):
            for x in range(8):
                i = y * 9 + x
                value = (value << 1) | (pixels[i] > pixels[i + 1])
        rgb = image.resize((1, 1), Image.Resampling.BOX).tobytes()
        return {
            "format": raw.format,
            "width": width,
            "height": height,
            "captured": str(captured) if captured else None,
            "dhash": f"{value:016x}",
            "color": int.from_bytes(rgb, "big"),
        }


def av_info(stream):
    # Only allow reads from the supplied stream, including for playlist-like inputs.
    proc = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-show_entries",
            "format=duration,format_name:format_tags=creation_time:stream=width,height,codec_type",
            "-of",
            "json",
            "pipe:0",
        ],
        stdin=stream,
        capture_output=True,
        timeout=30,
        check=True,
    )
    meta = json.loads(proc.stdout)
    fmt = meta.get("format", {})
    video = next((s for s in meta.get("streams", []) if s.get("codec_type") == "video"), {})
    seconds = float(fmt.get("duration", 0))
    return {
        "format": fmt.get("format_name"),
        "width": video.get("width"),
        "height": video.get("height"),
        "captured": fmt.get("tags", {}).get("creation_time"),
        "duration": seconds if math.isfinite(seconds) and seconds > 0 else None,
    }


def inspect_media(stream, kind, report=None):
    stream.seek(0)
    try:
        if kind == "image" and Image:
            return image_info(stream)
        if kind != "image" and FFPROBE:
            return av_info(stream)
    except Exception as exc:
        if report is not None:
            report.publish(
                "warning", message=f"Metadata unavailable: {exc}", exception=type(exc).__name__
            )
        # Malformed EXIF and unrecognized codecs raise many decoder-specific errors.
        logging.getLogger(__name__).debug("Metadata unavailable", exc_info=True)
    return {}


def thumbnail(stream):
    if not Image:
        return None
    with Image.open(stream) as raw:
        raw.draft("RGB", (600, 600))
        raw.thumbnail((600, 600))
        preview = ImageOps.exif_transpose(raw).convert("RGB")
        preview.info.clear()
        output = io.BytesIO()
        preview.save(output, format="JPEG", quality=84)
        return output.getvalue()
