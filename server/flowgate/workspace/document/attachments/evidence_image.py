"""How a test evidence image is stored: the system setting ``test_image_format``
(``account/settings/system/evidence_image_format.py``), read on every upload.

Files already stored are not converted. It applies to test evidence only, never to a file a person or an AI attaches
to a document or a chat.

* ``png256_webp`` (default): 256-color PNG; an image whose colors would change too much or that has transparent
  parts is stored as lossless WebP instead,
* ``webp``: lossless WebP,
* ``png256``: 256-color PNG (an image with transparent parts stays as sent: the color reduction has no alpha),
* ``original``: as sent.

An image is kept as sent whenever it cannot be converted or the result is not smaller. The 256-color result cannot
be turned back into the original.
"""
from __future__ import annotations

import io
import logging
import os

from flowgate.account.settings.system.evidence_image_format import ORIGINAL, PNG256, PNG256_WEBP, get_format

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
# png256_webp: the largest change of one color channel (0..255) a 256-color PNG may make. Screenshots measured at most
# 22, images with as many colors as a photo 33 to 36.
MAX_COLOR_CHANGE = 24
# A larger image is kept as sent: converting it would take too much memory and time for an upload.
MAX_PIXELS = 50_000_000
_MODES = ("1", "L", "LA", "P", "PA", "RGB", "RGBA")
_ORIENTATION = 0x0112  # EXIF tag


def is_image(filename: str) -> bool:
    return os.path.splitext(filename or "")[1].lower() in IMAGE_SUFFIXES


def convert(filename: str, data: bytes) -> tuple[str, bytes]:
    """``(filename, bytes)`` to store for an evidence file; the extension follows the format the image is stored in."""
    if not is_image(filename):
        return filename, data
    image_format = get_format()
    if image_format == ORIGINAL:
        return filename, data
    try:
        made = _converted(data, image_format)
    except Exception as exc:  # noqa: BLE001 -- the image as sent is still evidence
        logger.warning("test evidence image kept as sent: %s (%s)", filename, exc)
        return filename, data
    if made is None or len(made[1]) >= len(data):
        return filename, data
    suffix, stored = made
    stem, sent_suffix = os.path.splitext(filename)
    return (filename if sent_suffix.lower() == suffix else stem + suffix), stored


def _converted(data: bytes, image_format: str) -> tuple[str, bytes] | None:
    """``(extension, bytes)`` of the converted image; None when this image stays as sent."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as source:
        if (source.mode not in _MODES or getattr(source, "n_frames", 1) > 1
                or source.width * source.height > MAX_PIXELS or _deep_png(data)
                or source.getexif().get(_ORIENTATION, 1) != 1):
            return None
        profile = source.info.get("icc_profile")
        image = source.convert("RGBA" if source.has_transparency_data else "RGB")
    transparent = image.mode == "RGBA" and image.getextrema()[3][0] < 255
    if not transparent:
        image = image.convert("RGB")
        if image_format in (PNG256, PNG256_WEBP):
            # MAXCOVERAGE keeps the colors of small parts (badges, icons), not only those of large areas.
            reduced = image.quantize(256, method=Image.Quantize.MAXCOVERAGE)
            if image_format == PNG256 or _color_change(image, reduced) <= MAX_COLOR_CHANGE:
                return ".png", _saved(reduced, "PNG", profile, optimize=True)
    elif image_format == PNG256:
        return None
    return ".webp", _saved(image, "WEBP", profile, lossless=True, exact=True)


def _deep_png(data: bytes) -> bool:
    """A PNG of 16 bits per channel: it is read as 8 bits, so no conversion of it is lossless."""
    return data[:8] == b"\x89PNG\r\n\x1a\n" and data[24:25] == b"\x10"


def _color_change(image, reduced) -> int:
    from PIL import ImageChops

    return max(high for _, high in ImageChops.difference(image, reduced.convert("RGB")).getextrema())


def _saved(image, image_format: str, profile: bytes | None, **options) -> bytes:
    if profile:
        options["icc_profile"] = profile
    out = io.BytesIO()
    image.save(out, image_format, **options)
    return out.getvalue()
