package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// Only public, operational configuration fields are sent to the browser.
// The UI uses an explicit file path and never attempts to discover a config.
type Definition struct {
	Name           string    `json:"name"`
	Window         uint64    `json:"max_seconds_to_reach_end"`
	MaxTracked     *uint64   `json:"max_tracked_events,omitempty"`
	LogCompletions *bool     `json:"log_completions,omitempty"`
	LogMetadata    *bool     `json:"log_metadata,omitempty"`
	Services       []Service `json:"services"`
}

type Service struct {
	Name     string   `json:"name"`
	Required bool     `json:"required"`
	Children []string `json:"children"`
}

// Match the server's field names exactly. A struct unmarshal in Go also
// matches case-insensitively and lets a second value overwrite the first.
// A differently named extension must never override a real service flag.
func configObject(body []byte, fields map[string]any) bool {
	decoder := json.NewDecoder(bytes.NewReader(body))
	opening, err := decoder.Token()
	if err != nil || opening != json.Delim('{') {
		return false
	}
	for decoder.More() {
		key, err := decoder.Token()
		name, ok := key.(string)
		if err != nil || !ok {
			return false
		}
		dest, known := fields[name]
		if !known {
			var ignored json.RawMessage
			if decoder.Decode(&ignored) != nil {
				return false
			}
			continue
		}
		if dest == nil || decoder.Decode(dest) != nil {
			return false
		}
		fields[name] = nil // reject duplicate known fields
	}
	closing, err := decoder.Token()
	return err == nil && closing == json.Delim('}')
}

// encoding/json would silently replace an unpaired surrogate in a name.
// Check escapes only after json.Valid has checked their size and syntax.
func validConfigText(body []byte) bool {
	if !utf8.Valid(body) || !json.Valid(body) {
		return false
	}
	for i := 0; i < len(body); i++ {
		if body[i] != '\\' {
			continue
		}
		i++
		if body[i] != 'u' {
			continue
		}
		first, _ := strconv.ParseUint(string(body[i+1:i+5]), 16, 16)
		i += 4
		if !utf16.IsSurrogate(rune(first)) {
			continue
		}
		if !bytes.HasPrefix(body[i+1:], []byte(`\u`)) {
			return false
		}
		second, _ := strconv.ParseUint(string(body[i+3:i+7]), 16, 16)
		if utf16.DecodeRune(rune(first), rune(second)) == utf8.RuneError {
			return false
		}
		i += 6
	}
	return true
}

func definitions(path string) (map[string]*Definition, error) {
	if path == "" {
		return nil, nil
	}
	body, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var version *string
	var pipelines []json.RawMessage
	if !validConfigText(body) || !configObject(body, map[string]any{
		"version": &version, "pipelines": &pipelines,
	}) || version == nil || len(pipelines) == 0 {
		return nil, errors.New("invalid Nomarch config")
	}
	names := map[string]*Definition{}
	for _, raw := range pipelines {
		def := &Definition{}
		var services []json.RawMessage
		var completions, metadata json.RawMessage
		ok := configObject(raw, map[string]any{
			"name": &def.Name, "max_seconds_to_reach_end": &def.Window, "max_tracked_events": &def.MaxTracked,
			"log_completions": &completions, "log_metadata": &metadata, "services": &services,
		})
		if !ok || strings.TrimSpace(def.Name) == "" || def.Window == 0 || names[def.Name] != nil ||
			len(services) == 0 || len(services) > 32 || def.MaxTracked != nil && *def.MaxTracked == 0 {
			return nil, errors.New("invalid or duplicate pipeline definition")
		}
		if completions != nil {
			if json.Unmarshal(completions, &def.LogCompletions) != nil || def.LogCompletions == nil {
				return nil, errors.New("log_completions must be a boolean")
			}
		}
		if metadata != nil {
			if json.Unmarshal(metadata, &def.LogMetadata) != nil || def.LogMetadata == nil {
				return nil, errors.New("log_metadata must be a boolean")
			}
		}
		seen := map[string]bool{}
		for _, raw := range services {
			var s Service
			// Omitted and false have different meanings in config.json.
			var required *bool
			ok := configObject(raw, map[string]any{"name": &s.Name, "required": &required, "children": &s.Children})
			if !ok || strings.TrimSpace(s.Name) == "" || seen[s.Name] || required == nil || s.Children == nil {
				return nil, errors.New("each service needs a unique name, a required boolean and a children array")
			}
			s.Required = *required
			seen[s.Name] = true
			def.Services = append(def.Services, s)
		}
		for _, s := range def.Services {
			for _, child := range s.Children {
				if !seen[child] {
					return nil, errors.New("unknown child service")
				}
			}
		}
		names[def.Name] = def
	}
	return names, nil
}
