package main

import (
	"bytes"
	"sync"

	"github.com/prometheus/common/expfmt"
	"github.com/prometheus/common/model"
)

// Limit each retained byte buffer independently. Larger scrapes still
// reach the regular decoder up to the endpoint's 8 MiB response limit.
const maxReusableBytes = 1 << 20

// Nomarch emits the pipeline families together, followed by the process
// families. On a quiet server the process CPU counter can be the only
// change. Keep one validated pipeline block per source, never a timestamp,
// availability decision or process counter.
type scrapeCache struct {
	mu        sync.Mutex
	block     []byte
	pipelines map[string]*Pipeline
}

// Only use the shortcut for disjoint groups of ordinary 0.0.4 lines.
// Other formats, comments and interleaved families take the full parser.
func metricBlock(data []byte, prefix string) bool {
	for len(data) > 0 {
		line, rest, end := bytes.Cut(data, []byte{'\n'})
		if !end {
			return false
		}
		data = rest
		if !bytes.HasPrefix(line, []byte(prefix)) {
			name, ok := bytes.CutPrefix(line, []byte("# HELP "))
			if !ok {
				name, ok = bytes.CutPrefix(line, []byte("# TYPE "))
			}
			if !ok || !bytes.HasPrefix(name, []byte(prefix)) {
				return false
			}
		}
	}
	return true
}

func (c *scrapeCache) decode(body []byte) (*Reading, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.block != nil && bytes.HasPrefix(body, c.block) {
		tail := body[len(c.block):]
		if metricBlock(tail, "process_") {
			parser := expfmt.NewTextParser(model.UTF8Validation)
			families, err := parser.TextToMetricFamilies(bytes.NewReader(tail))
			if err == nil {
				result := processReading(families)
				result.Pipelines = c.pipelines
				return result, nil
			}
		}
	}
	result, err := decodeMetrics(body)
	if err != nil {
		return nil, err
	}
	cut := bytes.Index(body, []byte("\n# HELP process_")) + 1
	if cut == 0 {
		// Platforms without process metrics may have only the first block.
		cut = len(body)
	}
	if cut <= maxReusableBytes && metricBlock(body[:cut], "nomarch_") && metricBlock(body[cut:], "process_") {
		if cap(c.block) < cut {
			c.block = make([]byte, cut)
		}
		c.block = c.block[:cut]
		copy(c.block, body[:cut])
		c.pipelines = result.Pipelines
	} else {
		c.block, c.pipelines = nil, nil
	}
	return result, nil
}
