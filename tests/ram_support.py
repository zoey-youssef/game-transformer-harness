"""Helpers for ROM tests that change a game's RAM mid-run (pytest's `pythonpath` has `tests/`,
docs/testing.md)."""


def poke_work_ram(env, offset: int, value: int) -> None:
    """Writes one work-RAM byte (`memory(2)`) of a `RetroEnv`'s core through a savestate: the
    core has no RAM write, and the work RAM appears once in the state (docs/games.md, "RAM
    search")."""
    state = bytearray(env._core.serialize())
    at = state.find(env._core.memory(2))
    assert at >= 0
    state[at + offset] = value
    env._core.unserialize(bytes(state))
