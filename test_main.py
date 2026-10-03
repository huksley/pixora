import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import main

client = TestClient(main.app)


def make_image(fmt="PNG", size=(64, 48)) -> bytes:
    image = Image.new("RGB", size)
    for x in range(size[0]):
        for y in range(size[1]):
            image.putpixel((x, y), (x * 4 % 256, y * 5 % 256, (x + y) % 256))
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


def post(data: bytes, filename="test.png", **form):
    return client.post("/pixelize", files={"upload": (filename, data)}, data=form)


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "healthy"}


def test_index():
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Pixora" in res.text


def test_algorithms():
    res = client.get("/algorithms")
    assert res.status_code == 200
    body = res.json()
    assert body["default"] == "nearest-neighbor"
    assert {a["id"] for a in body["algorithms"]} == set(main.ALGORITHMS)


@pytest.mark.parametrize("algorithm", list(main.ALGORITHMS))
def test_pixelize_each_algorithm(algorithm):
    res = post(make_image(), algorithm=algorithm, pixel_size="8")
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "image/png"
    out = Image.open(io.BytesIO(res.content))
    assert out.size == (64, 48)
    # First 8x8 block must be a single color
    block = {out.getpixel((x, y)) for x in range(8) for y in range(8)}
    if algorithm.endswith("-block") or algorithm == "nearest-neighbor":
        assert len(block) == 1


def test_pixelize_jpeg_grayscale():
    res = post(make_image("JPEG"), filename="test.jpg", grayscale="true")
    assert res.status_code == 200, res.text
    out = Image.open(io.BytesIO(res.content)).convert("RGBA")
    r, g, b, _ = out.getpixel((10, 10))
    assert r == g == b


def test_unknown_algorithm():
    res = post(make_image(), algorithm="nope")
    assert res.status_code == 400
    assert "unknown algorithm" in res.json()["error"]


@pytest.mark.parametrize("pixel_size", ["0", "-1", str(main.MAX_PIXEL_SIZE + 1)])
def test_invalid_pixel_size(pixel_size):
    res = post(make_image(), pixel_size=pixel_size)
    assert res.status_code == 400


def test_not_an_image():
    res = post(b"hello world", filename="x.txt")
    assert res.status_code == 400
    assert "invalid" in res.json()["error"]


def test_unsupported_format():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="TIFF")
    res = post(buf.getvalue(), filename="x.tiff")
    assert res.status_code == 400
    assert "unsupported" in res.json()["error"]


def test_upload_too_large(monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 100)
    res = post(make_image())
    assert res.status_code == 413


def test_too_many_pixels(monkeypatch):
    monkeypatch.setattr(main, "MAX_PIXELS", 100)
    res = post(make_image())
    assert res.status_code == 413
    assert "megapixel" in res.json()["error"]


def test_missing_upload():
    res = client.post("/pixelize", data={"algorithm": "lanczos"})
    assert res.status_code == 422
