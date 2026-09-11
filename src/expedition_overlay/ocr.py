"""Reward-row image preprocessing and the Windows OCR helper client.

The pixel algorithms operate on flat byte/int sequences and are independent of
any GUI toolkit; only the thin ``QImage`` adapters at the bottom of the module
touch Qt.  ``WindowsOcrServer`` talks to the bundled C# helper, which wraps
``Windows.Media.Ocr`` and accepts any installed language tag.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage

from .resources import SOURCE_ROOT, resource_path

DEFAULT_OCR_LANGUAGE = "en-US"
HELPER_ENV_VAR = "EXPEDITION_OCR_HELPER"
HELPER_NAME = "ExpeditionWindowsOcr"
# Folder the packaged build ships the self-contained helper in, next to the
# launcher executable. Kept in sync with expedition_overlay.spec.
BUNDLED_HELPER_DIR = "ocr-helper"
LANGUAGE_MISSING_EXIT_CODE = 3

OCR_MAX_IMAGE_DIMENSION = 2400
OCR_TARGET_TEXT_HEIGHT = 96
OCR_RETRY_LARGE_TEXT_HEIGHT = 120


@dataclass(frozen=True)
class RowBand:
    """A vertical slice of the reward panel holding exactly one reward card."""

    top: int
    bottom: int


@dataclass(frozen=True)
class PreparedOcrFrame:
    """One captured frame, reduced to OCR-ready row images plus their source."""

    width: int
    height: int
    panel_width: int
    bands: tuple[RowBand, ...]
    images: tuple[bytes, ...]
    gray: bytes = b""


# --------------------------------------------------------------------------
# Pixel algorithms (toolkit independent)
# --------------------------------------------------------------------------


def otsu_threshold(gray: Sequence[int]) -> int:
    """Return the grey level that best separates dark text from background."""
    if not gray:
        return 127
    histogram = [0] * 256
    for value in gray:
        histogram[max(0, min(255, int(value)))] += 1
    total = len(gray)
    total_sum = sum(index * count for index, count in enumerate(histogram))
    background_weight = 0
    background_sum = 0
    best_variance = -1.0
    best_threshold = 127
    for threshold, count in enumerate(histogram):
        background_weight += count
        if background_weight == 0:
            continue
        foreground_weight = total - background_weight
        if foreground_weight == 0:
            break
        background_sum += threshold * count
        background_mean = background_sum / background_weight
        foreground_mean = (total_sum - background_sum) / foreground_weight
        variance = (
            background_weight * foreground_weight
            * (background_mean - foreground_mean) ** 2
        )
        if variance > best_variance:
            best_variance = variance
            best_threshold = threshold
    return best_threshold


def detect_row_bands(
    binary: Sequence[int],
    width: int,
    height: int,
    *,
    min_ink_ratio: float = 0.012,
    max_blank_gap: int = 4,
    min_height: int = 5,
    padding: int = 4,
) -> list[RowBand]:
    """Group rows of ink into padded bands, bridging small vertical gaps."""
    if width <= 0 or height <= 0 or len(binary) != width * height:
        return []
    minimum_ink = max(2, round(width * min_ink_ratio))
    active = [
        sum(binary[y * width : (y + 1) * width]) >= minimum_ink
        for y in range(height)
    ]
    raw: list[tuple[int, int]] = []
    start: int | None = None
    last_active = -1
    for y, is_active in enumerate(active):
        if is_active:
            if start is None:
                start = y
            last_active = y
        elif start is not None and y - last_active > max_blank_gap:
            if last_active - start + 1 >= min_height:
                raw.append((start, last_active))
            start = None
    if start is not None and last_active - start + 1 >= min_height:
        raw.append((start, last_active))
    return [
        RowBand(max(0, top - padding), min(height, bottom + padding + 1))
        for top, bottom in raw
    ]


def detect_reward_cards(
    gray: Sequence[int], width: int, height: int,
) -> tuple[int, list[RowBand]]:
    """Detect reward-card bands inside a user-selected panel-inner rectangle.

    Cards are brighter than the panel background, so a per-row median split by
    Otsu isolates them without depending on the client language.
    """
    if width <= 0 or height <= 0 or len(gray) != width * height:
        return 0, []
    row_scores: list[int] = []
    for y in range(height):
        offset = y * width
        values = sorted(gray[offset : offset + width])
        row_scores.append(values[(len(values) - 1) // 2])
    threshold = otsu_threshold(row_scores)
    active = [value > threshold for value in row_scores]

    candidates: list[RowBand] = []
    start: int | None = None
    for y, is_active in enumerate(active + [False]):
        if is_active and start is None:
            start = y
        elif not is_active and start is not None:
            if y > start:
                candidates.append(RowBand(start, y))
            start = None
    # A band that reaches the bottom edge is a clipped card or the world
    # behind a short panel, never a complete reward.
    candidates = [band for band in candidates if band.bottom < height]
    if not candidates:
        return width, []

    merge_gap = max(1, round(width * 0.002))
    merged: list[RowBand] = []
    for band in candidates:
        if merged and band.top - merged[-1].bottom <= merge_gap:
            merged[-1] = RowBand(merged[-1].top, band.bottom)
        else:
            merged.append(band)
    candidates = merged

    heights = sorted(band.bottom - band.top for band in candidates)
    typical_height = heights[len(heights) // 2]
    candidates = [
        band for band in candidates
        if band.bottom - band.top >= max(1, typical_height * 0.10)
    ]

    # A tall card split by an internal separator shows up as two short bands.
    joined: list[RowBand] = []
    index = 0
    while index < len(candidates):
        current = candidates[index]
        if index + 1 < len(candidates):
            following = candidates[index + 1]
            if (
                current.bottom - current.top < typical_height * 0.60
                and following.bottom - following.top < typical_height * 0.60
                and following.top - current.bottom <= typical_height * 0.08
            ):
                joined.append(RowBand(current.top, following.bottom))
                index += 2
                continue
        joined.append(current)
        index += 1
    candidates = joined

    heights = sorted(band.bottom - band.top for band in candidates)
    typical_height = heights[len(heights) // 2]
    minimum_height = max(2, round(typical_height * 0.45))
    return width, [
        band for band in candidates if band.bottom - band.top >= minimum_height
    ]


def _crop_pixels(
    pixels: Sequence[int], width: int, band: RowBand, left: int, right: int,
) -> list[int]:
    cropped: list[int] = []
    for y in range(band.top, band.bottom):
        cropped.extend(pixels[y * width + left : y * width + right])
    return cropped


def _adaptive_dark_foreground(
    gray: Sequence[int], width: int, height: int, *, radius: int = 8, offset: int = 10,
) -> list[int]:
    """Return dark text using each pixel's local background brightness."""
    stride = width + 1
    integral = [0] * (stride * (height + 1))
    for y in range(height):
        row_total = 0
        source_offset = y * width
        integral_offset = (y + 1) * stride
        previous_offset = y * stride
        for x in range(width):
            row_total += gray[source_offset + x]
            integral[integral_offset + x + 1] = (
                integral[previous_offset + x + 1] + row_total
            )

    binary = [0] * (width * height)
    for y in range(height):
        top = max(0, y - radius)
        bottom = min(height, y + radius + 1)
        for x in range(width):
            left = max(0, x - radius)
            right = min(width, x + radius + 1)
            total = (
                integral[bottom * stride + right]
                - integral[top * stride + right]
                - integral[bottom * stride + left]
                + integral[top * stride + left]
            )
            local_mean = total / ((right - left) * (bottom - top))
            if gray[y * width + x] <= local_mean - offset:
                binary[y * width + x] = 1
    return binary


def _clear_row_image_border(binary: list[int], width: int, height: int) -> None:
    border = max(2, round(height * 0.12))
    for y in range(height):
        for x in range(width):
            if y < border or y >= height - border or x >= width - border:
                binary[y * width + x] = 0


def mask_likely_reward_icons(binary: list[int], width: int, height: int) -> None:
    """Remove square icon components while preserving smaller text glyphs."""
    if width <= 0 or height <= 0:
        return
    tall_card = height > width * 0.12
    minimum_side = max(4, round(height * (0.25 if tall_card else 0.55)))
    maximum_side = max(minimum_side, round(height * 0.95))
    visited = bytearray(width * height)
    components: list[tuple[int, int, int, int]] = []
    for start in range(width * height):
        if not binary[start] or visited[start]:
            continue
        visited[start] = 1
        pending = deque([start])
        min_x = max_x = start % width
        min_y = max_y = start // width
        pixels = 0
        while pending:
            index = pending.popleft()
            pixels += 1
            x = index % width
            y = index // width
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
            for neighbor in (index - 1, index + 1, index - width, index + width):
                if neighbor < 0 or neighbor >= width * height or visited[neighbor]:
                    continue
                if abs(neighbor % width - x) > 1 or not binary[neighbor]:
                    continue
                visited[neighbor] = 1
                pending.append(neighbor)
        component_width = max_x - min_x + 1
        component_height = max_y - min_y + 1
        if not (
            minimum_side <= component_width <= maximum_side
            and minimum_side <= component_height <= maximum_side
            and 0.70 <= component_width / component_height <= 1.30
            and min_y < height * 0.65
            and pixels >= (component_width + component_height) * 0.6
        ):
            continue
        components.append((min_x, min_y, max_x, max_y))
    padding = max(1, round(height * 0.03))
    for min_x, min_y, max_x, max_y in components:
        for y in range(max(0, min_y - padding), min(height, max_y + padding + 1)):
            for x in range(max(0, min_x - padding), min(width, max_x + padding + 1)):
                binary[y * width + x] = 0


def _main_text_height(binary: Sequence[int], width: int, height: int) -> int:
    bands = detect_row_bands(
        binary, width, height,
        min_ink_ratio=0.01, max_blank_gap=1, min_height=3, padding=0,
    )
    return max((band.bottom - band.top for band in bands), default=max(1, height))


# --------------------------------------------------------------------------
# Qt image adapters
# --------------------------------------------------------------------------


def _packed_image_bytes(image: QImage, bytes_per_pixel: int) -> bytes:
    """Return tightly packed image bytes without per-pixel Qt calls."""
    width = image.width()
    height = image.height()
    packed_stride = width * bytes_per_pixel
    source_stride = image.bytesPerLine()
    source = bytes(image.constBits())
    if source_stride == packed_stride:
        return source
    return b"".join(
        source[offset : offset + packed_stride]
        for offset in range(0, source_stride * height, source_stride)
    )


def image_gray_channel(image: QImage) -> tuple[int, int, bytes]:
    """Return the image size and its luminance channel.

    The classic Rec.601 weights are computed here rather than delegated to
    ``Format_Grayscale8``: Qt's conversion uses different weights and shifts
    card bands that sit near the detection threshold.
    """
    if image.isNull():
        raise ValueError("The captured image could not be read.")
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height = image.width(), image.height()
    rgb = _packed_image_bytes(image, 3)
    gray = bytes(
        round(0.299 * red + 0.587 * green + 0.114 * blue)
        for red, green, blue in zip(rgb[0::3], rgb[1::3], rgb[2::3])
    )
    return width, height, gray


def detect_qimage_reward_cards(image: QImage) -> tuple[int, list[RowBand]]:
    """Detect card bands from an already-cropped panel-inner image."""
    if image.isNull():
        return 0, []
    width, height, gray = image_gray_channel(image)
    return detect_reward_cards(gray, width, height)


def _normalized_binary_image(
    binary: Sequence[int], width: int, height: int, *, target_text_height: int,
) -> QImage:
    """Scale a binarized row so its text height matches what the OCR expects."""
    text_height = _main_text_height(binary, width, height)
    margin = 12
    maximum_content_size = OCR_MAX_IMAGE_DIMENSION - margin * 2
    scale = max(0.1, min(
        12.0,
        target_text_height / max(1, text_height),
        maximum_content_size / max(1, width),
        maximum_content_size / max(1, height),
    ))
    source = QImage(
        bytes(0 if value else 255 for value in binary),
        width, height, width, QImage.Format.Format_Grayscale8,
    ).copy()
    output_width = max(1, round(width * scale))
    output_height = max(1, round(height * scale))
    scaled = source.scaled(
        output_width, output_height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    packed = _packed_image_bytes(scaled, 1)
    final_width = output_width + margin * 2
    final_height = output_height + margin * 2
    output = bytearray([255]) * (final_width * final_height)
    for y in range(output_height):
        source_offset = y * output_width
        target_offset = (y + margin) * final_width + margin
        output[target_offset : target_offset + output_width] = packed[
            source_offset : source_offset + output_width
        ]
    return QImage(
        bytes(output), final_width, final_height, final_width,
        QImage.Format.Format_Grayscale8,
    ).copy()


def prepare_row_image(
    gray: Sequence[int],
    width: int,
    band: RowBand,
    text_left: int,
    text_right: int,
    *,
    threshold_mode: str = "otsu",
    target_text_height: int = OCR_TARGET_TEXT_HEIGHT,
    mask_icons: bool = False,
) -> QImage:
    """Binarize, trim and rescale one reward row into an OCR input image."""
    crop_gray = _crop_pixels(gray, width, band, text_left, text_right)
    crop_width = text_right - text_left
    crop_height = band.bottom - band.top
    if threshold_mode == "otsu":
        threshold = otsu_threshold(crop_gray)
        crop = [1 if value <= threshold else 0 for value in crop_gray]
    elif threshold_mode == "adaptive":
        crop = _adaptive_dark_foreground(crop_gray, crop_width, crop_height)
    else:
        raise ValueError(f"Unsupported OCR binarization mode: {threshold_mode}")
    _clear_row_image_border(crop, crop_width, crop_height)
    if mask_icons:
        mask_likely_reward_icons(crop, crop_width, crop_height)
    active_columns = [
        x for x in range(crop_width)
        if any(crop[y * crop_width + x] for y in range(crop_height))
    ]
    if active_columns:
        margin = max(2, round(crop_height * 0.12))
        trim_left = max(0, active_columns[0] - margin)
        trim_right = min(crop_width, active_columns[-1] + margin + 1)
        crop = _crop_pixels(
            crop, crop_width, RowBand(0, crop_height), trim_left, trim_right,
        )
        crop_width = trim_right - trim_left
    return _normalized_binary_image(
        crop, crop_width, crop_height, target_text_height=target_text_height,
    )


def _image_bytes(image: QImage, image_format: str = "BMP") -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise RuntimeError("Could not open memory for the OCR image.")
    try:
        if not image.save(buffer, image_format):
            raise RuntimeError("Could not encode the OCR image in memory.")
    finally:
        buffer.close()
    return bytes(data)


def prepare_qimage_rows(image: QImage) -> PreparedOcrFrame:
    """Prepare Windows OCR row images without writing temporary files."""
    width, height, gray = image_gray_channel(image)
    panel_width, bands = detect_reward_cards(gray, width, height)
    images = tuple(
        _image_bytes(prepare_row_image(gray, width, band, 0, panel_width))
        for band in bands
    )
    return PreparedOcrFrame(width, height, panel_width, tuple(bands), images, gray)


def prepare_retry_row_images(
    frame: PreparedOcrFrame, row_indices: Sequence[int],
) -> dict[int, tuple[bytes, bytes, bytes]]:
    """Build alternate OCR inputs only for rows the primary pass could not read."""
    if not frame.gray:
        raise ValueError("The frame carries no source pixels for a retry pass.")
    retries: dict[int, tuple[bytes, bytes, bytes]] = {}
    for index in dict.fromkeys(row_indices):
        if index < 0 or index >= len(frame.bands):
            raise IndexError(f"Reward row index is out of range: {index}")
        band = frame.bands[index]
        variants = (
            prepare_row_image(
                frame.gray, frame.width, band, 0, frame.panel_width,
                threshold_mode="adaptive",
            ),
            prepare_row_image(
                frame.gray, frame.width, band, 0, frame.panel_width,
                target_text_height=OCR_RETRY_LARGE_TEXT_HEIGHT,
            ),
            prepare_row_image(
                frame.gray, frame.width, band, 0, frame.panel_width,
                threshold_mode="adaptive", mask_icons=True,
            ),
        )
        retries[index] = tuple(_image_bytes(variant) for variant in variants)
    return retries


# --------------------------------------------------------------------------
# Windows OCR helper process
# --------------------------------------------------------------------------


def find_ocr_helper(configured_path: str | None = None) -> Path:
    """Locate the built C# helper.

    Resolution order: explicit configuration, then the ``EXPEDITION_OCR_HELPER``
    environment variable, then the self-contained helper the packaged build
    ships in ``ocr-helper/``, then the newest ``dotnet build`` output under
    ``tools/ExpeditionWindowsOcr/bin/Release``.

    The bundled helper is checked before the development build so an installed
    copy never depends on a .NET runtime, and never picks up a stale build left
    behind by a checkout that happens to sit next to it.
    """
    for candidate in (configured_path, os.environ.get(HELPER_ENV_VAR)):
        if candidate:
            helper = Path(candidate)
            if helper.is_file():
                return helper
            raise RuntimeError(f"Configured Windows OCR helper not found: {helper}")

    bundled = resource_path(BUNDLED_HELPER_DIR, f"{HELPER_NAME}.exe")
    if bundled.is_file():
        return bundled

    build_root = SOURCE_ROOT / "tools" / HELPER_NAME / "bin" / "Release"
    for pattern in (f"**/{HELPER_NAME}.exe", f"**/{HELPER_NAME}.dll"):
        builds = sorted(
            build_root.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True,
        )
        if builds:
            return builds[0]
    raise RuntimeError(
        "The Windows OCR helper is not built. Run "
        "scripts\\build_ocr_helper.ps1 (requires the .NET 8 SDK)."
    )


def ocr_helper_command(helper: Path) -> list[str]:
    """Return the argv prefix that runs the helper, via dotnet for a .dll build."""
    if helper.suffix.casefold() == ".exe":
        return [str(helper)]
    dotnet = shutil.which("dotnet")
    if dotnet is None:
        raise RuntimeError("dotnet was not found. Install the .NET 8 SDK.")
    return [dotnet, str(helper)]


def missing_language_error(language: str) -> RuntimeError:
    return RuntimeError(
        f"Windows has no OCR language pack for {language}. Add it under "
        "Settings > Time & language > Language & region > (language) > "
        "Language options > Optional features > Optical character recognition."
    )


def ocr_language_available(
    language: str = DEFAULT_OCR_LANGUAGE, *, helper_path: str | None = None,
) -> bool:
    """Return whether Windows can create an OCR engine for ``language``."""
    if sys.platform != "win32":
        return False
    helper = find_ocr_helper(helper_path)
    result = subprocess.run(
        [*ocr_helper_command(helper), "--check", language],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    return result.returncode == 0


class WindowsOcrServer:
    """Long-lived Windows OCR helper driven by an in-memory request protocol."""

    def __init__(
        self,
        language: str = DEFAULT_OCR_LANGUAGE,
        *,
        helper_path: str | None = None,
        startup_timeout: float = 15.0,
        request_timeout: float = 45.0,
    ):
        self.language = language
        self.helper_path = helper_path
        self.startup_timeout = startup_timeout
        self.request_timeout = request_timeout
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._responses: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._next_id = 0

    def start(self) -> None:
        with self._lock:
            try:
                self._ensure_started()
            except Exception:
                self._stop_process()
                raise

    def recognize(self, images: Sequence[bytes]) -> list[str]:
        """Recognize a batch of images, restarting a dead helper exactly once."""
        if not images:
            return []
        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    return self._recognize_once(images)
                except Exception as exc:  # noqa: BLE001 - restart owned helper once
                    last_error = exc
                    self._stop_process()
                    if attempt:
                        break
            raise RuntimeError(
                str(last_error) if last_error else "Windows OCR failed."
            )

    def close(self) -> None:
        with self._lock:
            self._stop_process(graceful=True)

    def _ensure_started(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows OCR is only available on Windows.")
        if self._process is not None and self._process.poll() is None:
            return
        if self._process is not None:
            self._stop_process()
        helper = find_ocr_helper(self.helper_path)
        self._responses = queue.Queue()
        self._stderr = []
        self._process = subprocess.Popen(
            [*ocr_helper_command(helper), "--server", self.language],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(
            target=self._read_stdout, args=(self._process, self._responses), daemon=True,
        ).start()
        threading.Thread(
            target=self._read_stderr, args=(self._process, self._stderr), daemon=True,
        ).start()
        ready_line = self._wait_response(self.startup_timeout)
        try:
            ready = json.loads(ready_line)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Invalid startup reply from the OCR helper.") from exc
        if not isinstance(ready, dict) or ready.get("ready") is not True:
            raise RuntimeError(
                str(ready.get("error") or "The Windows OCR helper failed to start.")
            )

    def _recognize_once(self, images: Sequence[bytes]) -> list[str]:
        self._ensure_started()
        process = self._process
        if process is None or process.stdin is None:
            raise RuntimeError("Cannot reach the Windows OCR helper.")
        self._next_id += 1
        request_id = self._next_id
        request = {
            "Id": request_id,
            "Images": [base64.b64encode(image).decode("ascii") for image in images],
        }
        process.stdin.write(json.dumps(request, separators=(",", ":")) + "\n")
        process.stdin.flush()
        try:
            response = json.loads(self._wait_response(self.request_timeout))
        except json.JSONDecodeError as exc:
            raise RuntimeError("Invalid reply from the OCR helper.") from exc
        if not isinstance(response, dict):
            raise RuntimeError(  # noqa: TRY004 - malformed process protocol
                "Invalid reply from the OCR helper."
            )
        if response.get("error"):
            raise RuntimeError(str(response["error"]))
        texts = response.get("texts")
        if response.get("id") != request_id or not isinstance(texts, list):
            raise RuntimeError("The OCR helper replied out of order.")
        if len(texts) != len(images):
            raise RuntimeError("The OCR helper returned an incomplete batch.")
        return [str(value) for value in texts]

    def _wait_response(self, timeout: float) -> str:
        try:
            line = self._responses.get(timeout=timeout)
        except queue.Empty as exc:
            raise RuntimeError("The Windows OCR helper did not answer in time.") from exc
        if line is None:
            process = self._process
            if process is not None and getattr(
                process, "returncode", None,
            ) == LANGUAGE_MISSING_EXIT_CODE:
                raise missing_language_error(self.language)
            details = " ".join(self._stderr).strip()
            raise RuntimeError(details or "The Windows OCR helper exited.")
        return line

    @staticmethod
    def _read_stdout(process, responses: queue.Queue[str | None]) -> None:
        if process.stdout is not None:
            for line in process.stdout:
                responses.put(line.strip())
        responses.put(None)

    @staticmethod
    def _read_stderr(process, stderr: list[str]) -> None:
        if process.stderr is not None:
            for line in process.stderr:
                stderr.append(line.strip())

    def _stop_process(self, *, graceful: bool = False) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.poll() is None and graceful and process.stdin is not None:
            try:
                process.stdin.write('{"Command":"shutdown"}\n')
                process.stdin.flush()
                process.wait(timeout=2)
            except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
