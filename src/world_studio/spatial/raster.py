"""WSR1 deterministic binary raster chunk codec (float32 + packed validity bitmask, ADR-002)."""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from world_studio.core.errors import InvalidRasterValueError, ValidationError

WSR1_MAGIC = b"WSR1"
_HEADER_STRUCT = struct.Struct("<4sIII")


@dataclass(frozen=True)
class RasterTile:
    """2D chunk buffer (row-major: shape=(N, N)) with explicit boolean validity mask."""

    values: NDArray[np.float32]
    valid: NDArray[np.bool_]

    @property
    def cells_per_side(self) -> int:
        return int(self.values.shape[0])


def encode_wsr1(tile: RasterTile) -> bytes:
    """Encode RasterTile into canonical uncompressed WSR1 binary bytes."""
    if tile.values.ndim != 2 or tile.values.shape[0] != tile.values.shape[1]:
        raise ValidationError("RasterTile values must be a square 2D array")
    if tile.valid.shape != tile.values.shape:
        raise ValidationError("RasterTile valid mask shape must match values shape")
    n = int(tile.values.shape[0])
    if n <= 0 or (n & (n - 1)) != 0:
        raise ValidationError(f"cells_per_side must be a power of two, got {n}")

    valid_flat = np.asarray(tile.valid, dtype=np.bool_).reshape(-1)
    vals_flat = np.asarray(tile.values, dtype="<f4").reshape(-1).copy()

    # Reject NaN or Inf on valid cells
    if np.any(~np.isfinite(vals_flat[valid_flat])):
        raise InvalidRasterValueError("Valid raster cells cannot contain NaN or Infinity")

    # Canonicalize invalid cells to +0.0f and normalize -0.0f -> +0.0f on valid cells
    vals_flat[~valid_flat] = np.float32(0.0)
    zero_mask = vals_flat == np.float32(0.0)
    vals_flat[zero_mask] = np.float32(0.0)

    # Pack LSB-first validity bitmask; trailing unused bits in final byte are guaranteed 0
    mask_bytes = np.packbits(valid_flat.astype(np.uint8), bitorder="little").tobytes()
    header = _HEADER_STRUCT.pack(WSR1_MAGIC, n, 0, 0)
    return header + mask_bytes + vals_flat.astype("<f4").tobytes()


def decode_wsr1(raw: bytes) -> RasterTile:
    """Decode uncompressed WSR1 bytes into a RasterTile."""
    if len(raw) < _HEADER_STRUCT.size:
        raise ValidationError("Truncated WSR1 header")
    magic, n, flags, _reserved = _HEADER_STRUCT.unpack_from(raw, 0)
    if magic != WSR1_MAGIC:
        raise ValidationError(f"Invalid WSR1 magic: {magic!r}")
    if flags != 0:
        raise ValidationError(f"Unsupported WSR1 flags: {flags}")
    if n <= 0 or (n & (n - 1)) != 0:
        raise ValidationError(f"Invalid WSR1 cells_per_side: {n}")

    total_cells = n * n
    mask_len = (total_cells + 7) // 8
    expected_len = _HEADER_STRUCT.size + mask_len + total_cells * 4
    if len(raw) != expected_len:
        raise ValidationError(f"WSR1 byte length {len(raw)} != expected {expected_len}")

    mask_buf = np.frombuffer(raw, dtype=np.uint8, count=mask_len, offset=_HEADER_STRUCT.size)
    valid_flat = np.unpackbits(mask_buf, bitorder="little")[:total_cells].astype(np.bool_)
    vals_flat = np.frombuffer(
        raw,
        dtype="<f4",
        count=total_cells,
        offset=_HEADER_STRUCT.size + mask_len,
    ).copy()

    if np.any(~np.isfinite(vals_flat[valid_flat])):
        raise InvalidRasterValueError("Decoded WSR1 contains non-finite values in valid cells")

    return RasterTile(
        values=vals_flat.reshape((n, n)),
        valid=valid_flat.reshape((n, n)),
    )


def wsr1_sha256(wsr1_bytes: bytes) -> str:
    return hashlib.sha256(wsr1_bytes).hexdigest()


def compress_wsr1(wsr1_bytes: bytes) -> bytes:
    return zlib.compress(wsr1_bytes, level=6)


def decompress_wsr1(compressed_bytes: bytes) -> bytes:
    return zlib.decompress(compressed_bytes)
