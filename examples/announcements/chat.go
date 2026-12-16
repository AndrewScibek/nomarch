// A local chat worker. The runner owns the disposable working directory.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strconv"
	"time"
)

type message struct {
	ID        string `json:"id"`
	Workspace string `json:"workspace"`
	Release   string `json:"release"`
}

type job struct {
	message
	Chat      bool     `json:"chat"`
	Pipelines []string `json:"pipelines"`
}

var client = &http.Client{
	Transport:     &http.Transport{}, // direct loopback connections only
	Timeout:       3 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func checkIn(url, pipeline, id string) error {
	body, err := json.Marshal(map[string]any{
		"pipeline": pipeline, "service": "chat", "events": []string{id},
	})
	if err != nil {
		return err
	}
	resp, err := client.Post(url, "application/json", bytes.NewReader(body))
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	reply, err := io.ReadAll(io.LimitReader(resp.Body, 3))
	if err != nil {
		return err
	}
	if resp.StatusCode != http.StatusOK || string(reply) != "{}" {
		return fmt.Errorf("chat check-in failed (HTTP %d)", resp.StatusCode)
	}
	return nil
}

func main() {
	if len(os.Args) != 3 || (os.Args[2] != "release" && os.Args[2] != "attempt") {
		log.Fatal("usage: chat PORT release|attempt")
	}
	port, err := strconv.ParseUint(os.Args[1], 10, 16)
	if err != nil || port == 0 {
		log.Fatal("invalid port")
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/events", port)
	var jobs []job
	if err := json.NewDecoder(os.Stdin).Decode(&jobs); err != nil {
		log.Fatal(err)
	}
	file, err := os.OpenFile("chat.jsonl", os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		log.Fatal(err)
	}
	out := json.NewEncoder(file)
	sent := map[string]bool{}
	for _, j := range jobs {
		if !j.Chat {
			continue
		}
		key := j.Release // Broken: collapses every workspace on this release.
		if os.Args[2] == "attempt" {
			key = j.ID // A retry keeps its ID. Another workspace gets a fresh one.
		}
		if sent[key] {
			continue
		}
		if err := out.Encode(j.message); err != nil {
			log.Fatal(err)
		}
		sent[key] = true
		for _, pipeline := range j.Pipelines {
			if err := checkIn(url, pipeline, j.ID); err != nil {
				log.Fatal(err)
			}
		}
	}
	if err := file.Close(); err != nil {
		log.Fatal(err)
	}
}
