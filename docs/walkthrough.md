# Find the missing finish

[Dashboard](../README.md) · [Operator guide](operations.md)

This walkthrough sends six check-ins to a local Nomarch process and
checks how one missing service appears in the UI. The three checkpoints
each report two observations, but the finish sensor reports the same
UUID twice.

Use the [Nomarch repository](https://github.com/AndrewScibek/nomarch)
and this repository as sibling directories named `nomarch` and
`nomarch-ui`. Start each terminal at the root of `nomarch-ui`. You need
a stable Rust toolchain, Go 1.23+, a POSIX shell and curl.

## 1. Start Nomarch

Build the server and give it a new, private directory for this run.
The command prints the temporary path. Keep this terminal open.

```sh
(cd ../nomarch && cargo build --release --locked)
server="$(pwd)/../nomarch/target/release/nomarch"
run=$(mktemp -d)
cp ../nomarch/examples/duck-race/config.json "$run/config.json"
echo "$run"
cd "$run"
NOMARCH_BIND=127.0.0.1:18080 "$server" >nomarch.log
```

## 2. Start the dashboard

In another terminal, set `run` to the path printed above. The UI will
sample every two seconds. Wait until **Connection** shows a valid sample
before sending events. The first sample establishes the counter baseline.

```sh
run=/replace/with/the/printed/path
go build -trimpath -o nomarch-ui .
./nomarch-ui -nomarch http://127.0.0.1:18080 \
  -interval 2s -config "$run/config.json" -reports "$run/nomarch.log"
```

Open [the five-minute view](http://127.0.0.1:18082/#overview?range=5m).
This is live mode. A new chart has only a few seconds of data.

## 3. Run the race

In the third terminal, run the server repository's example.

```sh
../nomarch/examples/duck-race/send.sh
```

The script waits out the four-second startup window. After the next
sample, select `duck-race` and check the numbers.

| What you see | Why |
| --- | --- |
| 2 new IDs and 4 updates | Ada and Bo both pass the pond and bridge. Ada checks in twice at the finish. |
| 1 completion | Ada reached every required checkpoint. The duplicate leaves the mask unchanged. |
| 1 incomplete ID | Bo's UUID ends in `000b`. Its report names `finish` and its last four mask bits are `0011`. |
| 2 expiries and 0 tracked IDs | Both IDs stay in memory to absorb duplicates until their deadlines. |

Open **Loss reports** and search for `finish`. Open Bo's UUID to see the
two observations. The photo service is optional. You can copy the UUID
and look it up in the log.

Open **Connection** and look for **Since Nomarch started**. On this
fresh server, the counts should match the race. Restart just the UI
without `-reports`. The totals now appear on **Overview** even before
the first rate is available. Once there are two good samples, the chart
shows no new check-ins until you send another race.

## Check the dashboard

- Change the range and sort by **Incomplete**. Check that selecting a
  pipeline updates the plot, totals and recent losses.
- Pause updates in one tab. A second tab should keep receiving new samples.
  Resume and use the arrow keys on the chart to inspect a point.
- Stop Nomarch with Ctrl+C. Leave the dashboard running for one sample
  interval. It should display the last good sample with a connection
  warning. Restart the server to see the gap in the chart.
- Stop the UI with Ctrl+C when done. The temporary directory contains the
  copied configuration and the example log. It can be removed after inspection.

For a larger synthetic example, run `./nomarch-ui -demo`. Its generated
SaaS and infrastructure cases are based on the server's
[use cases](https://github.com/AndrewScibek/nomarch/blob/master/docs/use-cases.md).
The following image shows one report in demo mode.

<img src="report.png" width="390" alt="A catalog-change report shows published and search-visible as seen, cache-invalidated as missing and optional analytics as unseen.">
