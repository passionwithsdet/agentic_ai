# Agentic AI E-commerce Learning Project

Build a focused e-commerce assistant that uses validated business tools to help customers discover products, manage carts, and look up orders. The long-term learning goal is to connect those workflows to one observable, testable AI agent; the current codebase is the working API and commerce foundation, not yet an AI agent.

## 1. Goal

Deliver a runnable learning project that demonstrates:

- Relational customer, product, cart, and order data with enforced ownership and inventory rules.
- Working commerce APIs, including secure customer access and simulated checkout.
- A future single-agent workflow that uses tools instead of inventing business facts.
- Observable, repeatable tests and evaluations for tool choice, task completion, and grounded answers.

Real payment processing and production deployment are out of scope.

## 2. Tech stack

| Area | Technology | Status |
|---|---|---|
| Language | Python 3.12 | In use |
| API | FastAPI, Pydantic | In use |
| Relational database / ORM | PostgreSQL 16, SQLAlchemy 2, psycopg 3 | In use |
| Authentication | OAuth2 password flow, PyJWT (HS256), Argon2 via pwdlib | In use |
| Local environment | Docker Compose | In use |
| Tests / CI | Pytest, FastAPI TestClient, HTTPX, GitHub Actions | In use; API tests use SQLite |
| Structured logs | Python logging with JSON output and request IDs | In use |
| LLM and agent | OpenAI, LangChain, LangGraph | To do |
| Tool protocol | MCP / FastMCP | To do |
| Knowledge retrieval | LangChain ingestion/retrieval, PostgreSQL pgvector, OpenAI embeddings | To do |
| Tracing and evaluation | LangSmith, golden dataset, deterministic checks, judge calibration | To do |

## 3. Completed

- PostgreSQL schema and repeatable sample data: 5 customers, 10 products, 6 orders, and 11 order items. `init`/`seed` are repeatable; `reset --yes` recreates the database.
- Product search/filtering and customer registration/login. Passwords are Argon2-hashed; JWTs expire after 30 minutes.
- Customer-scoped profile and order lookup, plus per-customer cart view/add/update/remove APIs.
- Simulated checkout with explicit confirmation, stock/price revalidation, atomic order/inventory/cart updates, payment-decline simulation, and idempotent retries.
- JSON request/business logs with request correlation IDs; sensitive credentials and raw URLs are omitted.
- 11 API tests covering the main registration, access-control, cart, and checkout flows.

## 4. To do

1. Add PostgreSQL-backed API integration tests, including concurrent checkout and additional invalid-input cases; consider Alembic for future schema migrations.
2. Move commerce rules into service/repository modules and expose them as validated native agent tools.
3. Build the single-agent OpenAI/LangChain and LangGraph workflow, including conversation checkpoints, bounded failures, and explicit checkout approval.
4. Add an MCP server/client with business tools, a resource, and a prompt.
5. Add curated policy/product documents, RAG ingestion and retrieval with pgvector, and source-grounded answers.
6. Build a versioned evaluation harness with golden scenarios, deterministic checks, trajectory/RAG measures, and judge calibration against human labels.
7. Add optional LangSmith tracing and evaluation reports once the agent workflows exist.

## Run with Docker Compose

```bash
docker compose up --build
```

Compose starts PostgreSQL, creates the schema, loads the sample data, and serves the API at <http://localhost:8000>. Interactive API documentation is at <http://localhost:8000/docs>.

Create a customer, then use the email and password to request a JWT access token:

```bash
curl -X POST http://localhost:8000/api/customers \
  -H 'Content-Type: application/json' \
  -d '{"email":"new.customer@example.com","first_name":"New","last_name":"Customer","password":"ChooseAStrongPass2026!"}'
curl -X POST http://localhost:8000/api/auth/token \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d 'username=new.customer@example.com&password=ChooseAStrongPass2026!'
```

Use the returned `access_token` as a bearer token for customer and order lookups. The seeded accounts use `DemoCustomer2026!`:

```bash
curl 'http://localhost:8000/api/products?category=Audio&max_price=150'
curl http://localhost:8000/api/customers/maya.chen@example.com \
  -H 'Authorization: Bearer <access_token>'
curl http://localhost:8000/api/orders/ORD-2026-1001 \
  -H 'Authorization: Bearer <access_token>'
```

The sample dataset contains five customers, ten products, six orders, and their line items. The seed operation can be safely rerun; existing matching customers, products, and orders are preserved.

## Cart and simulated checkout

All cart and checkout endpoints require the signed-in customer's bearer token. Find product IDs with `GET /api/products`, then manage only that customer's cart:

```bash
curl http://localhost:8000/api/cart \
  -H 'Authorization: Bearer <access_token>'
curl -X POST http://localhost:8000/api/cart/items \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"product_id":1,"quantity":2}'
curl -X PUT http://localhost:8000/api/cart/items/1 \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"quantity":3}'
```

Checkout requires explicit `confirm: true` and a unique `Idempotency-Key`. It rechecks current stock and prices, simulates payment, creates an order, reduces inventory, and empties the cart atomically. Repeating a successful request with the same key returns the existing order without charging or decrementing stock again. To test a decline, set `simulate_payment_failure` to `true`; checkout returns `402` and leaves the cart and inventory unchanged.

```bash
curl -X POST http://localhost:8000/api/checkout \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Idempotency-Key: checkout-demo-0001' \
  -H 'Content-Type: application/json' \
  -d '{"confirm":true}'
```

To remove a cart line instead of checking out, use `DELETE /api/cart/items/{product_id}` with the same bearer token.

Passwords are hashed with Argon2. Access tokens expire after 30 minutes. Customer and order lookups require authentication and are restricted to the signed-in customer. The seeded passwords are for synthetic local data only. Compose supplies a development JWT secret by default; set a random `JWT_SECRET_KEY` of at least 32 characters in `.env` before using this outside local learning. Compose binds both services to localhost; do not expose these endpoints to an untrusted network.

## Local Python setup

Use Python 3.12, then install dependencies and set `DATABASE_URL` as shown in `.env.example`. Start PostgreSQL with `docker compose up -d db`, then run:

```bash
python -m pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://commerce:commerce@localhost:5433/commerce
export JWT_SECRET_KEY=replace-this-with-a-random-secret-at-least-32-characters-long
python -m app.manage init
uvicorn app.main:app --reload --no-access-log
```

`python -m app.manage init` creates any missing tables and loads sample data. `python -m app.manage seed` only loads missing sample records.

## Reset and recreate

Reset permanently drops all tables and their data, recreates the schema, and inserts the sample dataset. The explicit `--yes` flag is required:

```bash
python -m app.manage reset --yes
```

For a complete local Docker reset, stop the stack and remove its named database volume with `docker compose down -v`, then start it again with `docker compose up --build`.

## Data model

- `customers`: unique email and customer contact fields.
- `customer_credentials`: one-to-one customer password hashes, stored separately from profile data.
- `products`: unique SKU, category, non-negative price and inventory.
- `orders`: unique order number, customer foreign key, status, and order total.
- `order_items`: order/product foreign keys, positive quantity, and purchase-time unit price.
- `carts` and `cart_items`: one cart per customer, unique product lines, and positive quantities.
- `checkout_requests`: unique per-customer idempotency keys linked to the resulting order.

Foreign keys, uniqueness rules, and check constraints enforce core relationship and data-integrity requirements in the database. `POST /api/customers` registers a customer; `POST /api/auth/token` issues a JWT. Product filtering is public, while profile, order, cart, and checkout operations require a bearer token and enforce customer ownership.

## Tests and CI

```bash
python -m pip install -r requirements.txt
python -m pytest -q
```

GitHub Actions provisions PostgreSQL 16 and runs the database initialization/reset command against it, then runs the API tests (which use isolated SQLite test databases) with Python 3.12.

Application logs are JSON lines written to stdout. Each API response includes an `X-Request-ID` that is also attached to request and business-event logs; request logs use route templates and omit raw URLs, customer emails, passwords, and tokens. Set `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`, or `ERROR` to adjust verbosity. Uvicorn access logs are disabled to avoid logging raw paths.

The status and roadmap above distinguish implemented components from planned technologies; the presence of a technology in the original requirements does not mean it is already implemented.
