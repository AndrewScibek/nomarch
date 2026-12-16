.PHONY: build server dashboard bench test smoke demo examples signup webhook release-demo encore grafana-demo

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
	$(PYTHON) -B -m unittest discover -s examples/use-cases
	$(PYTHON) -B -m unittest discover -s examples/monitoring
	$(PYTHON) -B -m unittest discover -s examples/encore

smoke: build
	$(PYTHON) -B ui/checks/live.py

demo: build
	$(PYTHON) -B ui/checks/live.py --keep-open

examples:
	@printf '%s\n' \
	  'make signup        Which workspace is missing its owner?' \
	  'make webhook       Did the retry open a second ticket?' \
	  'make release-demo  Which build reached the Kubernetes route?' \
	  'make encore        Why did the lead change after voting closed?'

signup: build
	$(PYTHON) -B ui/checks/live.py --keep-open tenant-onboarding

webhook: build
	$(PYTHON) -B ui/checks/live.py --keep-open webhook-delivery

release-demo: build
	$(PYTHON) -B ui/checks/release.py --keep-open

grafana-demo: build
	$(PYTHON) -B examples/monitoring/release_demo.py --keep-open

encore: build
	$(PYTHON) -B examples/encore/replay.py --keep-open
