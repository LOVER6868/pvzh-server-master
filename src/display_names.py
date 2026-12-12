"""Display-only participant metadata, never account IDs or game state."""
import unicodedata


def native_display_name(data):
    value = data.get('PlayerName')
    if not isinstance(value, str):
        return None
    value = ''.join(c for c in value if not unicodedata.category(c).startswith('C') and unicodedata.category(c) not in ('Zl', 'Zp')).strip()[:32]
    return value or None


def selection_names(*players):
    return {p["Faction"]: name for p in players
            if p.get("Faction") in ("Plants", "Zombies")
            and (name := native_display_name(p)) is not None}
