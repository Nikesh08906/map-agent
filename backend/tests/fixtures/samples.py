"""Builders for small, real sample files (generated with the same libraries users' tools use)."""

from __future__ import annotations

import io
import json
import stat
import zipfile


def pdf_bytes(text: str = "Quarterly revenue grew strongly") -> bytes:
    """A minimal, valid one-page PDF with a text layer."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def docx_bytes() -> bytes:
    import docx

    document = docx.Document()
    document.add_heading("Shipment review", level=1)
    document.add_paragraph("Late deliveries fell by twelve percent in March.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Region", "On time"
    table.cell(1, 0).text, table.cell(1, 1).text = "North", "94%"
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Sales"
    sheet.append(["product", "units", "revenue"])
    for row in [["Widget", 10, 100.0], ["Gadget", 4, 80.0], ["Doohickey", 7, 35.0]]:
        sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def png_bytes(width: int = 4, height: int = 3) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("L", (width, height), color=255).save(out, format="PNG")
    return out.getvalue()


CSV_BYTES = b"product,units,revenue\nWidget,10,100\nGadget,4,80\n"
JSON_BYTES = json.dumps({"orders": [{"id": 1}], "currency": "EUR"}).encode()


def zip_bytes(entries: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
    return out.getvalue()


# Sales data with known answers, used to assert exact numbers in data tests.
# Revenue by region: North 1000+1500+250=2750, South 700+300=1000, East 5000 (outlier row).
# One exact duplicate row (Gizmo, South) and one missing units value.
SALES_CSV = (
    b"date,region,product,units,revenue\n"
    b"2026-01-05,North,Widget,10,1000\n"
    b"2026-01-12,North,Gadget,15,1500\n"
    b"2026-01-19,South,Widget,7,700\n"
    b"2026-02-02,South,Gizmo,3,300\n"
    b"2026-02-02,South,Gizmo,3,300\n"
    b"2026-02-09,North,Gizmo,,250\n"
    b"2026-02-16,East,Widget,50,5000\n"
    b"2026-02-23, West ,Gadget,1,90\n"
)
