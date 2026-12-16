// A local inbox worker. The runner owns the disposable working directory.
import { appendFileSync, readFileSync, writeFileSync } from "node:fs"
import { request } from "node:http"

function checkIn(port, pipeline, id) {
  const body = JSON.stringify({ pipeline, service: "inbox", events: [id] })
  return new Promise((resolve, reject) => {
    const req = request({
      hostname: "127.0.0.1", port, path: "/events", method: "POST", agent: false,
      headers: { "Content-Type": "application/json" },
      signal: AbortSignal.timeout(3000)
    }, response => {
      let reply = ""
      response.setEncoding("utf8")
      response.on("error", reject)
      response.on("data", chunk => {
        reply += chunk
        if (reply.length > 2) response.destroy(new Error("Unexpected response body"))
      })
      response.on("end", () => {
        if (response.statusCode === 200 && reply === "{}") resolve()
        else reject(new Error(`Inbox check-in failed (HTTP ${response.statusCode})`))
      })
    })
    req.on("error", reject)
    req.end(body)
  })
}

const port = Number(process.argv[2])
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid port")
const jobs = JSON.parse(readFileSync(0, "utf8"))
writeFileSync("inbox.jsonl", "", { flag: "wx", mode: 0o600 })
const sent = new Set()
for (const { id, workspace, release, pipelines } of jobs) {
  if (sent.has(id)) continue
  appendFileSync("inbox.jsonl", JSON.stringify({ id, workspace, release }) + "\n")
  sent.add(id)
  for (const pipeline of pipelines) await checkIn(port, pipeline, id)
}
