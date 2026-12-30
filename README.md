# Agentic AI E-commerce Learning Project

A runnable Python commerce API and single-agent learning project. The agent uses validated database tools, MCP, PostgreSQL-backed conversation checkpoints, and policy RAG; it cannot place an order without explicit approval of the exact cart shown to the customer. Payments are simulated, and the sample policies are synthetic.

## 1. Goal

- Maintain relational customer, product, cart, and order data with enforced ownership, inventory, and checkout rules.
- Expose the commerce flows through an authenticated FastAPI API and a tool-using LangGraph agent.
- Keep agent responses grounded in catalog data and curated policy documents.
- Make database reset, sample-data creation, PostgreSQL concurrency tests, and agent evaluations repeatable.

## 2. Tech stack

| Area | Technology | Status |
|---|---|---|
| Language / API | Python 3.12, FastAPI, Pydantic | Implemented |
| Relational database / ORM | PostgreSQL 16, SQLAlchemy 2, psycopg 3 | Implemented |
| Authentication | OAuth2 password flow, PyJWT (HS256), Argon2 via pwdlib | Implemented |
| LLM / workflow | OpenAI, LangChain, LangGraph | Implemented; live model calls require an API key |
| Native tools | Validated LangChain tools backed by commerce services/repositories | Implemented |
| Tool protocol | MCP Python SDK, LangChain MCP adapter, stdio server | Implemented |
| Knowledge retrieval | LangChain, OpenAI embeddings, PostgreSQL pgvector | Implemented |
| Tests / CI | Pytest, SQLite unit/API tests, PostgreSQL integration tests, GitHub Actions | Implemented |
| Evaluation | Versioned golden scenarios and deterministic trajectory/outcome scoring | Implemented |
| Local environment | Docker Compose, JSON structured logs | Implemented |
| Optional tracing | LangSmith | Not configured |

## Architecture

```mermaid
flowchart LR
    C[Customer / API client] -->|Bearer token| API[FastAPI]
    API --> AUTH[Auth and customer scope]
    API -->|chat or approval| GRAPH[LangGraph workflow]
    GRAPH <--> MODEL[OpenAI chat model]
    GRAPH --> NATIVE[Validated native tools]
    NATIVE --> SERVICES[Commerce services]
    SERVICES --> REPOS[Repositories]
    REPOS --> DB[(PostgreSQL commerce tables)]
    GRAPH --> MCPCLIENT[LangChain MCP client]
    MCPCLIENT -->|stdio| MCPSERVER[MCP server]
    MCPSERVER --> REPOS
    GRAPH --> RAG[Knowledge retrieval tool]
    RAG --> VECTORS[(pgvector policy chunks)]
    RAG --> EMBED[OpenAI embeddings]
    GRAPH --> CHECKPOINT[(PostgreSQL conversation checkpoints)]
    GRAPH -->|checkout request| INTERRUPT[Approval interrupt]
    INTERRUPT -->|preview + fingerprint| C
    C -->|approve / decline| API
```

**Component responsibilities**

- **FastAPI and auth** validate HTTP input, authenticate the customer, and bind the authenticated customer ID to agent tools. The model never supplies a customer ID.
- **LangChain** supplies the chat-model interface and structured tool schemas; its MCP adapter turns remote MCP tools into callable agent tools.
- **LangGraph** controls the agent loop, bounded tool execution, persistent thread state, and the checkout interrupt/resume lifecycle.
- **Native tools** call the existing commerce service/repository code for product search, customer-owned orders/carts, and checkout. These are ordinary in-process tools; they do not have to be MCP tools.
- **MCP** provides a standard protocol boundary for product details, the shipping-policy resource, and the product-finder prompt. Cart and checkout remain native tools so the workflow can bind customer identity and enforce approval directly.
- **RAG** embeds curated `knowledge/*.md` documents, retrieves relevant passages from pgvector, and returns source names for answers. It is for policy/document knowledge, not the live catalog or order state.
- **PostgreSQL** stores commerce records, LangGraph checkpoints, and pgvector collections. Checkpoint thread IDs include the authenticated customer ID so one customer's history cannot be loaded as another customer's.

## Supported workflows and use cases

| Workflow / use case | Typical request | What happens |
|---|---|---|
| Customer registration and sign-in | Create an account, then log in | Password is hashed; login returns a bearer token. Protected routes use that token. |
| Product discovery | “Find an audio system with 4 speakers under $100” | The agent maps constraints to `search_products`; SQL filters verified category, price, keywords, and `speaker_count`. The sample catalog returns `AUD-1003`. Unknown specifications remain null and are not inferred. |
| Product detail lookup | “What are the details for SKU AUD-1003?” | The agent can use the MCP `get_product_details` tool, which reads structured catalog data. |
| Order lookup | “Where is order ORD-2026-1001?” | The customer-bound `get_my_order` tool returns only an order owned by the authenticated customer. No live carrier tracking is connected. |
| Cart management | “Add two of product 1 to my cart” or “remove product 1” | Native tools read/change only the authenticated customer's cart and enforce positive quantities and available inventory. |
| Policy question | “What is the sample standard shipping estimate?” | `search_business_knowledge` retrieves matching policy passages from pgvector; the answer should cite returned source names. The current policy files are synthetic training fixtures. |
| Checkout | “Check out my cart” | The graph shows the exact cart and a fingerprint, pauses, and waits for a separate approval/decline request. Approval is rejected if the cart changed; checkout then rechecks inventory and uses the existing atomic/idempotent service. |
| Unsupported or underspecified request | “Does this speaker have a 4-speaker surround system?” when that field is unknown | The agent should use available evidence or ask a clarifying question; it must not fabricate a specification. |

These are commerce workflows, not a general-purpose web-search agent. Payment processing, returns/refunds execution, carrier tracking, product recommendations from external data, and real policy commitments are not implemented.

### HTTP API workflow reference

| Method and route | Auth | Workflow |
|---|---|---|
| `POST /api/customers` | Public | Register a customer. |
| `POST /api/auth/token` | Public | Verify credentials and issue a bearer token. |
| `GET /api/products` | Public | Search by `category`, `max_price`, `speaker_count`, `keywords`, and `limit`. |
| `GET /api/customers/{email}` | Bearer | Read the signed-in customer's own profile. |
| `GET /api/orders/{order_number}` | Bearer | Read an order owned by the signed-in customer. |
| `GET /api/cart` | Bearer | Read the customer's cart and total. |
| `POST /api/cart/items` | Bearer | Add a product and quantity. |
| `PUT /api/cart/items/{product_id}` | Bearer | Set the cart-line quantity. |
| `DELETE /api/cart/items/{product_id}` | Bearer | Remove a cart line. |
| `POST /api/checkout` | Bearer | Direct API checkout with `confirm: true` and an `Idempotency-Key` header. |
| `POST /api/agent/chat` | Bearer | Run a natural-language turn; accepts an optional `thread_id`. |
| `POST /api/agent/approve` | Bearer | Approve or decline the pending cart preview using its fingerprint. |

Direct commerce routes call services without an LLM. Agent routes use the graph and may choose among the following tools:

| Tool | Purpose |
|---|---|
| `search_products` | Structured catalog filters, including speaker count. |
| `commerce_get_product_details` (MCP) | Look up a product by SKU. |
| `get_my_order` | Look up only the authenticated customer's order. |
| `get_my_cart`, `add_to_my_cart`, `set_my_cart_quantity`, `remove_from_my_cart` | Read or modify only that customer's cart. |
| `checkout_my_cart` | Request checkout; the graph intercepts it and pauses for human approval instead of executing it as a normal tool. |
| `search_business_knowledge` | Retrieve policy passages and source metadata from pgvector. |

## 3. Completed

- PostgreSQL schema, foreign keys, uniqueness/check constraints, and repeatable sample data: 5 customers, 11 products, 6 orders, and 11 order items. Products have an optional `speaker_count`; unspecified facts remain `null`.
- Registration/login, hashed passwords, JWT authentication, customer-owned profiles/orders/carts, catalog search, and simulated checkout.
- Cart/checkout logic in service and repository modules, exposed as customer-bound validated tools. Checkout rechecks stock and price, updates inventory/order/cart atomically, supports idempotent retries, and handles conflicts.
- A single LangGraph agent with native commerce tools, MCP tools, RAG retrieval, bounded tool rounds, and PostgreSQL conversation checkpoints. Checkpoint IDs are scoped to the authenticated customer.
- Agent API endpoints: `POST /api/agent/chat` and `POST /api/agent/approve`. Checkout pauses with a cart preview; approval includes a fingerprint, and any cart change invalidates that preview.
- MCP server provides product details, a shipping-policy resource, and a product-finder prompt. The agent starts it over stdio.
- Synthetic shipping, returns, and warranty documents, repeatable pgvector ingestion, and source-returning knowledge search.
- Versioned golden scenarios for product search, policy retrieval, and checkout approval; an offline deterministic evaluator scores tool selection/arguments, outcome, sources, and approval safety.
- JSON request/business logs with request IDs. Credentials, customer emails, tokens, and raw URLs are not logged.

The synthetic catalog includes `AUD-1003`, a four-speaker audio system priced at $89.99, so the example request “Find an audio system having 4 speakers under $100” can match a verified structured product record. Other products keep unknown speaker counts as `null`; the agent must not infer them from product names.

## Run locally

Use Python 3.12 and Docker Compose. Copy `.env.example` to `.env`, set a random `JWT_SECRET_KEY`, and optionally add `OPENAI_API_KEY` for live agent/RAG calls:

```bash
docker compose up --build
```

Compose starts PostgreSQL with pgvector, creates the schema and sample data, and serves the API at <http://localhost:8000>. Interactive API documentation is at <http://localhost:8000/docs>. Without an OpenAI key, commerce APIs work normally and agent chat returns `503` with a clear configuration message.

To run the API without Compose:

```bash
python -m pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://commerce:commerce@localhost:5433/commerce
export JWT_SECRET_KEY=replace-this-with-a-random-secret-at-least-32-characters-long
export OPENAI_API_KEY=... # Optional; required for live agent and embedding calls
python -m app.manage init
uvicorn app.main:app --reload --no-access-log
```

The seeded accounts use `DemoCustomer2026!`. Product search is public; cart, order, checkout, and agent endpoints require a bearer token. Create a customer and request a token:

```bash
curl -X POST http://localhost:8000/api/customers \
  -H 'Content-Type: application/json' \
  -d '{"email":"new.customer@example.com","first_name":"New","last_name":"Customer","password":"ChooseAStrongPass2026!"}'
curl -X POST http://localhost:8000/api/auth/token \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d 'username=new.customer@example.com&password=ChooseAStrongPass2026!'
```

## Agent, MCP, and RAG walkthrough

Start a conversation with an optional client-generated thread ID:

```bash
curl -X POST http://localhost:8000/api/agent/chat \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"message":"Find audio under $100 with 4 speakers","thread_id":"product-search-1"}'
```

If the agent requests checkout, the response has `approval_required: true`, an exact cart preview, and an approval fingerprint. Send that fingerprint back to explicitly approve or decline:

```bash
curl -X POST http://localhost:8000/api/agent/approve \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"thread_id":"product-search-1","approved":true,"fingerprint":"<fingerprint-from-preview>"}'
```

If the cart changes after preview, approval is rejected and the customer must review the new cart. The MCP server is launched by the agent as a subprocess; its product tool reads verified catalog fields, while its resource/prompt provide policy/product-finder content. RAG results return document source names for grounded answers. All documents under `knowledge/` are explicitly synthetic training examples, not real commercial commitments.

The chat response includes a `thread_id`; pass it on later chat requests to continue that customer's conversation. The agent's high-level turn is: authenticate → load/build the customer-scoped graph → ask the model for a response or tool call → validate and execute tools → return the answer or pause for approval. Product/order/cart facts come from database tools; policy answers come from retrieved documents. MCP is not required for every tool call.

Index or refresh those documents after configuring `OPENAI_API_KEY` and PostgreSQL/pgvector:

```bash
python -m app.rag.ingest
```

## Data model and reset

Main tables: `customers`, `customer_credentials`, `products`, `orders`, `order_items`, `carts`, `cart_items`, and `checkout_requests`. Relationships and integrity constraints are enforced in PostgreSQL. `init` and `seed` preserve existing records; `reset --yes` destroys commerce data, agent checkpoints, and pgvector document tables before recreating and reseeding the commerce schema:

```bash
python -m app.manage reset --yes
```

The reset also removes indexed policy chunks; run `python -m app.rag.ingest` again to rebuild that index.

For a complete local Docker reset, remove the Compose database volume and recreate it:

```bash
docker compose down -v
docker compose up --build
```

Reset is destructive. Do not point it at a database containing data you need.

## Tests and CI

SQLite is used by default for fast API/agent-graph tests:

```bash
python -m pytest -q
```

Run the integration suite against a dedicated PostgreSQL database whose name ends in `_test`. Set both variables so test fixtures and application-owned database clients use the same test database:

```bash
createdb commerce_agentic_test
export TEST_DATABASE_URL=postgresql+psycopg://commerce:commerce@localhost:5433/commerce_agentic_test
export DATABASE_URL="$TEST_DATABASE_URL"
python -m pytest -q
```

The PostgreSQL suite covers concurrent checkout retries, last-item inventory conflicts, MCP subprocess discovery/invocation, and pgvector ingestion when the server has the `vector` extension installed. GitHub Actions uses the pgvector PostgreSQL image and runs the integration suite.

## Evaluation

`evaluation/golden_v1.json` is the versioned expected behavior set. Run its prompts against the live agent (requires a working DB, `OPENAI_API_KEY`, and indexed knowledge documents), then score the saved traces:

```bash
python -m app.evaluation run --customer-id 1 --output evaluation/runs.jsonl
python -m app.evaluation score \
  --runs evaluation/runs.jsonl \
  --report evaluation/report.json
```

The scorer is deterministic and does not call an LLM judge. Review and update golden expectations when the intended tool behavior changes. Live OpenAI calls are optional and were not required for the local automated tests.

Application logs are JSON lines written to stdout. API responses include an `X-Request-ID`. Set `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`, or `ERROR`; Uvicorn access logs are disabled to avoid raw-path logging. Compose binds services to localhost; do not expose this learning app to an untrusted network.
