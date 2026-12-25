"""JSON schéma strukturovaného výstupu (bonus): stav závad jako tabulka v UI.

Schéma určuje jen tvar odpovědi, ne agenta: agent `repair-desk` zůstává definovaný v `.claude/agents/`
a data dál bere jen z MCP nástrojů. Hodnoty, které nástroj nevrátil, musí být `null`.
"""

REPAIRS_TABLE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean", "description": "false, když hledaný nájemník, byt nebo závada v evidenci není"},
        "summary": {"type": "string", "description": "Jedna věta česky: komu závady patří, nebo co nebylo nalezeno"},
        "repairs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "unit_id": {"type": "string"},
                    "description": {"type": "string"},
                    "status": {"type": "string", "enum": ["nahlášeno", "čeká na schválení", "objednáno",
                                                          "v řešení", "vyřešeno", "zamítnuto"]},
                    "technician": {"type": ["string", "null"]},
                    "scheduled_for": {"type": ["string", "null"], "description": "RRRR-MM-DD"},
                    "payer": {"type": ["string", "null"]},
                    "cost_czk": {"type": ["integer", "null"]},
                },
                "required": ["ticket_id", "unit_id", "description", "status", "technician",
                             "scheduled_for", "payer", "cost_czk"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["found", "summary", "repairs"],
    "additionalProperties": False,
}

# tlačítko -> schéma; strukturovaný výstup jen tam, kde dává smysl
STRUCTURED_OUTPUTS = {"2": REPAIRS_TABLE_SCHEMA}
