"""Seam 2: the headless Interview eval.

Runs the real Claude Code plugin headless against each Synthetic Organization, with a
simulated Analyst answering from that organization's Persona Sheet, then grades the
Workspace deterministically: Interview Topic coverage, Discrepancies, Confirmations and
the final Segmentation Plan against the expected outcomes kept beside each Persona Sheet.

Opt-in only: nothing here runs in the gate. Start it with `tests/run_headless_eval.py`.
"""
