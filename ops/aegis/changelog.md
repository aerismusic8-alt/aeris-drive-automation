# Changelog (append-only)

Every self-upgrade with its hypothesis, the test that measured it, and the
rollback decision. `python3 ops/aegis.py log "..."` appends.

- 2026-12-29T08:45Z created `ops/aegis.py` and the three memory files. Hypothesis:
  a cycle whose numbers come from artifacts (heartbeat age, release counter,
  lyric count) cannot be satisfied by narration. Test: `test_operating_standard`
  (10 checks) plus `sync` printing one cycle line. Result: kept.
- 2026-12-29 baseline `sync`: worker 4.3 min, admin 0.5 min, release 0/2,
  lyrics 96, hold lifted -> ok. The gap this cycle names: today's two songs are
  not released.
