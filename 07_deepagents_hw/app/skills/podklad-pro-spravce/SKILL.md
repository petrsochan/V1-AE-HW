---
name: podklad-pro-spravce
description: Jak připravit podklad pro správce domu ke schválení opravy nad 5 000 Kč (postup, varianty, doporučení, citace). Přečti před zahájením práce.
---

# Podklad pro správce

Správce rozhoduje, zda schválí drahou opravu. Potřebuje na jednu obrazovku vědět: opakuje se závada, existuje
levnější cesta, co říkají pravidla a co ještě ověřit.

## Postup

1. **Historie** (sub-agent `historik`): opravil se stejný prvek už dřív? Kdy, za kolik a s jakým výsledkem?
2. **Pravidla** (sub-agent `pravnik`): co k této opravě říká smlouva domu, směrnice a NV 308/2015. Chtěj `chunk_id`.
3. **Varianty** (sub-agent `rozpoctar`): navrhovaná oprava a nejvýš dvě reálné alternativy (typicky seřízení nebo
   oprava místo výměny, jiný řemeslník). Chtěj `craftsman_id` a kódy z ceníku.
4. Porovnej zjištění. Když si odporují nebo chybí důležitý údaj, zeptej se sub-agenta ještě jednou, nejvýš jednou.
5. Vrať výsledek.

Kroky 1–3 na sobě nezávisí, zadej je najednou. Sub-agent nevidí tuto konverzaci: do zadání vždy napiš závadu,
`unit_id`, `building_id`, obor a doc_id smlouvy.

## Doporučení

| Hodnota | Kdy |
|:--|:--|
| `approve` | závada je popsaná jednoznačně a levnější varianta ji nevyřeší, nebo už dřív nepomohla |
| `ask` | rozhodnutí závisí na údaji, který chybí (stáří prvku, fotka, prohlídka na místě) |
| `reject` | závadu podle zjištění vyřeší výrazně levnější varianta |

## Pravidla pro text

- Piš česky, věcně, ve větách, které správce přečte za minutu.
- První varianta je vždy oprava navržená specialistou.
- Celkové ceny variant nepiš, spočítá je systém z ceníku. Ceny z historie uvést smíš.
- Neuváděj nic, co nevyplývá ze zadání nebo ze zjištění sub-agentů. Prázdná historie je také zjištění.
- Rozhoduje správce. Podklad jen doporučuje.
