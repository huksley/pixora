import io
import logging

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
    assert body["default"] == "lanczos"
    assert body["default_pixel_size"] == 12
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


def test_pixelize_mpo_jpeg():
    # Phone cameras often write multi-picture JPEGs, which Pillow reports as MPO
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(
        buf, format="MPO", save_all=True, append_images=[Image.new("RGB", (20, 15), "blue")]
    )
    res = post(buf.getvalue(), filename="photo.jpg")
    assert res.status_code == 200, res.text
    assert Image.open(io.BytesIO(res.content)).size == (40, 30)


@pytest.mark.parametrize("fmt,filename", [("HEIF", "IMG_0001.HEIC"), ("AVIF", "photo.avif"), ("WEBP", "photo.webp")])
def test_pixelize_modern_formats(fmt, filename):
    res = post(make_image(fmt), filename=filename)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(res.content)).size == (64, 48)


def test_pixelize_logs_metadata_and_timing(caplog):
    caplog.set_level(logging.INFO, logger="pixora-web")
    res = post(make_image("HEIF"), filename="IMG_0001.HEIC")
    assert res.status_code == 200
    assert int(res.headers["X-Process-Time-Ms"]) >= 0
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("pixelized"))
    assert "IMG_0001.HEIC" in line
    assert "'format': 'HEIF'" in line and "'size': '64x48'" in line
    assert "'format': 'PNG'" in line
    assert "'algorithm': 'lanczos'" in line and "'pixel_size': 12" in line
    assert "'total':" in line


def test_rejections_are_logged(caplog):
    caplog.set_level(logging.WARNING, logger="pixora-web")
    post(b"hello world", filename="notes.txt")
    messages = [r.getMessage() for r in caplog.records]
    assert any("cannot decode notes.txt" in m for m in messages)
    assert any(m.startswith("rejected notes.txt (400)") for m in messages)


def test_missing_upload_is_logged(caplog):
    caplog.set_level(logging.WARNING, logger="pixora-web")
    res = client.post("/pixelize", data={"algorithm": "lanczos"})
    assert res.status_code == 422
    assert "upload" in res.json()["error"]
    assert any("rejected request (422)" in r.getMessage() for r in caplog.records)


def test_unhandled_error_returns_json(monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(main, "pixelize", boom)
    res = TestClient(main.app, raise_server_exceptions=False).post(
        "/pixelize", files={"upload": ("x.png", make_image())}
    )
    assert res.status_code == 500
    assert res.json() == {"error": "internal server error"}
    assert any("kaboom" in r.getMessage() for r in caplog.records)


def test_pixelize_applies_exif_orientation():
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 CW
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, format="JPEG", exif=exif)
    res = post(buf.getvalue(), filename="photo.jpg")
    assert res.status_code == 200, res.text
    assert Image.open(io.BytesIO(res.content)).size == (30, 40)
    assert res.headers["X-Image-Width"] == "30"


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
    monkeypatch.setattr(main, "MAX_INPUT_PIXELS", 100)
    res = post(make_image())
    assert res.status_code == 413
    assert "megapixel" in res.json()["error"]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "HEIF"])
def test_large_image_is_scaled_down(monkeypatch, fmt):
    monkeypatch.setattr(main, "MAX_PIXELS", 768)  # 64x48 = 3072 px -> half size
    res = post(make_image(fmt), filename="big." + fmt.lower())
    assert res.status_code == 200, res.text
    assert Image.open(io.BytesIO(res.content)).size == (32, 24)
    assert (res.headers["X-Image-Width"], res.headers["X-Image-Height"]) == ("32", "24")
    assert (res.headers["X-Original-Width"], res.headers["X-Original-Height"]) == ("64", "48")


def test_rotated_large_image_reports_oriented_size(monkeypatch):
    monkeypatch.setattr(main, "MAX_PIXELS", 300)  # 40x30 = 1200 px -> half size
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 CW
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, format="JPEG", exif=exif)
    res = post(buf.getvalue(), filename="photo.jpg")
    assert res.status_code == 200, res.text
    assert Image.open(io.BytesIO(res.content)).size == (15, 20)
    assert (res.headers["X-Original-Width"], res.headers["X-Original-Height"]) == ("30", "40")


def test_concurrent_conversions_are_capped(monkeypatch):
    import threading
    import time

    real_pixelize = main.pixelize
    active, peak, lock = 0, 0, threading.Lock()

    def slow_pixelize(*args, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return real_pixelize(*args, **kwargs)

    monkeypatch.setattr(main, "pixelize", slow_pixelize)
    monkeypatch.setattr(main, "CONVERSION_SLOTS", threading.BoundedSemaphore(2))
    data = make_image()
    results = []
    threads = [threading.Thread(target=lambda: results.append(post(data).status_code)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [200] * 6
    assert peak == 2
