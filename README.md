# Pixora Web

> Turn any image into retro pixel art. A self-hosted web UI and HTTP API around [pixora](https://github.com/sepandhaghighi/pixora).

Pixora Web wraps the [pixora](https://github.com/sepandhaghighi/pixora) Python library (built on Pillow) in a small FastAPI service. It's built in the spirit of [image-compressor](https://github.com/huksley/image-compressor): one process, one page, no external frontend dependencies. It's ready for one-click deploys with [DollarDeploy](https://dollardeploy.com).

## Features

- Drag & drop, click to browse, or paste an image from the clipboard
- PNG, JPEG (including phone multi-picture JPEGs), WebP, GIF and BMP input; PNG output, EXIF rotation applied
- All 7 pixora algorithms: `nearest-neighbor`, `bilinear`, `bicubic`, `lanczos`, `mean-block`, `median-block`, `mode-block`
- Adjustable pixel size (1–256) and grayscale, with live preview as you change settings
- Side-by-side comparison, one-click PNG download
- Light/dark theme, mobile friendly
- REST API with OpenAPI docs at `/docs`
- Full-resolution phone photos up to 50 MP (e.g. iPhone 17 Pro 48 MP); anything above 16 MP is scaled down before pixelizing
- Upload, resolution and concurrency limits to keep the server healthy

## Deploy with DollarDeploy

This repo has a [`.dollardeploy.yml`](.dollardeploy.yml) with everything needed to deploy it as a `native` app:

| Setting       | Value                                                    |
| ------------- | -------------------------------------------------------- |
| Type          | `native`                                                 |
| Repository    | `https://github.com/huksley/pixora`                      |
| Build command | installs [uv](https://docs.astral.sh/uv/) if missing, then `uv sync --frozen --no-dev` |
| Start command | `uv run --frozen --no-dev main.py`                       |
| Main port     | `8000`                                                   |
| Health check  | `/health`                                                |

The app listens on `127.0.0.1` by default, so it's only reachable through DollarDeploy's TLS reverse proxy.

To list it in the one-click catalog at https://dollardeploy.com/r, copy `.dollardeploy.yml` to `pixora/.dollardeploy.yml` in [dollardeploy/templates](https://github.com/dollardeploy/templates) and open a PR.

## Run locally

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
make deps   # uv sync
make test   # uv run pytest
make run    # http://localhost:8000
make dev    # auto-reload
```

## API

### `POST /pixelize`

`multipart/form-data` fields:

| Field        | Default            | Description                                   |
| ------------ | ------------------ | --------------------------------------------- |
| `upload`     | *(required)*       | Image file                                    |
| `algorithm`  | `lanczos`          | One of the algorithms listed above            |
| `pixel_size` | `12`               | Block size in pixels, 1–256                   |
| `grayscale`  | `false`            | Convert the result to grayscale               |

On success it returns the `image/png` bytes. The `X-Image-Width`/`X-Image-Height` headers give the output size, `X-Original-Width`/`X-Original-Height` the input size (after EXIF rotation), and `X-Process-Time-Ms` the server time. On failure it returns `{"error": "..."}` with status 400, 413 or 422.

```bash
curl -F upload=@photo.jpg -F algorithm=mode-block -F pixel_size=12 \
  http://localhost:8000/pixelize -o pixel.png
```

### `GET /algorithms`

Lists the available algorithms, the default and the server limits.

### `GET /health`

```json
{"status": "healthy"}
```

## Configuration

| Variable         | Default   | Description                               |
| ---------------- | --------- | ----------------------------------------- |
| `PORT`           | `8000`    | HTTP port                                 |
| `HOST`           | `127.0.0.1` | Listen address (falls back to `APP_LISTEN_HOSTNAME`); use `0.0.0.0` to expose directly |
| `MAX_UPLOAD_MB`  | `40`      | Max upload size                           |
| `MAX_INPUT_MEGAPIXELS` | `50` | Largest accepted input resolution (width × height) |
| `MAX_MEGAPIXELS` | `16`      | Inputs above this are scaled down before pixelizing |
| `MAX_CONCURRENT` | `2`       | Conversions running at once; others wait  |

The block algorithms (`mean-block`, `median-block`, `mode-block`) run in pure Python. They take about 0.5s per 4 megapixels, so raise `MAX_MEGAPIXELS` with care.

A 48 MP photo takes about 0.6s (JPEG) to 2s (HEIC) with `lanczos` and 2.5–4s with the block algorithms. Decoding a 48 MP HEIC needs about 0.6 GB of RAM, so plan for roughly 1 GB per concurrent conversion.

## License

MIT. [pixora](https://github.com/sepandhaghighi/pixora) is MIT licensed by Sepand Haghighi.
