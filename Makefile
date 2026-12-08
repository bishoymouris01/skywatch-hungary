# SkyWatch Hungary: common tasks. On Windows without make, run the commands after the colon
# lines directly (see README).

DBT = cd transform && DBT_PROFILES_DIR=. uv run dbt

.PHONY: install ingest flights aircraft-db compact record dbt dbt-sample docs app app-dev test lint format

install:            ## Install all dependency groups
	uv sync --all-groups

ingest:             ## Fetch one /states/all snapshot (1 credit)
	uv run python -m ingest.fetch_states

flights:            ## Fetch yesterday's LHBP/LHDC arrivals and departures (4 x 30 credits)
	uv run python -m ingest.fetch_airport_flights

aircraft-db:        ## Refresh the slim aircraft reference
	uv run python -m ingest.fetch_aircraft_db

compact:            ## Merge yesterday's snapshot files into one Parquet per day
	uv run python -m ingest.compact

record:             ## High-frequency local recording: make record MINUTES=30 INTERVAL=15
	uv run python -m ingest.record_local --minutes $(or $(MINUTES),30) --interval $(or $(INTERVAL),15)

dbt:                ## Build all models and tests on the real data in data/
	mkdir -p transform/target data/marts
	$(DBT) build --target prod

dbt-sample:         ## Build all models and tests on the fixed sample in data/sample/
	mkdir -p transform/target data/sample/marts
	$(DBT) build --target sample --vars '{data_dir: ../data/sample}'

docs:               ## Generate dbt docs
	$(DBT) docs generate --target prod

app:                ## Run the Streamlit dashboard
	uv run streamlit run app/streamlit_app.py

app-dev:            ## Dashboard on a local recording: make app-dev DIR=data/local/dev/marts
	SKYWATCH_MARTS_DIR=$(or $(DIR),data/local/dev/marts) uv run streamlit run app/streamlit_app.py

test:               ## Unit tests (ingest client + dbt sessionization unit tests)
	uv run pytest

lint:               ## Ruff lint + format check
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .
