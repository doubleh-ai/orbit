"""Privacy-preserving disk-cached raster map tile proxy (global ArcGIS + China AMap)."""

from __future__ import annotations

import os
import urllib.request
from pathlib import Path

from . import config

VALID_STYLES = ("dark", "dark_ref", "street", "amap")
_MAX_TILE_BYTES = 512_000


def valid_tile_coords(style: str, z: int, x: int, y: int) -> bool:
    if style not in VALID_STYLES:
        return False
    if not (0 <= z <= 17):
        return False
    limit = 1 << z
    return 0 <= x < limit and 0 <= y < limit


def _upstream_url(style: str, z: int, x: int, y: int) -> str:
    if style == "street":
        return f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"
    if style == "dark":
        return f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
    if style == "dark_ref":
        return f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
    if style == "amap":
        shard = ((x + y) % 4) + 1
        return f"https://webrd0{shard}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}"
    raise ValueError(f"unsupported style: {style}")


def _detect_media_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def _download_tile(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "OrbitMapProxy/0.6"})
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            data = resp.read(_MAX_TILE_BYTES + 1)
        if len(data) > _MAX_TILE_BYTES or _detect_media_type(data) is None:
            return None
        return data
    except Exception:
        return None


def fetch_tile(style: str, z: int, x: int, y: int) -> tuple[bytes, str] | None:
    """Fetch a raster tile with disk caching and automatic overseas fallback for AMap."""
    if not valid_tile_coords(style, z, x, y):
        return None

    cache_dir = Path(config.data_dir()) / "tile_cache" / style / str(z)
    cache_file = cache_dir / f"{x}_{y}.tile"
    if cache_file.is_file():
        try:
            cached = cache_file.read_bytes()
            media = _detect_media_type(cached)
            if media and len(cached) >= 67:
                return cached, media
        except OSError:
            pass

    if os.environ.get("ORBIT_OFFLINE_TILES") == "1":
        return None

    data = _download_tile(_upstream_url(style, z, x, y))
    # AutoNavi returns ~179B blank placeholder PNGs outside China; seamlessly serve global street tile instead.
    if style == "amap" and (data is None or len(data) <= 220):
        fallback = _download_tile(_upstream_url("street", z, x, y))
        if fallback is not None:
            data = fallback

    if data is None:
        return None
    media = _detect_media_type(data)
    if media is None or len(data) < 67:
        return None

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache_dir / f".{x}_{y}.{os.getpid()}.tmp"
        tmp.write_bytes(data)
        tmp.replace(cache_file)
    except OSError:
        pass

    return data, media
