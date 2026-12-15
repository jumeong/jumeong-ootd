import argparse
import re
import shutil
import subprocess
from html import escape
from pathlib import Path
from urllib.parse import quote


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
                target = output / "media" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    shutil.copyfile(root / relative, target)
            prefix = f"./media/{product_id}/"
            loading = ' loading="lazy"' if index else ""
            images.append(
                f'<a class="photo" href="{prefix}{quote(original)}">'
                f'<img src="{prefix}{quote(preview)}" alt="{escape(alt)}"{loading} decoding="async"></a>'
            )
        credits = re.findall(r"^\d+\. (.+)$", content.partition("\n## \ucd9c\ucc98")[2], re.MULTILINE)
        sources = "".join(f"<li>{render_credit(credit)}</li>" for credit in credits)
        sources = f"<section><h2>\ucd9c\ucc98</h2><ol>{sources}</ol></section>" if sources else ""
        products.append(
            f'<template id="product-{escape(product_id)}">'
            f'<h2 class="product-title">{escape(title)}</h2>'
            f'<div class="photos">{"".join(images)}</div>{sources}</template>'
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
