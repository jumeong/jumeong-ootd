"""Reconcile scan candidates with the mobile review catalog before sign-off."""

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def source_identity(url):
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    query = parse_qs(parsed.query)
    host = parsed.netloc.lower().removeprefix("www.")
    if host == "youtu.be":
        return "youtube", parts[0]
    if host in {"youtube.com", "m.youtube.com"}:
        if parts[0] == "shorts" and len(parts) > 1:
            return "youtube", parts[1]
        return "youtube", query.get("v", [""])[0]
    if host == "instagram.com":
        for index, part in enumerate(parts[:-1]):
            if part in {"p", "reel", "highlights"}:
                return part, parts[index + 1]
    return "", ""


def fingerprint(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def collect_photos(scope, scan, minimum):
    paths = scope.get("ig_images", {})
    still_scores = scan.get("ig-photos", {}).get("scores", {})
    canonical = {}
    photos = {}
    for key, path in sorted(paths.items(), key=lambda row: row[0].startswith("archive/")):
        if key not in still_scores or still_scores[key] < minimum:
            continue
        parts = key.split("/")
        archive = parts[0] == "archive"
        post = parts[1] if archive else parts[0]
        if not archive:
            digest = fingerprint(path)
            if digest:
                canonical[(post, digest)] = key
        else:
            equivalent = canonical.get((post, fingerprint(path)))
            if equivalent:
                continue
        photos[f"photo:{key}"] = dict(source=post, seconds=None, score=still_scores[key],
                                      path=path, slot=None if archive else parts[1])
    return photos


def frame_candidates(scope, scan, minimum):
    videos = {}
    unscanned = []
    legacy = []
    sources = list(scope.get("youtube", {})) + [f"ig/{key}" for key in scope.get("ig_videos", {})]
    for key in sources:
        record = scan.get(key, {})
        if not record.get("frames") or record.get("error"):
            unscanned.append(key)
            continue
        seconds = record.get("frame_scores")
        if seconds is None:
            legacy.append(key)
            seconds = record.get("picks", [])
        for time, score in seconds:
            if score >= minimum:
                videos[f"video:{key}@{time:.3f}"] = dict(source=key, seconds=time, score=score,
                                                         path=record.get("path"), slot=None)
    return videos, unscanned, legacy


def parse_timestamp(value):
    if not isinstance(value, str):
        return float(value)
    if re.fullmatch(r"\d+(?:\.\d+)?s?", value):
        return float(value.removesuffix("s"))
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", value)
    if not match or not any(match.groups()):
        raise ValueError(f"Invalid video timestamp: {value!r}")
    return sum(float(amount or 0) * scale for amount, scale in zip(match.groups(), (3600, 60, 1)))


def index_catalog(rows):
    photos = defaultdict(list)
    videos = defaultdict(list)
    explicit = defaultdict(list)
    for card in rows:
        number = card.get("displayNumber", card["number"])
        for key in card.get("audit_keys", []):
            explicit[key].append(number)
        url = card["url"]
        kind, source = source_identity(url)
        query = parse_qs(urlparse(url).query)
        slot = query.get("img_index", ["1"])[0]
        if kind == "p" and card.get("seconds") is None:
            photos[(source, slot)].append(number)
        if kind in {"p", "reel"} and card.get("seconds") is not None:
            videos[f"ig/{source}/{slot}"].append((card["seconds"], number))
            if slot == "1":
                videos[f"ig/{source}"].append((card["seconds"], number))
        if kind == "youtube":
            time = card.get("seconds", query.get("t", ["0"])[0])
            videos[source].append((parse_timestamp(time), number))
    return photos, videos, explicit


def reconcile(scope, scan, catalog, registry, minimum, decisions, assets_dir):
    published = {card["id"]: card for card in catalog}
    cards = [{**registry.get(card["id"], {}), **card} for card in catalog
             if (assets_dir / card["image"]).is_file()]
    broken_cards = sorted(set(published) - {card["id"] for card in cards})
    photos, video_times, explicit = index_catalog(cards)
    candidates = collect_photos(scope, scan, minimum)
    video_rows, unscanned, legacy = frame_candidates(scope, scan, minimum)
    candidates.update(video_rows)
    for key, row in scope.get("evidence", {}).items():
        if key not in candidates:
            candidates[key] = row
    remaining = {}
    reviewed = {}
    for key, row in candidates.items():
        matches = explicit[key]
        src, timestamp = row["source"], row["seconds"]
        if not matches and timestamp is None and row.get("slot"):
            matches = photos[(src, str(row["slot"]))]
        if not matches and timestamp is not None:
            interval = scan.get(src, {}).get("interval", 0)
            # Treat repeated samples only as nearby frames, not as all footage from the source.
            tolerance = min(2.0, max(0.15, interval / 2))
            matches = [number for time, number in video_times[src] if abs(time - timestamp) <= tolerance]
        decision = decisions.get(key, {})
        if matches:
            reviewed[key] = {"cards": matches}
        elif decision.get("status") == "rejected" and decision.get("reason", "").strip():
            reviewed[key] = decision
        else:
            remaining[key] = row
    inaccessible = {}
    unindexed_slides = []
    for key, post in scope.get("posts", {}).items():
        if post.get("issue") or not post.get("slides"):
            inaccessible[key] = post.get("issue") or "no slide inventory"
        else:
            missing = [item["index"] for item in post["slides"] if not item.get("path")]
            if missing:
                inaccessible[key] = missing
            for item in post["slides"]:
                slot = f"{key}/{item['index']}"
                assets = scope.get("ig_videos" if item.get("type") == "video" else "ig_images", {})
                if item.get("path") and slot not in assets:
                    unindexed_slides.append(slot)
    photo_scan = scan.get("ig-photos", {})
    expected_photos = set(scope.get("ig_images", {}))
    compared_keys = photo_scan.get("compared_keys")
    stills_complete = (set(compared_keys) == expected_photos if compared_keys is not None
                       else photo_scan.get("compared", 0) == len(expected_photos))
    if expected_photos and compared_keys is None:
        stills_complete = False
    complete = not any((remaining, broken_cards, unscanned, legacy, inaccessible, unindexed_slides, not stills_complete))
    return dict(complete=complete, threshold=minimum, pending=remaining, reviewed=reviewed,
                unavailable_posts=inaccessible, unindexed_slides=unindexed_slides,
                unscanned_videos=unscanned,
                legacy_truncated_scores=legacy, image_scan_complete=stills_complete,
                missing_card_images=broken_cards)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path, help="directory containing scope.json and vision.json")
    parser.add_argument("catalog", type=Path, help="mobile site catalog.json")
    parser.add_argument("--registry", type=Path, help="review-sources.json with original frame timestamps")
    parser.add_argument("--decisions", type=Path, help="candidate keys with explicit rejection reasons")
    parser.add_argument("--threshold", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    catalog = read_json(args.catalog)
    registry = read_json(args.registry) if args.registry else {}
    decisions = read_json(args.decisions) if args.decisions else {}
    report = reconcile(read_json(args.audit / "scope.json"), read_json(args.audit / "vision.json"),
                       catalog, registry, args.threshold, decisions, args.catalog.parent)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"pending={len(report['pending'])} reviewed={len(report['reviewed'])} "
          f"unavailable_posts={len(report['unavailable_posts'])} "
          f"legacy_sources={len(report['legacy_truncated_scores'])} complete={report['complete']}")
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
