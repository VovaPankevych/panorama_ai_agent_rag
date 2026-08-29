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
Q    ?=

.DEFAULT_GOAL := help
.PHONY: help install login qr-login preview backfill sync index index-dry \
        index-rebuild refresh status ask chat serve ui-install ui test \
        test-mcp sync-mcp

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

# --- Ask the archive ---------------------------------------------------------

# Question goes in Q so it needs no nested quoting:
#   make ask Q="what did the team decide about the launch?"
#   make ask Q="..." ARGS="--json"          machine-readable structured output
#   make ask Q="..." ARGS="--debug-scores"  print every retrieved chunk's relevance
# Q is exported and expanded by the shell, not pasted into the command line by
# make: that way a question containing apostrophes ("today's bookings"), quotes,
# or $ needs no escaping.
export Q
ask: ## Ask one question (make ask Q="what was discussed about X?")
	@test -n "$$Q" || { echo 'usage: make ask Q="your question"'; exit 2; }
	$(RUN) ask "$$Q" $(ARGS)

chat: ## Interactive REPL; follow-up questions keep context
	$(RUN) chat $(ARGS)

# --- Web chat UI (two processes: run serve and ui in separate terminals) ------

# Retrieval and the MCP booking tools are both async now, so --allow-blocking is
# no longer needed — the event loop is never blocked.
#
# DISABLE_TRUSTSTORE: the server otherwise calls truststore.inject_into_ssl(),
# verifying TLS through macOS Security, which rejects Supabase's pooler
# certificate ("not standards compliant") and breaks every DB connection. This
# reverts to Python's normal certifi CA bundle — the same verification the CLI
# already uses. Certificates are still checked.
serve: ## Start the agent server on :2024 (terminal 1)
	DISABLE_TRUSTSTORE=true $(UV) run langgraph dev --no-browser $(ARGS)

ui-install: ## Scaffold / install the Agent Chat UI in ui/
	@test -d ui || npx --yes create-agent-chat-app --project-name ui \
		--package-manager npm --framework nextjs --include-agent react -Y
	cd ui && npm install
	@test -f ui/apps/web/.env.local || { \
		echo 'NEXT_PUBLIC_API_URL=http://localhost:2024'   >  ui/apps/web/.env.local; \
		echo 'NEXT_PUBLIC_ASSISTANT_ID=panorama_rag'       >> ui/apps/web/.env.local; \
		echo 'NEXT_PUBLIC_LANGSMITH_API_KEY='              >> ui/apps/web/.env.local; }

# Only the web app. The scaffold's root `dev` script also starts its own example
# agent server on :2024, which would fight with `make serve`.
ui: ## Start the chat UI on :3000 (terminal 2, needs `make serve` running)
	cd ui/apps/web && npm run dev

# --- Development -------------------------------------------------------------

# Two invocations, not one: both suites live in a package called `tests` and both
# contain fakes.py and test_config.py, so a single pytest run collides on the
# module names.
test: ## Run both test suites (panorama_rag + panorama_mcp)
	$(UV) run pytest -q $(ARGS)
	$(MAKE) test-mcp

test-mcp: ## Run only the panorama_mcp suite
	$(UV) run pytest -q panorama_mcp/tests $(ARGS)

# --- panorama_mcp -> deploy repo ---------------------------------------------

# Development happens here; ../panorama_mcp stays the repo Vercel builds. This
# pushes this copy over there so you can review, commit and push a deploy.
# Excludes are what must NOT be overwritten in the target: its git history, its
# own venv/env, and its own lockfile (this repo's is the workspace's).
#   make sync-mcp ARGS="--dry-run"   see what would change first
MCP_DEPLOY_REPO ?= ../panorama_mcp
sync-mcp: ## Copy panorama_mcp/ out to the deploy repo, then show its git status
	@test -d "$(MCP_DEPLOY_REPO)" || { echo "no deploy repo at $(MCP_DEPLOY_REPO)"; exit 2; }
	rsync -a --delete $(ARGS) \
		--exclude '.git/' --exclude '.venv/' --exclude '.env' \
		--exclude 'uv.lock' --exclude '__pycache__/' --exclude '.pytest_cache/' \
		--exclude '.idea/' \
		panorama_mcp/ "$(MCP_DEPLOY_REPO)/"
	@echo; echo "--- git status in $(MCP_DEPLOY_REPO) ---"
	@cd "$(MCP_DEPLOY_REPO)" && git status --short || true
