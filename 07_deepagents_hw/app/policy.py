"""Pravidla s penězi. Čistý kód, žádný model - testuje tests/test_policy.py.

Model jen posoudí z dokumentů DRUH opravy (Responsibility.basis). Kdo platí,
kolik to stojí a zda je třeba schválení, rozhoduje tady kód:

- cena     = výjezd řemeslníka + položky ceníku + hodiny navíc × sazba
- plátce   = smlouva ve prospěch nájemce > věcný výčet § 4 > limit 1 000 Kč § 5 > roční limit § 6
- správce  = každá oprava nad 5 000 Kč (směrnice správce, čl. 2)
- nájemník = když platí on, musí předem souhlasit (směrnice správce, čl. 3)
"""

from dataclasses import asdict, dataclass

MINOR_REPAIR_LIMIT_CZK = 1_000  # NV 308/2015 § 5
APPROVAL_LIMIT_CZK = 5_000  # směrnice správce čl. 2 / zadání
ANNUAL_LIMIT_PER_M2_CZK = 100  # NV 308/2015 § 6


class PolicyError(ValueError):
    """Návrh modelu neprošel kontrolou kódu (neznámý kód ceníku, špatný řemeslník)."""


@dataclass
class Decision:
    estimated_czk: int
    payer: str  # "tenant" | "landlord"
    payer_reason: str
    needs_manager: bool
    needs_tenant_consent: bool
    lines: list[dict]

    def to_dict(self) -> dict:
        return asdict(self)


def price(craftsman: dict, price_list: list[dict], codes: list[str], extra_hours: float) -> tuple[int, list[dict]]:
    by_code = {p["code"]: p for p in price_list}
    unknown = [c for c in codes if c not in by_code]
    if unknown:
        raise PolicyError(f"neznámé kódy ceníku: {unknown}")
    if not codes and not extra_hours:
        raise PolicyError("návrh neobsahuje žádnou práci")
    lines = [{"item": f"Výjezd ({craftsman['name']})", "czk": int(craftsman["call_out_czk"])}]
    lines += [{"item": by_code[c]["title"], "code": c, "czk": int(by_code[c]["price_czk"])} for c in codes]
    if extra_hours:
        lines.append({"item": f"Práce navíc {extra_hours:g} h × {craftsman['hourly_czk']} Kč",
                      "czk": round(extra_hours * craftsman["hourly_czk"])})
    return sum(line["czk"] for line in lines), lines


def who_pays(basis: str, estimated_czk: int, area_m2: float, tenant_paid_this_year: int) -> tuple[str, str]:
    if basis == "lease_landlord":
        return "landlord", "nájemní smlouva svěřuje tuto opravu pronajímateli (má přednost před NV 308/2015)"
    if basis == "not_minor":
        return "landlord", "nejde o drobnou opravu podle NV 308/2015 - hradí pronajímatel"
    if basis == "minor_by_type":
        reason = "drobná oprava podle věcného vymezení (§ 4 NV 308/2015)"
    elif estimated_czk <= MINOR_REPAIR_LIMIT_CZK:
        reason = f"drobná oprava podle výše nákladů do {MINOR_REPAIR_LIMIT_CZK} Kč (§ 5 NV 308/2015)"
    else:
        return "landlord", (f"náklady {estimated_czk} Kč přesahují {MINOR_REPAIR_LIMIT_CZK} Kč a nejde o položku "
                            "z věcného výčtu - hradí pronajímatel")
    annual_limit = int(area_m2 * ANNUAL_LIMIT_PER_M2_CZK)
    if tenant_paid_this_year + estimated_czk > annual_limit:
        return "landlord", (f"{reason}, ale nájemník by překročil roční limit {annual_limit} Kč "
                            f"(§ 6 NV 308/2015, letos už zaplatil {tenant_paid_this_year} Kč) - hradí pronajímatel")
    return "tenant", reason


def decide(*, basis: str, craftsman: dict, price_list: list[dict], codes: list[str], extra_hours: float,
           area_m2: float, tenant_paid_this_year: int) -> Decision:
    total, lines = price(craftsman, price_list, codes, extra_hours)
    payer, reason = who_pays(basis, total, area_m2, tenant_paid_this_year)
    return Decision(estimated_czk=total, payer=payer, payer_reason=reason,
                    needs_manager=total > APPROVAL_LIMIT_CZK, needs_tenant_consent=payer == "tenant", lines=lines)
