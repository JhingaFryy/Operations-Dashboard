"""Downloadable, read-only pending work and exemption summary."""
from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

import app.core.pdf_time  # noqa: F401 - correct PDF metadata UTC offset (reportlab 5.0.0 bug)
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Spacer, LongTable, TableStyle, PageBreak

from app.core.ist_time import format_ist
from app.services.pdf_fonts import Paragraph  # Hindi + English: switches font only when needed

SATISFIED = {'SUBMITTED', 'UNDER_REVIEW', 'APPROVED'}
STAGES = {'TEST_BEFORE':'Test Before', 'SCHEDULE_INSPECTION':'Schedule', 'TEST_AFTER':'Test After'}


def category(row):
    if not row.get('is_active'):
        return None
    if row.get('under_amc'):
        return 'Under AMC - not required'
    if not row.get('is_required'):
        return 'Optional - not required'
    if row.get('checksheet_status') in SATISFIED:
        return None
    status = row.get('display_status', 'Pending')
    if status in {'Skipped', 'Not Required (Legacy Start)'}:
        return None
    if status == 'Awaiting Inspection':
        return 'Awaiting inspection - not pending yet'
    return status


def build_pending_summary_pdf(payload: dict) -> bytes:
    """Caller must provide an authorized, unfiltered scope with include_satisfied=True."""
    if not payload.get('bldcms_available'):
        raise ValueError('Checksheet status is unavailable; a reliable report cannot be generated.')
    styles = getSampleStyleSheet()
    navy = colors.HexColor('#17324d')
    styles.add(ParagraphStyle(name='ReportTitle', fontName='Helvetica-Bold', fontSize=20, leading=24, textColor=navy, spaceAfter=8))
    styles.add(ParagraphStyle(name='ReportSmall', fontName='Helvetica', fontSize=8, leading=11, spaceAfter=5))
    styles.add(ParagraphStyle(name='ReportCell', fontName='Helvetica', fontSize=8, leading=11))
    styles.add(ParagraphStyle(name='ReportHead', fontName='Helvetica-Bold', fontSize=8, leading=10, textColor=colors.white))
    styles.add(ParagraphStyle(name='ReportLoco', fontName='Helvetica-Bold', fontSize=14, leading=18, textColor=navy, spaceAfter=6))
    def p(value, style='ReportCell'):
        return Paragraph(escape(str(value if value is not None else '-')).replace('\n','<br/>'), styles[style])
    generated = payload.get('generated_at')
    try:
        instant = datetime.fromisoformat(generated.replace('Z','+00:00')) if isinstance(generated,str) else generated
        stamp = format_ist(instant)   # 24-hour IST; a naive value is UTC (never the server's zone)
        if stamp == '—':
            raise ValueError('no timestamp')
    except (ValueError, AttributeError):
        stamp = format_ist(datetime.now(timezone.utc))
    groups = payload.get('groups', [])
    scope = 'All sections' if payload.get('scope_section_id') is None else 'Your authorized section only'
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=landscape(A4), rightMargin=14*mm, leftMargin=14*mm,
        topMargin=16*mm, bottomMargin=16*mm, title='BL-DCMS Pending Checksheet Summary', author='BL-DCMS')
    width = doc.width
    def table(headers, rows, widths):
        data = [[p(h,'ReportHead') for h in headers]] + [[p(c) for c in row] for row in rows]
        result = LongTable(data, colWidths=[width*x for x in widths], repeatRows=1, hAlign='LEFT', splitInRow=1)
        result.setStyle(TableStyle([
            ('BACKGROUND',(0,0),(-1,0),navy), ('VALIGN',(0,0),(-1,-1),'TOP'),
            ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#f0f4f8')]),
            ('LINEBELOW',(0,0),(-1,0),0.5,navy), ('BOTTOMPADDING',(0,0),(-1,-1),6),
            ('TOPPADDING',(0,0),(-1,-1),6), ('LEFTPADDING',(0,0),(-1,-1),7),
            ('RIGHTPADDING',(0,0),(-1,-1),7)]))
        return result
    story = [p('Pending checksheet summary','ReportTitle'), p(f'Generated {stamp} | {scope}','ReportSmall'),
        p('Pending work is listed with optional and Under AMC exemptions. Exempt work does not require filling and does not count as pending. Submitted required work is included in totals but omitted from the detail list.','ReportSmall')]
    total = sum(g.get('counts',{}).get('total',0) for g in groups)
    pending = sum(g.get('counts',{}).get('pending',0) for g in groups)
    story += [p(f'{len(groups)} active visit{"s" if len(groups) != 1 else ""} | {pending} pending of {total} applicable checksheets','ReportLoco'),Spacer(1,4*mm)]
    if not groups:
        story.append(p('No active shed visits in your authorized scope.','ReportSmall'))
    for index, group in enumerate(groups):
        if index:
            story.append(PageBreak())
        loco = group.get('loco_number','-')
        schedule = group.get('schedule_variant') or group.get('schedule_family') or '-'
        story.append(p(f'Locomotive {loco} | {schedule} | Visit {group.get("shed_visit_id","-")}','ReportLoco'))
        if not group.get('work_package_generated'):
            story.append(p('Requirements have not been generated for this visit. Pending work is unknown.','ReportSmall'))
            continue
        incomplete = group.get('unconfigured_stages',[]) + group.get('partially_configured_stages',[])
        if incomplete:
            story.append(p('Configuration incomplete: '+', '.join(STAGES.get(x,x) for x in incomplete)+'. Zero pending does not mean this visit is ready.','ReportSmall'))
        by_section = defaultdict(list)
        for row in group.get('requirements',[]):
            if row.get('is_active'):
                by_section[row.get('section_name') or 'Unassigned section'].append(row)
        summaries = []
        for section, counts in sorted(group.get('section_counts',{}).items()):
            if not counts.get('total'):
                continue
            rows = by_section[section]
            summaries.append([section, counts.get('total',0),counts.get('pending',0),
                sum(not r.get('is_required') and not r.get('under_amc') for r in rows),
                sum(bool(r.get('under_amc')) for r in rows)])
        if summaries:
            story += [table(['Section','Total','Pending','Optional (not required)','Under AMC (not required)'], summaries,[.32,.12,.12,.22,.22]),Spacer(1,5*mm)]
        details = []
        extended_remarks = []
        for section, rows in sorted(by_section.items()):
            for row in rows:
                state = category(row)
                if state is None:
                    continue
                label = row.get('minor_inspection_equipment_label') or row.get('minor_inspection_equipment_name') or row.get('equipment_name') or row.get('template_name') or 'Checksheet'
                template = row.get('template_name')
                if template and template != label:
                    label += '\n'+template
                remark = row.get('optional_remark') if not row.get('is_required') else None
                if not row.get('is_required') and not remark:
                    remark = 'No remark recorded (existing optional entry).'
                if remark and len(remark) > 280:
                    number = len(extended_remarks) + 1
                    extended_remarks.append((f'{number}. {section} - {label}', remark))
                    remark = f'See extended remark {number} below.'
                details.append([section,label,STAGES.get(row.get('workflow_stage_type'),row.get('maintenance_type') or 'Schedule'),state,remark or '-'])
        if details:
            story.append(table(['Section','Checksheet / equipment','Stage','Work status','Optional remark'],details,[.12,.33,.12,.20,.23]))
        else:
            story.append(p('No pending work or optional/AMC exemptions in this scope.','ReportSmall'))
        if extended_remarks:
            story += [Spacer(1, 4*mm), p('Extended optional remarks', 'ReportLoco')]
            for label, remark in extended_remarks:
                story += [p(label, 'ReportSmall'), p(remark, 'ReportSmall'), Spacer(1, 2*mm)]
    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont('Helvetica',8)
        canvas.setFillColor(colors.HexColor('#536477'))
        canvas.drawString(14*mm,9*mm,'BL-DCMS | Operational summary | '+stamp)
        canvas.drawRightString(landscape(A4)[0]-14*mm,9*mm,f'Page {document.page}')
        canvas.restoreState()
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return stream.getvalue()
