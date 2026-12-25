Domovník je webová aplikace pro firmu spravující nájemní domy. Správce nebo nájemník v ní napíše jeden dotaz a tlačítkem vybere, který ze tří AI agentů ho vyřídí.
- Poradce - odpoví podle dokumentů domu (nájemní smlouva, domovní řád, nařízení o drobných opravách, návody ke spotřebičům) a vždy uvede zdroj.
- Evidence závad - najde nájemníka nebo závadu ve skutečné databázi a řekne stav opravy, řemeslníka, termín a kdo platí. Když záznam neexistuje, řekne to a nic si nedomyslí.
- Oznámení - napíše a uloží text na nástěnku domu podle definované šablony.
Agenti se liší nejen promptem, ale i tím, co umějí - jen čtení dokumentů, MCP server s databází, skill se šablonou.
Definovaní jsou v Claude Code (`.claude/`), takže stejně fungují v terminálu přes `claude --agent`, a aplikace je spouští přes Claude Agent SDK tak, aby agenta vybíral kód, ne model.
Odpověď se v prohlížeči zobrazuje průběžně se seznamem volaných nástrojů.
Agenti smí jen to, co výslovně potřebují.
Zápis je možný jen do jedné složky.
Běh má limit kol a ceny.
Výpadek db skončí srozumitelnou chybou místo vymyšlené odpovědi.
Žádný klíč není v kódu ani v repozitáři.
