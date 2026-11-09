"""Errors the engine reports back to the Analyst as tool errors."""


class EngineError(Exception):
    """A request the engine cannot satisfy, phrased so the Analyst can act on it."""


def required_text(value: str, what: str) -> str:
    """`value` without surrounding blanks, refused if nothing is left."""
    if not value.strip():
        raise EngineError(f"{what} is empty. Give it in English.")
    return value.strip()
