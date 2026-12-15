# The turntable arrived. Where are the speakers?

[Incidents](README.md) · [Scan importer](../../examples/use-cases/split_shipment.py) · [Configuration](../../examples/use-cases/incidents.json)

A record shop sends one order in two boxes. Its order page shows two
carrier scans. The customer can track the turntable, but the speakers
still say “packed.” Should the shop send a replacement?

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py split-shipment
```

The packing list assigns a UUID to each **box**. Both boxes checked in
at `expected` and `packed`. The importer saw two scans for the turntable.
Nomarch reports the speakers' UUID with `carrier-scan` missing. Check the
carrier's copy before arranging another shipment.

## Read the next page by hand

The carrier's feed contains all three rows. The importer requests two
at a time, ordered by second and then sequence number.

| Second | Sequence | Box | First page |
| ---: | ---: | --- | --- |
| 42 | 101 | Turntable | Read |
| 42 | 102 | Turntable | Read |
| 42 | 103 | Speakers | Still waiting |

What should the importer ask for after row 102?

```mermaid
flowchart TD
    A["Last row read · second 42, scan 102"]
    A --> B["After second 42"]
    A --> C["After the pair 42, 102"]
    B --> D["No more rows"]
    C --> E["Second 42, scan 103"]
    D --> F["Speakers missing carrier-scan"]
    E --> G["Speakers complete"]
```

The first query uses `WHERE second > 42`. All three rows are in the
same second. The importer exits normally without ever seeing scan 103.
Changing `>` to `>=` alone could return the first page forever.

## Try the repair

```sh
python3 -B examples/use-cases/incidents.py split-shipment --fixed
```

The [repaired importer](../../examples/use-cases/split_shipment.py)
keeps both fields from the last row. Its next query is equivalent to

```sql
SELECT second, sequence, box FROM scans
WHERE (second, sequence) > (42, 102)
ORDER BY second, sequence
LIMIT 2
```

Now the terminal shows `imported 103` for Speakers. The turntable still
has two scans. Both UUIDs complete exactly once in this window.

This works for a stable feed with a unique ordering key. A live feed
can add a late row behind an already saved cursor. Use the provider's
continuation token when available, or revisit a bounded overlap and
deduplicate by scan ID. Keep the durable cursor with the imported data.

## Where else this happens

A support inbox can miss the last ticket created in a busy second.
A catalog synchronizer can miss a product when many prices change at
once. Both need an independent record of which items to expect. If
the importer created each UUID only after reading a row, scan 103
would never have started a timer.

The four-hour example window starts at the packing list. Choose a
deadline that includes the actual wait for pickup, import and reporting.
[Size the window](../capacity.md) in boxes per second. The report
identifies the box that needs investigation. The carrier feed provides
the evidence that it was already scanned.
