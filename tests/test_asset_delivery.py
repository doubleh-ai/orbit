"""Only fingerprinted public JS and CSS negotiate content encoding."""

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.app import security_headers


@pytest.fixture
def bundles(tmp_path):
    from server.assets import BundleFiles

    path = tmp_path / "index-abcd1234.js"
    body = b"const example = 'static';\n" * 3000
    for filename in (path.name, "style-ABCDEFGH.css", "index.js", "photo-abcdefgh.webp"):
        (tmp_path / filename).write_bytes(body)
    app = FastAPI()
    app.middleware("http")(security_headers)
    app.mount("/assets", BundleFiles(directory=tmp_path))
    with TestClient(app) as client:
        yield client, path, "/assets/" + path.name, body


def test_bundle_variants_preserve_entity_headers(bundles):
    client, _, url, body = bundles
    variants = {}
    for encoding in ("identity", "gzip"):
        headers = {"Accept-Encoding": encoding}
        get = client.get(url, headers=headers)
        head = client.head(url, headers=headers)
        assert head.content == b""
        assert get.content == body
        for response in (get, head):
            assert response.headers.get("content-encoding", "identity") == encoding
            assert response.headers["vary"] == "Accept-Encoding"
            assert "immutable" in response.headers["cache-control"]
            assert get.headers["etag"] == response.headers["etag"]
            assert head.headers["content-length"] == response.headers["content-length"]
        assert (int(get.headers["content-length"]) < len(body)) == (encoding == "gzip")
        variants[encoding] = get.headers["etag"]
        revalidate = {**headers, "If-Modified-Since": get.headers["last-modified"]}
        assert client.head(url, headers=revalidate).status_code == 304
        assert client.get(url, headers={**revalidate, "If-None-Match": '"stale"'}).status_code == 200
        for candidate in [variants[encoding], "W/" + variants[encoding]]:
            response = client.get(url, headers={**headers, "If-None-Match": candidate})
            assert response.status_code == 304 and response.content == b""
            assert response.headers["vary"] == "Accept-Encoding"
            assert response.headers["etag"] == variants[encoding]
    assert variants["gzip"] != variants["identity"]
    for sent, wanted in [("identity", "gzip"), ("gzip", "identity")]:
        response = client.get(url, headers={"Accept-Encoding": wanted, "If-None-Match": variants[sent]})
        assert response.status_code == 200 and response.content == body
        assert response.headers["etag"] == variants[wanted]


def test_bundle_negotiation_and_range(bundles):
    client, _, url, body = bundles
    for accept, expect in [("br, GZip;q=0.7", True), ("gzip;q=0,*;q=1", False),
                           ("br", False), ("*", True), ("gzip;q=0.1,identity;q=0.5", False)]:
        response = client.get("/assets/style-ABCDEFGH.css", headers={"Accept-Encoding": accept})
        assert response.content == body
        assert ("content-encoding" in response.headers) is expect
    headers = {"Accept-Encoding": "gzip", "Range": "bytes=7-31"}
    response = client.get(url, headers=headers)
    assert response.status_code == 206 and response.content == body[7:32]
    assert response.headers["content-range"] == f"bytes 7-31/{len(body)}"
    assert "content-encoding" not in response.headers and response.headers["vary"] == "Accept-Encoding"
    response = client.get(url, headers={**headers, "If-Range": '"other"'})
    assert response.status_code == 200 and response.content == body
    response = client.get(url, headers={**headers, "Range": "bytes=99999999-"})
    assert response.status_code == 416


def test_preencoded_responses_are_not_compressed_twice(bundles, monkeypatch):
    from server.assets import BundleFiles

    client, _, url, body = bundles
    file_response = BundleFiles.file_response

    def preencoded(*args, **kwargs):
        response = file_response(*args, **kwargs)
        response.headers["content-encoding"] = "br"
        response.headers["vary"] = "Origin"
        return response

    monkeypatch.setattr(BundleFiles, "file_response", preencoded)
    head = client.head(url, headers={"Accept-Encoding": "br, gzip"})
    assert head.headers["content-encoding"] == "br"
    assert head.headers["vary"] == "Origin, Accept-Encoding"
    assert int(head.headers["content-length"]) == len(body)


def test_bundle_skips_missing_unfingerprinted_and_changed_assets(bundles):
    client, path, url, body = bundles
    headers = {"Accept-Encoding": "gzip"}
    for name in ("photo-abcdefgh.webp", "index.js"):
        response = client.get("/assets/" + name, headers=headers)
        assert response.content == body and "content-encoding" not in response.headers
    first = client.get(url, headers=headers)
    path.write_bytes(body + b"// Release")
    new = client.get(url, headers={**headers, "If-None-Match": first.headers["etag"]})
    assert new.content == path.read_bytes()
    assert new.headers["etag"] != first.headers["etag"]
    path.unlink()
    missing = client.get(url, headers=headers)
    assert missing.status_code == 404
    assert "immutable" not in missing.headers.get("cache-control", "")


def test_compression_is_off_loop_and_cache_is_bounded(bundles, monkeypatch):
    from server import assets

    client, path, url, body = bundles
    headers = {"Accept-Encoding": "gzip"}
    encoded = assets._encoded
    encoded.cache_clear()

    def check_thread(*args):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        return encoded(*args)

    monkeypatch.setattr(assets, "_encoded", check_thread)
    assert client.get(url, headers=headers).content == body
    assert client.head(url, headers=headers).headers["content-encoding"] == "gzip"
    assert encoded.cache_info().hits == 1
    for index in range(26):
        file = path.with_name(f"chunk-{index:08}.js")
        file.write_bytes(body)
        assert client.head("/assets/" + file.name, headers=headers).headers["content-encoding"] == "gzip"
    assert encoded.cache_info().currsize == 24
    for size in (512, 2 * 1024 * 1024 + 1):
        path.write_bytes(b"a" * size)
        assert "content-encoding" not in client.head(url, headers=headers).headers
    assert encoded.cache_info().misses == 27
    encoded.cache_clear()
