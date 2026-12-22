import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime
from html import escape
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

import av
import cv2

from ootd_media import (
    MediaAccessLimited, VIDEO_ID, channel_ids, decode_image, download_video, product_images, sampled_frames,
    save_frame, video_url,
)


def positive(value):
    number = float(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("0보다 큰 수를 입력하세요.")
    return number


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1 이상의 정수를 입력하세요.")
    return number


def video_id(value):
    if not VIDEO_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("11자리 YouTube 영상 ID를 입력하세요.")
    return value


def local_source(value):
    identifier, separator, filename = value.partition("=")
    if not separator or not Path(filename).is_file():
        raise argparse.ArgumentTypeError("ID=파일경로 형식으로 존재하는 영상 파일을 지정하세요.")
    return video_id(identifier), Path(filename)


def review_time(value):
    identifier, separator, seconds = value.partition("=")
    if not separator:
        raise argparse.ArgumentTypeError("영상ID=초 형식으로 입력하세요.")
    timestamp = float(seconds)
    if not 0 <= timestamp < float("inf"):
        raise argparse.ArgumentTypeError("0초 이상의 영상 시각을 입력하세요.")
    return video_id(identifier), timestamp


def settings():
    parser = argparse.ArgumentParser(description="상품 사진과 채널 영상의 상의 프레임을 비교합니다.")
    parser.add_argument("product_url")
    parser.add_argument("--video", action="append", type=video_id, default=[], help="지정한 영상 ID만 검색합니다. 반복 가능")
    parser.add_argument("--local", action="append", type=local_source, default=[], help="ID=파일경로로 보유 영상 지정. 반복 가능")
    parser.add_argument("--reference", action="append", type=Path, default=[], help="상품 페이지 사진 대신 지정한 이미지 사용. 반복 가능")
    parser.add_argument("--confirmed-reference", action="append", type=Path, default=[], help="상품 사진에 추가할 확인된 착장 이미지. 반복 가능")
    parser.add_argument("--limit", type=positive_int, help="일반 영상과 쇼츠에서 각각 최신 N편만 검사")
    parser.add_argument("--interval", type=positive, default=2.0, help="1차 검색 프레임 간격(초), 기본 2")
    parser.add_argument("--min-score", type=float, default=0.58, help="후보로 저장할 시각 유사도, 기본 0.58")
    parser.add_argument("--max-results", type=positive_int, default=20)
    parser.add_argument("--per-video", type=positive_int, default=4)
    parser.add_argument("--reference-count", type=positive_int, default=10)
    parser.add_argument("--cache", type=Path, default=Path(".cache"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--jobs", type=positive_int, default=1, help="동시에 분석할 영상 개수")
    parser.add_argument("--device", choices=("cpu", "intel-gpu"), default="cpu", help="프레임 분석에 사용할 장치")
    parser.add_argument("--resume", action="store_true", help="같은 출력 폴더에 저장된 영상별 분석을 재사용")
    parser.add_argument("--review", action="store_true", help="개수 제한 없이 번호가 붙은 검수용 미리보기 생성")
    parser.add_argument("--review-cap", type=positive_int, help="검수용 미리보기에서 영상당 최대 후보 수")
    parser.add_argument("--review-at", action="append", type=review_time, default=[], help="검수용으로 추가 확인할 영상ID=초")
    args = parser.parse_args()
    if not 0 <= args.min_score <= 1:
        parser.error("--min-score는 0부터 1 사이여야 합니다.")
    if args.resume and not args.output:
        parser.error("--resume에는 이전 --output 폴더를 지정해야 합니다.")
    if (args.review_at or args.review_cap) and not args.review:
        parser.error("--review-at과 --review-cap에는 --review를 함께 지정하세요.")
    return args


def load_images(paths):
    images = []
    for path in paths:
        image = decode_image(path.read_bytes())
        if image is None or min(image.shape[:2]) < 36:
            raise ValueError(f"비교할 사진을 읽을 수 없거나 크기가 너무 작습니다: {path}")
        images.append(image)
    return images


def save_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for attempt in range(12):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 11:
                raise
            time.sleep(0.05 * (attempt + 1))


def scan(matcher, path, interval, minimum, per_video, requested=(), review=False):
    sampled = 0

    def frames_with_count():
        nonlocal sampled
        for frame in sampled_frames(path, interval):
            sampled += 1
            yield frame

    matches = list(matcher.matches(frames_with_count()))
    scores = {}
    for hit in matches:
        scores[hit.time] = max(hit.score, scores.get(hit.time, hit.score))
    evidence = {"frames": sampled, "frame_scores": sorted(scores.items()), "interval": interval, "path": str(path.resolve())}
    selected = []
    distance = max(5, 2 * interval)
    best = max((match.score for match in matches), default=None)
    visible = len({match.time for match in matches})
    if review:
        for timestamp in requested:
            frames = sampled_frames(path, .25, max(0, timestamp - .5), timestamp + .6)
            nearby = [hit for hit in matcher.matches(frames) if hit.score >= minimum]
            if nearby:
                selected.append(max(nearby, key=lambda hit: hit.score))
        requested_times = {hit.time for hit in selected}
    for hit in sorted(matches, key=lambda hit: hit.score, reverse=True):
        if hit.score < minimum:
            break
        if any(abs(hit.time - earlier.time) < distance for earlier in selected):
            continue
        selected.append(hit)
        if per_video is not None and len(selected) >= per_video:
            break

    if review:
        return selected, best, visible, requested_times, evidence

    refined = []
    for hit in selected:
        span = min(interval / 2, 1.5)
        frames = sampled_frames(path, 0.25, max(0, hit.time - span), hit.time + span)
        nearby = [candidate for candidate in matcher.matches(frames) if candidate.score >= minimum]
        refined.append(max([hit, *nearby], key=lambda item: item.score + 0.025 * item.sharpness))
    return refined, best, visible, set(), evidence


def save_review_previews(source, folder, identifier, hits, requested, interval):
    previews = folder / "previews"
    previews.mkdir(exist_ok=True)
    remaining = {round(hit.time, 3): hit for hit in hits}
    rows = []

    def save(timestamp, image):
        hit = remaining.pop(round(timestamp, 3), None)
        if hit is None:
            return
        filename = f"{identifier}-{round(hit.time * 1000):08d}.jpg"
        encoded, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not encoded:
            raise ValueError(f"미리보기 저장 실패: {filename}")
        (previews / filename).write_bytes(jpg.tobytes())
        rows.append({"image": f"previews/{filename}", "video_id": identifier,
                     "seconds": round(hit.time, 3), "width": image.shape[1], "height": image.shape[0],
                     "score": round(hit.score, 4), "requested": hit.time in requested,
                     "url": f"{video_url(identifier)}&t={int(hit.time)}s"})

    if not remaining:
        return rows
    for timestamp, image in sampled_frames(source, interval, end=max(remaining) + 0.002):
        save(timestamp, image)
        if not remaining:
            break
    for seconds in list(remaining):
        for timestamp, image in sampled_frames(source, .001, max(0, seconds - .04), seconds + .04):
            save(timestamp, image)
    if remaining:
        raise ValueError(f"미리보기 프레임 {len(remaining)}개를 다시 읽지 못했습니다.")
    return rows


def write_report(folder, report):
    save_json(folder / "matches.json", report)
    cards = []
    for number, item in enumerate(report["matches"], 1):
        filename = escape(item["image"])
        cards.append(
            f'<article><a href="{filename}"><img src="{filename}" loading="lazy" alt="영상 착장 후보"></a>'
            f'<p><strong>#{number:04d}</strong> · <a href="{escape(item["url"])}">YouTube · {item["seconds"]:.2f}초</a><br>'
            f'{item["width"]} × {item["height"]} · 유사도 {item["score"]:.3f}</p></article>'
        )
    content = "".join(cards) or "<p>저장된 후보 장면이 없습니다.</p>"
    page = f'''<!DOCTYPE html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>마이라이브러리 착장 후보</title>
    <style>
    body{{font:16px system-ui,sans-serif;margin:32px auto;padding:0 16px;max-width:1150px;background:#f7f6f3;color:#201f1d}}
    main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px}}
    img{{width:100%;height:360px;object-fit:contain;background:#e9e7e3}} p{{line-height:1.6}}
    </style>
    <h1>마이라이브러리 착장 후보</h1>
    <p><a href="{escape(report['product_url'])}">상품 페이지</a> · 분석한 영상 {len(report['scanned'])}편
    · 후보 {len(cards)}장 · 오류 {len(report['errors'])}건 · <a href="matches.json">상세 결과</a></p>
    <main>{content}</main></html>'''
    (folder / "index.html").write_text(page, encoding="utf-8")


def main():
    args = settings()
    if urlsplit(args.product_url).scheme not in {"http", "https"} or urlsplit(args.product_url).hostname not in {"mylibrary.kr", "www.mylibrary.kr"}:
        raise ValueError("마이라이브러리 상품 URL을 입력하세요.")
    local = dict(args.local)
    if args.video or local:
        ids = list(dict.fromkeys([*args.video, *local]))
        errors = []
    else:
        ids, errors = channel_ids(args.limit)
    if not ids:
        raise RuntimeError(f"검색할 영상을 가져오지 못했습니다. {errors}")

    product = urlsplit(args.product_url).path.split("/")[2:3]
    slug = re.sub(r"[^a-zA-Z0-9_-]", "-", product[0]) if product else "product"
    folder = args.output or (Path("results") / slug / datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    if folder.exists() and any(folder.iterdir()) and not args.resume:
        raise ValueError(f"출력 폴더가 비어 있지 않습니다: {folder}")
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint = folder / "scan-progress.json"
    configuration = {
        "product_url": args.product_url, "interval": args.interval, "min_score": args.min_score,
        "per_video": args.per_video, "reference_count": args.reference_count,
        "references": [str(path.resolve()) for path in args.reference],
        "confirmed": [str(path.resolve()) for path in args.confirmed_reference],
        "local": {key: str(path.resolve()) for key, path in local.items()},
    }
    if args.review:
        configuration.update(review=True, review_at=[list(pair) for pair in args.review_at])
        if args.review_cap:
            configuration["review_cap"] = args.review_cap
    if args.resume:
        state = json.loads(checkpoint.read_text(encoding="utf-8"))
        if state["configuration"] != configuration:
            raise ValueError("이전 실행과 동일한 상품, 기준 사진, 검색 간격과 점수 조건을 지정하세요.")
    else:
        state = {"configuration": configuration, "scanned": {}, "errors": {}}
    state["video_ids"] = ids
    save_json(checkpoint, state)

    references = load_images(args.reference) if args.reference else product_images(args.product_url, args.reference_count)
    confirmed = load_images(args.confirmed_reference)
    print(f"비교 사진 {len(references) + len(confirmed)}장 · 검색 영상 {len(ids)}편", flush=True)
    # Keep model download and initialization out of --help and source selection.
    from ootd_vision import GarmentMatcher, Match
    matcher = GarmentMatcher(references, args.cache, confirmed, args.device)
    report = {
        "product_url": args.product_url, "reference_count": len(references), "confirmed_reference_count": len(confirmed),
        "scan_interval": args.interval, "min_score": args.min_score,
        "scanned": [], "matches": [], "errors": errors,
    }
    recoverable = (OSError, RuntimeError, ValueError, av.error.FFmpegError)
    review_times = {}
    for identifier, seconds in args.review_at:
        review_times.setdefault(identifier, []).append(seconds)

    def analyze(identifier):
        source = local.get(identifier) or download_video(identifier, args.cache)
        hits, best, visible, requested, evidence = scan(
            matcher, source, args.interval, args.min_score,
            args.review_cap if args.review else args.per_video, review_times.get(identifier, ()), args.review,
        )
        row = {"video_id": identifier, "upper_body_frames": visible, "best_score": best,
               "candidates": [asdict(hit) for hit in hits], "audit": evidence}
        if args.review:
            row["previews"] = save_review_previews(source, folder, identifier, hits, requested, args.interval)
        return row

    pending = [identifier for identifier in ids if identifier not in state["scanned"]]
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {executor.submit(analyze, identifier): identifier for identifier in pending}
        for index, future in enumerate(as_completed(futures), len(ids) - len(pending) + 1):
            identifier = futures[future]
            try:
                row = future.result()
                state["scanned"][identifier] = row
                state["errors"].pop(identifier, None)
                print(f"[{index}/{len(ids)}] 분석 완료 · {identifier} · 후보 {len(row['candidates'])}개", flush=True)
            except recoverable as error:
                state["errors"][identifier] = str(error)
                print(f"[{index}/{len(ids)}] 분석 실패 · {identifier} · {error}", file=sys.stderr, flush=True)
                if isinstance(error, MediaAccessLimited):
                    save_json(checkpoint, state)
                    for pending_future in futures:
                        pending_future.cancel()
                    break
            save_json(checkpoint, state)

    audit_folder = folder / "review-audit"
    audit_folder.mkdir(exist_ok=True)
    save_json(audit_folder / "scope.json", {"youtube": {identifier: {"url": video_url(identifier)} for identifier in ids}})
    audit_rows = {}
    for identifier in ids:
        row = state["scanned"].get(identifier)
        if row:
            audit_rows[identifier] = row.get("audit", {
                "frames": row["upper_body_frames"], "interval": args.interval,
                "picks": [[hit["time"], hit["score"]] for hit in row["candidates"]],
            })
        elif identifier in state["errors"]:
            audit_rows[identifier] = {"error": state["errors"][identifier]}
    save_json(audit_folder / "vision.json", audit_rows)

    candidates = []
    for identifier in ids:
        if identifier in state["errors"]:
            errors.append({"source": video_url(identifier), "error": state["errors"][identifier]})
        if identifier in state["scanned"]:
            row = state["scanned"][identifier]
            report["scanned"].append({key: value for key, value in row.items() if key not in {"candidates", "previews", "audit"}})
            if args.review:
                report["matches"].extend(row["previews"])
                continue
            candidates.extend((Match(**hit), identifier) for hit in row["candidates"])

    if args.review:
        from review_gallery import sort_and_write
        sort_and_write(folder, report)
        print(f"검수 후보 {len(report['matches'])}장 · {folder.resolve() / 'index.html'}", flush=True)
        return 1 if errors else 0

    sources = local.copy()
    unavailable = set()
    for hit, identifier in sorted(candidates, key=lambda item: item[0].score, reverse=True):
        if len(report["matches"]) >= args.max_results:
            break
        if identifier in unavailable:
            continue
        try:
            if identifier not in sources:
                try:
                    print(f"원본 화질 영상 확인 중 · {identifier}", flush=True)
                    sources[identifier] = download_video(identifier, args.cache, native=True)
                except recoverable:
                    unavailable.add(identifier)
                    raise
            filename = f"{identifier}-{round(hit.time * 1000):08d}.png"
            actual, width, height = save_frame(sources[identifier], hit.time, folder / filename)
        except recoverable as error:
            errors.append({"source": video_url(identifier), "seconds": hit.time, "error": str(error)})
            print(f"원본 프레임 저장 실패 · {identifier} · {error}", file=sys.stderr)
            continue
        report["matches"].append({
            "image": filename, "video_id": identifier, "seconds": round(actual, 3),
            "width": width, "height": height, "score": round(hit.score, 4),
            "url": f"{video_url(identifier)}&t={max(0, int(actual))}s",
        })

    write_report(folder, report)
    print(f"후보 {len(report['matches'])}장 · {folder.resolve() / 'index.html'}", flush=True)
    return 1 if errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as failure:
        print(f"실행 실패 · {failure}", file=sys.stderr)
        sys.exit(1)
