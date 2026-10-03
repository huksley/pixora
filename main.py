"""Pixora Web: HTTP service and web UI for converting images into pixel art."""

import io
import logging
import os
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener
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
ORIENTATION_TAG = 0x0112
# MPO is the multi-picture JPEG variant written by many phones and cameras,
# HEIF is the iPhone camera format (.heic), decoded via pillow-heif
ACCEPTED_FORMATS = {"PNG", "JPEG", "MPO", "WEBP", "GIF", "BMP", "HEIF", "AVIF"}

register_heif_opener()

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
DEFAULT_ALGORITHM = "lanczos"
DEFAULT_PIXEL_SIZE = 12

STATIC_DIR = Path(__file__).parent / "static"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pixora-web")

app = FastAPI(title="Pixora Web", version="0.1.0", docs_url="/docs", redoc_url=None)


def error(message: str, status_code: int, filename: str | None = None) -> JSONResponse:
    log.warning("rejected %s (%d): %s", filename or "request", status_code, message)
    return JSONResponse({"error": message}, status_code=status_code)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    message = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
    return error(message, 422)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # uvicorn logs the full traceback as well
    log.error("unhandled error on %s %s: %r", request.method, request.url.path, exc)
    return JSONResponse({"error": "internal server error"}, status_code=500)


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
        "default_pixel_size": DEFAULT_PIXEL_SIZE,
        "max_pixel_size": MAX_PIXEL_SIZE,
        "pixora_version": PIXORA_VERSION,
    }


@app.post("/pixelize")
def pixelize_handler(
    upload: UploadFile = File(...),
    algorithm: str = Form(DEFAULT_ALGORITHM),
    pixel_size: int = Form(DEFAULT_PIXEL_SIZE),
    grayscale: bool = Form(False),
) -> Response:
    name = upload.filename
    if algorithm not in ALGORITHMS:
        return error(f"unknown algorithm '{algorithm}', expected one of: {', '.join(ALGORITHMS)}", 400, name)
    if not 1 <= pixel_size <= MAX_PIXEL_SIZE:
        return error(f"pixel_size must be between 1 and {MAX_PIXEL_SIZE}", 400, name)

    started = time.perf_counter()
    data = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        return error("no file uploaded with key 'upload'", 400, name)
    if len(data) > MAX_UPLOAD_BYTES:
        return error(f"file exceeds {MAX_UPLOAD_MB}MB upload limit", 413, name)

    try:
        image = Image.open(io.BytesIO(data))
        source = {
            "format": image.format,
            "mode": image.mode,
            "size": f"{image.width}x{image.height}",
            "bytes": len(data),
            "content_type": upload.content_type,
            "frames": getattr(image, "n_frames", 1),
            "orientation": image.getexif().get(ORIENTATION_TAG, 1),
        }
        if image.format not in ACCEPTED_FORMATS:
            return error(
                f"unsupported image format {image.format}, expected PNG, JPEG, HEIC, WEBP, AVIF, GIF or BMP", 400, name
            )
        width, height = image.size
        if width * height > MAX_PIXELS:
            return error(f"image is {width}x{height}, larger than the {MAX_MEGAPIXELS:g} megapixel limit", 413, name)
        image = ImageOps.exif_transpose(image).convert("RGBA")
        width, height = image.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        log.warning("cannot decode %s (%d bytes, content-type %s): %r", name, len(data), upload.content_type, exc)
        return error("invalid or unsupported image file", 400, name)
    decoded = time.perf_counter()

    algorithm_class, _ = ALGORITHMS[algorithm]
    try:
        result = pixelize(image, algorithm=algorithm_class(pixel_size=pixel_size), grayscale=grayscale)
    except PixoraError as exc:
        return error(str(exc), 400, name)
    converted = time.perf_counter()

    out = io.BytesIO()
    result.save(out, format="PNG", optimize=True)
    body = out.getvalue()
    finished = time.perf_counter()

    total_ms = (finished - started) * 1000
    log.info(
        "pixelized %s input=%s output=%s options=%s timing_ms=%s",
        name,
        source,
        {"format": "PNG", "mode": result.mode, "size": f"{result.width}x{result.height}", "bytes": len(body)},
        {"algorithm": algorithm, "pixel_size": pixel_size, "grayscale": grayscale},
        {
            "decode": round((decoded - started) * 1000, 1),
            "pixelize": round((converted - decoded) * 1000, 1),
            "encode": round((finished - converted) * 1000, 1),
            "total": round(total_ms, 1),
        },
    )
    return Response(
        content=body,
        media_type="image/png",
        headers={
            "X-Image-Width": str(width),
            "X-Image-Height": str(height),
            "X-Process-Time-Ms": f"{total_ms:.0f}",
        },
    )


if __name__ == "__main__":
    import uvicorn

    # Listen on loopback by default so the app is only reachable via the reverse proxy
    # (DollarDeploy proxies to 127.0.0.1); set HOST=0.0.0.0 to expose it directly
    host = os.getenv("HOST") or os.getenv("APP_LISTEN_HOSTNAME") or "127.0.0.1"
    uvicorn.run(app, host=host, port=int(os.getenv("PORT", "8000")), proxy_headers=True)
