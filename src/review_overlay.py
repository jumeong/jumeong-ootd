import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from threading import local
import time

import cv2
import numpy as np

from ootd_media import decode_image
from review_gallery import PAGE_SIZE, page_name, sort_and_write


GARMENTS = re.compile(r"\b(cardigan|knit|pants|trouser|jacket|blazer|shirt|coat|denim|sweater|vest|tee)\w*\b")


def outfit_label(lines):
    words = " ".join(line.lower() for line in lines)
    compact = re.sub(r"[^a-z0-9]", "", words)
    product = bool(re.search(r"halo.{0,10}raccoon.{0,10}cardigan", compact))
    if product and "eclipse" in compact:
        return 3, "제품명·Eclipse 표기"
    other_color = re.search(r"\b(charcoal|ringtail)\b", words)
    if product and other_color:
        return -1, f"다른 색상 {other_color[0].title()} 표기"
    if product:
        return 2, "제품명 표기"
    garment_lines = [line for line in lines if GARMENTS.search(line.lower())]
    if garment_lines and re.search(r"outfit|item\s*[:.]|mylibrary", words):
        return 1, "착장 정보 표기"
    return 0, ""


def read_overlay(engine, path):
    frame = decode_image(path.read_bytes())
    if frame is None:
        return None
    # Small text on the source frame is easier to read after scaling the preview.
    if max(frame.shape[:2]) < 1000:
        scale = 1000 / max(frame.shape[:2])
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    result, _ = engine(frame, use_cls=False)
    lines = [line[1] for line in result or [] if float(line[2]) >= 0.50]
    priority, label = outfit_label(lines)
    return priority, label


def create_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1,
                    det_limit_side_len=1000, det_limit_type="max")


def overlay_layout(path):
    frame = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if frame is None:
        return 0
    height, width = frame.shape
    # Outfit cards commonly use several short, closely aligned, high-contrast lines.
    detail = cv2.morphologyEx(frame, cv2.MORPH_TOPHAT, np.ones((5, 5), np.uint8))
    mask = ((detail > 28) & (frame > 154)).astype(np.uint8)
    mask[:round(height * .1)] = 0
    mask[round(height * .89):] = 0
    mask[round(height * .68):, round(width * .24):round(width * .76)] = 0
    merged = cv2.dilate(mask, np.ones((2, 6), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(merged)
    lines = [(int(x), int(y), int(w)) for x, y, w, h, area in components[1:]
             if 3 <= h <= 16 and 16 <= w <= width * .43 and area > 25]
    return max((sum(abs(x - other_x) < 13 and 5 <= abs(y - other_y) <= 40
                    for other_x, other_y, _ in lines) for x, y, _ in lines), default=0)


def main():
    parser = argparse.ArgumentParser(description="검수 후보의 영상 화면에서 착장 표기를 찾아 우선 정렬합니다.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--follow", action="store_true", help="새 후보가 생성되는 동안 순차적으로 처리")
    parser.add_argument("--jobs", type=int, default=2, help="화면 글씨 인식 병렬 작업 수")
    parser.add_argument("--shortlist", type=int, help="텍스트 배치가 비슷한 상위 N장만 OCR로 확인")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs는 1 이상이어야 합니다.")
    if args.shortlist is not None and (args.shortlist < 1 or args.follow):
        parser.error("--shortlist는 완료된 갤러리에 1 이상의 값으로 지정하세요.")

    cv2.setNumThreads(1)

    folder = args.folder
    manifest = folder / "matches.json"
    checkpoint = folder / "scan-progress.json"
    overlay_file = folder / "overlay-progress.json"
    seen = json.loads(overlay_file.read_text(encoding="utf-8")) if overlay_file.is_file() else {}
    engines = local()

    def recognize(relative):
        if not hasattr(engines, "ocr"):
            engines.ocr = create_engine()
        return read_overlay(engines.ocr, folder / relative) or (0, "")

    def read_rows(pool, rows):
        paths = [row["image"] for row in rows if row["image"] not in seen]
        for start in range(0, len(paths), 32):
            batch = paths[start:start + 32]
            seen.update(zip(batch, pool.map(recognize, batch)))
            temporary = overlay_file.with_suffix(".tmp")
            temporary.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
            temporary.replace(overlay_file)
            print(f"화면 글씨 확인 · {len(seen)}장", flush=True)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        while True:
            if manifest.is_file():
                try:
                    report = json.loads(manifest.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    if not args.follow:
                        raise
                    time.sleep(1)
                    continue
                pages = max(1, (len(report["matches"]) + PAGE_SIZE - 1) // PAGE_SIZE)
                if args.follow and not (folder / page_name(pages)).exists():
                    time.sleep(1)
                    continue
                rows = report["matches"]
                if args.shortlist is not None:
                    relative = [row["image"] for row in rows]
                    weights = dict(zip(relative, pool.map(overlay_layout, (folder / name for name in relative))))
                    rows = sorted(rows, key=lambda row: (weights[row["image"]], row["score"]), reverse=True)
                    rows = rows[:args.shortlist]
                read_rows(pool, rows)
                for row in report["matches"]:
                    row["overlay_priority"], row["overlay_label"] = seen.get(row["image"], (0, ""))
                report["ocr_reviewed"] = sum(row["image"] in seen for row in report["matches"])
                sort_and_write(folder, report)
                marked = sum(row["overlay_priority"] > 0 for row in report["matches"])
                print(f"화면 글씨를 확인한 후보 {report['ocr_reviewed']}장 · 착장 표기가 읽힌 후보 {marked}장", flush=True)
                return
            if not args.follow:
                raise FileNotFoundError(manifest)
            if checkpoint.is_file():
                state = json.loads(checkpoint.read_text(encoding="utf-8"))
                read_rows(pool, [row for video in state["scanned"].values() for row in video.get("previews", ())])
            time.sleep(2)


if __name__ == "__main__":
    main()
