"""
Seed sample documents for E2E and edge-case testing.

Creates the following files in ``DATA_DIR/samples/``:
  - ``sample_msa.txt``       — Simple MSA-style text document
  - ``sample_sow.txt``       — Simple SOW-style text document
  - ``sample_minimal.htm``   — Minimal HTML contract fragment
  - ``sample_no_text.bin``   — Simulates an image-only PDF (no text layer)

A real scanned PDF would be placed here manually for full E2E testing.

Usage:
    python scripts/seed_sample_docs.py
"""
from __future__ import annotations

import os
import sys

# Add backend to sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


SAMPLE_MSA_TXT = """\
MASTER SERVICES AGREEMENT

This Master Services Agreement ("Agreement") is entered into as of January 1, 2026,
by and between Acme Corp ("Client") and TechCo Inc ("Service Provider").

1. SERVICES

1.1 Scope of Services
Service Provider shall provide software development and consulting services as described
in the applicable Statements of Work ("SOW") executed under this Agreement.

1.2 Performance Standards
Service Provider shall perform all services in a professional and workmanlike manner
consistent with industry standards.

2. PAYMENT TERMS

2.1 Fees
Client shall pay Service Provider the fees set forth in each SOW within thirty (30) days
of receipt of an accurate invoice.

2.2 Late Payment
Invoices not paid within the payment period shall bear interest at the rate of 1.5%
per month or the maximum rate permitted by law, whichever is less.

3. CONFIDENTIALITY

3.1 Obligations
Each party agrees to maintain in strict confidence all Confidential Information received
from the other party and to use such information solely for the purposes of this Agreement.

3.2 Exceptions
The obligations of confidentiality shall not apply to information that:
(a) is or becomes publicly known through no breach of this Agreement;
(b) was rightfully known to the receiving party prior to disclosure;
(c) is independently developed by the receiving party without reference to Confidential Information.

4. INDEMNIFICATION

4.1 Indemnification by Service Provider
Service Provider shall indemnify, defend, and hold harmless Client from and against any
claims, damages, losses, and expenses arising out of or relating to Service Provider's
breach of this Agreement or negligent acts or omissions.

4.2 Indemnification by Client
Client shall indemnify, defend, and hold harmless Service Provider from and against any
claims arising out of Client's use of the services in violation of applicable law.

5. LIMITATION OF LIABILITY

Notwithstanding anything to the contrary in this Agreement, neither party shall be liable
to the other for any indirect, incidental, special, consequential, or punitive damages.
In no event shall either party's total liability exceed the fees paid in the twelve (12)
months preceding the claim.

6. TERMINATION

6.1 Termination for Convenience
Either party may terminate this Agreement upon thirty (30) days written notice to the other party.

6.2 Termination for Cause
Either party may terminate this Agreement immediately upon written notice if the other party
materially breaches this Agreement and fails to cure such breach within fifteen (15) days
after receipt of written notice specifying the breach.

7. GOVERNING LAW

This Agreement shall be governed by the laws of the State of Delaware, without regard to
its conflict of laws principles.

8. DISPUTE RESOLUTION

Any dispute arising out of or relating to this Agreement shall be resolved by binding
arbitration administered by the American Arbitration Association.

IN WITNESS WHEREOF, the parties have executed this Agreement as of the date first written above.

ACME CORP                           TECHCO INC
By: ___________________             By: ___________________
Name: John Smith                    Name: Jane Doe
Title: CEO                          Title: President
"""

SAMPLE_SOW_TXT = """\
STATEMENT OF WORK

Project: CRM Integration Phase 1
SOW Number: SOW-2026-001
Effective Date: February 1, 2026

This Statement of Work ("SOW") is entered into pursuant to the Master Services Agreement
dated January 1, 2026, between Acme Corp ("Client") and TechCo Inc ("Service Provider").

1. PROJECT DESCRIPTION

Service Provider shall design, develop, and deliver a CRM integration connecting Client's
Salesforce instance with its internal ERP system, as more fully described herein.

2. DELIVERABLES

Service Provider shall deliver the following:
(a) Technical Architecture Document within 14 days of SOW execution;
(b) Integration API specification within 21 days of SOW execution;
(c) Working integration prototype within 60 days of SOW execution;
(d) Final production-ready integration within 90 days of SOW execution.

3. MILESTONES AND PAYMENT SCHEDULE

Milestone 1: Architecture Document Approved — $25,000
Milestone 2: API Specification Approved — $25,000
Milestone 3: Prototype Accepted — $50,000
Milestone 4: Final Delivery and Acceptance — $100,000

4. ACCEPTANCE CRITERIA

Client shall have ten (10) business days following delivery of each Deliverable to review
and either accept or reject the Deliverable with written explanation of deficiencies.

5. SERVICE LEVELS

Service Provider shall maintain 99.5% uptime for the integration service measured monthly.
Downtime exceeding the SLA shall result in service credits of 10% of the monthly fee
per hour of excess downtime.

6. INTELLECTUAL PROPERTY

All work product developed specifically for Client under this SOW shall be considered
work-for-hire and shall be the exclusive property of Client upon full payment.

7. TERM

This SOW shall commence on the Effective Date and shall terminate upon Final Acceptance
or June 30, 2026, whichever occurs first.
"""

SAMPLE_HTM = """\
<!DOCTYPE html>
<html>
<head><title>Sample Contract Fragment</title></head>
<body>
<h1>NON-DISCLOSURE AGREEMENT</h1>
<p>This Non-Disclosure Agreement ("Agreement") is entered into between the parties.</p>

<h2>1. Definition of Confidential Information</h2>
<p>For purposes of this Agreement, "Confidential Information" means any data or information
that is proprietary to the Disclosing Party and not generally known to the public.</p>

<h2>2. Obligations of Receiving Party</h2>
<p>The Receiving Party agrees to:</p>
<ul>
<li>(a) hold the Confidential Information in strict confidence;</li>
<li>(b) not disclose the Confidential Information to any third parties;</li>
<li>(c) use the Confidential Information only for the purpose of evaluating a potential
business relationship between the parties.</li>
</ul>

<h2>3. Term</h2>
<p>The obligations of this Agreement shall remain in effect for a period of three (3) years
from the date of disclosure of the Confidential Information.</p>
</body>
</html>
"""


def main() -> None:
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logger = logging.getLogger(__name__)

    from app.config import get_settings
    settings = get_settings()

    samples_dir = os.path.join(settings.DATA_DIR, "samples")
    os.makedirs(samples_dir, exist_ok=True)

    files = {
        "sample_msa.txt": SAMPLE_MSA_TXT.encode("utf-8"),
        "sample_sow.txt": SAMPLE_SOW_TXT.encode("utf-8"),
        "sample_minimal.htm": SAMPLE_HTM.encode("utf-8"),
    }

    for fname, content in files.items():
        fpath = os.path.join(samples_dir, fname)
        with open(fpath, "wb") as fh:
            fh.write(content)
        logger.info("Written: %s (%d bytes)", fpath, len(content))

    # Create a stub binary that simulates a PDF with no text layer
    no_text_path = os.path.join(samples_dir, "sample_no_text.bin")
    with open(no_text_path, "wb") as fh:
        # Minimal PDF header with no content stream (no text layer)
        fh.write(b"%PDF-1.4\n")
        fh.write(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        fh.write(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
        fh.write(b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n")
        fh.write(b"xref\n0 4\n0000000000 65535 f \n")
        fh.write(b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n9\n%%EOF\n")
    logger.info("Written: %s (stub no-text PDF)", no_text_path)

    logger.info("Sample documents seeded in %s", samples_dir)
    logger.info(
        "NOTE: For a real scanned/image-only PDF test, place a scanned PDF at %s",
        os.path.join(samples_dir, "sample_scanned.pdf"),
    )


if __name__ == "__main__":
    main()
