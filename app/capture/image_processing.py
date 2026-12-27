"""Image resizing, encoding, blank-frame checks and perceptual hashing."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, ImageStat

# Precomputed 32-point DCT-II matrix for the 64-bit pHash.
_N = 32
_DCT = np.cos(np.pi / _N * (np.arange(_N)[:, None] + 0.5) * np.arange(_N)[None, :])


@dataclass(slots=True)
class ProcessedImage:
    data: bytes
    width: int
    height: int
    image_format: str
    phash: str
    file_size: int


def _to_rgb(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        converted = image.convert("RGBA")
        background = Image.new("RGB", converted.size, (12, 16, 28))
        background.paste(converted, mask=converted.split()[-1])
        return background
    return image.convert("RGB")


def resize_to_fit(image: Image.Image, max_dimension: int) -> Image.Image:
    """Downscale only (never upscale), preserving aspect ratio."""
    width, height = image.size
    longest = max(width, height)
    if longest <= max_dimension:
        return image
    scale = max_dimension / float(longest)
    new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def perceptual_hash(image: Image.Image) -> str:
    """Compute a 64-bit DCT perceptual hash as 16 lowercase hex characters."""
    gray = ImageOps.grayscale(image).resize((_N, _N), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray, dtype=np.float64)
    coefficients = _DCT @ pixels @ _DCT.T
    low = coefficients[:8, :8].copy()
    ac = low.flatten()[1:]  # discard the DC term
    median = float(np.median(ac))
    bits = (low > median).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def hamming_distance(left: str, right: str) -> int:
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except (TypeError, ValueError):
        return 64


def is_near_duplicate(left: str | None, right: str | None, threshold: int = 4) -> bool:
    if not left or not right:
        return False
    return hamming_distance(left, right) <= threshold


def is_blank_image(image: Image.Image) -> bool:
    """Detect all-black/uniform frames (typical of a failed or secure-desktop grab)."""
    try:
        gray = ImageOps.grayscale(image)
        if gray.size[0] < 2 or gray.size[1] < 2:
            return True
        stat = ImageStat.Stat(gray)
        return float(stat.stddev[0]) < 1.2
    except Exception:
        return True


def prepare_capture(
    image: Image.Image,
    *,
    max_dimension: int = 1280,
    image_format: str = "jpeg",
    jpeg_quality: int = 80,
) -> ProcessedImage:
    """Resize, perceptually hash and compress a newly grabbed frame."""
    rgb = _to_rgb(image)
    resized = resize_to_fit(rgb, max_dimension)
    phash = perceptual_hash(rgb)
    fmt = image_format.lower()
    buffer = io.BytesIO()
    if fmt == "webp":
        resized.save(buffer, format="WEBP", quality=jpeg_quality, method=4)
        actual_format = "WEBP"
        extension = "webp"
    else:
        resized.save(buffer, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)
        actual_format = "JPEG"
        extension = "jpg"
    data = buffer.getvalue()
    return ProcessedImage(
        data=data,
        width=resized.width,
        height=resized.height,
        image_format=actual_format,
        phash=phash,
        file_size=len(data),
    )


def extension_for_format(image_format: str) -> str:
    return "webp" if image_format.lower() == "webp" else "jpg"


def prepare_for_inference(
    path: str | Path,
    *,
    max_dimension: int = 1280,
    quality: int = 85,
) -> tuple[bytes, int, int]:
    """Load a stored screenshot and produce an inference-sized JPEG (local only)."""
    with Image.open(path) as opened:
        rgb = _to_rgb(ImageOps.exif_transpose(opened))
        resized = resize_to_fit(rgb, max_dimension)
        buffer = io.BytesIO()
        resized.save(buffer, format="JPEG", quality=quality, optimize=True)
        return buffer.getvalue(), resized.width, resized.height
