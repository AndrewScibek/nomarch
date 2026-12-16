"""Plot changes in process CPU per check-in relative to the published build."""

from math import ceil, floor
from html import escape
from run import BASE, CASES, ROUNDS
from summarize import check, pairs, read

LABELS = {
    "ordered": "Ordered completions",
    "shuffled": "Shuffled completions",
    "missing": "One missing worker",
    "medium": "128 IDs per POST",
    "single": "One ID per POST",
    "pretty": "Indented JSON",
    "tagged": "Tagged batches",
    "tagged-shuffle": "Tagged and shuffled",
    "onboarding": "Signup without access",
    "fanout": "Nine downstream workers",
    "mixed": "Mixed outcomes",
}


def pct(value, digits=0):
    label = f"{value:+.{digits}f}%".replace("-", "−")
    return label if round(value, digits) else "0%"


def draw(rows):
    check(rows)
    results = {name: pairs(rows, name, "published", "candidate", "cpu_ns_per_checkin")
               for name in CASES}
    low = min(-40, 10 * floor(min(r[3] for r in results.values()) / 10))
    high = max(20, 10 * ceil(max(r[4] for r in results.values()) / 10))

    def x(value):
        return round(250 + 460 * (value - low) / (high - low), 2)

    print('''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 620" width="960" height="620"
     role="img" aria-labelledby="chart-title chart-desc">
  <title id="chart-title">Server CPU per check-in compared with the published build</title>
  <desc id="chart-desc">The dot marks the median change for each workload. The horizontal line covers the middle half of the paired changes. Values to the left of zero use less CPU. The adjacent table gives each median.</desc>
  <style>
    text {font:16px system-ui,sans-serif;fill:#253e57;font-variant-numeric:tabular-nums}
    .title {font-weight:700;font-size:22px;fill:#142d43}
    .note {font-size:15px;fill:#47617b}
    .value {font-weight:650}
  </style>
  <rect width="960" height="620" fill="#f1f6fa" rx="12"/>
  <text class="title" x="21" y="34">Server CPU per check-in compared with the published build</text>
  <text class="note" x="21" y="64">Each line spans the middle half of 12 paired changes. The dot marks the median.</text>
  <text class="value" x="21" y="103">Workload</text>
  <text class="value" x="825" y="103" text-anchor="end">Median</text>
  <text class="value" x="930" y="103" text-anchor="end">Lower</text>
  <rect x="12" y="119" width="936" height="441" rx="8" fill="white"/>''')
    step = 10 * max(1, ceil((high - low) / 90))
    for tick in range(step * ceil(low / step), high + 1, step):
        style = 'stroke="#7891a9" stroke-width="1.6"' if tick == 0 else 'stroke="#cedbe6" stroke-dasharray="4 4"'
        print(f'  <text class="note" x="{x(tick)}" y="103" text-anchor="middle">{pct(tick)}</text>')
        print(f'  <path d="M{x(tick)} 119V560" {style}/>')
    for index, (case, result) in enumerate(results.items()):
        _, _, mid, q1, q3, lower, _, _ = result
        color = "#087b65" if q3 < 0 else "#a04b0b" if q1 > 0 else "#496b92"
        print(f'  <g transform="translate(0 {140 + index * 40})">')
        print(f'    <text x="21" y="5">{escape(LABELS[case])}</text>')
        print(f'    <path d="M{x(q1)} 0H{x(q3)}" stroke="{color}" stroke-width="6" stroke-linecap="round"/>')
        print(f'    <circle cx="{x(mid)}" cy="0" r="7" fill="{color}" stroke="white" stroke-width="2"/>')
        print(f'    <text class="value" x="825" y="5" text-anchor="end">{pct(mid, 1)}</text>')
        print(f'    <text x="930" y="5" text-anchor="end">{lower} / {len(ROUNDS)}</text>')
        print('  </g>')
    print('''  <text class="note" x="21" y="594">Left of zero means less CPU. “Lower” counts rounds where the candidate used less CPU.</text>
</svg>''')


if __name__ == "__main__":
    draw(read(BASE / "trials.csv"))
