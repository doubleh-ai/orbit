"""Bounded compression for public Vite bundles. No application responses enter this cache."""

import gzip
import hashlib
import os
import re
from functools import lru_cache

from fastapi import Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.datastructures import Headers
from starlette.staticfiles import NotModifiedResponse, StaticFiles

FINGERPRINT = re.compile(r"[\w-]+-[a-zA-Z0-9_-]{8,}\.(?:js|css)")
BUNDLE_TYPES = {"application/javascript", "text/javascript", "text/css"}


def _accepts_gzip(headers):
    weights = {}
    for line in headers.getlist("accept-encoding"):
        for part in line.lower().split(","):
            name, _, options = part.partition(";")
            q = 1.0
            if options:
                match = re.fullmatch(r"\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)\s*", options)
                q = float(match[1]) if match else 0
            weights[name.strip()] = q
    quality = weights.get("gzip", weights.get("*", 0))
    return quality > 0 and quality >= weights.get("identity", 0)


def _signature(stat):
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


@lru_cache(maxsize=24)
def _encoded(path, signature):
    # At most 12 MiB of compressed bundles. Read only the file Starlette
    # resolved, and don't cache new bytes against a replaced file's metadata.
    with open(path, "rb") as file:
        if _signature(os.fstat(file.fileno())) != signature:
            return None
        raw = file.read(signature[-1])
        if _signature(os.fstat(file.fileno())) != signature or len(raw) != signature[-1]:
            return None
    data = gzip.compress(raw, compresslevel=6, mtime=0)
    if len(data) >= len(raw) or len(data) > 512 * 1024:
        return None
    return data, '"' + hashlib.sha256(data).hexdigest() + '"'


class BundleFiles(StaticFiles):
    async def get_response(self, path, scope):
        if not FINGERPRINT.fullmatch(path):
            return await super().get_response(path, scope)

        # Let StaticFiles handle directory containment, method and missing
        # files, but evaluate validators only after choosing a representation.
        headers = Headers(scope=scope)
        raw = [(k, v) for k, v in scope["headers"] if k not in (b"if-none-match", b"if-modified-since")]
        response = await super().get_response(path, {**scope, "headers": raw})
        if (not isinstance(response, FileResponse) or response.stat_result is None
                or response.headers.get("content-type", "").partition(";")[0] not in BUNDLE_TYPES):
            return response
        response.headers.add_vary_header("Accept-Encoding")
        if ("range" not in headers and "content-encoding" not in response.headers
                and 1024 <= response.stat_result.st_size <= 2 * 1024 * 1024 and _accepts_gzip(headers)):
            try:
                encoded = await run_in_threadpool(_encoded, response.path, _signature(response.stat_result))
            except OSError:
                # Follow StaticFiles' normal response if a build replaced a file mid-request.
                return await super().get_response(path, scope)
            if encoded:
                data, etag = encoded
                if "accept-ranges" in response.headers:
                    del response.headers["accept-ranges"]
                response.headers.update({"Content-Encoding": "gzip", "Content-Length": str(len(data)), "ETag": etag})
                response = Response(data if scope["method"] == "GET" else b"", headers=response.headers)
        if self.is_not_modified(response.headers, headers):
            return NotModifiedResponse(response.headers)
        return response
