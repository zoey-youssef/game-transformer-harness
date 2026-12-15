"""PC Engine CD frames, from our PCE Fast fork (docs/dump.md, "PC Engine CD"): a HuCard's files,
since the CD unit adds nothing to the picture, under their own console name."""

from __future__ import annotations

import dataclasses

from gtharness.dump import pce

CD_RAM = 0x80 * 0x2000
"""The CD unit's 64 KB of RAM, from bank $80. The core has it in its memory map only with a disc
loaded, and answers the same private memory ids either way."""

SYSTEM = dataclasses.replace(pce.SYSTEM, name="PC Engine CD", mapped=CD_RAM)
