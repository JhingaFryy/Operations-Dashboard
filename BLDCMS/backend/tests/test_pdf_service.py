from pathlib import Path

from app.services.pdf_service import PdfService


def test_generate_pdf_writes_file(tmp_path):
    output_dir = tmp_path / "pdfs"
    output_dir.mkdir()

    service = PdfService(output_dir=str(output_dir))
    report_path = service.generate_pdf(
        title="Sample Report",
        metadata={"Status": "APPROVED"},
        sections=[{"title": "Summary", "rows": [("Field", "Value")]}],
    )

    assert Path(report_path).exists()
    assert Path(report_path).suffix == ".pdf"
