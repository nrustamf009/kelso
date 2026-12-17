# PMI Transcribe — one command to set up, one to run.
#   make setup        install everything (LITE=1 skips pyannote/torch)
#   make dev          start the hub on http://<hub>:8000 (web + workers + Inbox watcher)
#   make test         unit + integration tests (no models, no network)
#   make e2e          browser test of the phone recorder + Android app uploader vs a real hub (needs Node)
#   make demo         try it: hub with sample talks in every state, no sign-in (RESET=1 starts over)
#   make smoke        end-to-end run on the bundled fixture
#   make bench FILES="a.m4a b.m4a"   ASR speed (RTF) and WER on your own recordings

SHELL := /bin/bash
UV ?= uv
HUB := hub
RUN := cd $(HUB) && $(UV) run
# Intel Macs: PyTorch has no current build for them, so speaker separation (pyannote) is skipped there
INTEL_MAC := $(if $(filter Darwin_x86_64,$(shell uname -s 2>/dev/null)_$(shell uname -m 2>/dev/null)),1,)

.PHONY: setup dev demo preview test e2e lint smoke bench doctor run pair fixtures google-login google-e2e retention recorder-install recorder-test recorder-android

setup:
	@command -v ffmpeg >/dev/null || { echo "ffmpeg missing: macOS 'brew install ffmpeg', Ubuntu 'sudo apt install ffmpeg'"; exit 1; }
	@command -v $(UV) >/dev/null || { echo "uv missing: curl -LsSf https://astral.sh/uv/install.sh | sh"; exit 1; }
	@$(if $(INTEL_MAC),echo "Intel Mac: installing without speaker separation (no PyTorch build for Intel Macs).",true)
	cd $(HUB) && $(UV) sync --python 3.12 $(if $(LITE)$(INTEL_MAC),,--extra diarize)
	@[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example: edit it (see docs/RUNBOOK.md)"; }
	$(RUN) pmi-transcribe doctor || true

dev:
	$(RUN) pmi-transcribe serve

demo:
	$(RUN) pmi-transcribe demo $(if $(RESET),--reset,)

# one-file interactive preview of the demo (no hub needed to open it): .demo/preview.html
preview:
	$(RUN) python ../scripts/static_preview.py ../.demo/preview.html

test:
	$(RUN) pytest -q -m "not e2e and not real_asr"

e2e:
	$(RUN) pytest -q -m e2e

lint:
	$(RUN) ruff check pmi_hub tests && $(UV) run ruff check ../scripts

smoke:
	bash scripts/smoke.sh

bench:
	$(RUN) python ../scripts/bench_asr.py $(FILES)

doctor:
	$(RUN) pmi-transcribe doctor

run:
	$(RUN) pmi-transcribe run $(FILE) --room $(ROOM)

pair:
	$(RUN) pmi-transcribe pair --room $(ROOM)

fixtures:
	$(RUN) python tests/fixtures/make_fixtures.py

google-login:
	$(RUN) pmi-transcribe google-login

# DRY=1 uses an in-memory Drive (no Google access needed)
google-e2e:
	$(RUN) python ../scripts/google_e2e.py $(if $(DRY),--dry-run,--cleanup)

retention:
	$(RUN) pmi-transcribe retention

recorder-install:
	cd recorder && npm ci

recorder-test:
	cd recorder && npm test && npm run -s typecheck

recorder-android:
	cd recorder && npx expo prebuild --platform android && cd android && ./gradlew assembleRelease
