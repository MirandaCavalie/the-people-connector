.PHONY: dev migrate migrate-down test batch logs db-shell lint typecheck install

# Start all services
dev:
	docker compose up -d
	@echo "API: http://localhost:8000"
	@echo "Health: http://localhost:8000/health"

# Stop all services
down:
	docker compose down

# Run Alembic migrations
migrate:
	cd backend && alembic upgrade head

# Rollback last migration
migrate-down:
	cd backend && alembic downgrade -1

# Create a new migration (usage: make migration name="add_something")
migration:
	cd backend && alembic revision --autogenerate -m "$(name)"

# Run tests
test:
	cd backend && pytest -v

# Run tests with coverage
test-cov:
	cd backend && pytest -v --cov=app --cov-report=term-missing

# Trigger a manual batch run
batch:
	curl -s -X POST http://localhost:8000/api/batch/run | python3 -m json.tool

# Check health
health:
	curl -s http://localhost:8000/health | python3 -m json.tool

# View API logs
logs:
	docker compose logs -f api

# Open psql shell
db-shell:
	docker compose exec db psql -U nexus -d nexus

# Install backend dependencies (using uv if available, else pip)
install:
	cd backend && (uv pip install -e ".[dev]" 2>/dev/null || pip install -e ".[dev]")

# Type check
typecheck:
	cd backend && mypy app/

# Run API server locally (outside Docker)
run:
	cd backend && uvicorn app.main:app --reload --port 8000
