# API quick reference

All routes are under `/api` and require `Authorization: Bearer <access token>` except token routes.

* `POST /auth/token/` — `{username,password}` → JWT pair.
* `GET /products/?search=` — paginated catalog.
* `POST /purchases/` — supplier, invoice reference, date and item list; confirms stock atomically.
* `POST /sales/` — item list, optional customer/discount, and payments; validates totals and deducts stock atomically.
* `POST /returns/` — invoice number, sale item quantities and refund mode; validates remaining quantity and restocks atomically.
* `GET /dashboard/`, `GET /reports/sales/` — live KPIs and sales data.
* `POST /demo/reset/` — admin-only seed reset.
