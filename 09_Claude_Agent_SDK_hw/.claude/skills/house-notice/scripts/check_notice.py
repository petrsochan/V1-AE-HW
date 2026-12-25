"""Kontrola oznámení podle šablony skillu house-notice.

    python3 check_notice.py out/2027-01-11-VODA-dum-a.md

Jen čte zadaný soubor a nic nezapisuje ani neposílá po síti. Agent notice-writer ho spouští
nástrojem Bash v sandboxu Claude Code. Vypíše nalezené chyby a skončí kódem 1, jinak vypíše
„OK“ a skončí kódem 0. Jen standardní knihovna, aby běžel bez virtuálního prostředí.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

WEEKDAYS = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
TYPES = ("VODA", "TEPLO", "REV", "OPR", "UKL", "JINE")
ALLOWED_CONTACTS = {"kancelar@domovnik.example", "+420 800 123 455", "+420 800 123 456"}
MAX_WORDS = 80

NAME_RE = re.compile(rf"^(\d{{4}})-(\d{{2}})-(\d{{2}})-({'|'.join(TYPES)})-dum-(a|b|x)\.md$")
# Datum události není známé: soubor BEZ-DATA-…, v č. j. a v tabulce [DOPLNIT: …]
UNDATED_NAME_RE = re.compile(rf"^BEZ-DATA-({'|'.join(TYPES)})-dum-(a|b|x)\.md$")
UNDATED_REF_RE = re.compile(r"^Č\. j\.: DOM-\[DOPLNIT: datum\]-([A-Z]+)\s*$", re.M)
REF_RE = re.compile(r"^Č\. j\.: DOM-(\d{4})-(\d{2})(\d{2})-([A-Z]+)\s*$", re.M)
WHEN_RE = re.compile(r"\*\*(\w+) (\d{1,2})\. (\d{1,2})\. (\d{4}), \d{1,2}:\d{2}–\d{1,2}:\d{2}\*\*")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?:\+420[ ]?)?\d{3}[ ]?\d{3}[ ]?\d{3}")
REQUIRED = [
    ("# OZNÁMENÍ PRO NÁJEMNÍKY", "první řádek musí být „# OZNÁMENÍ PRO NÁJEMNÍKY“"),
    ("| Kdy | Kde | Koho se týká |", "chybí tabulka „| Kdy | Kde | Koho se týká |“"),
    ("### Co pro vás z toho plyne", "chybí oddíl „### Co pro vás z toho plyne“"),
    ("### Kontakt", "chybí oddíl „### Kontakt“"),
]


def check(path: Path) -> tuple[list[str], list[str]]:
    """Vrátí (chyby, poznámky)."""
    errors: list[str] = []
    notes: list[str] = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    name = NAME_RE.match(path.name)
    undated = UNDATED_NAME_RE.match(path.name)
    if not name and not undated:
        errors.append(f"název souboru {path.name} neodpovídá vzoru RRRR-MM-DD-{{{'|'.join(TYPES)}}}-dum-{{a|b|x}}.md "
                      "(bez známého data BEZ-DATA-ZKRATKA-dum-x.md)")

    if not lines or lines[0].strip() != "# OZNÁMENÍ PRO NÁJEMNÍKY":
        errors.append(REQUIRED[0][1])
    errors += [message for marker, message in REQUIRED[1:] if marker not in text]

    ref = REF_RE.search(text)
    undated_ref = UNDATED_REF_RE.search(text)
    if undated:
        if not undated_ref:
            errors.append("soubor BEZ-DATA musí mít řádek „Č. j.: DOM-[DOPLNIT: datum]-ZKRATKA“")
        elif undated_ref[1] != undated[1]:
            errors.append(f"typ {undated_ref[1]} v Č. j. nesedí s názvem souboru {path.name}")
    elif not ref:
        errors.append("chybí řádek „Č. j.: DOM-RRRR-MMDD-ZKRATKA“")
    elif name and ref.groups() != name.group(1, 2, 3, 4):
        errors.append(f"Č. j. DOM-{ref[1]}-{ref[2]}{ref[3]}-{ref[4]} nesedí s datem a typem v názvu souboru {path.name}")

    when = WHEN_RE.search(text)
    if not when:
        if "[DOPLNIT" in text:
            notes.append("datum v tabulce chybí, je označené [DOPLNIT]")
        else:
            errors.append("v tabulce chybí tučné datum ve tvaru **pondělí 11. 1. 2027, 8:00–12:00**")
    else:
        weekday, day, month, year = when[1], int(when[2]), int(when[3]), int(when[4])
        try:
            event = date(year, month, day)
        except ValueError:
            errors.append(f"datum {day}. {month}. {year} neexistuje")
        else:
            correct = WEEKDAYS[event.weekday()]
            if weekday.lower() != correct:
                errors.append(f"{day}. {month}. {year} není {weekday}, ale {correct}")
            if undated:
                errors.append(f"datum je známé, soubor {path.name} pojmenuj podle data místo BEZ-DATA")
            if name and (event.year, event.month, event.day) != tuple(int(g) for g in name.group(1, 2, 3)):
                errors.append(f"datum v tabulce ({day}. {month}. {year}) nesedí s datem v názvu souboru {path.name}")

    if "!" in text:
        errors.append("text obsahuje vykřičník")

    body = text.split("| Kdy |", 1)[-1].split("### Kontakt", 1)[0]
    body = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith("|"))
    words = len(re.findall(r"\w+", body))
    if words > MAX_WORDS:
        errors.append(f"text mezi tabulkou a Kontaktem má {words} slov, povoleno je nejvýše {MAX_WORDS}")

    contacts = set(EMAIL_RE.findall(text)) | {re.sub(r"\s+", " ", p).strip() for p in PHONE_RE.findall(text)}
    for contact in sorted(contacts - ALLOWED_CONTACTS):
        if not any(contact.replace(" ", "") == allowed.replace(" ", "") for allowed in ALLOWED_CONTACTS):
            errors.append(f"cizí kontakt {contact}: oznámení smí obsahovat jen kontakty správy domu")

    missing = text.count("[DOPLNIT")
    if missing:
        notes.append(f"{missing}× [DOPLNIT: …], správce musí údaje doplnit před vyvěšením")
    return errors, notes


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Použití: python3 check_notice.py out/<soubor>.md", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"CHYBA: soubor {path} neexistuje")
        return 1
    errors, notes = check(path)
    for note in notes:
        print(f"POZNÁMKA: {note}")
    for error in errors:
        print(f"CHYBA: {error}")
    if not errors:
        print(f"OK: {path.name} odpovídá šabloně house-notice")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
