.PHONY: build server dashboard bench test smoke demo incidents room-change announcements bike-map grafana-demo search-upgrade preview-cleanup encore examples

PYTHON ?= python3

build: server dashboard

server:
	cargo build --release --locked

dashboard:
	cd ui && go build -trimpath -o nomarch-ui .

bench:
	cargo build --release --locked --manifest-path bench/Cargo.toml

test:
	cargo test --locked
	cargo test --locked --manifest-path bench/Cargo.toml
	cd ui && go test ./...
	$(PYTHON) -B -m unittest discover -s scripts
	$(PYTHON) -B -m unittest discover -s bench/scripts
	$(PYTHON) -B -m unittest discover -s examples -p test_find.py
	$(PYTHON) -B -m unittest discover -s examples/use-cases
	$(PYTHON) -B -m unittest discover -s examples/room-change
	$(PYTHON) -B -m unittest discover -s examples/announcements
	$(PYTHON) -B -m unittest discover -s examples/bike-map
	$(PYTHON) -B -m unittest discover -s examples/monitoring
	$(PYTHON) -B -m unittest discover -s examples/search-upgrade
	$(PYTHON) -B -m unittest discover -s examples/preview-cleanup
	$(PYTHON) -B -m unittest discover -s examples/encore

smoke: build
	$(PYTHON) -B ui/checks/live.py

examples:
	@$(PYTHON) -B examples/find.py

demo: build
	$(PYTHON) -B ui/checks/live.py --keep-open

incidents: build
	$(PYTHON) -B ui/checks/live.py --incidents --keep-open

room-change: build
	$(PYTHON) -B examples/room-change/run.py

announcements: server
	$(PYTHON) -B examples/announcements/run.py

bike-map: server
	$(PYTHON) -B examples/bike-map/run.py

grafana-demo: build
	$(PYTHON) -B examples/monitoring/release_demo.py --keep-open

search-upgrade: build
	$(PYTHON) -B examples/search-upgrade/replay.py --keep-open

preview-cleanup: build
	$(PYTHON) -B examples/preview-cleanup/run.py --keep-open

encore: build
	$(PYTHON) -B examples/encore/replay.py --keep-open
