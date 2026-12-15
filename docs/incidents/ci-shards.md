# Seven passes. Did we run all seven tests?

[Incidents](README.md) · [Test runner](../../examples/use-cases/ci_shards.py) · [GitHub Actions template](../../examples/use-cases/github-shards.yml)

A pull request changes how customers download exports. The CI summary
shows three successful test commands and seven passes. Would you trust it
to catch a stale download?

## Reproduce the mistake locally

Run from the repository root. No GitHub account or runner is needed.

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py ci-shards
```

The example discovers and executes real Python tests from this checkout.
It deliberately gives the Exports job the Catalog selector. The two suites
happen to be the same size.

| Job | Tests planned | Tests that passed | What Nomarch sees |
| --- | --- | --- | --- |
| Catalog | 2 catalog tests | 2 catalog tests | Complete |
| Exports | 2 download tests | 2 catalog tests | `plan-matched` missing |
| Backup | 3 restore tests | 3 restore tests | Complete |

The seven passes cover **five distinct tests**. Both
[download tests](../../examples/use-cases/test_saas_export.py) are absent.
The test runner compares the names of successful tests against the plan.
Nomarch tracks whether that comparison passed for each job's UUID.

```mermaid
sequenceDiagram
    participant P as Planner
    participant N as Nomarch
    participant E as Exports job
    P->>N: planned · one UUID for this job
    P->>E: Same UUID and two export test IDs
    E->>N: started
    E->>E: Two catalog tests pass
    E->>N: command-passed
    E->>E: Both expected IDs are absent
    Note over N: Deadline · plan-matched missing
```

```sh
python3 -B examples/use-cases/incidents.py ci-shards --fixed
```

Exports now runs its own suite. All seven distinct tests pass and all
three UUIDs complete. The local exercise exits successfully when it
reproduces the **expected** incident. The optional CI job below fails
when it detects the mismatch.

## Why keep a separate record in Nomarch?

The CI check can fail a running job immediately. A job that never
starts cannot fail its own check. By recording the expected jobs before
dispatch, the planner gives Nomarch something to report even in that case.

| Missing at the deadline | First place to look |
| --- | --- |
| `started`, `command-passed` and `plan-matched` | Runner queue, skipped or cancelled job, and the reporting step |
| `command-passed` and `plan-matched` | Failing test, import error or interrupted runner |
| `plan-matched` alone | Compare the expected and successful test names. Look for a wrong selector, a skipped case or a lost check-in. |

The example rejects empty plans and overlapping assignments. It cannot
find a test nobody put in the plan. Review the module list separately.
For an OS matrix where the same test belongs on several platforms,
include the platform in the assignment identity.

## Try the optional GitHub Actions workflow

The [manual workflow](../../examples/use-cases/github-shards.yml)
is an inactive template. It uses [a job output to define the matrix](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/run-job-variations#using-an-output-to-define-two-matrices).
Each entry carries one UUID, the run and attempt numbers, and its test
IDs. Only the pipeline name, checkpoint and UUIDs go to Nomarch.

1. Load `ci-shards` from [incidents.json](../../examples/use-cases/incidents.json)
   on a trusted listener. Include queue time and execution in the deadline.
   The sample allows 20 minutes. For a deliberate loss, wait out
   [startup suppression](../operations.md#deadlines-and-retries) **before**
   starting the plan. The local demo does this with its two-second window.
2. Use runners with a private route to the listener and set the
   `NOMARCH_URL` repository variable to its origin. Adjust `runs-on` in
   both jobs to fit your network. Do not expose the unauthenticated
   listener to the internet for this exercise.
3. In a checkout containing the examples and their tests, review and copy
   the template into `.github/workflows/` on the
   [default branch for manual dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
   Run **Verify the tests each job ran** on a trusted revision.
4. Open the run summary. Copy the Exports UUID into the dashboard's
   [Look up UUID](../../ui/docs/operations.md#look-up-a-uuid) if enabled,
   or find it in Nomarch's log. With the default input all three jobs
   should pass. Dispatch again with `repeat_catalog` checked. Only Exports
   should fail, listing the missing and unexpected IDs.

The [workflow helper](../../examples/use-cases/github_shards.py) checks
[the run and attempt numbers](https://docs.github.com/en/actions/reference/workflows-and-actions/variables).
A partial rerun that inherits an earlier plan still runs the tests and
skips check-ins against the stale UUID. Rerun the plan and all jobs for
fresh IDs. If Nomarch is unavailable, reporting warns and the test
comparison still decides the job's result.

Need just one UUID for the entire run? Start with
[the two-suite workflow](../use-cases.md#github-checks).
