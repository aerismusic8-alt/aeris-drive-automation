# Analysis-first

Every AR task starts with a Gemini Enterprise preflight. The answer is an input,
not a pass/fail gate: no render or upload waits on it, and a dead desktop never
turns a scheduled rail red.

## Run

```bash
python3 ops/gemini_preflight.py --task-type system --task "..." --out work/preflight.md
```

`--task-type` selects the model from `ops/gemini_models.py`:

| Task type | Primary | Why |
|---|---|---|
| `trading` | Gemini 3.1 Pro · Preview | skeptical on the $150 whole-share math; concise |
| `shopee` | Gemini 4 Neon | harshest on 0 orders and conversion |
| `social` | Gemini 3.8 Flash | strong social score and ~42 s latency |
| `system` | Gemini 3.1 Pro · Preview | best concise system score; no Auto drift |
| `creative` | Gemini 3.5 Flash | strongest creative/social detail |
| `routine` | Gemini 3.8 Flash | fast and balanced |

`Auto` is not a default route. The matrix showed it was fastest but optimistic
and drifted on a fact (called implemented slippage unresolved). It stays
available with `--model Auto` for comparison only.

## Ledger

`preflight-ledger.jsonl` is append-only metadata: timestamp, task type, model,
task SHA-256, sizes, latency, output path, status. It never stores the prompt,
the answer, or credentials. The output file holds the answer when `--out` is
given.

## Second opinion

For high-risk work (trading and shopee), if the primary says go, run the route's
`second_opinion` model before an irreversible action:

```bash
python3 ops/gemini_preflight.py --task-type shopee --model "Gemini 4 Carbon" \
  --task "..." --out work/preflight-second.md
```

## Evidence

The route table comes from the 8-model × 2-run matrix:
`docs/model-matrix/2026-12-16/REPORT.md`.
