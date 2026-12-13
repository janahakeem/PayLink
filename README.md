# PayLink

PayLink is a bill-payment and digital-wallet backend built with FastAPI, PostgreSQL, RabbitMQ, and asynchronous notification and reconciliation workers.

## Quick Start

Run the full stack (API, PostgreSQL + migrations, RabbitMQ, and background workers) with two commands:

```bash
git clone https://github.com/Kenzy0o0/PayLink.git
cd PayLink && docker compose up
```

Health check is at `http://localhost:8000/health` and interactive API docs are at `http://localhost:8000/docs`.
