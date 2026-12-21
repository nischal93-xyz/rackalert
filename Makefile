# RackAlert convenience targets
.PHONY: bootstrap up down logs test lint e2e audit

bootstrap:            ## generate .env with fresh secrets (once)
	python3 scripts/bootstrap_dev.py

up: ## build and start the full stack (http://localhost:3000)
	@test -f .env || python3 scripts/bootstrap_dev.py
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f api simulator

test:                 ## backend unit + integration tests
	cd backend && python -m pytest

lint:
	cd backend && ruff check . && ruff format --check .
	cd frontend && npx tsc --noEmit

e2e:                  ## Playwright against the running stack
	cd e2e && npx playwright test

audit:                ## screenshots at 1280x800 and 390x844, light + dark
	cd e2e && node visual-audit.mjs
