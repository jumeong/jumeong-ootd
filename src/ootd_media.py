from contextlib import closing, contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

import av
from bs4 import BeautifulSoup
import cv2
import numpy as np


CHANNEL = "https://www.youtube.com/@mylibrary_seoul"
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}


class MediaAccessLimited(RuntimeError):
    pass


def fetch(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def decode_image(data):
    return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)


def product_images(url, maximum):
    if urlsplit(url).hostname not in {"mylibrary.kr", "www.mylibrary.kr"}:
        raise ValueError("마이라이브러리 상품 URL을 입력하세요.")
    page = BeautifulSoup(fetch(url), "html.parser")
    candidates = []
    main_image = page.select_one('meta[property="og:image"]')
    if main_image and main_image.get("content"):
        candidates.append(main_image["content"])
    for selector in (
        ".xans-product-addimage img, .xans-product-image img",
        'img[src*="/web/product/big/"], img[src*="/web/product/extra/"]',
        '#prdDetail img, img[src*="/web/product/small/"]',
    ):
        for image in page.select(selector):
            source = image.get("data-src") or image.get("ec-data-src") or image.get("src")
            if source:
                candidates.append(source)

    images = []
    seen = set()
    for source in candidates:
        image_url = urljoin(url, source)
        if urlsplit(image_url).scheme not in {"http", "https"} or image_url in seen:
            continue
        seen.add(image_url)
        try:
            image = decode_image(fetch(image_url))
        except OSError as error:
            print(f"상품 이미지 건너뜀: {error}", file=sys.stderr)
            continue
        if image is not None and min(image.shape[:2]) >= 180:
            images.append(image)
        if len(images) >= maximum:
            break
    if not images:
        raise ValueError("상품 페이지에서 비교할 이미지를 찾지 못했습니다. --reference로 사진을 지정할 수 있습니다.")
    return images


def run_ytdlp(arguments, timeout=None):
    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--encoding", "utf-8",
        "--socket-timeout", "20", "--extractor-retries", "2", "--retries", "2",
    ]
    request_delay = os.environ.get("OOTD_YTDLP_REQUEST_DELAY")
    if request_delay:
        command.extend(["--sleep-requests", request_delay])
    if shutil.which("node"):
        command.extend(["--js-runtimes", "node"])
    try:
        result = subprocess.run(
            [*command, *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"yt-dlp 작업이 {timeout}초 제한을 넘었습니다.") from error
    if result.returncode:
        diagnostics = result.stderr.casefold()
        if "http error 429" in diagnostics or "sign in to confirm you" in diagnostics:
            raise MediaAccessLimited("YouTube에서 영상 데이터 요청을 제한했습니다.")
        if result.stderr:
            print(result.stderr.strip(), file=sys.stderr)
        raise RuntimeError(f"yt-dlp 종료 코드 {result.returncode}")
    return result.stdout.splitlines()


def channel_ids(limit):
    ids = {}
    failures = []
    for section in ("videos", "shorts"):
        options = ["--flat-playlist", "--print", "%(id)s"]
        if limit:
            options.extend(["--playlist-end", str(limit)])
        try:
            for video_id in run_ytdlp([*options, f"{CHANNEL}/{section}"]):
                if VIDEO_ID.fullmatch(video_id):
                    ids.setdefault(video_id, None)
        except RuntimeError as error:
            failures.append({"source": f"{CHANNEL}/{section}", "error": str(error)})
    return list(ids), failures


def video_url(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


def download_video(video_id, cache, native=False):
    folder = (cache / ("native" if native else "scan")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    for existing in folder.glob(f"{video_id}.*"):
        if existing.suffix in VIDEO_EXTENSIONS and existing.is_file():
            return existing
    formats = (
        "bestvideo/best"
        if native else
        "bestvideo[height<=480][protocol=https]/best[height<=480][protocol=https]/worstvideo/worst"
    )
    with TemporaryDirectory(prefix=f".{video_id}-", dir=folder) as staging:
        paths = run_ytdlp([
            "--no-playlist", "--no-simulate", "--no-progress", "--format", formats,
            "--output", str(Path(staging) / "%(id)s.%(ext)s"), "--print", "after_move:filepath",
            "--http-chunk-size", "10M",
            video_url(video_id),
        ], timeout=600 if native else 240)
        if not paths or not Path(paths[-1]).is_file():
            raise RuntimeError("yt-dlp가 영상 파일을 저장하지 못했습니다.")
        downloaded = Path(paths[-1])
        destination = folder / downloaded.name
        try:
            downloaded.replace(destination)
        except PermissionError:
            if not destination.is_file():
                raise
        return destination


@contextmanager
def open_video(path):
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(f"영상 스트림이 없습니다: {path}")
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        yield container, stream


def frame_image(frame, max_edge=None):
    scale = min(1, max_edge / max(frame.width, frame.height)) if max_edge else 1
    if scale == 1:
        return frame.to_ndarray(format="bgr24")
    return frame.reformat(
        width=round(frame.width * scale), height=round(frame.height * scale), format="bgr24"
    ).to_ndarray()


def sampled_frames(path, interval, start=0, end=None, max_edge=768):
    with open_video(path) as (container, stream):
        origin = stream.start_time or 0
        if start:
            container.seek(origin + int(start / stream.time_base), stream=stream)
        next_time = start
        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            timestamp = float((frame.pts - origin) * stream.time_base)
            if end is not None and timestamp > end:
                break
            if timestamp + 0.001 < next_time:
                continue
            yield timestamp, frame_image(frame, max_edge)
            next_time = start + (int((timestamp - start + 0.001) / interval) + 1) * interval


def save_frame(path, timestamp, output):
    # Decode immediately around the requested presentation timestamp, at native size.
    start = max(0, timestamp - 0.15)
    frames = sampled_frames(path, 0.001, start, timestamp + 0.15, max_edge=None)
    nearest_distance = float("inf")
    selected = None
    with closing(frames):
        for actual_time, image in frames:
            distance = abs(actual_time - timestamp)
            if distance >= nearest_distance:
                break
            nearest_distance = distance
            selected = actual_time, image
    if selected is None:
        raise ValueError(f"{timestamp:.3f}초 근처의 프레임을 찾지 못했습니다.")
    actual_time, image = selected
    encoded, png = cv2.imencode(".png", image)
    if not encoded:
        raise ValueError("PNG 인코딩에 실패했습니다.")
    output.write_bytes(png.tobytes())
    return actual_time, image.shape[1], image.shape[0]
