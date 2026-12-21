"""Decode one bounded raster into a monochrome target in encoded raster order."""

from __future__ import annotations

import base64
import binascii
from io import BytesIO
from struct import Struct, error as StructError
from typing import Mapping

import numpy as np
from PIL import Image

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_BASE64 = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
MAX_IMAGE_SIDE = 8192
MAX_IMAGE_PIXELS = 16_777_216
_IMAGE_PATH = "/target/appearance"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_CHUNK_HEADER = Struct(">I4s")
_PNG_CHUNK_CRC = Struct(">I")


class RenderInputError(ValueError):
    """Invalid image-path input, with the path and code used by the response schema."""

    def __init__(self, path: str, code: str, message: str):
        self.path = path
        self.code = code
        super().__init__(message)


class ImageLimitReached(ValueError):
    """The encoded or decoded raster would exceed its processing budget."""


def _validate_png_chunks(data: bytes) -> None:
    """Check every complete chunk, including the terminal IEND CRC."""
    view = memoryview(data)
    offset = len(_PNG_SIGNATURE)
    while offset + 12 <= len(view):
        length, kind = _PNG_CHUNK_HEADER.unpack_from(view, offset)
        crc_offset = offset + 8 + length
        end = crc_offset + 4
        if end > len(view):
            break
        checksum = binascii.crc32(view[offset + 4:crc_offset])
        if checksum != _PNG_CHUNK_CRC.unpack_from(view, crc_offset)[0]:
            break
        if kind == b"IEND":
            if length == 0 and end == len(view):
                return
            break
        offset = end
    raise RenderInputError(
        _IMAGE_PATH + "/data_base64", "invalid_image",
        "PNG chunks must have valid checksums and end with a complete IEND chunk.",
    )


def decode_monochrome(appearance: Mapping) -> np.ndarray:
    encoded = appearance["data_base64"]
    data_path = _IMAGE_PATH + "/data_base64"
    if len(encoded) > MAX_IMAGE_BASE64:
        raise ImageLimitReached("Target raster exceeds 8 MiB of image bytes.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RenderInputError(data_path, "invalid_image", "Expected strict base64 image data.") from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageLimitReached("Target raster exceeds 8 MiB of image bytes.")

    media_type = appearance["media_type"]
    if data.startswith(_PNG_SIGNATURE):
        image_format = "PNG"
        actual_media_type = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        image_format = "JPEG"
        actual_media_type = "image/jpeg"
    else:
        raise RenderInputError(data_path, "invalid_image", "Expected a PNG or JPEG raster.")
    if media_type != actual_media_type:
        raise RenderInputError(
            _IMAGE_PATH + "/media_type", "invalid_image", "Declared media type differs from the image bytes.",
        )

    try:
        with BytesIO(data) as buffer:
            with Image.open(buffer, formats=[image_format]) as image:
                width, height = image.size
                if max(width, height) > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
                    raise ImageLimitReached("Target raster exceeds 8192 px on an axis or 16,777,216 pixels.")
                if getattr(image, "n_frames", 1) != 1:
                    raise RenderInputError(data_path, "invalid_image", "Expected a single-frame target raster.")
                if image_format == "PNG":
                    _validate_png_chunks(data)
                image.load()
                if image.mode.startswith("I;16"):
                    # Pillow's L conversion clips 16-bit grayscale instead of scaling it.
                    return ((np.asarray(image, dtype=np.uint32) + 128) // 257).astype(np.uint8)
                # Keep encoded row/column order. The target is an opaque grayscale plane.
                with image.convert("L") as monochrome:
                    return np.asarray(monochrome)
    except Image.DecompressionBombError as exc:
        raise ImageLimitReached("Target raster exceeds the decoded pixel limit.") from exc
    except (OSError, SyntaxError, EOFError, OverflowError, StructError, ValueError) as exc:
        if isinstance(exc, (RenderInputError, ImageLimitReached)):
            raise
        raise RenderInputError(data_path, "invalid_image", "PNG or JPEG data is malformed.") from exc
