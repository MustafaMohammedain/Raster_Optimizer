"""Small HTML reports for the Inspect and Codec Advisor tools (opened from Processing's Results
Viewer). Plain HTML with inline styles: QGIS shows it in its own viewer or the system browser."""
import html

STYLE = ("body{font-family:Segoe UI,Arial,sans-serif;font-size:13px;color:#222;margin:18px}"
         "h1{font-size:18px;margin:0 0 4px}h2{font-size:14px;margin:18px 0 6px}"
         "table{border-collapse:collapse;margin:4px 0 10px}td,th{border-bottom:1px solid #ddd;"
         "padding:3px 10px 3px 0;text-align:left;vertical-align:top}th{color:#555;font-weight:600}"
         "td.n{text-align:right;font-variant-numeric:tabular-nums}.ok{color:#1a7f37}.warn{color:#9a6700}"
         ".fail{color:#cf222e}.muted{color:#666}")


def esc(value):
    return html.escape("" if value is None else str(value))


def fmt_bytes(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return "{:,.0f} {}".format(n, unit) if unit == "B" else "{:,.1f} {}".format(n, unit)
        n /= 1024.0
    return ""


def table(rows, head=None, numeric=()):
    out = ["<table>"]
    if head:
        out.append("<tr>" + "".join("<th>{}</th>".format(esc(h)) for h in head) + "</tr>")
    for row in rows:
        cells = []
        for i, cell in enumerate(row):
            raw = isinstance(cell, tuple)          # (html, css class) is passed through as it is
            text, cls = (cell if raw else (esc(cell), ""))
            if i in numeric:
                cls = (cls + " n").strip()
            cells.append('<td class="{}">{}</td>'.format(cls, text) if cls else "<td>{}</td>".format(text))
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</table>")
    return "\n".join(out)


def page(title, body):
    return ("<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{t}</title><style>{s}</style></head>"
            "<body>{b}</body></html>").format(t=esc(title), s=STYLE, b=body)


def write(path, title, body):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page(title, body))
    return path
