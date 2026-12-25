"""Kontrolní skript skillu house-notice, který agent notice-writer spouští v sandboxu."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".claude" / "skills" / "house-notice" / "scripts" / "check_notice.py"
spec = importlib.util.spec_from_file_location("check_notice", SCRIPT)
check_notice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_notice)

GOOD = """# OZNÁMENÍ PRO NÁJEMNÍKY
**Domovník s.r.o. · správa domu Korunní 12, Praha 2**
Č. j.: DOM-2027-0111-VODA

## Odstávka studené vody

| Kdy | Kde | Koho se týká |
|:--|:--|:--|
| **pondělí 11. 1. 2027, 8:00–12:00** | celý dům | všichni nájemníci |

Z důvodu výměny hlavního uzávěru bude přerušena dodávka studené vody.

### Co pro vás z toho plyne
- Natočte si předem vodu.

### Kontakt
Dotazy: správa domu, kancelar@domovnik.example, tel. +420 800 123 455 (Po–Pá 8:00–16:00).
Havárie mimo pracovní dobu: nonstop dispečink **+420 800 123 456**.

Děkujeme za pochopení.
*Správa domu, Domovník s.r.o.*
"""


def write(tmp_path: Path, text: str, name: str = "2027-01-11-VODA-dum-a.md") -> Path:
    path = tmp_path / "out" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_good_notice_passes(tmp_path):
    assert check_notice.check(write(tmp_path, GOOD)) == ([], [])


@pytest.mark.parametrize("change,expected", [
    (("pondělí 11. 1. 2027", "úterý 11. 1. 2027"), "není úterý, ale pondělí"),
    (("pondělí 11. 1. 2027", "úterý 12. 1. 2027"), "nesedí s datem v názvu"),
    (("DOM-2027-0111-VODA", "DOM-2027-0111-OPR"), "Č. j."),
    (("předem vodu.", "předem vodu!"), "vykřičník"),
    (("celý dům", "celý dům, pan Novák 777 123 456"), "cizí kontakt 777 123 456"),
    (("### Kontakt", "### Dotazy"), "Kontakt"),
    (("Z důvodu", "slovo " * 90 + "Z důvodu"), "nejvýše 80"),
])
def test_errors_are_found(tmp_path, change, expected):
    errors, _ = check_notice.check(write(tmp_path, GOOD.replace(*change)))
    assert any(expected in e for e in errors), errors


def test_bad_file_name_and_placeholders(tmp_path):
    text = GOOD.replace("**pondělí 11. 1. 2027, 8:00–12:00**", "[DOPLNIT: termín]")
    errors, notes = check_notice.check(write(tmp_path, text, "oznameni.md"))
    assert any("název souboru" in e for e in errors)
    assert any("[DOPLNIT" in n for n in notes) and not any("tučné datum" in e for e in errors)


def test_cli_exit_codes(tmp_path):
    good = write(tmp_path, GOOD)
    bad = write(tmp_path, GOOD.replace("vodu.", "vodu!"), "2027-01-11-OPR-dum-a.md")
    ok = subprocess.run([sys.executable, "-B", str(SCRIPT), str(good)], capture_output=True, text=True, encoding="utf-8")
    fail = subprocess.run([sys.executable, "-B", str(SCRIPT), str(bad)], capture_output=True, text=True, encoding="utf-8")
    assert ok.returncode == 0 and ok.stdout.startswith("OK:")
    assert fail.returncode == 1 and "CHYBA:" in fail.stdout


UNDATED = (GOOD.replace("**pondělí 11. 1. 2027, 8:00–12:00**", "[DOPLNIT: termín]")
           .replace("DOM-2027-0111-VODA", "DOM-[DOPLNIT: datum]-VODA"))


def test_notice_without_known_date_passes_with_notes(tmp_path):
    errors, notes = check_notice.check(write(tmp_path, UNDATED, "BEZ-DATA-VODA-dum-a.md"))
    assert errors == [] and any("[DOPLNIT" in n for n in notes)


@pytest.mark.parametrize("text,name,expected", [
    (UNDATED, "BEZ-DATA-OPR-dum-a.md", "nesedí s názvem"),
    (UNDATED, "2027-01-11-VODA-dum-a.md", "Č. j."),
    (GOOD, "BEZ-DATA-VODA-dum-a.md", "datum je známé"),
])
def test_undated_name_and_content_must_match(tmp_path, text, name, expected):
    errors, _ = check_notice.check(write(tmp_path, text, name))
    assert any(expected in e for e in errors), errors
