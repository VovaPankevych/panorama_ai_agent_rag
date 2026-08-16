# Command shortcuts for panorama_rag — this project's "package.json scripts".
# Run `make` with no target to list everything.
#
# Extra CLI flags go through ARGS, the way `npm run x -- --flag` does:
#   make index ARGS="--chat @somechat"
#   make test  ARGS="tests/test_chunking.py -v"
#
# Note: `make sync` pulls Telegram messages. To install dependencies (`uv sync`),
# use `make install` — the two "syncs" are unrelated.

UV   ?= uv
RUN  := $(UV) run panorama-rag
ARGS ?=

.DEFAULT_GOAL := help
.PHONY: help install login qr-login preview backfill sync index index-dry \
        index-rebuild refresh status test

help: ## List available commands
	@echo "panorama_rag commands — use: make <target> [ARGS=\"...\"]"
	@echo
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) \
		| awk -F':.*## ' '{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: ## Install/refresh the Python environment (uv sync)
	$(UV) sync

# --- Telegram auth -----------------------------------------------------------

login: ## Interactive Telegram login; prints TG_SESSION for .env
	$(RUN) login $(ARGS)

qr-login: ## Telegram login by QR code, no SMS/app code needed
	$(RUN) qr-login $(ARGS)

# --- Telegram -> Postgres ----------------------------------------------------

preview: ## DRY RUN: sample fetched Telegram data, no DB writes
	$(RUN) preview $(ARGS)

backfill: ## One-time: pull full history of every dialog into Postgres
	$(RUN) backfill $(ARGS)

sync: ## Pull new Telegram messages into Postgres (repeatable, cheap)
	$(RUN) sync $(ARGS)

status: ## Per-chat message counts and backfill state
	$(RUN) status $(ARGS)

# --- Postgres -> Chroma ------------------------------------------------------

index: ## Chunk + embed new/changed messages into Chroma Cloud
	$(RUN) index $(ARGS)

index-dry: ## DRY RUN: print sample chunks, nothing sent to OpenAI or Chroma
	$(RUN) index --dry-run $(ARGS)

index-rebuild: ## Re-embed every chunk from scratch (pays for a full run)
	$(RUN) index --rebuild $(ARGS)

# --- Both --------------------------------------------------------------------

# Recipe rather than prerequisites, so the order holds even under `make -j`:
# indexing must read a Postgres that sync has already updated.
refresh: ## sync + index: bring Postgres AND Chroma fully up to date
	$(MAKE) sync
	$(MAKE) index

# --- Development -------------------------------------------------------------

test: ## Run the test suite
	$(UV) run pytest -q $(ARGS)
