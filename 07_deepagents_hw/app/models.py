"""Strukturované výstupy modelu (Pydantic). Model vyplní formulář, kód ho zkontroluje a rozhodne."""

from typing import Literal

from pydantic import BaseModel, Field

Trade = Literal["instalater", "elektrikar", "topenar", "udrzbar"]


class FaultReport(BaseModel):
    """Co dispečer zjistil z rozhovoru s nájemníkem."""

    complete: bool = Field(description="True, když víš CO je rozbité a KDE v bytě. Jinak se doptej.")
    question_for_tenant: str | None = Field(
        default=None, description="Jedna krátká doplňující otázka (jen když complete = false)")
    summary: str = Field(description="Popis závady jednou větou pro řemeslníka, česky")
    location: str | None = Field(default=None, description="Kde v bytě, např. 'kuchyň', 'koupelna'")
    trade: Trade | None = Field(
        default=None, description="instalater = voda/odpady/baterie/WC; elektrikar = zásuvky/jističe/světla; "
                                  "topenar = kotel/radiátory/topení; udrzbar = okna/dveře/zámky/žaluzie/spotřebiče")
    urgency: Literal["emergency", "urgent", "normal"] = Field(
        description="emergency = zápach plynu, požár, voda teče k sousedům; urgent = nejde topení/teplá voda; "
                    "normal = ostatní")
    availability: str | None = Field(
        default=None, description="Kdy může nájemník pustit řemeslníka, jak to řekl (např. 'po 16:00', 'kdykoli')")


class Responsibility(BaseModel):
    """Posouzení, kdo opravu hradí - jen podle nalezených úryvků dokumentů."""

    basis: Literal["lease_landlord", "minor_by_type", "not_minor", "unclear"] = Field(
        description="lease_landlord = nájemní smlouva výslovně svěřuje tuto opravu pronajímateli; "
                    "minor_by_type = oprava je ve věcném výčtu drobných oprav (§ 4 NV 308/2015) - jen výměna "
                    "drobné součásti, ne celého zařízení; not_minor = výměna celého zařízení/okna/křídla, rozvody ve "
                    "zdi apod.; unclear = úryvky to nerozhodují (o drobnosti pak rozhodne cena do 1 000 Kč)")
    explanation: str = Field(description="1-2 věty česky pro nájemníka, proč")
    citations: list[str] = Field(description="chunk_id úryvků, o které se posouzení opírá (jen z poskytnutých)")
    tenant_tip: str | None = Field(
        default=None, description="Co může nájemník bezpečně zkusit sám podle manuálu (např. reset), jinak null")
    tip_citation: str | None = Field(default=None, description="chunk_id, odkud je tip")


class Quote(BaseModel):
    """Návrh specialisty: kdo a co udělá. Cenu z toho spočítá kód."""

    craftsman_id: int = Field(description="Id řemeslníka z list_craftsmen, který má volné termíny")
    price_codes: list[str] = Field(description="Kódy úkonů z get_price_list, které oprava potřebuje")
    extra_hours: float = Field(default=0, ge=0, le=8, description="Hodiny práce navíc nad rámec položek ceníku")
    work_description: str = Field(description="Co přesně má řemeslník udělat, česky")


class Consent(BaseModel):
    """Odpověď nájemníka na nabídku placené opravy."""

    agrees: bool = Field(description="True jen při jasném souhlasu s objednáním a cenou")
    availability: str | None = Field(default=None, description="Kdy může přijít řemeslník, pokud to zmínil")


class Booking(BaseModel):
    """Výsledek plánovače termínu."""

    booked: bool
    slot_id: int | None = None
    note: str = Field(description="Krátce, proč tento termín (nebo proč se nepodařilo)")


class RepairOption(BaseModel):
    """Jedna varianta opravy. Cenu z ní spočítá kód."""

    title: str = Field(description="Krátký název varianty, např. 'Výměna celého křídla'")
    craftsman_id: int = Field(description="Id řemeslníka z ceníkové rešerše")
    price_codes: list[str] = Field(description="Přesné kódy úkonů z ceníku")
    extra_hours: float = Field(default=0, ge=0, le=40, description="Hodiny práce navíc nad rámec ceníku")
    note: str = Field(description="Výhody, nevýhody a rizika, 1-2 věty bez celkové ceny")


class Briefing(BaseModel):
    """Podklad pro správce k opravě nad 5 000 Kč (deep agent)."""

    recommendation: Literal["approve", "ask", "reject"] = Field(
        description="approve = schválit; ask = nejdřív doplnit údaj nebo prohlédnout; reject = stačí levnější varianta")
    summary: str = Field(description="Doporučení a hlavní důvod, 2-4 věty česky")
    history: str = Field(description="Co ukázala historie bytu, 1-2 věty (i když je prázdná)")
    options: list[RepairOption] = Field(description="1-3 varianty, první je návrh specialisty")
    questions: list[str] = Field(description="Co má správce před rozhodnutím ověřit, 0-3 body")
    citations: list[str] = Field(description="chunk_id úryvků, o které se podklad opírá")
