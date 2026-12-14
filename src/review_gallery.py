from html import escape
import json
from math import ceil
from pathlib import PurePosixPath


PAGE_SIZE = 48


def sort_and_write(folder, report):
    annotated = folder / "overlay-confirmed.json"
    if annotated.is_file():
        overrides = json.loads(annotated.read_text(encoding="utf-8"))
        for row in report["matches"]:
            row.update(overrides.get(row["image"], {}))
    report["matches"].sort(key=lambda row: (-row.get("overlay_priority", 0), not row.get("requested"),
                                            -row["score"], row["video_id"], row.get("seconds") or 0))
    for number, row in enumerate(report["matches"], 1):
        row["number"] = number
    (folder / "matches.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_review_gallery(folder, report)


def page_name(number):
    return "index.html" if number == 1 else f"page-{number:03d}.html"


def write_review_gallery(folder, report):
    matches = report["matches"]
    title = escape(report.get("title", "마이라이브러리 착장 후보"))
    text_order = "<p>화면에서 제품명이나 착장 정보가 읽힌 후보를 앞에 배치했습니다.</p>" if any(
        row.get("overlay_priority", 0) > 0 for row in matches
    ) else ""
    coverage = ""
    if report.get("coverage"):
        coverage_items = "".join(f"<li>{escape(item)}</li>" for item in report["coverage"])
        coverage = f"<details open><summary>조사 범위</summary><ul>{coverage_items}</ul></details>"
    evidence = ""
    if report.get("source_evidence"):
        links = "".join(f'<li><a href="{escape(item["url"])}">{escape(item["label"])}</a></li>'
                        for item in report["source_evidence"])
        evidence = f"<details><summary>설명에 Eclipse가 적힌 영상 · 프레임 확인 대기</summary><ul>{links}</ul></details>"
    followup_links = []
    for row in matches:
        if row.get("followup"):
            number = row["number"]
            destination = page_name(ceil(number / PAGE_SIZE))
            followup_links.append(f'<a href="{destination}#candidate-{number}">#{number:04d}</a>')
    followup = ""
    if followup_links:
        followup = '<p>추가 조사 후보 ' + ' · '.join(followup_links) + '</p>'
    pages = max(1, ceil(len(matches) / PAGE_SIZE))
    for page in range(1, pages + 1):
        rows = matches[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        cards = []
        for row in rows:
            image = escape(row["image"])
            full_image = escape(row.get("full_image", row["image"]))
            seconds = row.get("seconds")
            stamp = f" · {int(seconds // 60):02}:{seconds % 60:06.3f}" if seconds is not None else ""
            source = escape(row.get("source_label", row["video_id"]))
            mark = " · 직접 알려주신 구간" if row.get("requested") else ""
            if row.get("followup"):
                mark += " · 추가 확인"
            if row.get("overlay_label"):
                mark += " · " + escape(row["overlay_label"])
            if row.get("full_image"):
                suffix = PurePosixPath(row["full_image"]).suffix.lstrip(".").upper()
                mark += " · 원본 " + escape(suffix)
            if row.get("evidence_url"):
                mark += f' · <a href="{escape(row["evidence_url"])}">착장 확인 근거</a>'
            cards.append(
                f'<article id="candidate-{row["number"]}"><a href="{full_image}">'
                f'<img src="{image}" alt="후보 {row["number"]}" loading="lazy"></a>'
                f'<p><strong>#{row["number"]:04d}</strong> · <a href="{escape(row["url"])}">'
                f'{source}{stamp}</a><br>유사도 {row["score"]:.3f}{mark}</p></article>'
            )
        links = []
        if page > 1:
            links.append(f'<a href="{page_name(page - 1)}">이전</a>')
        visible = sorted({1, pages, *range(max(1, page - 3), min(pages, page + 3) + 1)})
        previous = 0
        for number in visible:
            if previous and number > previous + 1:
                links.append('<span aria-hidden="true">…</span>')
            if number == page:
                links.append(f'<strong aria-current="page">{number}</strong>')
            else:
                links.append(f'<a href="{page_name(number)}">{number}</a>')
            previous = number
        if page < pages:
            links.append(f'<a href="{page_name(page + 1)}">다음</a>')
        navigation = f'<nav aria-label="후보 페이지">{" ".join(links)}</nav>'
        content = "".join(cards) or "<p>유사도 기준을 통과한 장면이 없습니다.</p>"
        html = f'''<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
body{{font:16px system-ui,sans-serif;margin:32px auto;padding:0 18px;max-width:1440px;background:#f8f7f4;color:#211f1d}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:14px}}
article{{background:#fff;border:1px solid #e4e1dc;border-radius:8px;overflow:hidden}}
article p{{margin:10px 12px;line-height:1.5}} strong{{font-variant-numeric:tabular-nums}}
img{{display:block;width:100%;height:240px;object-fit:contain;background:#e7e5e1}}
nav{{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}}nav a,nav strong{{padding:4px 7px}}
article:target{{outline:3px solid #604db0}}input,button{{font:inherit;padding:4px 7px}}
</style>
<h1>{title}</h1>
<p><a href="{escape(report['product_url'])}">상품 페이지</a> · 유사도 {report['min_score']:.2f} 이상
· 영상 {len(report['scanned'])}편 · 검수용 미리보기 {len(matches)}장 · 오류 {len(report['errors'])}건</p>
{text_order}
{coverage}
{evidence}
{followup}
<p>번호는 모든 페이지에서 이어집니다. 사진을 누르면 확대되고, 출처 링크를 누르면 영상이나 게시물이 열립니다.</p>
<form id="jump"><label for="number">후보 번호 </label><input id="number" type="number" min="1" max="{len(matches)}" required> <button>이동</button></form>
{navigation}<main>{content}</main>{navigation}</html>'''
        html = html.replace("</html>", f'''<script>
document.querySelector('#jump').addEventListener('submit', event => {{
  event.preventDefault();
  const number = Number(document.querySelector('#number').value);
  const page = Math.ceil(number / {PAGE_SIZE});
  const file = page === 1 ? 'index.html' : 'page-' + String(page).padStart(3, '0') + '.html';
  location.href = file + '#candidate-' + number;
}});
</script></html>''')
        (folder / page_name(page)).write_text(html, encoding="utf-8")
