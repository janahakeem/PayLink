# PayLink

PayLink is a bill-payment and digital-wallet backend built with FastAPI, PostgreSQL, RabbitMQ, and asynchronous notification and reconciliation workers.

## Quick Start

Run the full stack (API, PostgreSQL + migrations, RabbitMQ, and background workers) with two commands:

```bash
git clone https://github.com/janahakeem/PayLink.git
cd PayLink && docker compose up
```

Health check is at `http://localhost:8000/health` and interactive API docs are at `http://localhost:8000/docs`.

## Operational Notes

- **Notification Worker Heartbeat Limitation:** Under `NOTIFICATION_PROFILE=production`, `NotificationDispatcher` uses blocking `time.sleep` for the `10s`, `60s`, and `300s` retry delays inside a `pika.BlockingConnection` consumer (`app/notifications/worker.py`). A sustained provider outage reaching the `300s` retry can exceed RabbitMQ's default 60-second AMQP heartbeat timeout; set `NOTIFICATION_PROFILE=test` (`10ms`, `20ms`, `30ms`) for local demos and tests.
