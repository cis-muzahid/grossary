# GroceryPilot POS

GroceryPilot is a grocery storefront and internal POS application built with **React + Vite + TypeScript** on the frontend and **Django + Django REST Framework + SimpleJWT** on the backend.

The project includes:

- **Customer storefront** at `/shop`, with guest cart, authenticated cart, wishlist, checkout, order history, saved addresses, payment preferences, and account pages.
- **Internal admin/POS shell** with dashboard, POS checkout, held sales, products, suppliers, purchases, customers, returns, transfers, reports, settings, and demo tools.
- **Location-aware inventory** using `Location` and `InventoryBalance`, with atomic stock adjustments, purchases, sales, returns, transfers, and stock ledgers.
- **Demo/simulated payments only.** No real payment gateway is configured. The application does not accept or store card numbers or CVV.

> **Security:** Never commit `.env`, `.demo-seed.env`, SQLite databases, backups, logs, or generated build artifacts. They are excluded by `.gitignore`; use `.env.example` as the template for local configuration.

## Architecture

```text
backend/           Django project, REST API, migrations, management commands, tests
frontend/          React + Vite + TypeScript storefront and admin/POS shell
docs/              API reference, test cases, staging cutover runbook
.github/workflows/ CI workflow (SQLite backend tests + frontend build)
docker-compose.yml Local/self-hosted PostgreSQL, Django/Gunicorn, and nginx stack
```

Storefront orders use `Order` / `OrderItem`. POS sales use `Sale` / `SaleItem`. `InventoryBalance` is the stock source of truth per product/location; legacy `Product.stock` mirrors the active default location for compatibility.

## Prerequisites

- **Python 3.10+** (CI and Docker use Python 3.12; Python 3.10 is also tested)
- **Node.js 18+** and **npm 9+** (CI uses Node 20)
- **SQLite** (bundled with Python) for local development
- Optional: **Docker + Docker Compose** for the containerized PostgreSQL stack

## Quick start (local development)

### 1. Configure environment

Run from the repository root:

```bash
cp .env.example .env
```

The default `.env.example` uses SQLite (`DATABASE_ENGINE=sqlite`, `DATABASE_NAME=db.sqlite3`). The backend loads `.env` from the repository root through `backend/config/settings.py`.

For local development, keep `DJANGO_DEBUG=true`, set a non-default `DJANGO_SECRET_KEY`, and leave `DATABASE_ENGINE=sqlite`. See [Environment variables](#environment-variables) for details.

### 2. Backend setup

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
python backend/manage.py migrate
python backend/manage.py check
```

Start the backend API on port **8000** (the Vite dev proxy targets `http://127.0.0.1:8000`):

```bash
python backend/manage.py runserver 0.0.0.0:8000
```

### 3. Seed demo data

The seed command is additive and safe to re-run; it creates only missing records and does not overwrite existing rows:

```bash
python backend/manage.py seed_demo_data
```

On first run, the command creates or reuses the local, gitignored `.demo-seed.env` file (mode `600`) and stores generated development credentials there:

- `DEMO_ADMIN_USERNAME` — default `demo_admin` (admin/staff/superuser)
- `DEMO_CASHIER_USERNAME` — default `demo_cashier` (non-customer cashier)
- `DEMO_CUSTOMER_USERNAME` — default `demo_customer` (storefront customer)

Passwords are randomly generated 24-character development-only values unless you provide `DEMO_ADMIN_PASSWORD`, `DEMO_CASHIER_PASSWORD`, and `DEMO_CUSTOMER_PASSWORD` (or edit `.demo-seed.env` before the first seed). **Do not reuse real passwords and never commit `.demo-seed.env`.**

The command creates missing demo users, settings, categories, products, suppliers, customers, purchases, sales, payments, held sales, stock movements, audit records, transfers, storefront orders, and order items. It seeds locations `DEMO-MAIN` and `DEMO-PICKUP` with product balances.

`seed_demo` is a deprecated alias for `seed_demo_data`. `seed_demo --reset` and `reset_demo` are disabled and do not delete data.

### 4. Frontend setup

Open a second terminal from the repository root:

```bash
cd frontend
npm ci
npm run dev -- --host 0.0.0.0 --port 5001
```

`frontend/vite.config.ts` already runs Vite on port `5001` and proxies `/api` requests to `http://127.0.0.1:8000`.

Open:

- Storefront: <http://localhost:5001/shop>
- Root chooser: <http://localhost:5001/>
- Admin/POS login: <http://localhost:5001/admin/login>
- Backend API: <http://localhost:8000/api/>

Use the credentials in your local `.demo-seed.env` for demo admin, cashier, or customer access.

### Windows PowerShell quick start

```powershell
copy .env.example .env
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
python backend\manage.py migrate
python backend\manage.py seed_demo_data
python backend\manage.py runserver 0.0.0.0:8000
```

Second PowerShell window:

```powershell
cd frontend
npm ci
npm run dev -- --host 0.0.0.0 --port 5001
```

## Environment variables

Start from `.env.example`. Important backend variables:

| Variable | Purpose | Local default |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Django secret key. Required to be non-default when `DJANGO_DEBUG=false`. | Placeholder in `.env.example` |
| `DJANGO_DEBUG` | Debug mode. Must be `false` for production/release. | `true` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hosts. Must be restricted in production. | `localhost,127.0.0.1` |
| `DATABASE_ENGINE` | `sqlite`, `postgres`, or `postgresql`. | `sqlite` |
| `DATABASE_NAME` | SQLite file name/path or PostgreSQL database name. Relative SQLite paths resolve inside `backend/`. | `db.sqlite3` |
| `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_HOST`, `DATABASE_PORT` | PostgreSQL connection settings. | Empty / `localhost` / `5432` |
| `DATABASE_CONN_MAX_AGE`, `DATABASE_SSLMODE` | PostgreSQL connection reuse and optional SSL mode. | `60` / empty |
| `DJANGO_CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS` | Comma-separated full origins for cross-origin/proxied deployments. | Empty |
| `DJANGO_TRUST_PROXY`, `DJANGO_SECURE_SSL_REDIRECT`, `DJANGO_SECURE_COOKIES`, `DJANGO_HSTS_SECONDS` | HTTPS/proxy hardening settings. | Conservative local defaults |

Frontend variable:

| Variable | Purpose | Default |
| --- | --- | --- |
| `VITE_API_URL` | Base URL for API requests. For local dev, the default `/api` uses the Vite proxy. | `/api` |

Demo-seed variables (only needed for local synthetic data; prefer the auto-generated `.demo-seed.env`):

- `DEMO_ADMIN_USERNAME`, `DEMO_ADMIN_PASSWORD`
- `DEMO_CASHIER_USERNAME`, `DEMO_CASHIER_PASSWORD`
- `DEMO_CUSTOMER_USERNAME`, `DEMO_CUSTOMER_PASSWORD`
- `DEMO_SEED_ENV_FILE` — optional path override for the credentials file.

## Testing and checks

### Backend

Run tests with a SQLite test environment. This is the same environment used by CI and is important if your workspace `.env` points to PostgreSQL:

```bash
DJANGO_DEBUG=true \
DJANGO_SECRET_KEY=ci-placeholder-only \
DATABASE_ENGINE=sqlite \
DATABASE_NAME=/tmp/grocerypilot-ci.sqlite3 \
python backend/manage.py test apps.core -v 1
```

Run system checks and migration drift checks (CI-equivalent environment shown):

```bash
DJANGO_DEBUG=true \
DJANGO_SECRET_KEY=ci-placeholder-only \
DATABASE_ENGINE=sqlite \
DATABASE_NAME=/tmp/grocerypilot-ci.sqlite3 \
python backend/manage.py check

DJANGO_DEBUG=true \
DJANGO_SECRET_KEY=ci-placeholder-only \
DATABASE_ENGINE=sqlite \
DATABASE_NAME=/tmp/grocerypilot-ci.sqlite3 \
python backend/manage.py makemigrations --check --dry-run
```

For normal local development against your `.env` SQLite database:

```bash
python backend/manage.py migrate
python backend/manage.py check
```

> The backend suite includes tests that assert SQLite/local development behavior. Running it with `.env` configured for PostgreSQL can fail those tests. Use the CI-equivalent environment above for the full local verification run.

### Frontend

```bash
cd frontend
npm ci
npm run test:security
npm run build
```

`npm run build` runs `tsc -b` and the Vite production build.

### CI

`.github/workflows/ci.yml` currently runs:

1. Backend: fresh SQLite migrations, `manage.py check`, and the full backend test suite.
2. Frontend: `npm ci` and `npm run build`.

CI does **not** yet run `npm run test:security`, browser QA, PostgreSQL integration tests, or Docker smoke tests.

## Project structure

```text
backend/
  config/                     Django settings, URLs, WSGI
  apps/core/                  Core models, commerce APIs, permissions, migrations, tests
  apps/catalog/               Categories and products API
  apps/inventory/             Suppliers, purchases, stock adjustments, location inventory, transfers
  apps/sales/                 Sales, held sales, returns, receipts
  apps/customers/             Customer records
  apps/reports/               Dashboard, sales reports, exports
  apps/demo/                  Demo reset endpoint
  apps/core/management/commands/  Seed, audit, readiness, migration, and repair commands
frontend/
  src/main.tsx                Customer portal routes and admin/POS shell
  src/components/             Storefront, customer pages, address book, transfers, auth dialog
  src/lib/api.ts              Axios client, JWT and guest-cart helpers
  tests/login-security.test.mjs
docs/
  API.md                      API quick reference (legacy/partial)
  TEST_CASES.md               QA test cases (legacy/partial)
  STAGING_CUTOVER_RUNBOOK.md  SQLite-to-PostgreSQL cutover operator runbook
```

### Main frontend routes

| Route | Purpose |
| --- | --- |
| `/` | Storefront/admin chooser |
| `/shop` | Customer storefront |
| `/cart` | Customer cart and checkout |
| `/wishlist` | Customer wishlist |
| `/account` | Customer account tabs |
| `/admin/login`, `/login` | Admin/POS authentication |
| `/pos` | POS checkout |
| `/products`, `/suppliers`, `/purchases`, `/transfers` | Admin catalog/purchasing/inventory workflows |
| `/customers`, `/returns` | Customer and returns workflows |
| `/reports`, `/settings`, `/demo` | Admin reporting, settings, and demo tools |

## API overview

All API routes are under `/api`. Authentication uses JWT bearer tokens (`/api/auth/token/`, `/api/auth/token/refresh/`). Public storefront product/location reads are allowed; mutations and internal POS endpoints require appropriate roles.

Customer storefront APIs:

- `POST /api/shop/signup/`, `GET|PATCH /api/shop/profile/`
- `GET|POST /api/shop/addresses/`, `PATCH|DELETE /api/shop/addresses/<id>/`
- `GET /api/shop/orders/`, `GET /api/shop/orders/<id>/`
- `GET /api/shop/cart/`, `POST /api/shop/cart/merge/`, `PUT|DELETE /api/shop/cart/items/<product_id>/`
- `POST /api/shop/cart/coupon/`
- `GET /api/shop/wishlist/`, `POST|DELETE /api/shop/wishlist/<product_id>/`
- `GET|POST /api/shop/payment-methods/`, `DELETE /api/shop/payment-methods/<id>/`
- `POST /api/shop/checkout/` (idempotency key required; demo payment only)

Internal/admin APIs include `/api/products/`, `/api/categories/`, `/api/suppliers/`, `/api/purchases/`, `/api/sales/`, `/api/returns/`, `/api/customers/`, `/api/locations/`, `/api/inventory/<location_id>/`, `/api/transfers/`, `/api/dashboard/`, `/api/reports/sales/`, `/api/reports/sales/export/`, `/api/settings/`, `/api/users/`, and `/api/demo/reset/`.

See [`docs/API.md`](docs/API.md) for the current quick reference. The customer-commerce API documentation is still partial and should be expanded as part of ongoing documentation work.

## Docker and PostgreSQL deployment

SQLite is the default local database. PostgreSQL is supported through environment settings and the Compose stack:

```bash
cp .env.example .env
# Edit .env:
# - DATABASE_ENGINE=postgres
# - DATABASE_NAME, DATABASE_USER, DATABASE_PASSWORD, DATABASE_HOST, DATABASE_PORT
# - DJANGO_DEBUG=false
# - a random DJANGO_SECRET_KEY
# - production DJANGO_ALLOWED_HOSTS / CSRF / CORS settings as needed
docker compose up -d --build db
docker compose run --rm backend python manage.py migrate
docker compose run --rm backend python manage.py collectstatic --noinput
docker compose up -d backend frontend
```

The frontend is served at <http://localhost:8080> by default (`FRONTEND_PORT` overrides the host port). The application does not auto-migrate or seed during container startup.

Optional synthetic demo data in Compose (only for intentionally non-production environments):

```bash
docker compose run --rm backend python manage.py seed_demo_data
```

Review credentials in the generated `.demo-seed.env` or provide `DEMO_*_PASSWORD` environment variables for a disposable environment.

For readiness preflight and cutover details:

```bash
docker compose run --rm backend python manage.py release_readiness
```

## Database migrations, cutover, and repair tooling

### Active migrations

The active `core` migration graph is:

1. `0001_initial`
2. `0002_bootstrap_main_location`
3. `0003_customer_commerce`

Archived legacy migrations `0001`–`0009` are retained under `backend/apps/core/old_migrations/` for historical reference. Older documentation and the staging runbook still mention migration names `0007_location_one_default` and `0009_customeraddress_details_and_default`; those files are **not** part of the active migration graph. Do not run `migrate core 0007` or `sqlmigrate core 0009` against this repository. Reconcile the runbook with the active migration graph and confirm the state of any shared/staging database before attempting a cutover.

If an existing local `backend/db.sqlite3` was created by older migrations, verify its migration state read-only before applying or changing anything:

```bash
python backend/manage.py showmigrations core
python backend/manage.py diagnose_location_integrity
```

Do not delete databases or repair records without a verified backup and an approved procedure.

### Read-only diagnostics and migration tools

Useful management commands:

```bash
# Read-only checks
python backend/manage.py diagnose_location_integrity
python backend/manage.py release_readiness
python backend/manage.py verify_cutover_readiness --json

# Staging PostgreSQL cutover dry-run (operator-approved target only)
python backend/manage.py migrate_sqlite_to_postgres --help
```

The repository includes the full operator runbook, QA reconciliation tools, location-integrity repair commands, and SQLite-to-PostgreSQL migration toolkit. Because parts of the runbook still reference the legacy `0007`/`0009` migration names, review and update the runbook before using its migration steps on any environment. Operator write commands require explicit confirmation flags and should only be used against verified backups/staging targets.

See:

- [`docs/STAGING_CUTOVER_RUNBOOK.md`](docs/STAGING_CUTOVER_RUNBOOK.md) — operator runbook (review migration references against the active graph before use)
- `python backend/manage.py <command> --help` for exact options on every management command

## Troubleshooting

### `no such table`

Run migrations against the configured database, then seed if needed:

```bash
python backend/manage.py migrate
python backend/manage.py seed_demo_data
```

### Backend tests fail when `.env` uses PostgreSQL

The test suite asserts SQLite/local behavior in several tests. Run it with the CI-equivalent SQLite environment shown in [Testing and checks](#testing-and-checks), or temporarily point a separate environment at SQLite without editing the committed template.

### Frontend API errors / requests go to the wrong port

- Start the backend on port **8000**.
- Start Vite on port **5001**.
- Confirm `frontend/vite.config.ts` proxies `/api` to `http://127.0.0.1:8000`.
- For a non-proxied setup, set `VITE_API_URL` to the full API base URL (for example `http://localhost:8000/api`) and configure CORS/CSRF origins.

### Cannot log in with demo accounts

Check the local `.demo-seed.env` file created by `seed_demo_data` for the generated usernames/passwords, or reset the local database and seed again. Never commit that file.

### Port already in use

Change the `runserver` or `npm run dev` port and update the proxy/API URL accordingly.

## Documentation

- [`docs/API.md`](docs/API.md) — API quick reference
- [`docs/TEST_CASES.md`](docs/TEST_CASES.md) — QA test cases
- [`docs/STAGING_CUTOVER_RUNBOOK.md`](docs/STAGING_CUTOVER_RUNBOOK.md) — staging cutover and repair runbook
- `.env.example` — environment template
- `.github/workflows/ci.yml` — CI commands
