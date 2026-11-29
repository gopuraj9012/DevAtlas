"""PDF report for an in-memory analysis (reportlab). Built from the analysis result only."""
from __future__ import annotations

import io
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

VIOLET = colors.HexColor("#6d28d9")
VIOLET_SOFT = colors.HexColor("#f3effe")
ORANGE = colors.HexColor("#ea6a0c")
RED = colors.HexColor("#c62828")
GREY = colors.HexColor("#6b6b76")
LINE = colors.HexColor("#e4e4ea")
INK = colors.HexColor("#111114")
MAX_METHODS = 800

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Title"], fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=INK, alignment=TA_LEFT, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], fontName="Helvetica-Bold", fontSize=14, leading=18, textColor=INK, spaceBefore=12, spaceAfter=6)
H3 = ParagraphStyle("h3", parent=_ss["Heading3"], fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=VIOLET, spaceBefore=8, spaceAfter=3)
BODY = ParagraphStyle("body", parent=_ss["BodyText"], fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=9.5, textColor=GREY)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=7.8, leading=9.8)
MONO = ParagraphStyle("mono", parent=CELL, fontName="Courier", fontSize=7.5, leading=9.5)
HEAD = ParagraphStyle("head", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)


def _t(s) -> str:
    """Escape for Paragraph markup and keep to the PDF core-font character set."""
    text = escape(str(s if s is not None else ""))
    return text.encode("latin-1", "replace").decode("latin-1")


def _list(items, limit: int = 8) -> str:
    items = [i for i in items if i]
    if not items:
        return "-"
    more = f" (+{len(items) - limit} more)" if len(items) > limit else ""
    return ", ".join(_t(i) for i in items[:limit]) + more


def _table(header: list[str], rows: list[list], widths: list[float], mono_cols: tuple[int, ...] = (), risk_rows: set[int] | None = None) -> Table:
    data = [[Paragraph(_t(h), HEAD) for h in header]]
    for r in rows:
        data.append([c if isinstance(c, Paragraph) else Paragraph(str(c), MONO if i in mono_cols else CELL) for i, c in enumerate(r)])
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), VIOLET),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafc")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for i in risk_rows or set():
        style.append(("TEXTCOLOR", (0, i + 1), (-1, i + 1), RED))
    t.setStyle(TableStyle(style))
    return t


def _on_page(canvas, doc, title: str):
    canvas.saveState()
    w, h = doc.pagesize
    canvas.setFillColor(VIOLET)
    canvas.rect(0, h - 8 * mm, w, 8 * mm, fill=1, stroke=0)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawString(12 * mm, h - 5.5 * mm, "DevAtlas  -  code analysis report")
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(w - 12 * mm, h - 5.5 * mm, _t(title)[:90])
    canvas.setFillColor(GREY)
    canvas.drawString(12 * mm, 7 * mm, "Static analysis without a compiler. Links carry a confidence: exact, interface, likely, ambiguous.")
    canvas.drawRightString(w - 12 * mm, 7 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build_pdf(result: dict, source: dict | None = None) -> bytes:
    buf = io.BytesIO()
    pagesize = landscape(A4)
    doc = SimpleDocTemplate(buf, pagesize=pagesize, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{result['name']} - code analysis", author="DevAtlas")
    width = pagesize[0] - 24 * mm
    s, code = result["stats"], result["code"]
    cs = code["stats"]
    story: list = []

    story += [Paragraph(_t(f"{result['name']}: code analysis"), H1),
              Paragraph(_t(f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by DevAtlas. "
                           "Nothing from this analysis was saved; this report is the only copy."), SMALL)]
    if source:
        kind = {"folder": "folder upload", "archive": "zip", "github": "GitHub", "bitbucket": "Bitbucket", "git": "Git"}.get(source.get("kind", ""), source.get("kind", ""))
        where = source.get("repo") or (source.get("name") if source.get("kind") == "archive" else "") or ""
        story.append(Paragraph(_t(f"Source: {kind} {where}{(' @' + source['ref']) if source.get('ref') else ''}".strip()), SMALL))
    story.append(Spacer(1, 6))

    glance = [
        ["Files analysed", s["source_files"], "Lines", f"{s['lines']:,}", "Projects", s["projects"]],
        ["Classes and interfaces", cs["types"], "Methods", cs["methods"], "Properties", cs["properties"]],
        ["Controller actions", cs["actions"], "Views and pages", cs["view_files"], "AJAX / fetch calls", cs["ajax_calls"]],
        ["Calls resolved", cs["calls_resolved"], "Risk patterns", sum(1 for f in result["findings"] if f["risk"]), "Scripts", cs["script_files"]],
    ]
    g = Table([[Paragraph(_t(c), CELL if i % 2 == 0 else ParagraphStyle("v", parent=CELL, fontName="Helvetica-Bold", fontSize=11)) for i, c in enumerate(r)] for r in glance],
              colWidths=[width / 6] * 6)
    g.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), VIOLET_SOFT), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                           ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.white), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story += [Paragraph("At a glance", H2), g]
    if result.get("truncated"):
        story.append(Paragraph("Some files were skipped because the analysis hit a size limit; results cover what was read.", SMALL))

    story += [Paragraph("Projects detected", H2),
              _table(["Project", "Framework", "System", "Stack", "Packages"],
                     [[_t(p["name"]), _t(p["framework"]), _t(p["system"]), _list(p.get("stack") or [], 6), _list(p.get("packages") or [], 8)] for p in result["projects"]],
                     [width * x for x in (0.2, 0.14, 0.08, 0.28, 0.30)])]

    risky = {i for i, f in enumerate(result["findings"]) if f["risk"]}
    story += [Paragraph("Signals and risk patterns", H2),
              _table(["Signal", "Count", "Example"],
                     [[(f"<font color='#c62828'><b>{_t(f['label'].replace('RISK · ', 'Risk: '))}</b></font>" if f["risk"] else _t(f["label"])), f["count"], _t((f["examples"] or [""])[0])]
                      for f in result["findings"]],
                     [width * 0.42, width * 0.08, width * 0.5], mono_cols=(2,), risk_rows=risky)]

    layers = cs.get("layers", {})
    if layers:
        story += [Paragraph("Layers", H2), _table(["Layer", "Types"], [[_t(k), v] for k, v in sorted(layers.items())], [width * 0.3, width * 0.1])]

    story += [PageBreak(), Paragraph(f"Classes and interfaces ({len(code['classes'])})", H2),
              _table(["Type", "Layer", "File", "Inherits / implements", "Injected dependencies", "Used by", "Methods"],
                     [[_t(f"{c['name']} ({c['kind']})"), _t(c["layer"]), _t(c["file"].rsplit("/", 1)[-1]), _list(c["bases"], 4), _list(c["dependencies"], 4), _list(c["used_by"], 5), c["methods"]]
                      for c in code["classes"]],
                     [width * x for x in (0.17, 0.1, 0.15, 0.16, 0.17, 0.19, 0.06)])]

    groups = code["methods_block"]["groups"]
    total = sum(len(g["methods"]) for g in groups)
    story += [PageBreak(), Paragraph(f"Methods ({total})", H2),
              Paragraph("Called by = methods in this codebase that call it. Calls = methods it calls here (framework calls left out). "
                        "Front end = views, forms, scripts and controls that reach it. Returns = the view or action an action result leads to.", SMALL)]
    shown = 0
    for gr in groups:
        if shown >= MAX_METHODS:
            break
        rows = []
        for m in gr["methods"]:
            if shown >= MAX_METHODS:
                break
            shown += 1
            sig = _t(m["signature"]) + (f"<br/><font color='#6d28d9'>{_t(' '.join(m['verbs']) or 'ANY')} {_t(m['route'])}</font>" if m.get("route") else "")
            rows.append([
                Paragraph(sig, MONO), Paragraph(f"L{m['line']}", CELL),
                Paragraph(_list([c["label"] for c in m["called_by"]]), CELL), Paragraph(_list([c["label"] for c in m["calls"]]), CELL),
                Paragraph(_list([f"{f['label']} in {f['view'].rsplit('/', 1)[-1]} L{f['line']}" for f in m["front_end"]], 5), CELL),
                Paragraph(_list([f"{r['kind'].replace('_', ' ')} {r['label']}".strip() for r in m["returns"]], 3), CELL),
            ])
        if not rows:
            continue
        heading = Paragraph(_t(f"{gr['type']}  -  {gr['layer']}  -  {gr['file'].rsplit('/', 1)[-1]}"), H3)
        table = _table(["Method", "Line", "Called by", "Calls", "Front-end callers", "Returns"], rows, [width * x for x in (0.27, 0.05, 0.17, 0.17, 0.2, 0.14)])
        story.append(KeepTogether([heading, table]) if len(rows) < 6 else heading)
        if len(rows) >= 6:
            story.append(table)
    if total > shown:
        story.append(Paragraph(f"{total - shown} more methods are not listed. Sign in and save the analysis to browse them all in the Code map.", SMALL))

    views = code["views"]
    if views:
        story += [PageBreak(), Paragraph(f"Views, pages and scripts ({len(views)})", H2),
                  _table(["File", "Kind", "Rendered by", "Layout / master", "Links, forms, AJAX and events"],
                         [[_t(v["path"]), _t(v["kind"].replace("_", " ")), _list(v["rendered_by"], 4), _t((v["layout"] or "-").rsplit("/", 1)[-1]),
                           _list([f"{ln['kind'].replace('_', ' ')} {ln['what']} -> {', '.join(ln['targets']) or 'unmatched'}" for ln in v["links"]]
                                 + [f"{e['control']} {e['event']} -> {e['handler']}" for e in v["events"]], 6)] for v in views],
                         [width * x for x in (0.26, 0.08, 0.16, 0.12, 0.38)], mono_cols=(0,))]

    doc.build(story, onFirstPage=lambda c, d: _on_page(c, d, result["name"]), onLaterPages=lambda c, d: _on_page(c, d, result["name"]))
    return buf.getvalue()
