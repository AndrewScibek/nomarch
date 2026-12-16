# The lobby still says Studio A

[Incidents](README.md) · [Browser clients](../../examples/room-change/board.js) · [Server](../../examples/room-change/run.py) · [Configuration](../../examples/room-change/config.json)

The organizer moves a photography workshop to Studio B. Both screens
receive the new room. A few seconds later somebody follows the lobby
sign to Studio A.

**How can delivery succeed and the sign still be wrong?** Run the
schedule and watch both answers come back from Nomarch for the same
change.

## Try it live

From the repository root, use stable Rust, Go 1.23+, Python 3.9+ and Make.

```sh
make room-change
```

After the build, allow about five seconds for startup suppression to end.
Open the printed URL in a browser and keep the tab visible. The example
starts a temporary schedule, Nomarch and the dashboard on three free
loopback ports. It uses synthetic data. You can stop all three with
Ctrl+C in the terminal.

1. Select **Apply both replies**. Both screens switch to **Studio B**.
   Watch the lobby for another second. Its revision slips from 42 to 41
   and the room returns to **Studio A**.
2. Check **Nomarch reports**. Delivery completes first. At the
   five-second deadline Display reports `lobby-current` missing. The
   page waits for the actual log entries.
3. Copy the UUID beside **Nomarch reports**. Choose **Open dashboard**,
   then **Look up UUID**. Paste the ID and press Enter. Expand each
   **Observed mask** to compare the two reports.
4. Back on the schedule, choose **Keep the newer revision**. The lobby
   receives the same older reply but ignores it. Both screens keep
   Studio B. Both checks complete under a new UUID. Look it up to
   confirm the repair. The earlier loss stays in the log.

![The stage shows Studio B at revision 42. The lobby has reverted to Studio A at revision 41. Delivery completed and Display is missing lobby-current.](room-change.png)

## Same change, two questions

The [schedule](../../examples/room-change/run.py) assigns a UUID and
reports `published` to two pipelines. Each screen fetches the new room
and the [browser](../../examples/room-change/board.js) checks two
different things about it.

| Pipeline | Checkpoint | Evidence for the first run |
| --- | --- | --- |
| `room-delivery` | `stage-received` and `lobby-received` | Both clients got a response with this UUID, revision 42 and Studio B. Mask ends in `111`. |
| `room-display` | `stage-current` and `lobby-current` | Only the stage still showed the correct revision and room after both callbacks. Mask ends in `011`. |

```mermaid
sequenceDiagram
    participant S as Schedule
    participant L as Lobby
    participant N as Nomarch
    S-->>L: Revision 41 · Studio A
    Note over L: Hold this callback
    S->>N: Publish the change to both pipelines
    S-->>L: Revision 42 · Studio B
    L->>N: Report lobby-received
    L->>L: Apply the earlier callback
    alt Apply both replies
        Note over L: Studio A remains on screen
        Note over N: Missing lobby-current at expiry
    else Keep the newer revision
        Note over L: Studio B stays on screen
        L->>N: Report lobby-current
    end
```

The diagram follows the lobby. The stage receives and displays the
new value in both runs. The example deliberately delays **processing**
the earlier reply in one browser tab. You can reproduce the race on
a fast connection without changing network settings.

The display probe reads the room text, revision and publication UUID
from the page after the callbacks. This catches a stale client view.
It cannot prove that a physical display is powered on, that anyone
saw it or that a later message won't change it again.

## Use the same idea in your app

A support desk assigns a ticket to a teammate. The server saved the
change and sent a notification. The teammate's inbox still shows it
as unassigned. Give that assignment a UUID and compare delivery with
the item the inbox actually renders. If the browser received version
42 and displays 41, start with late callbacks and cached responses.
If it never received 42, inspect the subscription and reconnect path.

Use fixed service names for fixed roles like the two screens here.
For a changing audience, use [one UUID per intended recipient](split-shipment.md)
and keep the audience list in your application. Decide how to handle
offline recipients before choosing a deadline.

A missing check-in alone cannot distinguish a stale view from a
reporting failure. Compare the application's revision and network logs
with the UUID. For configuration changes on a server, try the
[three-Pod example](config-reload.md).

## Run the checks

```sh
python3 -B -m unittest discover -s examples/room-change
```

For the optional browser check, build both binaries with `make build`.
Use the [dashboard's Playwright setup](../../ui/README.md#development)
to install the browser and expose `playwright-core` through `NODE_PATH`.
Run this from the repository root with the same setup.

```sh
NODE_PATH="$tools/node_modules" node examples/room-change/check.cjs
```

The [browser check](../../examples/room-change/check.cjs) follows the two
screens at desktop and phone widths, compares the UUIDs and masks with
dashboard lookups, and simulates a busy lookup. Only the read may retry.
The monitoring requests must still correspond to a single publication.
