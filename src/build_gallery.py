import argparse
import hashlib
import re
import shutil
import subprocess
from html import escape
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageOps


IMAGE = re.compile(r"^\[!\[([^\]]*)\]\(([^)]+)\)\]\(([^)]+)\)$", re.MULTILINE)
CREDIT_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


def render_credit(line):
    parts = []
    start = 0
    for link in CREDIT_LINK.finditer(line):
        parts.append(escape(line[start:link.start()]))
        label, url = link.groups()
        parts.append(f'<a href="{escape(url)}">{escape(label)}</a>')
        start = link.end()
    parts.append(escape(line[start:]))
    return "".join(parts)


def file_hash(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()[:8]


def build_preview(source, destination, url, version):
    previews = []
    with Image.open(source) as original:
        image = ImageOps.exif_transpose(original)
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
        for edge in (960, 1600):
            preview = image.copy()
            preview.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            if previews and preview.size == previews[-1][2]:
                break
            suffix = f".{edge}.webp"
            target = destination.with_name(destination.name + suffix)
            target.parent.mkdir(parents=True, exist_ok=True)
            preview.save(target, "WEBP", quality=82, method=4)
            previews.append((f"{url}{suffix}?v={version}", preview.width, preview.size))
    fallback, _, (width, height) = previews[0]
    srcset = ", ".join(f"{path} {pixels}w" for path, pixels, _ in previews)
    return (
        f'src="{fallback}" srcset="{srcset}" width="{width}" height="{height}" '
        'sizes="(max-width: 844px) calc(100vw - 24px), 820px"'
    )


def build(root, output):
    tracked = set(subprocess.check_output(
        ["git", "ls-files", "-z"], cwd=root, encoding="utf-8"
    ).rstrip("\0").split("\0"))
    options, products = [], []
    for readme in sorted(tracked):
        folder = Path(readme).parent
        if Path(readme).name != "README.md" or len(folder.parts) != 1:
            continue
        content = (root / readme).read_text(encoding="utf-8-sig")
        photos = IMAGE.findall(content)
        if not photos:
            continue
        title = content.splitlines()[0].removeprefix("# ").strip()
        product_id = quote(folder.name)
        options.append(f'<option value="{escape(product_id)}">{escape(title)}</option>')
        images = []
        for index, (alt, preview, original) in enumerate(photos):
            for filename in {preview, original}:
                relative = (folder / filename).as_posix()
                if relative not in tracked or not Path(filename).suffix.lower() in {
                    ".png", ".jpg", ".jpeg", ".webp", ".avif"
                }:
                    raise ValueError(f"{readme}: invalid image {filename}")
            destination = output / "media" / folder / original
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / folder / original, destination)
            preview_version = file_hash(root / folder / preview)
            original_version = file_hash(root / folder / original)
            attributes = build_preview(
                root / folder / preview,
                output / "previews" / folder / preview,
                f"./previews/{product_id}/{quote(preview)}",
                preview_version,
            )
            prefix = f"./media/{product_id}/"
            loading = ' loading="lazy"' if index else ""
            images.append(
                f'<a class="photo" href="{prefix}{quote(original)}?v={original_version}">'
                f'<img {attributes} alt="{escape(alt)}"{loading} decoding="async"></a>'
            )
        credits_section = content.partition("\n## \ucd9c\ucc98")[2].split("\n## ")[0]
        credits = re.findall(r"^\d+\. (.+)$", credits_section, re.MULTILINE)
        sources = "".join(f"<li>{render_credit(credit)}</li>" for credit in credits)
        sources = f"<section><h2>\ucd9c\ucc98</h2><ol>{sources}</ol></section>" if sources else ""
        notes_section = content.partition("\n## \uba54\ubaa8")[2].split("\n## ")[0]
        note_lines = re.findall(r"^(?:- |\d+\. )(.+)$", notes_section, re.MULTILINE)
        notes = "".join(f"<li>{render_credit(note)}</li>" for note in note_lines)
        notes = f"<section><h2>\uba54\ubaa8</h2><ul>{notes}</ul></section>" if notes else ""
        products.append(
            f'<template id="product-{escape(product_id)}">'
            f'<h2 class="product-title">{escape(title)}</h2>'
            f'<div class="photos">{"".join(images)}</div>{sources}{notes}</template>'
        )
    if not products:
        raise ValueError("No outfit galleries found")
    assets = root / "src" / "gallery"
    output.mkdir(parents=True, exist_ok=True)
    for asset in ("index.html", "gallery.css", "gallery.js"):
        shutil.copyfile(assets / asset, output / asset)
    index = output / "index.html"
    html = index.read_text(encoding="utf-8-sig")
    index.write_text(html.replace("<!-- options -->", "".join(options))
                         .replace("<!-- products -->", "\n".join(products)), encoding="utf-8")
    print(f"Built {len(products)} collections")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(Path(__file__).resolve().parents[1], args.output)
