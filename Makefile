.PHONY: build server dashboard stats bench test smoke demo

PYTHON ?= python3

build: server dashboard stats

server:
	cargo build --release --locked

dashboard:
	cd ui && go build -trimpath -o nomarch-ui .

stats:
	cd stats && go build -trimpath -o nomarch-stats .

bench:
	cargo build --release --locked --manifest-path bench/Cargo.toml

test:
	cargo test --locked
	cargo test --locked --manifest-path bench/Cargo.toml
	cd ui && go test ./...
	cd stats && go test ./...
	$(PYTHON) -B -m unittest discover -s scripts
	$(PYTHON) -B -m unittest discover -s bench/scripts
	$(PYTHON) -B -m unittest discover -s examples/use-cases

smoke: build
	$(PYTHON) -B ui/checks/live.py

demo: build
	$(PYTHON) -B ui/checks/live.py --keep-open
