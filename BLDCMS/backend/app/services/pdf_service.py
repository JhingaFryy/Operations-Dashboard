import collections
from datetime import datetime, timezone

from app.domain.answer_display import display_answer
from app.core.ist_time import format_ist, format_ist_date_and_time, ist_date_of
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import app.core.pdf_time  # noqa: F401 - correct PDF metadata UTC offset (reportlab 5.0.0 bug)
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.pdf_fonts import Paragraph  # Hindi + English: switches font only when needed

from app.services.pdf_field_resolution import is_printable_value, resolve_minor_inspection_fields, resolve_tb_ta_fields
from app.services.validation_service import PASS, FAIL_STATUS, validate_checksheet_values


IST = ZoneInfo("Asia/Kolkata")


class PdfService:
    def __init__(self, output_dir: str | None = None):
        base_dir = Path(__file__).resolve().parent.parent.parent
        self.output_dir = Path(output_dir) if output_dir else base_dir / "storage" / "pdfs"
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _format_value(self, value: Any) -> str:
        if value is None:
            return "—"
        if isinstance(value, datetime):
            # PDF-visible dates show DATE ONLY (no time-of-day) - see _format_ist_date_time for
            # the IST-converted signature-block dates, which follow the same rule. The stored
            # datetime itself is untouched; only this rendering strips the time component. The
            # date is the Asia/Kolkata calendar date (a naive value is UTC, canonical storage):
            # 23 Oct 01:00 IST is stored as 22 Oct 19:30 UTC and must print as 23 Oct.
            return ist_date_of(value).strftime("%Y-%m-%d")
        return str(value)

    def _cell(self, value: Any, style: ParagraphStyle) -> Paragraph:
        # Every table cell must be a Paragraph, not a raw string - reportlab's Table does NOT
        # wrap plain strings, so any value wider than its column silently overflows into the
        # row above/below instead of wrapping, which is what caused the overlapping text.
        # Paragraph wraps automatically and the row height expands to fit, for every column count.
        text = self._format_value(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        # Multiline answers/remarks keep their line breaks (a Paragraph otherwise joins them into one line).
        text = text.replace("\r\n", "\n").replace("\n", "<br/>")
        return Paragraph(text, style)

    def _build_story(
        self,
        title: str,
        metadata: dict[str, str],
        sections: list[dict[str, Any]],
        banner: str | None = None,
        extra_story: list[Any] | None = None,
    ) -> list[Any]:
        styles = getSampleStyleSheet()
        banner_style = ParagraphStyle(
            name="BannerStyle",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            spaceAfter=2,
            alignment=1,
            textColor=colors.HexColor("#0f4c81"),
        )
        title_style = ParagraphStyle(
            name="TitleStyle",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=24,
            spaceAfter=12,
            textColor=colors.HexColor("#0f4c81"),
        )
        section_style = ParagraphStyle(
            name="SectionStyle",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=16,
            spaceBefore=10,
            spaceAfter=6,
            textColor=colors.HexColor("#1f4e79"),
        )
        header_cell_style = ParagraphStyle(
            name="HeaderCellStyle",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=11,
            textColor=colors.HexColor("#0f4c81"),
        )
        body_cell_style = ParagraphStyle(
            name="BodyCellStyle",
            parent=styles["BodyText"],
            fontName="Helvetica",
            fontSize=9,
            leading=11,
        )
        dense_cell_style = ParagraphStyle(
            name="DenseCellStyle",
            parent=body_cell_style,
            fontSize=8,
            leading=10,
        )
        # Module 29.9: the ONLY validation-aware styling this module contains - a plain color
        # override applied wherever a caller's row_styles says to. This file never decides PASS/
        # FAIL itself (see validate_checksheet_values); it only renders whichever style a caller
        # already resolved, keeping the PDF generator free of any validation calculation.
        fail_cell_style = ParagraphStyle(
            name="FailCellStyle",
            parent=dense_cell_style,
            textColor=colors.red,
            fontName="Helvetica-Bold",
        )

        story: list[Any] = []
        if banner:
            story.append(Paragraph(banner, banner_style))
            story.append(Spacer(1, 0.05 * inch))
        story.append(Paragraph(title, title_style))
        story.append(Paragraph("Generated by BL-DCMS", styles["Italic"]))
        story.append(Spacer(1, 0.12 * inch))

        white_header_style = ParagraphStyle(name="WhiteHeaderStyle", parent=header_cell_style, textColor=colors.whitesmoke)
        metadata_rows = [[Paragraph("Field", white_header_style), Paragraph("Value", white_header_style)]]
        for key, value in metadata.items():
            metadata_rows.append([self._cell(key, body_cell_style), self._cell(value, body_cell_style)])
        metadata_table = Table(metadata_rows, colWidths=[1.8 * inch, 4.7 * inch])
        metadata_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f4c81")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 1), (-1, -1), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ])
        )
        story.append(metadata_table)
        story.append(Spacer(1, 0.2 * inch))

        for section in sections:
            # An explicit falsy title means "no heading for this block" - used by the combined
            # Minor Inspection section document, where each equipment's attribution table follows
            # its checkpoint table under the one EQUIPMENT heading. A MISSING title still falls
            # back to "Details", so every existing caller renders exactly as before.
            section_title = section.get("title", "Details")
            if section_title:
                story.append(Paragraph(str(section_title), section_style))
            headers = list(section.get("headers", ["Field", "Value"]))
            cell_style = dense_cell_style if len(headers) > 2 else body_cell_style
            # Optional, same length as "rows" - row_styles[i] is a {column_index: "fail"} dict
            # naming which cells in that row should render red instead of the normal style. Purely
            # a rendering instruction handed in by the caller (see generate_checksheet_pdf); this
            # function never computes PASS/FAIL itself.
            row_styles = section.get("row_styles")
            rows = [[Paragraph(str(h), header_cell_style) for h in headers]]
            for row_index, row in enumerate(section.get("rows", [])):
                overrides = (row_styles[row_index] if row_styles else None) or {}
                # Generic for any column count - a prior version only ever took row[0]/row[1],
                # silently dropping every column past the second on any >2-column table (still
                # true of every caller until this fix, e.g. the report export's 6-column table).
                # Every value is wrapped in a Paragraph (not a raw string) so long text wraps
                # within its column and the row grows to fit, instead of overflowing into the
                # row above/below.
                rows.append([
                    self._cell(v, fail_cell_style if overrides.get(col_index) == "fail" else cell_style)
                    for col_index, v in enumerate(row)
                ])

            col_widths = section.get("col_widths") or (
                [1.8 * inch, 4.7 * inch] if len(headers) == 2 else None
            )
            table = Table(rows, repeatRows=1, colWidths=col_widths)
            table.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dcebf7")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ])
            )
            story.append(table)
            story.append(Spacer(1, 0.12 * inch))

        if extra_story:
            story.extend(extra_story)

        return story

    def _render_to_bytes(
        self,
        title: str,
        metadata: dict[str, str],
        sections: list[dict[str, Any]],
        banner: str | None = None,
        extra_story: list[Any] | None = None,
    ) -> bytes:
        buffer = BytesIO()
        document = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=0.6 * inch, leftMargin=0.6 * inch, topMargin=0.6 * inch, bottomMargin=0.6 * inch)
        story = self._build_story(title, metadata, sections, banner=banner, extra_story=extra_story)
        document.build(story)
        return buffer.getvalue()

    def generate_pdf(
        self,
        title: str,
        metadata: dict[str, str],
        sections: list[dict[str, Any]],
        banner: str | None = None,
        extra_story: list[Any] | None = None,
        file_name_hint: str | None = None,
    ) -> str:
        # file_name_hint lets a caller keep a stable, unique storage filename (e.g. the checksheet
        # id) independent of the document's own visible title - needed since Module 29.7 replaces
        # the checksheet PDF's displayed title with the equipment name, which is not unique across
        # checksheets and would otherwise produce colliding/ambiguous file names.
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        stem = (file_name_hint or title).lower().replace(" ", "_")
        file_name = f"{stem}_{timestamp}.pdf"
        output_path = self.output_dir / file_name
        pdf_bytes = self._render_to_bytes(title, metadata, sections, banner=banner, extra_story=extra_story)
        output_path.write_bytes(pdf_bytes)
        return str(output_path)

    def save_pdf_bytes(self, pdf_bytes: bytes, file_name_hint: str) -> str:
        """Writes an already-fully-built PDF (e.g. a client-signed PDF from the Digital Signature
        workflow, which embeds a cryptographic signature over bytes this module already rendered)
        to storage, using the same timestamped-filename convention as generate_pdf."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        stem = file_name_hint.lower().replace(" ", "_")
        output_path = self.output_dir / f"{stem}_{timestamp}.pdf"
        output_path.write_bytes(pdf_bytes)
        return str(output_path)

    def _format_ist_date_time(self, dt: Any) -> tuple[str, str]:
        """(date, time) in IST - e.g. ("09-Jul-2026", "03:42 PM IST"). A naive stored timestamp is
        IST wall clock (app.core.ist_time explains why); labelling it UTC here printed every
        checksheet 5h30m late, the same defect the Dashboard had."""
        return format_ist_date_and_time(dt)

    def _esc(self, value: Any) -> str:
        return self._format_value(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _signature_block(self, technician_name: str, employee_id: str, submitted_at: Any, digital_signature: Any = None) -> list[Any]:
        # Left column: who actually filled the checksheet and when (name, employee id, and the
        # actual submission timestamp - never an approval date/time, which this PDF deliberately
        # does not show anywhere). Right column: empty "(Reserved)" placeholder until a checksheet
        # is digitally signed (Module 39), at which point it renders the real Supervisor Digital
        # Signature metadata - Name, Employee ID, Certificate Owner, Signing Date & Time,
        # Certificate Serial Number, and Signature Status, per Module 39's PDF Signing spec.
        styles = getSampleStyleSheet()
        header_style = ParagraphStyle(name="SigHeaderStyle", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=9)
        body_style = ParagraphStyle(name="SigBodyStyle", parent=styles["BodyText"], fontName="Helvetica", fontSize=9)
        reserved_style = ParagraphStyle(name="SigReservedStyle", parent=body_style, textColor=colors.grey, fontName="Helvetica-Oblique")
        signed_style = ParagraphStyle(name="SigSignedStyle", parent=body_style, textColor=colors.HexColor("#1a7f37"))

        # PDF-visible timestamps show DATE ONLY (no time-of-day) - the underlying
        # DigitalSignature.signing_timestamp/ChecksheetHeader.submitted_at rows in the database
        # are untouched; this only affects what gets rendered onto the page below.
        submitted_date, _ = self._format_ist_date_time(submitted_at)

        if digital_signature is not None:
            sign_date, _ = self._format_ist_date_time(digital_signature.signing_timestamp)
            valid_from, _ = self._format_ist_date_time(digital_signature.certificate_valid_from)
            valid_to, _ = self._format_ist_date_time(digital_signature.certificate_valid_to)
            lines = [
                "<b>Digitally Signed By</b>",
                f"Name: {self._esc(digital_signature.supervisor_name)}",
                f"Employee ID: {self._esc(digital_signature.supervisor_employee_id)}",
                f"Approval Date: {sign_date}",
                f"Certificate Owner: {self._esc(digital_signature.certificate_subject)}",
                f"Certificate Serial Number: {self._esc(digital_signature.certificate_serial_number)}",
                f"Certificate Issuer: {self._esc(digital_signature.certificate_issuer)}",
                f"Certificate Validity: {valid_from} to {valid_to}",
                f"Signature Status: {self._esc(digital_signature.verification_status)}",
            ]
            right_cell = Paragraph("<br/>".join(lines), signed_style)
        else:
            right_cell = Paragraph("(Reserved)", reserved_style)

        table = Table(
            [
                [Paragraph("Filled By", header_style), Paragraph("Supervisor Digital Signature", header_style)],
                [Paragraph(f"Technician Name: {technician_name or '—'}", body_style), right_cell],
                [Paragraph(f"Employee ID: {employee_id or '—'}", body_style), Paragraph("", body_style)],
                [Paragraph("Submitted On", header_style), Paragraph("", body_style)],
                [Paragraph(submitted_date, body_style), Paragraph("", body_style)],
            ],
            colWidths=[3.25 * inch, 3.25 * inch],
        )
        table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dcebf7")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("SPAN", (1, 1), (1, 4)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ])
        )
        # Never split across pages: a header row stranded at the foot of one page with the signature
        # details on the next reads as an unsigned block.
        return [Spacer(1, 0.1 * inch), KeepTogether([table])]

    def _build_checksheet_document(
        self, header: Any, digital_signature: Any = None, status_override: str | None = None,
    ) -> tuple[str, dict[str, str], list[dict[str, Any]], str, list[Any]]:
        # digital_signature/status_override let the Digital Signature workflow (Module 39) render
        # the PDF that is ABOUT to be cryptographically signed with its final visual content
        # (Status: APPROVED, the real signature block) already in place - at that point in
        # digital_signature_v2_service.complete_signature the DigitalSignature DB row does
        # not exist yet (it is only created once signing has actually succeeded), so header's own
        # relationship/status can't be used directly. Every other caller passes neither and gets
        # the header's own current, persisted state exactly as before.
        technician_name = getattr(header.technician, "name", None) or header.technician_mobile
        employee_id = getattr(header.technician, "employee_id", None)
        if digital_signature is not None:
            supervisor_name = digital_signature.supervisor_name
        else:
            decided_by_user = getattr(header, "approved_by_user", None) or getattr(header, "rejected_by_user", None)
            supervisor_name = getattr(decided_by_user, "name", None)

        equipment_name = getattr(header.equipment, "equipment_name", None)
        equipment_code = getattr(header.equipment, "equipment_code", None)
        if equipment_name and equipment_code:
            display_title = f"{equipment_name} ({equipment_code})"
        else:
            display_title = equipment_name or f"Checksheet #{header.id}"

        section_name = getattr(header.section, "name", None)

        # Minor Inspection equipment checksheet (migrations/028): identity comes from the NEW
        # directory, and the schedule shown is the visit's REAL variant (an IA0 report says IA0 even
        # though it carries the IC checkpoint set).
        minor_equipment = getattr(header, "minor_inspection_equipment", None)
        if minor_equipment is not None:
            return self._build_minor_inspection_document(
                header, minor_equipment, section_name, technician_name, employee_id, supervisor_name,
                digital_signature, status_override,
            )

        metadata_items: list[tuple[str, Any]] = [
            ("Section", section_name or header.section_id),
            ("Equipment", equipment_name or header.equipment_id),
            ("Locomotive Number", getattr(header.locomotive, "loco_number", None)),
            ("Locomotive Type", getattr(header.locomotive, "loco_model", None)),
            ("Technology", getattr(header.locomotive, "technology", None)),
            ("Work Type", header.work_type),
        ]

        # Hotfix: Traction Motor Number / Maintenance Type are only meaningful for M35-TM
        # checksheets - every other section leaves both columns null on the header row, which
        # previously rendered as a permanent "—" pair on every non-TM PDF. Shown only for that
        # section, and only ever from the checksheet's own submitted header data (never a
        # constant) - a M35-TM checksheet with a genuinely blank value still renders "—" here,
        # same as any other optional field elsewhere in this table.
        if section_name == "M35-TM":
            metadata_items.append(("Traction Motor Number", header.traction_motor_number))
            metadata_items.append(("Maintenance Type", header.maintenance_type))

        metadata_items += [
            ("Template", getattr(header.template, "template_name", None) or header.template_id),
            ("Technician", technician_name),
            ("Supervisor", supervisor_name),
        ]

        metadata = dict(metadata_items)

        submitted_values = [v for v in (header.values or [])
                            if is_printable_value(v, getattr(header.locomotive, "loco_model", None))]

        # Module 29.9/29.10: validated once here, against the FULL set of the equipment template's
        # own fields (via header.template.fields, not just header.values) plus whatever else the
        # checksheet has a value row for (e.g. a section common page). Deriving this purely from
        # header.values would silently drop a GROUP's own validation_rule/validation_threshold
        # metadata (Rules 3/4) whenever that group happens to have no submitted value row of its
        # own for any reason - the group carries the rule, not its leaves, so the cross-field check
        # must always be able to see it regardless of submission completeness. This PDF module only
        # ever renders the resulting PASS/FAIL, it never computes it.
        # migrations/060: per-field locomotive-model scope. A field belonging to another model's
        # subsection was never shown to the technician, so it must not print as an empty row here
        # either - on this locomotive it is not part of the performa at all.
        loco_model = getattr(header.locomotive, "loco_model", None)
        all_fields = [
            f for f in (header.template.fields if header.template else [])
            if f.applies_to_loco_model(loco_model)
        ]
        seen_field_ids = {f.id for f in all_fields}
        for v in (header.values or []):
            if getattr(v, "field", None) and v.field.id not in seen_field_ids:
                all_fields.append(v.field)
                seen_field_ids.add(v.field.id)
        # Read through the shared answer reading: a legacy boolean value prints as OK / Not OK
        # while the stored record is untouched (app/domain/answer_display.py).
        values_by_field_id = {v.field_id: display_answer(v.field_value, v.field)
                              for v in (header.values or [])}
        validation_results = validate_checksheet_values(all_fields, values_by_field_id)

        # A checksheet's values span both its own equipment template's fields AND (if the section
        # has one) a separate common-page template's fields (Module 29.5) - the original paper
        # form shows the common page's fields (Aux Serial No/Make/dates, ...) as plain header
        # info, not as numbered checking points, so they get their own section here rather than
        # being interleaved into the S.No table by (page_number, display_order) - each template
        # numbers those independently starting from 1, so a combined sort would restart mid-table.
        auxiliary_rows = sorted(
            (v for v in submitted_values if v.field.template_id != header.template_id),
            key=lambda value: (value.field.page_number, value.field.display_order),
        )
        checking_point_rows = sorted(
            (v for v in submitted_values if v.field.template_id == header.template_id),
            key=lambda value: (value.field.page_number, value.field.display_order),
        )
        sections = []
        if auxiliary_rows:
            sections.append({
                "title": "Auxiliary Information",
                "headers": ["Field", "Value"],
                "rows": [(value.field.field_label, value.field_value) for value in auxiliary_rows],
            })
        # Observation is column index 4 - marked "fail" (rendered red) wherever
        # validate_checksheet_values decided FAIL for that specific field, and left alone
        # (normal colour) for PASS or for any field the engine has no opinion on.
        checking_point_row_styles = [
            {4: "fail"} if validation_results.get(value.field_id, PASS).status == FAIL_STATUS else {}
            for value in checking_point_rows
        ]
        sections.append({
            # Column labels and Standard/Authority values match the original TMB reference
            # checksheet exactly (see Module 29.5/29.6's TMB template metadata) - both are read
            # from TemplateField.effective_standard_value/_authority_reference, never generated,
            # inheriting from the nearest ancestor group when a grouped leaf has none of its own
            # (the paper form lists Standard/Authority once per checking point, not per sub-row).
            "title": "Checking Points",
            "headers": ["Sr. No.", "Checking Point Details", "Standard", "Authority", "Observation"],
            "col_widths": [0.7 * inch, 2.7 * inch, 1.3 * inch, 1.0 * inch, 1.6 * inch],
            "row_styles": checking_point_row_styles,
            "rows": [
                (
                    value.field.display_order,
                    value.field.breadcrumb_label(),
                    value.field.effective_standard_value(),
                    value.field.effective_authority_reference(),
                    value.field_value,
                )
                for value in checking_point_rows
            ],
        })
        sections.append({
            "title": "Final Status",
            "headers": ["Field", "Value"],
            "rows": [
                ("Status", status_override or header.status),
                ("Decided By", supervisor_name),
                ("Rejection Reason", header.rejection_reason if header.status == "REJECTED" else None),
            ],
        })

        effective_signature = digital_signature if digital_signature is not None else getattr(header, "digital_signature", None)
        extra_story = self._signature_block(technician_name, employee_id, header.submitted_at, effective_signature)

        return display_title, metadata, sections, "BL – Digital Checksheet Management System", extra_story

    def _minor_checkpoint_rows(self, header: Any, resolved: Any) -> tuple[list, list]:
        """Checkpoint rows (with FAIL styling) from the shared resolver - identical in the individual and the
        combined document. Group headings are shown, never result rows."""
        values_by_field_id = {v.field_id: display_answer(v.field_value, v.field) for v in (header.values or [])}
        validation_results = validate_checksheet_values(resolved.checkpoint_fields, values_by_field_id)
        rows, row_styles = [], []
        for r in resolved.checkpoints:
            if r.is_group:
                rows.append((r.serial, r.label, "", ""))
                row_styles.append({})
                continue
            rows.append((r.serial, r.label, r.standard, r.value))
            failed = validation_results.get(r.field_id, PASS).status == FAIL_STATUS
            row_styles.append({3: "fail"} if failed else {})
        return rows, row_styles

    @staticmethod
    def _additional_values_sections(additional: list, title: str = "Additional Recorded Values") -> list[dict[str, Any]]:
        """Recorded values with no directory/template row today - printed, never silently dropped."""
        if not additional:
            return []
        return [{
            "title": title,
            "headers": ["Sr. No.", "Field", "Standard", "Recorded Value"],
            "col_widths": [0.7 * inch, 3.6 * inch, 1.3 * inch, 1.7 * inch],
            "rows": [(r.serial, r.label, r.standard, r.value) for r in additional],
        }]

    def _build_minor_inspection_document(
        self, header: Any, equipment: Any, section_name: str | None, technician_name: str | None,
        employee_id: str | None, supervisor_name: str | None, digital_signature: Any, status_override: str | None,
    ) -> tuple[str, dict[str, str], list[dict[str, Any]], str, list[Any]]:
        equipment_label = equipment.display_label
        performa = getattr(header.template, "minor_inspection_performa_variant", None)
        resolved = resolve_minor_inspection_fields(header, equipment)
        metadata = {
            "Section": section_name or header.section_id,
            "Equipment": equipment_label,
            **({"Performa": performa} if performa else {}),
            "Locomotive Number": getattr(header.locomotive, "loco_number", None),
            "Locomotive Type": getattr(header.locomotive, "loco_model", None),
            "Technology": getattr(header.locomotive, "technology", None),
            # Instance metadata printed at the top of the performa (e.g. PT Details S.N.), shown with the header
            # data - never as checkpoint rows. Resolved by the shared resolver the combined document also uses.
            **{row.label: row.value for row in resolved.header_params},
            "Schedule": header.schedule_variant,
            "Workflow Stage": "Schedule Inspection",
            "Shed Visit": header.shed_visit_id,
            "Technician": technician_name,
            "Supervisor": supervisor_name,
        }

        rows, row_styles = self._minor_checkpoint_rows(header, resolved)
        sections = [
            {
                "title": "Schedule Inspection Checkpoints",
                "headers": ["Sr. No.", "Schedule Activity", "Standard", "Result"],
                "col_widths": [0.7 * inch, 3.6 * inch, 1.3 * inch, 1.7 * inch],
                "row_styles": row_styles,
                "rows": rows,
            },
            *self._additional_values_sections(resolved.additional),
            {
                "title": "Final Status",
                "headers": ["Field", "Value"],
                "rows": [
                    ("Status", status_override or header.status),
                    ("Decided By", supervisor_name),
                    ("Rejection Reason", header.rejection_reason if header.status == "REJECTED" else None),
                ],
            },
        ]
        effective_signature = digital_signature if digital_signature is not None else getattr(header, "digital_signature", None)
        extra_story = self._signature_block(technician_name, employee_id, header.submitted_at, effective_signature)
        title = f"{section_name or 'Section'} Minor Inspection - {equipment_label}"
        return title, metadata, sections, "BL – Digital Checksheet Management System", extra_story

    def generate_checksheet_pdf(self, header: Any) -> str:
        display_title, metadata, sections, banner, extra_story = self._build_checksheet_document(header)
        return self.generate_pdf(
            display_title, metadata, sections, banner=banner, extra_story=extra_story,
            file_name_hint=f"checksheet_{header.id}",
        )

    def generate_checksheet_pdf_bytes(self, header: Any, digital_signature: Any = None, status_override: str | None = None) -> bytes:
        """Renders the same checksheet document as generate_checksheet_pdf but returns raw bytes
        instead of writing to storage - used by the Digital Signature workflow (Module 39/45) to
        produce the not-yet-cryptographically-signed PDF that the Dashboard's local signer client
        hands to the Windows-side signing bridge, before the final signed bytes come back and are
        written to disk via PdfService.save_pdf_bytes. See _build_checksheet_document for what
        digital_signature/status_override are for."""
        display_title, metadata, sections, banner, extra_story = self._build_checksheet_document(header, digital_signature, status_override)
        return self._render_to_bytes(display_title, metadata, sections, banner=banner, extra_story=extra_story)

    def _build_tb_ta_document(
        self, tb_header: Any, ta_header: Any = None,
        digital_signature: Any = None, tb_exception: str | None = None,
    ) -> tuple[str, dict[str, str], list[dict[str, Any]], str, list[Any]]:
        """One parameter per row, with independent TB/TA readings. Either side may be absent;
        skipped TB is explicit and never borrows TA values. One final combined DSC follows
        the Test Before approval record; historical individual signatures are not copied.
        """
        reference = tb_header or ta_header
        if reference is None:
            raise ValueError('A Test Before or Test After checksheet is required')
        technician_name = (getattr(tb_header.technician, "name", None) or tb_header.technician_mobile) if tb_header else 'Not recorded'
        equipment_name = getattr(reference.equipment, "equipment_name", None)
        equipment_code = getattr(reference.equipment, "equipment_code", None)
        if equipment_name and equipment_code:
            display_title = f"{equipment_name} ({equipment_code}) - Test Before / Test After"
        else:
            display_title = f"Test Before / Test After - Shed Visit #{reference.shed_visit_id}"

        section_name = getattr(reference.section, "name", None)
        metadata = {
            "Shed Visit ID": reference.shed_visit_id,
            "Section": section_name or reference.section_id,
            "Equipment": equipment_name or reference.equipment_id,
            "Locomotive Number": getattr(reference.locomotive, "loco_number", None),
            "Locomotive Type": getattr(reference.locomotive, "loco_model", None),
            "Technology": getattr(reference.locomotive, "technology", None),
            "Schedule Variant": reference.schedule_variant,
            "Template": getattr(reference.template, "template_name", None) or reference.template_id,
            "Technician (Test Before)": technician_name,
            "Test Before Status": tb_exception or (tb_header.status if tb_header else 'Not recorded'),
            "Test Before Approved By": getattr(getattr(tb_header, 'approved_by_user', None), 'name', None),
            "Test Before Approval Date": self._format_ist_date_time(getattr(tb_header, 'approved_at', None))[0],
            "Test After Status": ('APPROVED' if digital_signature else ta_header.status) if ta_header else "Not yet submitted",
        }

        # Field-key matching, never row position and never display text (see this module's
        # combined-report brief): both dicts key on TemplateField.field_key, which is stable and
        # unique per template, not on field_id/order/label. ta_values_by_key is intentionally
        # empty (not "same as tb") whenever ta_header is None - that emptiness is what makes every
        # Test After cell render blank instead of ever inheriting the Test Before value.
        # Pairing: a reading belongs to the exact template field it was recorded on (field id). field_key is the
        # fallback that pairs a reading taken on ANOTHER template's field with the same key - used only where the
        # key is unique on that side, because a template can carry two fields with one key and a key lookup would
        # then print one reading twice and lose the other.
        reference_template_id = reference.template_id

        def _side(header: Any) -> tuple[dict, dict]:
            if header is None:
                return {}, {}
            rows = [v for v in (header.values or []) if getattr(v, "field", None)]
            by_id = {v.field_id: display_answer(v.field_value, v.field) for v in rows}
            # Only readings taken on ANOTHER template's field pair by key; a reading on this template's own field is
            # printed on that field's row (by id) and must never also fill a sibling field that shares its key.
            foreign = [v for v in rows if v.field.template_id != reference_template_id]
            key_counts = collections.Counter(v.field.field_key for v in foreign)
            by_key = {v.field.field_key: display_answer(v.field_value, v.field) for v in foreign if key_counts[v.field.field_key] == 1}
            return by_id, by_key

        tb_by_id, tb_values_by_key = _side(tb_header)
        ta_by_id, ta_values_by_key = _side(ta_header)          # empty whenever ta_header is None (never copied)

        def _reading(by_id: dict, by_key: dict, field: Any) -> Any:
            return by_id[field.id] if field.id in by_id else by_key.get(field.field_key)

        def _top_group(field: Any) -> Any:
            # Walk to the top-most ancestor group field - this is one of the source proforma's 5
            # structural blocks (BLOCK_1..BLOCK_5), never invented/renamed here (see the seed
            # script header comment on why these stay neutral group keys).
            node = field
            while node.parent is not None:
                node = node.parent
            return node

        # migrations/060: the locomotive's model scopes which fields are part of this performa at
        # all (the Bogie & Underframe "WAP7 / WAG9 / WAG9H LOCOS" subsection). Out-of-scope rows
        # were never rendered to the technician and must not print as empty rows in the report.
        # A field deactivated/deleted AFTER a value was recorded on it keeps its recorded row (shared resolver).
        template_fields, tb_additional, ta_additional = resolve_tb_ta_fields(reference, tb_header, ta_header)
        # Sort by the field's own (page_number, display_order) is not enough on its own - two
        # fields in different blocks can share the same in-block display_order (each block numbers
        # its own checkpoints from 1, like the "Auxiliary Information"/"Checking Points" split in
        # _build_checksheet_document). The block's own display_order is the primary sort key so
        # the template's 5 source blocks always come out in their own order, never interleaved.
        template_fields.sort(key=lambda f: (f.page_number, _top_group(f).display_order, f.display_order))

        sections: list[dict[str, Any]] = []
        current_group_id = object()
        current_rows: list[tuple[Any, ...]] = []
        current_styles: list[dict] = []
        validation_fields = list(reference.template.fields) if reference.template else []
        tb_validation = validate_checksheet_values(validation_fields, {v.field_id:v.field_value for v in (getattr(tb_header,'values',None) or [])})
        ta_validation = validate_checksheet_values(validation_fields, {v.field_id:v.field_value for v in (getattr(ta_header,'values',None) or [])})

        def _flush(group_field: Any) -> None:
            if not current_rows:
                return
            title = getattr(group_field, "field_label", None) or "Checking Points"
            sections.append({
                "title": title,
                "headers": ["Sr. No.", "Checkpoint / Parameter", "Standard", "Test Before", "Test After"],
                "col_widths": [0.6 * inch, 2.3 * inch, 1.5 * inch, 1.15 * inch, 1.15 * inch],
                "rows": list(current_rows),
                "row_styles": list(current_styles),
            })

        last_group_field = None
        for field in template_fields:
            top = _top_group(field)
            # Use the top ancestor's identity when the field actually has a group ancestor,
            # otherwise treat the field itself as its own singleton "group" so ungrouped fields
            # never get silently merged into an unrelated neighboring group.
            group_key = top.id if top is not field else f"__field_{field.id}"
            if group_key != current_group_id:
                _flush(last_group_field)
                current_rows = []
                current_styles = []
                current_group_id = group_key
                last_group_field = top if top is not field else field

            label = field.breadcrumb_label()
            standard = field.effective_standard_value()
            unit = field.unit
            if standard and unit:
                standard_display = f"{standard} ({unit})"
            else:
                standard_display = standard or unit

            current_rows.append((
                field.display_order,
                label,
                standard_display,
                _reading(tb_by_id, tb_values_by_key, field) if tb_header else 'Not performed',
                _reading(ta_by_id, ta_values_by_key, field),
            ))
            current_styles.append({column:'fail' for column, results in ((3,tb_validation),(4,ta_validation))
                                   if results.get(field.id, PASS).status == FAIL_STATUS})

        _flush(last_group_field)
        sections += self._additional_values_sections(tb_additional, "Additional Recorded Values - Test Before")
        sections += self._additional_values_sections(ta_additional, "Additional Recorded Values - Test After")

        if not sections:
            sections.append({
                "title": "Checking Points",
                "headers": ["Sr. No.", "Checkpoint / Parameter", "Standard", "Test Before", "Test After"],
                "col_widths": [0.6 * inch, 2.3 * inch, 1.5 * inch, 1.15 * inch, 1.15 * inch],
                "rows": [],
            })

        # Test Before approval plus one signature over the whole paired document.
        styles = getSampleStyleSheet()
        label_style = ParagraphStyle(
            name="TbTaSigLabel", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=10,
            textColor=colors.HexColor("#0f4c81"), spaceBefore=8, keepWithNext=True,
        )
        extra_story: list[Any] = [Paragraph("Test Before Approval", label_style)]
        extra_story.append(Paragraph(self._esc(tb_exception or
            f"Recorded by {technician_name}; supervisor: {getattr(getattr(tb_header, 'approved_by_user', None), 'name', None) or 'Not yet approved'}."), styles['BodyText']))
        if ta_header is not None:
            ta_technician_name = getattr(ta_header.technician, "name", None) or ta_header.technician_mobile
            extra_story.append(Paragraph("Combined Test Before / Test After Sign-off", label_style))
            signature_story = self._signature_block(
                ta_technician_name,
                getattr(ta_header.technician, "employee_id", None),
                ta_header.submitted_at,
                digital_signature,
            )
            for flowable in signature_story[:-1]:
                flowable.keepWithNext = True
            extra_story += signature_story

        return display_title, metadata, sections, "BL – Digital Checksheet Management System", extra_story

    def _build_minor_section_signoff_document(
        self, signoff: Any, headers: list, supervisor_name: str | None,
        digital_signature: Any = None,
        amc_equipment: list[str] | None = None,
    ) -> tuple[str, dict[str, str], list[dict[str, Any]], str, list[Any]]:
        """The ONE combined Minor Inspection document a Supervisor signs for a whole section.

        Composed from the EXACT checksheet instances handed in - the ones pinned to the sign-off -
        in the order they are given, which is the frozen equipment order recorded at signing time.
        Nothing is re-queried or re-sorted here: alphabetical reordering would silently change what
        a signature commits to, and re-resolving "this section's checksheets" at render time is the
        very thing the pinning table exists to prevent.

        Checkpoint order inside each equipment follows the directory's own display_order, the same
        authoritative source _build_minor_inspection_document uses for a single checksheet, so the
        combined document prints each performa exactly as its individual PDF would.

        UNDER AMC EQUIPMENT IS NAMED, NOT OMITTED. An AMC requirement has no checksheet for a
        Supervisor to sign, so it cannot appear among the sections above - but leaving it out silently
        would make the document read as though that equipment were never part of this section's work.
        It is listed in its own block instead, stated as handled by Firm Staff under contract. The
        Supervisor signs for the workshop's inspections and for an accurate account of what the
        workshop did NOT inspect; inventing a result, or implying one by omission, would be the one
        thing a signed document must never do.
        """
        first = headers[0] if headers else None
        # The sign-off's own locomotive; the draft rendered at signing carries it explicitly, and the pinned
        # checksheets' locomotive (the same source every individual checksheet PDF prints) is the fallback.
        locomotive = getattr(signoff, "locomotive", None) or getattr(first, "locomotive", None)
        metadata = {
            "Locomotive Number": signoff.locomotive_number_snapshot,
            "Locomotive Type": getattr(locomotive, "loco_model", None),
            "Technology": signoff.technology,
            "Schedule": signoff.schedule_variant,
            "Workflow Stage": "Schedule Inspection",
            "Section": signoff.section_name_snapshot,
            "Shed Visit": signoff.shed_visit_id,
            "Equipment Checksheets": len(headers),
            "Supervisor": supervisor_name,
        }

        sections: list[dict[str, Any]] = []
        for header in headers:
            if header.schedule_family == 'MAJOR':
                _, equipment_metadata, equipment_sections, _, _ = self._build_checksheet_document(header)
                sections.append({
                    'title': f"CHECKSHEET: {header.template.template_name} (#{header.id})",
                    'headers': ['Field', 'Value'],
                    # The checksheet's own identity (equipment, and for M35-TM the recorded Traction Motor
                    # Number / Maintenance Type) travels with it - the individual document's header data.
                    'rows': [*((k, equipment_metadata[k]) for k in ('Equipment', 'Traction Motor Number', 'Maintenance Type')
                               if k in equipment_metadata),
                             ('Technician', getattr(header.technician, 'name', None)),
                             ('Submitted On', self._format_ist_date_time(header.submitted_at)[0]),
                             ('Reviewed On', self._format_ist_date_time(header.approved_at)[0])],
                })
                sections.extend(equipment_sections)
                continue
            equipment = getattr(header, "minor_inspection_equipment", None)
            equipment_label = equipment.display_label if equipment is not None else (
                getattr(header.template, "template_name", None) or f"Checksheet #{header.id}"
            )
            performa = getattr(header.template, "minor_inspection_performa_variant", None)
            # The same resolution the individual document uses (app/services/pdf_field_resolution.py).
            resolved = resolve_minor_inspection_fields(header, equipment)
            rows, row_styles = self._minor_checkpoint_rows(header, resolved)

            title = f"EQUIPMENT: {equipment_label}"
            if performa:
                title = f"{title}  (Performa {performa})"
            if resolved.header_params:
                # Equipment-specific header parameters (e.g. PT Details S.N.) directly under the heading,
                # before the checkpoints - exactly the data the individual document prints in its header.
                sections.append({
                    "title": title,
                    "headers": ["Field", "Value"],
                    "rows": [(r.label, r.value) for r in resolved.header_params],
                })
                title = None
            sections.append({
                "title": title,
                "headers": ["Sr. No.", "Schedule Activity", "Standard", "Result"],
                "col_widths": [0.7 * inch, 3.6 * inch, 1.3 * inch, 1.7 * inch],
                "row_styles": row_styles,
                "rows": rows,
            })
            for extra in self._additional_values_sections(resolved.additional):
                sections.append(extra)

            # Who filled this particular equipment checksheet, and when it was reviewed. Carried
            # per equipment because one section's checksheets are filled by different technicians,
            # and the combined document must not lose that attribution.
            reviewed_date, _ = self._format_ist_date_time(header.approved_at)
            submitted_date, _ = self._format_ist_date_time(header.submitted_at)
            sections.append({
                "title": None,
                "headers": ["Field", "Value"],
                "rows": [
                    ("Technician", getattr(getattr(header, "technician", None), "name", None)),
                    ("Submitted On", submitted_date),
                    ("Review Status", header.status),
                    ("Reviewed On", reviewed_date),
                    ("Checksheet Ref.", f"#{header.id}"),
                ],
            })

        extra_story = self._signature_block(
            getattr(getattr(first, "technician", None), "name", None) if first else None,
            getattr(getattr(first, "technician", None), "employee_id", None) if first else None,
            getattr(first, "submitted_at", None) if first else None,
            digital_signature,
        )
        if amc_equipment:
            # Appended AFTER the inspected equipment, so the document reads as "here is what was
            # inspected, and here is what was not, and why".
            sections.append({
                "title": "UNDER AMC - NOT INSPECTED BY WORKSHOP",
                "rows": [
                    (name, "UNDER AMC - handled by Firm Staff under contract")
                    for name in amc_equipment
                ],
            })
            metadata["Under AMC"] = f"{len(amc_equipment)} equipment (Firm Staff)"

        inspection_label = f'{signoff.schedule_variant} INSPECTION' if signoff.schedule_variant in ('TOH', 'IOH') else 'MINOR INSPECTION'
        display_title = f"{inspection_label} CHECKSHEET - {signoff.section_name_snapshot}"
        return display_title, metadata, sections, "BL – Digital Checksheet Management System", extra_story

    def generate_minor_section_signoff_pdf_bytes(
        self, signoff: Any, headers: list, supervisor_name: str | None = None,
        digital_signature: Any = None,
        amc_equipment: list[str] | None = None,
    ) -> bytes:
        """Raw bytes of the combined section document, for the DSC prepare/complete flow.

        Read-only: renders whatever the pinned headers already hold and writes nothing.
        """
        display_title, metadata, sections, banner, extra_story = (
            self._build_minor_section_signoff_document(
                signoff, headers, supervisor_name, digital_signature, amc_equipment,
            )
        )
        return self._render_to_bytes(
            display_title, metadata, sections, banner=banner, extra_story=extra_story,
        )

    def generate_tb_ta_pdf_bytes(self, tb_header: Any, ta_header: Any = None, *, digital_signature: Any = None, tb_exception: str | None = None) -> bytes:
        """Combined Test Before / Test After report, scoped to one shed_visit_id. Read-only: never
        writes/mutates any checksheet row - purely renders whatever tb_header/ta_header already
        hold. See _build_tb_ta_document for the field-key pairing and anti-copy guarantee."""
        display_title, metadata, sections, banner, extra_story = self._build_tb_ta_document(tb_header, ta_header, digital_signature, tb_exception)
        return self._render_to_bytes(display_title, metadata, sections, banner=banner, extra_story=extra_story)

    def generate_tb_ta_pdf(self, tb_header: Any, ta_header: Any = None) -> str:
        display_title, metadata, sections, banner, extra_story = self._build_tb_ta_document(tb_header, ta_header)
        return self.generate_pdf(
            display_title, metadata, sections, banner=banner, extra_story=extra_story,
            file_name_hint=f"tb_ta_{tb_header.shed_visit_id}",
        )

    def generate_report_pdf(self, title: str, rows: list[dict[str, Any]]) -> str:
        if not rows:
            sections = [{"title": "No data", "headers": ["Message"], "rows": [("No checksheets matched the selected filters.", "")] }]
            return self.generate_pdf(title, {"Generated": format_ist(datetime.now(timezone.utc))}, sections)

        headers = list(rows[0].keys())
        sections = [{
            "title": "Filtered Checksheets",
            "headers": headers,
            "rows": [(row.get(header, "")) for header in headers for row in [row]]
        }]
        return self.generate_pdf(title, {"Generated": format_ist(datetime.now(timezone.utc))}, sections)
