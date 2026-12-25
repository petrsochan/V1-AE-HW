"""Pravidla s penězi (app/policy.py) - čistý kód, bez modelu a bez databáze."""

import pytest

import policy

PLUMBER = {"name": "Petr Vodička", "call_out_czk": 300, "hourly_czk": 600}
WINDOWS = {"name": "Okna Novák s.r.o.", "call_out_czk": 400, "hourly_czk": 650}
PRICES = [
    {"code": "INST-TESNENI", "title": "Výměna těsnění", "price_czk": 250},
    {"code": "INST-BATERIE", "title": "Výměna baterie", "price_czk": 1900},
    {"code": "UDR-OKENNI-KRIDLO", "title": "Výměna křídla", "price_czk": 12500},
]


def decide(basis, craftsman=PLUMBER, codes=("INST-TESNENI",), hours=0.0, area=60.0, paid=0):
    return policy.decide(basis=basis, craftsman=craftsman, price_list=PRICES, codes=list(codes),
                         extra_hours=hours, area_m2=area, tenant_paid_this_year=paid)


def test_price_is_call_out_plus_items_plus_hours():
    total, lines = policy.price(PLUMBER, PRICES, ["INST-TESNENI"], 1.5)
    assert total == 300 + 250 + 900
    assert [line["czk"] for line in lines] == [300, 250, 900]


def test_unknown_price_code_is_rejected():
    with pytest.raises(policy.PolicyError):
        policy.price(PLUMBER, PRICES, ["INST-NEEXISTUJE"], 0)


def test_empty_proposal_is_rejected():
    with pytest.raises(policy.PolicyError):
        policy.price(PLUMBER, PRICES, [], 0)


def test_minor_repair_by_type_is_paid_by_tenant_with_consent():
    d = decide("minor_by_type")  # kapající kohoutek: 550 Kč
    assert (d.payer, d.estimated_czk, d.needs_tenant_consent, d.needs_manager) == ("tenant", 550, True, False)


def test_unclear_type_under_1000_is_minor_by_cost():
    d = decide("unclear")
    assert d.payer == "tenant" and "§ 5" in d.payer_reason


def test_unclear_type_over_1000_is_landlords():
    d = decide("unclear", codes=["INST-BATERIE"])  # 2 200 Kč
    assert d.payer == "landlord" and not d.needs_tenant_consent


def test_lease_clause_beats_regulation():
    d = decide("lease_landlord")  # např. kotel v domě A
    assert d.payer == "landlord" and "smlouva" in d.payer_reason


def test_annual_limit_shifts_payment_to_landlord():
    d = decide("minor_by_type", area=42.0, paid=3900)  # limit 4 200 Kč, 3 900 + 550 > 4 200
    assert d.payer == "landlord" and "§ 6" in d.payer_reason


def test_over_5000_needs_manager_approval():
    d = decide("not_minor", craftsman=WINDOWS, codes=["UDR-OKENNI-KRIDLO"])  # 12 900 Kč
    assert d.needs_manager and d.payer == "landlord" and d.estimated_czk == 12_900


def test_exactly_5000_does_not_need_approval():
    d = decide("not_minor", codes=[], hours=(5000 - 300) / 600)
    assert d.estimated_czk == 5000 and not d.needs_manager
