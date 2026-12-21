#!/usr/bin/env python3
"""Build the Indonesian Video Production guide PDF from its Markdown sources."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.enums import TA_CENTER  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import (  # type: ignore[import-untyped]
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import mm  # type: ignore[import-untyped]
from reportlab.pdfbase import pdfmetrics  # type: ignore[import-untyped]
from reportlab.pdfbase.ttfonts import TTFont  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/architecture/video-production-guide-id.pdf"
SOURCES = [
    ROOT / "docs/architecture/video-production-executive.md",
    ROOT / "docs/architecture/video-production-overview.md",
    ROOT / "docs/architecture/video-production-stages.md",
]
FONT = Path("/usr/share/fonts/truetype/dejavu")
pdfmetrics.registerFont(TTFont("DejaVu", str(FONT / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(FONT / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFontFamily(
    "DejaVu", normal="DejaVu", bold="DejaVu-Bold", italic="DejaVu", boldItalic="DejaVu-Bold"
)

styles = getSampleStyleSheet()
styles.add(
    ParagraphStyle(
        name="DocTitle",
        parent=styles["Title"],
        fontName="DejaVu-Bold",
        fontSize=23,
        leading=30,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#18324b"),
        spaceAfter=14,
    )
)
styles.add(
    ParagraphStyle(
        name="DocSubtitle",
        parent=styles["Normal"],
        fontName="DejaVu",
        fontSize=11,
        leading=16,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#526477"),
        spaceAfter=16,
    )
)
styles.add(
    ParagraphStyle(
        name="H1ID",
        parent=styles["Heading1"],
        fontName="DejaVu-Bold",
        fontSize=18,
        leading=23,
        textColor=colors.HexColor("#18324b"),
        spaceBefore=14,
        spaceAfter=9,
        keepWithNext=True,
    )
)
styles.add(
    ParagraphStyle(
        name="H2ID",
        parent=styles["Heading2"],
        fontName="DejaVu-Bold",
        fontSize=13,
        leading=17,
        textColor=colors.HexColor("#245b78"),
        spaceBefore=11,
        spaceAfter=6,
        keepWithNext=True,
    )
)
styles.add(
    ParagraphStyle(
        name="H3ID",
        parent=styles["Heading3"],
        fontName="DejaVu-Bold",
        fontSize=10.5,
        leading=14,
        textColor=colors.HexColor("#245b78"),
        spaceBefore=8,
        spaceAfter=4,
        keepWithNext=True,
    )
)
styles.add(
    ParagraphStyle(
        name="BodyID",
        parent=styles["BodyText"],
        fontName="DejaVu",
        fontSize=9,
        leading=13,
        spaceAfter=5,
        wordWrap="CJK",
    )
)
styles.add(ParagraphStyle(name="SmallID", parent=styles["BodyID"], fontSize=7.5, leading=10))
styles.add(
    ParagraphStyle(
        name="CodeID",
        parent=styles["Code"],
        fontName="DejaVu",
        fontSize=7.3,
        leading=10,
        backColor=colors.HexColor("#f1f4f7"),
        borderPadding=7,
        spaceBefore=5,
        spaceAfter=8,
    )
)
styles.add(
    ParagraphStyle(
        name="BulletID",
        parent=styles["BodyID"],
        leftIndent=13,
        firstLineIndent=-9,
        bulletIndent=0,
        spaceAfter=3,
    )
)


def inline(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"<font color='#16749a'>\1</font>", text)
    text = re.sub(r"`([^`]+)`", r"<font name='DejaVu-Bold'>\1</font>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", text)
    return text


def page_footer(canvas: object, doc: object) -> None:  # type: ignore[no-untyped-def]
    canvas.saveState()
    canvas.setFont("DejaVu", 7.5)
    canvas.setFillColor(colors.HexColor("#627384"))
    canvas.drawString(
        18 * mm, 12 * mm, "Video Engines · Panduan arsitektur produksi video · Bahasa Indonesia"
    )
    canvas.drawRightString(A4[0] - 18 * mm, 12 * mm, str(doc.page))
    canvas.restoreState()


def build() -> None:
    story = [
        Spacer(1, 42 * mm),
        Paragraph("Alur Produksi Video", styles["DocTitle"]),
        Paragraph(
            "Panduan eksekutif, arsitektur, modul, dan prinsip implementasi", styles["DocSubtitle"]
        ),
        Spacer(1, 9 * mm),
        Paragraph(
            "Video Engines · Versi Bahasa Indonesia · 21 Desember 2026", styles["DocSubtitle"]
        ),
        PageBreak(),
    ]
    first_title = True
    for source in SOURCES:
        lines = source.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            if line.startswith("# "):
                if not first_title:
                    story.append(PageBreak())
                title = line[2:].strip()
                story.append(Paragraph(inline(title), styles["H1ID"]))
                first_title = False
                i += 1
                continue
            if line.startswith("## "):
                story.append(Paragraph(inline(line[3:].strip()), styles["H2ID"]))
                i += 1
                continue
            if line.startswith("### "):
                story.append(Paragraph(inline(line[4:].strip()), styles["H3ID"]))
                i += 1
                continue
            if line.startswith("> "):
                story.append(
                    KeepTogether(
                        [Paragraph(inline(line[2:].strip()), styles["SmallID"]), Spacer(1, 3)]
                    )
                )
                i += 1
                continue
            if line.startswith("```"):
                i += 1
                block = []
                while i < len(lines) and not lines[i].startswith("```"):
                    block.append(
                        lines[i].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    )
                    i += 1
                story.append(Paragraph("<br/>".join(block), styles["CodeID"]))
                i += 1
                continue
            if line.startswith("| "):
                raw = []
                while i < len(lines) and lines[i].startswith("| "):
                    raw.append(lines[i])
                    i += 1
                rows = []
                for row in raw:
                    cells = [c.strip() for c in row.strip().strip("|").split("|")]
                    if cells and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in cells):
                        continue
                    rows.append([Paragraph(inline(c), styles["SmallID"]) for c in cells])
                if rows:
                    cols = max(map(len, rows))
                    width = (A4[0] - 36 * mm) / cols
                    table = Table(
                        [r + [""] * (cols - len(r)) for r in rows],
                        colWidths=[width] * cols,
                        repeatRows=1,
                        hAlign="LEFT",
                    )
                    table.setStyle(
                        TableStyle(
                            [
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5eef4")),
                                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#18324b")),
                                ("FONTNAME", (0, 0), (-1, 0), "DejaVu-Bold"),
                                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#c6d1da")),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                                ("TOPPADDING", (0, 0), (-1, -1), 4),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                                (
                                    "ROWBACKGROUNDS",
                                    (0, 1),
                                    (-1, -1),
                                    [colors.white, colors.HexColor("#f8fafb")],
                                ),
                            ]
                        )
                    )
                    story.extend([Spacer(1, 4), table, Spacer(1, 7)])
                continue
            if re.match(r"^\d+\. ", line):
                story.append(Paragraph(inline(line), styles["BulletID"]))
                i += 1
                continue
            if line.startswith("- "):
                story.append(Paragraph("• " + inline(line[2:].strip()), styles["BulletID"]))
                i += 1
                continue
            para = [line.strip()]
            i += 1
            while (
                i < len(lines)
                and lines[i].strip()
                and not re.match(r"^(#{1,3} |>|```|\| |- |\d+\. )", lines[i])
            ):
                para.append(lines[i].strip())
                i += 1
            story.append(Paragraph(inline(" ".join(para)), styles["BodyID"]))
    doc = SimpleDocTemplate(
        str(OUT),
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=17 * mm,
        bottomMargin=20 * mm,
        title="Alur Produksi Video - Video Engines",
        author="Video Engines",
    )
    doc.build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    print(OUT)


if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print(f"PDF generation failed: {exc}", file=sys.stderr)
        raise
