package main

// CPU is a counter, RSS a gauge. Keep the deltas and observed duration
// together so a short busy interval cannot outweigh a long quiet one.
// Separate counts distinguish actual zeros from unavailable measurements.
type ProcessBar struct {
	Through      int64   `json:"through"`
	Samples      int     `json:"samples"`
	CPUSeconds   float64 `json:"cpuSeconds"`
	Seconds      float64 `json:"seconds"`
	CPUIntervals int     `json:"cpuIntervals"`
	RSS          uint64  `json:"rss"`
	RSSSamples   int     `json:"rssSamples"`
	Gap          bool    `json:"gap,omitempty"`
}

func (s *sample) cpuSince(before *sample) (cpu, seconds float64) {
	if s.gap || s.CPU == nil || before.CPU == nil || *s.CPU < *before.CPU {
		return 0, 0
	}
	return *s.CPU - *before.CPU, s.At.Sub(before.At).Seconds()
}

// Use the same clock boundaries as the event charts. Only a counter
// delta needs the reading that precedes the start of the visible range.
func (v *View) addProcess(entries []*sample) {
	if len(entries) == 0 {
		return
	}
	v.ProcessBars = make([]ProcessBar, 0, min(len(entries), 31))
	for i, s := range entries {
		at := s.At.UnixMilli()
		if at <= v.At-v.Range {
			continue
		}
		n := len(v.ProcessBars)
		if n == 0 || at > v.ProcessBars[n-1].Through {
			v.ProcessBars = append(v.ProcessBars, ProcessBar{Through: v.barEnd(at)})
		}
		b := &v.ProcessBars[len(v.ProcessBars)-1]
		b.Samples++
		if s.RSS != nil {
			b.RSS = max(b.RSS, *s.RSS)
			b.RSSSamples++
		}
		// The first retained sample can still mark a known interruption.
		b.Gap = b.Gap || s.gap
		if i > 0 {
			if cpu, seconds := s.cpuSince(entries[i-1]); seconds > 0 {
				b.CPUSeconds += cpu
				b.Seconds += seconds
				b.CPUIntervals++
			}
		}
	}
}
