# Try a check before you instrument a service

[Docs](../README.md) · [Offline check builder](index.html) · [Replay command](../../examples/use-cases/try_checks.py)

You have four check-ins from a signup. Can the customer invite a
teammate? Change which workers reported, see what Nomarch would say
and save a configuration you can test with the server.

**Open [index.html](index.html) in your browser.** On GitHub, choose
**Download raw file** first. The file contains all 16 examples. It makes
no network requests and keeps edits in this tab until you reload or
close it. The preview needs no build, login or running server.

![The signup has four check-ins from three services. Selecting the zero bit highlights owner-access and shows the membership check.](signup.png)

## Try three changes

Start with **Workspace signup**. A check-in from `schema-ready` arrives
twice. The mailer checks in once. The user never gets an `owner-access`
check-in. In the preview, select the **0** in `1011` to see where the
worker should check the owner's role. The rightmost bit belongs to
service 1.

| Change | What the preview shows | Why |
| --- | --- | --- |
| Set `owner-access` to **Once** | Complete at `owner-access`, mask `0111` | The last required service just checked in. The welcome email arrives after completion. Select its zero bit to see **After completion**. |
| Choose **Reset example** and clear **Required** for `owner-access` | Complete at `schema-ready`, mask `0011` | You changed the rule. A signup without the owner role now passes. |
| Set every service to **Skipped** | No report | A UUID needs a first observation to start a timer. Have an [independent observer](../bike-map.md) record expected work. |

The builder uses the order of the rows to simulate arrivals. Each
**Twice** choice repeats the same UUID immediately. A real deployment
can deliver the observations in any order. Optional services that
arrive **before** completion can appear in its mask.

## Find a starting point

Each example has a different answer to **what should get one UUID?**
Select any bit to see an application check for that service.

| Builder examples | Give one UUID to each… |
| --- | --- |
| [Workspace signup](../use-cases.md#tenant-onboarding) · [Data export](../use-cases.md#saas-export) | Signup or requested file, even for the same person |
| [Release notes](../announcements.md) · [Calendar update](../incidents/meeting-moved.md) | Workspace delivery or meeting edit |
| [Webhook delivery](../use-cases.md#webhook-delivery) · [Catalog update](../use-cases.md#catalog-change) | Provider delivery or product revision |
| [Shipment tracking](../incidents/split-shipment.md) | Box on the packing list |
| [Release package](../use-cases.md#release-candidate) · [GitHub Actions suites](../use-cases.md#github-checks) · [GitHub Actions matrix](../incidents/ci-shards.md) | Build, workflow attempt or job in the matrix |
| [Deployment rollout](../use-cases.md#k8s-rollout) · [ConfigMap reload](../incidents/config-reload.md) | Deployment attempt or configuration change on one replica |
| [Backup restore](../use-cases.md#scheduled-backup) · [Bike map refresh](../bike-map.md) | Scheduled time, including a slot when no worker ran |
| [Radio play counts](../incidents/repeated-hour.md) · [Podcast release](../incidents/podcast-mix.md) | Hour with its UTC offset or clip in a release |

## Save the pipeline and replay the check-ins

1. Choose a template. Rename services, add or remove rows and choose
   the [deadline and ID limit](../operations.md#size-a-pipeline). An
   empty limit uses time alone for retention. Keep test values small.
2. **Save JSON** exports one pipeline. Put the file in the repository
   root or use its full path in the command. Keep private configuration
   outside version control.
3. Choose **Copy command**. It includes skipped and repeated names.
   These are choices for this run and stay out of the configuration.
   Copy the command again after changing the check-ins. If you also
   changed the pipeline, save the JSON again and check its filename.
4. From the repository root, build with stable Rust and run the command
   with Python 3.9+. For the original signup example, use the following.

```sh
cargo build --release --locked
python3 -B examples/use-cases/try_checks.py nomarch-tenant-onboarding.json --skip owner-access --repeat schema-ready
```

The [replay](../../examples/use-cases/try_checks.py) uses a copy of
the selected pipeline, a two-second window and completion logs on. It
starts an isolated server on loopback, waits for startup suppression to
end and submits one fresh UUID in the selected order. It checks the log
and six counters, then removes its temporary files. The original JSON
stays unchanged. No jobs, emails or rollouts are triggered.

You should see four check-ins, three distinct services and one report.
Compare the actual line with **Expected log line**. The server prints a
real UUID where the preview says `<uuid>`.

### Use the terminal alone

You can also choose a pipeline from an existing file. With no path the
command reads [the eight original examples](../../examples/use-cases/config.json).

```sh
python3 -B examples/use-cases/try_checks.py --pipeline tenant-onboarding --skip owner-access --repeat schema-ready
python3 -B examples/use-cases/try_checks.py --pipeline github-checks --skip python-passed --repeat rust-passed
python3 -B examples/use-cases/try_checks.py examples/bike-map/config.json --pipeline bike-slot --skip job-seen fresh-map
```

The replay exits successfully when Nomarch reports exactly what you
requested, including a deliberate gap. A missing log, extra report,
wrong mask or unexpected counter fails the run. A plan that skips
everything should have zero admissions and zero reports.

The editor uses simple names of 1–64 ASCII letters, digits, dots,
underscores or dashes, starting with a letter or digit. Renaming a
service updates its parents' `children` lists. New services start with
empty lists. These links document topology. They do not enforce order.
See [the server configuration](../operations.md#configure-the-process)
for the full set of options.

## Verify the builder

The optional [browser check](check.cjs) uses the
[dashboard's browser test setup](../../ui/README.md#development) with
`playwright-core` and headless Chromium. From the repository root, run
the first command to compare the 16 downloads with their source
pipelines. Add `--live` after building the server to check the predicted
reports against real local runs, including an empty attempt and all 32
bits set.

```sh
NODE_PATH="$tools/node_modules" node docs/check-builder/check.cjs
NODE_PATH="$tools/node_modules" node docs/check-builder/check.cjs --live
```
