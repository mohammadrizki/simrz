from urllib.parse import parse_qs, urlsplit

import pytest

from app.services import kfa


def test_kfa_reads_all_pages_and_only_active_medicine_codes(monkeypatch):
    calls = []
    def fake(request):
        url = urlsplit(request.full_url)
        calls.append(url)
        if url.path.endswith("accesstoken"):
            assert request.get_method() == "POST"
            return {"access_token": "test-token"}
        assert request.get_header("Authorization") == "Bearer test-token"
        page = int(parse_qs(url.query)["page"][0])
        assert parse_qs(url.query)["product_type"] == ["farmasi"]
        codes = {1: [("92000001", True), ("91000001", True)], 2: [("93000001", True), ("93000002", False)]}
        return {"total": 4, "page": page, "items": {"data": [
            {"kfa_code": code, "name": code, "active": active, "state": "valid"} for code, active in codes[page]
        ]}}

    monkeypatch.setattr(kfa, "baca_json", fake)
    names, skipped = kfa.ambil_katalog_obat("synthetic-id", "synthetic-secret")
    assert names == {"92000001": "92000001", "93000001": "93000001"} and skipped == 0
    assert len(calls) == 3


def test_kfa_rejects_incomplete_pagination(monkeypatch):
    responses = iter([{"access_token": "test-token"}, {"total": 1, "page": 1, "items": {"data": []}}])
    monkeypatch.setattr(kfa, "baca_json", lambda _: next(responses))
    with pytest.raises(ValueError, match="Paginasi"):
        kfa.ambil_katalog_obat("synthetic-id", "synthetic-secret")
