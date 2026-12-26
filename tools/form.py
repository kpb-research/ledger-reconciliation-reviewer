"""Build-time only. Regenerate the fixed-width blank fictional evidence form."""
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

target = Path(__file__).resolve().parents[1] / "form.pdf"
page = Canvas(str(target), pagesize=(612, 792), invariant=1, pageCompression=0)
page.setTitle("Fictional USD | evidence form")
page.setAuthor("Synthetic example")
page.setCreator("Review example")
page.setFillColorRGB(.06, .16, .21)
page.rect(0, 650, 612, 142, fill=1, stroke=0)
page.setFillColorRGB(.55, .88, .79)
page.setFont("Helvetica-Bold", 11)
page.drawString(44, 744, "SYNTHETIC    /    USD                                      SAVED SOURCE     01   /   01")
page.setFillColorRGB(1, 1, 1)
page.setFont("Helvetica-Bold", 26)
page.drawString(44, 700, "Closed trades and cash")
page.setFont("Helvetica", 11)
page.drawString(44, 674, "Fictional exercise only. All trades close before the observed cash movement.")
page.setFillColorRGB(.06, .16, .21)
page.setFont("Helvetica-Bold", 10)
page.drawString(44, 613, "LOCATOR")
page.drawString(128, 613, "OBSERVATION    /    T0 THROUGH T8")
page.setStrokeColorRGB(.76, .81, .83)
for n in range(1, 10):
    y = 618 - 47 * n
    page.line(44, y + 25, 568, y + 25)
    page.setFont("Courier-Bold", 11)
    page.drawString(44, y - 4, f"p1:L{n}")
    page.setFont("Courier", 11)
    page.drawString(128, y - 4, f"SLOT_{n}".ljust(64, "_"))
page.line(44, 169, 568, 169)
page.setFont("Helvetica-Bold", 11)
page.drawString(44, 132, "Reading this sheet")
page.setFont("Helvetica", 11)
page.drawString(44, 109, "Each pair is one long round trip. There are no costs or open positions.")
page.drawString(44, 89, "Cash is a separate observation. An unclassified amount cannot explain a balance.")
page.drawString(44, 69, "The verifier links these bytes to a saved report. It does not interpret this page.")
page.save()
