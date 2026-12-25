---
name: house-notice
description: Firemní šablona a styl oznámení pro nájemníky správcovské firmy Domovník s.r.o. (odstávky, revize, opravy, úklid). Použij vždy, když píšeš oznámení na nástěnku domu.
---

# Oznámení pro nájemníky – Domovník s.r.o.

Každé oznámení musí mít **přesně tuto strukturu** (Markdown). Nic nevynechávej a pořadí neměň.

```markdown
# OZNÁMENÍ PRO NÁJEMNÍKY
**Domovník s.r.o. · správa domu {DŮM}**
Č. j.: DOM-{RRRR}-{MMDD}-{ZKRATKA}

## {Předmět – nejvýše 6 slov}

| Kdy | Kde | Koho se týká |
|:--|:--|:--|
| **{den v týdnu} {D. M. RRRR}, {HH:MM}–{HH:MM}** | {místo v domě} | {byty / všichni nájemníci} |

{Co se bude dít a proč – 1 až 3 věty.}

### Co pro vás z toho plyne
- {konkrétní dopad nebo pokyn 1}
- {konkrétní dopad nebo pokyn 2}

### Kontakt
Dotazy: správa domu, kancelar@domovnik.example, tel. +420 800 123 455 (Po–Pá 8:00–16:00).
Havárie mimo pracovní dobu: nonstop dispečink **+420 800 123 456**.

Děkujeme za pochopení.
*Správa domu, Domovník s.r.o.*
```

## Hodnoty

- `{DŮM}`: „Korunní 12, Praha 2“ (dům A) nebo „Táborská 45, Brno“ (dům B). Byty `A-…` jsou v domě A, byty `B-…` v domě B (`A-SPOL` a `B-SPOL` jsou společné prostory). Pokud dům nejde určit ani podle bytu, napiš `[DOPLNIT: dům]`.
- `{ZKRATKA}`: typ oznámení – `VODA` (odstávka vody), `TEPLO` (odstávka topení), `REV` (revize), `OPR` (oprava), `UKL` (úklid), `JINE`.
- Č. j. používá datum události, ne dnešní datum. Když datum neznáš, napiš `Č. j.: DOM-[DOPLNIT: datum]-{ZKRATKA}` a v tabulce `[DOPLNIT: termín]`.

## Styl

- Vykej, piš věcně a klidně. Žádné vykřičníky, žádná emoji, žádné VELKÉ výkřiky kromě nadpisu.
- Text mezi tabulkou a „Kontaktem“ má nejvýše **80 slov**.
- Datum a čas vždy tučně v tabulce, ve tvaru `pondělí 11. 1. 2027, 8:00–12:00`.
- Hlučné práce smějí být jen v pracovní dny 8:00–18:00 a v sobotu 9:00–12:00 (domovní řád). Pokud zadání tomu odporuje, upozorni na to v odpovědi uživateli a v oznámení napiš `[DOPLNIT: povolený čas]`.
- Chybějící údaje si nevymýšlej, označ je `[DOPLNIT: …]`.

## Uložení

- Ulož do `out/{RRRR}-{MM}-{DD}-{ZKRATKA}-{dum-a|dum-b|dum-x}.md` (datum události), např. `out/2027-01-11-VODA-dum-a.md`.
- Když datum události neznáš, ulož do `out/BEZ-DATA-{ZKRATKA}-{dum-a|dum-b|dum-x}.md`. Datum si nevymýšlej.
- Ukládej **jen do složky `out/`**.

## Kontrola

Po uložení oznámení spusť nástrojem `Bash` kontrolní skript tohoto skillu (jen čte soubor, běží v sandboxu):

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/check_notice.py out/{soubor}.md
```

- `OK` – oznámení odpovídá šabloně.
- `CHYBA: …` – oprav soubor (znovu `Write` do stejné cesty) a kontrolu spusť znovu, nejvýše dvakrát.
  Chybný den v týdnu oprav podle skriptu, ne podle sebe.
- `POZNÁMKA: …` – předej uživateli (např. údaje k doplnění).
- Když hook příkaz zamítne (sandbox na tomto počítači není), oznámení nech, jak je, a v odpovědi napiš,
  že automatická kontrola neproběhla.
