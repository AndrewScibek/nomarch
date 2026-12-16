# Why did only one team get the release notes?

[Docs](README.md) · [Run the example](../examples/announcements/run.py) · [Pipeline configuration](../examples/announcements/config.json)

Three workspaces use your SaaS product. Every workspace gets each release
announcement in its inbox. Birch and Cedar also asked for a post in team
chat. After you ship r42, Birch sees the post. Cedar asks when the
release is coming.

**What should count as a missed delivery?** Requiring chat everywhere
would page you for Alder on every release. Making chat optional would
let Cedar disappear from the investigation.

## Run the three workers

From the repository root, use stable Rust, Make, Python 3.9+, Go 1.23+
and Node.js 20+. The workers need only their standard libraries.

```sh
make announcements
```

The example starts a temporary Nomarch server on loopback and runs
the broken worker and its repair. Inbox and chat are local files.
Nothing goes to an actual team. Allow about eight seconds after the
build for startup and expiry. The runner checks the message files and
all 18 reports, then removes the working directory.

| Workspace | Asked for | First run | After the repair |
| --- | --- | --- | --- |
| Alder | Inbox | Inbox | Inbox |
| Birch | Inbox and chat | Inbox and one chat post | Inbox and one chat post |
| Cedar | Inbox and chat | Inbox only | Inbox and one chat post |

Birch's job arrives twice in **both** runs. Suppressing that duplicate
is correct. Suppressing Cedar's first copy loses a delivery.

```mermaid
flowchart TD
    A["Publish r42"] --> B["Alder · ID A"]
    A --> C["Birch · ID B"]
    A --> D["Cedar · ID C"]
    B --> E["Inbox only"]
    C --> F["Inbox and chat"]
    D --> G["Inbox and chat"]
    E --> H["A complete"]
    F --> I["B complete"]
    G --> J["C missing chat"]
```

## Find the check that separates Alder from Cedar

Every job carries a UUID and the list of pipelines to observe. The
example sends the same work to three policies so you can compare them
without triggering extra deliveries. Each policy observes three UUIDs
per run.

| Policy | First run reports missing chat for | After the repair | Interpretation |
| --- | --- | --- | --- |
| `always-chat` | Alder and Cedar | Alder | Alder never requested chat. |
| `optional-chat` | Nobody | Nobody | All three inbox writes complete the pipeline. |
| `inbox-only` or `inbox-chat`, chosen per delivery | **Cedar** | Nobody | Only the two subscribers must reach chat. |

To see the actual UUIDs and masks, run the following after the build.

```sh
python3 -B examples/announcements/run.py --reports
```

Find **Cedar** under **Deduplicate by release**. Search the output for
its UUID. The reports for `always-chat` and `inbox-chat` end in `011`
and `missing ["chat"]`. Its `optional-chat` report ends in the same
three bits and says **completed**. The rightmost bit is `scheduled`,
the next is `inbox` and the third is `chat`.

Now find **Birch**. Its `inbox-chat` mask ends in `111`, but even
Birch's `optional-chat` mask ends in `011`. The inbox worker runs first.
Nomarch emits completion as soon as all required steps arrive. A later
optional check-in [cannot update that report](operations.md#deadlines-and-retries).
An unset optional bit alone tells you very little about delivery.

## Follow one ID through Python, Node.js and Go

1. The [Python scheduler](../examples/announcements/run.py) saves each
   workspace's plan, then reports `scheduled`. That gives Nomarch an
   observation even if both downstream workers miss a job.
2. The [Node.js inbox worker](../examples/announcements/inbox.mjs)
   writes one message per UUID and reports `inbox` after the write.
3. The [Go chat worker](../examples/announcements/chat.go) skips Alder.
   It saves Birch's post and reports `chat`. The first version uses
   `j.Release` as the key for messages it already sent. Both the Birch
   retry and the Cedar delivery match `r42`, so both get skipped.
4. The repair keys the chat worker's set by `j.ID`. Birch's retry still
   matches. Cedar has its own UUID, so it gets a post and a check-in.

Each worker sends only the pipeline name, service name and UUIDs to
[`POST /events`](operations.md#http-api). Workspace names and release
content stay in the application. The check confirms a local write.
A real integration could check the provider's message ID or fetch the
post from the intended channel before reporting. A reader opening it
would need a separate observation.

## Apply the pattern

Use just the two subscription pipelines in a real service. Select one
when scheduling each delivery. Store that decision with the UUID so a
worker retry can load the same plan. Use a stable set of pipeline names
across customers. Pick a [window](operations.md#size-a-pipeline) that
includes queueing, delivery and reporting time.

The demo's set of sent IDs lasts for one process. For workers that can
restart, store the unique delivery key durably and [save the pending
check-in with the write](outbox.md). For an external chat provider,
use its idempotency mechanism or reconcile uncertain deliveries before
sending again. A missing check-in alone is insufficient reason to repost.

This distinction also helps with other jobs that have different promises.

- A **CI build** for a pull request needs tests. A tagged release also
  needs a downloadable package that [passes a smoke test](use-cases.md#release-candidate).
- A **Kubernetes rollout** for a background worker needs a successful
  probe job. An HTTP deployment also needs a [version check on the public route](release-path.md).
- A **report delivery** needs a file the recipient can open. Only
  scheduled deliveries to a partner need a second check at the partner's
  destination. [Verify the file contents](use-cases.md#saas-export) before
  reporting either step.
