"""Pixora Web: HTTP service and web UI for converting images into pixel art."""

import io
import logging
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, UnidentifiedImageError
from pixora import (
    Bicubic,
    Bilinear,
    Lanczos,
    MeanBlock,
    MedianBlock,
    ModeBlock,
    NearestNeighbor,
    PixoraError,
    pixelize,
)
from pixora import __version__ as PIXORA_VERSION

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_MEGAPIXELS = float(os.getenv("MAX_MEGAPIXELS", "16"))
MAX_PIXELS = int(MAX_MEGAPIXELS * 1_000_000)
MAX_PIXEL_SIZE = 256
ACCEPTED_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}

# Refuse to decode anything far beyond our own limit (decompression bombs).
Image.MAX_IMAGE_PIXELS = MAX_PIXELS * 2

ALGORITHMS = {
    "nearest-neighbor": (NearestNeighbor, "Nearest-neighbor resampling, crisp and fast"),
    "bilinear": (Bilinear, "Bilinear resampling, softer block colors"),
    "bicubic": (Bicubic, "Bicubic resampling, smooth block colors"),
    "lanczos": (Lanczos, "Lanczos resampling, sharp and detailed"),
    "mean-block": (MeanBlock, "Mean RGB color of each block (slower)"),
    "median-block": (MedianBlock, "Median RGB color of each block (slower)"),
    "mode-block": (ModeBlock, "Most frequent color of each block (slower)"),
}
DEFAULT_ALGORITHM = "nearest-neighbor"

STATIC_DIR = Path(__file__).parent / "static"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pixora-web")

app = FastAPI(title="Pixora Web", version="0.1.0", docs_url="/docs", redoc_url=None)


def error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/health")
def health() -> dict:
    return {"status": "healthy"}


@app.get("/algorithms")
def algorithms() -> dict:
    return {
        "default": DEFAULT_ALGORITHM,
        "algorithms": [{"id": key, "description": desc} for key, (_, desc) in ALGORITHMS.items()],
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_megapixels": MAX_MEGAPIXELS,
        "max_pixel_size": MAX_PIXEL_SIZE,
        "pixora_version": PIXORA_VERSION,
    }


@app.post("/pixelize")
def pixelize_handler(
    upload: UploadFile = File(...),
    algorithm: str = Form(DEFAULT_ALGORITHM),
    pixel_size: int = Form(8),
    grayscale: bool = Form(False),
) -> Response:
    if algorithm not in ALGORITHMS:
        return error(f"unknown algorithm '{algorithm}', expected one of: {', '.join(ALGORITHMS)}", 400)
    if not 1 <= pixel_size <= MAX_PIXEL_SIZE:
        return error(f"pixel_size must be between 1 and {MAX_PIXEL_SIZE}", 400)

    data = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        return error("no file uploaded with key 'upload'", 400)
    if len(data) > MAX_UPLOAD_BYTES:
        return error(f"file exceeds {MAX_UPLOAD_MB}MB upload limit", 413)

    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in ACCEPTED_FORMATS:
            return error(f"unsupported image format, expected one of: {', '.join(sorted(ACCEPTED_FORMATS))}", 400)
        width, height = image.size
        if width * height > MAX_PIXELS:
            return error(f"image is {width}x{height}, larger than the {MAX_MEGAPIXELS:g} megapixel limit", 413)
        image = image.convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        return error("invalid or unsupported image file", 400)

    algorithm_class, _ = ALGORITHMS[algorithm]
    try:
        result = pixelize(image, algorithm=algorithm_class(pixel_size=pixel_size), grayscale=grayscale)
    except PixoraError as exc:
        return error(str(exc), 400)

    out = io.BytesIO()
    result.save(out, format="PNG", optimize=True)
    body = out.getvalue()
    log.info(
        "pixelized %s (%dx%d, %d bytes) algorithm=%s pixel_size=%d grayscale=%s -> %d bytes",
        upload.filename, width, height, len(data), algorithm, pixel_size, grayscale, len(body),
    )
    return Response(
        content=body,
        media_type="image/png",
        headers={"X-Image-Width": str(width), "X-Image-Height": str(height)},
    )


if __name__ == "__main__":
    import uvicorn

    # DollarDeploy sets APP_LISTEN_HOSTNAME=127.0.0.1 so the app is only reachable via its TLS proxy
    host = os.getenv("HOST") or os.getenv("APP_LISTEN_HOSTNAME") or "0.0.0.0"
    uvicorn.run(app, host=host, port=int(os.getenv("PORT", "8000")), proxy_headers=True)
