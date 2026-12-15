# The radio station that lost an hour

[Incidents](README.md) · [Hourly importer](../../examples/use-cases/repeated_hour.py) · [Configuration](../../examples/use-cases/incidents.json)

The overnight feed contains three hours of plays. The importer committed
three writes. The station expects 42 plays, yet its report shows 28.
Which hour would you reimport?

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py repeated-hour
```

## Two hours share a label

The station supplies a UTC offset with every reading. These are the
three readings in the November 2, 2025 sample. Both occurrences of
01:00 are real, one hour apart.

| Feed time | Plays | Stored under | What survives |
| --- | ---: | --- | --- |
| 01:00 −04:00 | 14 | 01:00 | Overwritten by the next row |
| 01:00 −05:00 | 21 | 01:00 | 21 plays |
| 02:00 −05:00 | 7 | 02:00 | 7 plays |

The importer drops the offset before choosing a key. SQLite updates
the existing row on conflict. Every write succeeds. Reading a row back
immediately after each write would also succeed.

```mermaid
sequenceDiagram
    participant I as Importer
    participant T as Report table
    participant N as Nomarch
    I->>N: Expect each hourly UUID
    I->>T: Store 14 plays at 01:00
    I->>N: First hour written
    I->>T: Replace 01:00 with 21 plays
    I->>N: Second hour written
    I->>T: Store 7 plays at 02:00
    I->>N: Third hour written
    T-->>I: Final rows contain 21 and 7
    I->>N: Only hours two and three are visible
    Note over N: First UUID missing visible
```

The scheduled import assigns a UUID to each expected hour. Only after
the **whole import** does the verifier read the table and compare each
row's UUID and count with the source. Even if both readings had exactly
the same number of plays, the first UUID would still be missing.

## Try the repair

```sh
python3 -B examples/use-cases/incidents.py repeated-hour --fixed
```

The [key function](../../examples/use-cases/repeated_hour.py) converts the
feed timestamps to UTC before writing. The keys become 05:00, 06:00 and
07:00 UTC. The three rows survive, all three UUIDs complete, and the sum
is 14 + 21 + 7 = 42.

A retry against the old key could erase the second hour again. Check the
key first, then rebuild the affected rows from the original feed. The
sample has one station and explicit offsets. In a shared table, include
the station ID in the key. If an input has only “01:00” with no way to
tell the two occurrences apart, get a disambiguating value from the source.

## Apply it to an analytics job

Use the same pattern for hourly SaaS usage, event counts per region or
the partitions of an overnight warehouse load. Record the intended
partitions before a worker starts. Let the **reader of the published
snapshot** confirm what survived the last write.

The example tracks an import of existing hours. Its ten-minute window
covers the import and final read, regardless of how many hours the data
represents. If readers can see a later replacement after the check,
schedule a separate reconciliation for that snapshot.
