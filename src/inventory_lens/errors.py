"""Errors the engine reports back to the Analyst as tool errors."""


class EngineError(Exception):
    """A request the engine cannot satisfy, phrased so the Analyst can act on it."""
