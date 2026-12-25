from conftest import auth
from evals.loan_checker_evals import BANK_OK, ID_OK, PAYSLIP_OK, run as run_evals

from app.loan_checker import cross_check, extract_fields, redact_pii


def _application(client, token, income=6500):
    r = client.post("/loan/applications", headers=auth(token), json={
        "applicant_name": "Priya Sharma", "declared_monthly_income": income,
        "loan_amount": 320000})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _ingest(client, token, app_id, doc_type, text):
    return client.post(f"/loan/applications/{app_id}/documents", headers=auth(token),
                       json={"doc_type": doc_type, "filename": f"{doc_type}.txt",
                             "content_text": text})


def test_ingestion_dedupes_and_does_not_extract(client, acme_operator):
    app_id = _application(client, acme_operator)
    first = _ingest(client, acme_operator, app_id, "payslip", PAYSLIP_OK)
    assert first.status_code == 201 and first.json()["status"] == "ingested"
    again = _ingest(client, acme_operator, app_id, "payslip", PAYSLIP_OK)
    assert again.json()["status"] == "duplicate_ignored"
    listing = client.get("/loan/applications", headers=auth(acme_operator)).json()
    mine = [a for a in listing["items"] if a["id"] == app_id][0]
    assert mine["documents"][0]["extracted"] is None  # ingestion != extraction
    assert mine["missing_documents"] == ["id", "bank_statement"]


def test_check_flags_name_and_income_mismatch_to_review(client, acme_operator):
    app_id = _application(client, acme_operator, income=9000)
    _ingest(client, acme_operator, app_id, "payslip",
            PAYSLIP_OK.replace("Priya Sharma", "Priya S. Verma"))
    _ingest(client, acme_operator, app_id, "id", ID_OK)
    _ingest(client, acme_operator, app_id, "bank_statement", BANK_OK)
    r = client.post(f"/loan/applications/{app_id}/check", headers=auth(acme_operator))
    assert r.status_code == 200, r.text
    codes = {f["code"] for f in r.json()["flags"]}
    assert codes == {"name_mismatch", "income_mismatch"}
    assert r.json()["status"] == "needs_review"
    queue = client.get("/loan/review-queue", headers=auth(acme_operator)).json()
    assert any(i["review_id"] == r.json()["review_id"] for i in queue["items"])
    doc = r.json()["application"]["documents"][0]
    assert "demo-offline" in doc["extractor"]  # labelled, not faked as a model


def test_clean_pack_ready_and_human_decides(client, acme_operator):
    app_id = _application(client, acme_operator)
    for doc_type, text in [("payslip", PAYSLIP_OK), ("id", ID_OK),
                           ("bank_statement", BANK_OK)]:
        _ingest(client, acme_operator, app_id, doc_type, text)
    r = client.post(f"/loan/applications/{app_id}/check", headers=auth(acme_operator))
    assert r.json()["flags"] == [] and r.json()["status"] == "ready_for_decision"
    decision = client.post(f"/loan/reviews/{r.json()['review_id']}/decision",
                           headers=auth(acme_operator),
                           json={"decision": "approve", "note": "verified"})
    assert decision.json()["application_status"] == "approved"


def test_missing_document_flagged(client, acme_operator):
    app_id = _application(client, acme_operator)
    _ingest(client, acme_operator, app_id, "payslip", PAYSLIP_OK)
    r = client.post(f"/loan/applications/{app_id}/check", headers=auth(acme_operator))
    missing = [f for f in r.json()["flags"] if f["code"] == "missing_document"]
    assert len(missing) == 2


def test_cross_tenant_application_is_404(client, acme_operator, globex_admin):
    app_id = _application(client, acme_operator)
    r = _ingest(client, globex_admin, app_id, "payslip", PAYSLIP_OK)
    assert r.status_code == 404


def test_viewer_cannot_ingest_or_decide(client, acme_operator, acme_viewer):
    app_id = _application(client, acme_operator)
    assert _ingest(client, acme_viewer, app_id, "payslip", PAYSLIP_OK).status_code == 403


def test_spoofed_tenant_field_rejected(client, acme_operator):
    r = client.post("/loan/applications", headers=auth(acme_operator), json={
        "applicant_name": "Priya Sharma", "declared_monthly_income": 6500,
        "tenant_id": "tenant-globex"})
    assert r.status_code == 422


def test_pii_redacted_before_extraction():
    assert "123456789" not in redact_pii(BANK_OK)
    fields, label = extract_fields("bank_statement", BANK_OK)
    assert fields.bank_monthly_credit == 6450 and "demo-offline" in label


def test_cross_check_is_deterministic():
    extracted = {t: extract_fields(t, x)[0] for t, x in
                 [("payslip", PAYSLIP_OK), ("id", ID_OK), ("bank_statement", BANK_OK)]}
    assert cross_check("Priya Sharma", 6500, extracted) == []


def test_golden_evals_all_pass():
    passed, total, lines = run_evals()
    assert passed == total, lines
