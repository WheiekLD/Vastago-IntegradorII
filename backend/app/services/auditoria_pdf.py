"""Informe legible del resultado persistido, sin ejecutar de nuevo la auditoría."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from html import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def generar(job):
    for name, file in (("Vastago", "Vera.ttf"), ("VastagoBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(Path(reportlab.__file__).parent / "fonts" / file)))
    brown, ink = colors.HexColor("#613b2a"), colors.HexColor("#302822")
    body = ParagraphStyle("CuerpoAuditoria", fontName="Vastago", fontSize=8.5, leading=12, textColor=ink, spaceAfter=5)
    heading = ParagraphStyle("SeccionAuditoria", parent=body, fontName="VastagoBold", fontSize=12, leading=16, spaceBefore=14, spaceAfter=8, keepWithNext=True)
    title = ParagraphStyle("TituloAuditoria", parent=heading, fontSize=20, leading=25, textColor=brown)
    story, width = [], A4[0] - 80

    def text(value):
        if value is None:
            return "No registrado"
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
        return str(value)

    def p(value, style=body):
        return Paragraph(escape(text(value)).replace("\n", "<br/>"), style)

    def table(headers, rows, widths=None):
        if not rows:
            story.append(p("Sin registros en esta ejecución."))
            return
        cells = [[p(h) for h in headers]] + [[p(c) for c in row] for row in rows]
        grid = Table(cells, colWidths=widths or [width / len(headers)] * len(headers), repeatRows=1, hAlign="LEFT")
        grid.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#efe7dc")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LINEBELOW", (0, 0), (-1, 0), .7, brown),
            ("LINEBELOW", (0, 1), (-1, -1), .3, colors.HexColor("#ded4c8")),
        ]))
        story.append(grid)

    def date(value):
        if not value:
            return "No registrada"
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=-5))).strftime("%d/%m/%Y %H:%M:%S") + " (Lima, UTC-05)"

    story += [p("Vástago & Co", heading), p(job["titulo"], title), p("Ejecución " + job["id"]), Spacer(1, 8)]
    report = job.get("resultado") or {}
    table(["Dato", "Valor"], [
        ["Resultado", report.get("estado", job["estado"])], ["Responsable de la ejecución", job["responsable"]],
        ["Inicio / fin", date(job["iniciado_en"]) + " / " + date(job.get("finalizado_en"))],
        ["Entorno / servicio", job["entorno"] + " / " + (job.get("url") or "Sin URL configurada")],
        ["Commit / revisión del código", job.get("version") or job.get("revision")],
        ["Duración del servidor", str(job.get("duracion_ms")) + " ms"],
    ], [140, width - 140])
    if job["estado"] != "Completada":
        story.append(p(job.get("error") or "La ejecución todavía no ha terminado."))
    else:
        story += [p("Alcance y método", heading), p(report.get("metodo"))]
        for note in report.get("notas", []):
            story.append(p(note))
        story.append(p("Métricas de esta ejecución", heading))
        table(["Métrica", "Valor observado"], [[s["etiqueta"], s["valor"]] for s in report.get("indicadores", [])])
        story.append(p("Comprobaciones y resultados", heading))
        table(["Comprobación", "Estado / origen", "Evidencia y observación"], [
            [c["nombre"], c["estado"] + (" / manual" if c.get("manual") else " / técnica"), c["detalle"]]
            for c in report.get("comprobaciones", [])], [140, 95, width - 235])
        story.append(p("Datos de la revisión", heading))
        # Las tablas conservan datos legibles y limitan las listas extensas; el JSON
        # descargable conserva todos los registros y la estructura original.
        for name, values in report.get("visual", {}).items():
            if not values:
                continue
            story.append(p(name.replace("_", " ").capitalize(), heading))
            if name == "matriz":
                values = [{"perfil": r["rol"], "operacion": c["nombre"], "esperado": c["esperado"], "respuesta": str(c["http"]) + " / " + c.get("metodo", "GET")}
                          for r in values for c in r["comprobaciones"]]
            if isinstance(values, list) and all(isinstance(v, dict) for v in values):
                limit = 60 if name in ("matriz", "comparacion") else 30
                columns = list(dict.fromkeys(k for row in values for k in row))
                if len(columns) <= 5:
                    table([c.replace("_", " ").capitalize() for c in columns], [[v.get(c) for c in columns] for v in values[:limit]])
                else:
                    table(["Registro", "Detalle"], [[str(i + 1), "\n".join(k + ": " + text(v) for k, v in row.items())] for i, row in enumerate(values[:limit])], [50, width - 50])
                if len(values) > limit:
                    story.append(p(f"Se muestran {limit} de {len(values)} registros. El reporte JSON contiene la lista completa."))
            elif isinstance(values, dict):
                table(["Dato", "Valor"], [[k.replace("_", " "), v] for k, v in values.items()])
            else:
                story.append(p(values))
        if job.get("archivos"):
            story.append(p("Evidencias manuales adjuntas", heading))
            story.append(p("Archivos privados conservados cifrados en la base de datos. Una evidencia manual no constituye una comprobación automática."))
            for file in job["archivos"]:
                story.append(p(file["nombre"], heading))
                story.append(p(f"Control: {file['control']}. Responsable: {file['responsable']}. Fecha: {date(file['registrada_en'])}. Tamaño: {file['bytes']} bytes."))
                story.append(p("SHA-256: " + file["sha256"]))
        if job.get("confirmaciones"):
            story.append(p("Revisión manual y responsables", heading))
            table(["Responsable / fecha", "Observación", "Archivo vinculado"], [
                [r["responsable"] + "\n" + date(r["registrada_en"]), r["observacion"], r.get("archivo_id") or "Sin adjunto; no acredita cumplimiento"] for r in job["confirmaciones"]],
                  [120, width - 245, 125])
    stream = BytesIO()
    def footer(canvas, doc):
        canvas.setFont("Vastago", 8)
        canvas.setFillColor(brown)
        canvas.drawString(40, 25, "Vástago & Co - Auditoría " + job["id"][:8])
        canvas.drawRightString(A4[0] - 40, 25, f"Página {doc.page}")
    SimpleDocTemplate(stream, pagesize=A4, rightMargin=40, leftMargin=40, topMargin=30, bottomMargin=45,
                      title="Auditoría - " + job["titulo"], author=job["responsable"]).build(story, onFirstPage=footer, onLaterPages=footer)
    stream.seek(0)
    return stream
