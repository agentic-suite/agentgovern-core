# LangGraph run records

The compatibility table marks a cell `live-verified` only when a run record in `tests/results/live/` names the adapter and the stage. This guide says where the records come from and how one gets committed. Design: [design/intake.md](../design/intake.md) §16.4, §20.

Claude Code is not run live in 0.1.0 (decision in §24 Q24). It has no CI leg, no key and no run record. Only the LangGraph adapter has records.

**Approvals.** The LangGraph `approve` stage is `live-verified`: its leg runs a real graph with a scripted model turn through `GovernedToolNode` against the real approval stage, and the record names `approve`. The Claude Code `approve` stage is `fixture-verified` only: a captured `PreToolUse` payload goes through the adapter and the real approval stage with a fake terminal principal, the conformance result lists `approve`, and the compatibility table rejects a live record for Claude Code. Neither leg uses a model or a secret ([design/approve.md](../design/approve.md) §18).

## The CI legs

`.github/workflows/langgraph-range.yml` runs the LangGraph adapter tests, the approval tests (`tests/approve/test_langgraph_approve.py` and the live leg `tests/approve/test_langgraph_live_leg.py`) and `tests/conformance` against the tested range (`langgraph >=1.2.24,<1.3`, `langgraph-prebuilt >=1.1.3,<1.2`). No model is called and no secret is used.

| Leg | Versions | When | Blocks |
|---|---|---|---|
| minimum | `langgraph==1.2.24`, `langgraph-prebuilt==1.1.3` | push, pull request, nightly | yes |
| latest-in-range | newest releases the range allows | push, pull request, nightly | yes |
| nightly | newest releases, pre-releases allowed | schedule and manual run | no; a failure shows as a warning and in the job summary |

Each leg runs `uv sync --locked`, then installs its own versions into that job's environment. `uv.lock` is not changed, and the jobs in `ci.yml` keep the locked versions.

A green leg runs `scripts/live_record.py emit --stages guard,record,approve`. It reads the installed `langgraph` and `langgraph-prebuilt` versions and writes one record, then uploads it as the artifact `langgraph-run-record-<leg>`:

```json
{
  "adapter": "langgraph",
  "ci_run_id": "<the numeric GitHub run id>",
  "date": "<YYYY-MM-DD>",
  "harness_version": "langgraph 1.2.24, langgraph-prebuilt 1.1.3",
  "stages": ["guard", "record", "approve"]
}
```

## Committing a record

A record is committed only from a real, green CI run. Never write one by hand.

1. Open the green run of the workflow `LangGraph range` and download the artifact (`gh run download <run id> -n langgraph-run-record-minimum -D <empty dir>`).
2. Install it: `python scripts/live_record.py install <dir>/langgraph-minimum.json`.
3. The script checks the record (adapter, numeric run id, date, stages, both versions named) and writes `tests/results/live/langgraph-<versions>-<run id>.json`. It never overwrites an existing file.
4. Run `make generate`, then commit the record together with the regenerated `docs/reference/compatibility.md` and `compatibility.json`.

The acceptance for the 0.1.0 part of gate GB3 is records for the minimum and the latest-in-range legs. The nightly record is optional.
