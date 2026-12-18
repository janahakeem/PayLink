# PayLink — One-Page Deployment Comparison

**Baseline Stack (`compose.yaml` & `Dockerfile`):** One Python 3.12 FastAPI container (`app` on port `8000` with `/health`), a one-shot Alembic runner (`migrate`), two RabbitMQ worker containers (`notifications-worker`, `reconciliation-worker`), PostgreSQL 16 (`db` with `pgdata` volume), RabbitMQ 3 (`rabbitmq`), and the three mock billers (`electroco-mock`, `aquaco-mock`, `topupnet-mock`).

## Side-by-Side Comparison

| Dimension | Local Docker Compose *(Current Setup)* | Cloud Option 1: Single Cloud VM *(e.g., AWS EC2 / Azure VM + Docker Compose)* | Cloud Option 2: Managed Containers + Managed DB/Broker *(e.g., ECS Fargate / Azure Container Apps + RDS + Amazon MQ)* |
| :--- | :--- | :--- | :--- |
| **Cost** | **Lowest (\$0 cloud bill):** Runs on an existing team laptop/self-hosted Windows runner (`ci.yml` `deploy` job) using local CPU, RAM, and Docker volumes. | **Low & predictable (~\$20–\$50/month):** Single Linux VM (2–4 vCPU, 4–8 GB RAM) plus small EBS/managed disk; all containers run on one host with no managed DB/MQ surcharge. | **Highest (~\$120–\$300+/month):** Pay per vCPU/GB for `app` + 2 worker tasks, load balancer, Managed PostgreSQL (RDS/Flexible Server), and Managed RabbitMQ (Amazon MQ / CloudAMQP). |
| **Scaling** | **Vertical / single-host only:** Bounded by one laptop's CPU/RAM; scaling `app` or workers horizontally across machines is not supported without leaving single-host Compose. | **Vertical scaling first:** Easy to resize the VM up, or run `--scale app=2` behind Nginx on the same host, but DB, RabbitMQ, and `app` still compete for the same machine's resources. | **Independent horizontal auto-scaling:** `app` scales on HTTP RPS (`100 req/s` target in `NFR-2`), `notifications-worker` / `reconciliation-worker` scale on RabbitMQ queue depth, and Managed DB scales read/storage separately. |
| **Operational & Availability Risk** | **High availability risk, low vendor risk:** Laptop sleep, Windows runner downtime, power/network loss, or local disk failure takes down API, DB, and queues together; no public HTTPS endpoint or automated off-site DB backup. | **Moderate risk:** Better uptime and public static IP/TLS than a laptop, but still a **single point of failure** (one OS, one Docker daemon, manual PostgreSQL backups/patching, manual rollback via [rollback.md](rollback.md)). | **Lowest infrastructure risk, higher cloud config complexity:** Multi-AZ managed DB backups/failover, zero-downtime rolling container deploys, built-in HTTPS/IAM secrets; main risks are misconfigured VPC/IAM rules, cold starts, and variable cloud spend. |

---

## Analysis by Criterion

### 1. Cost
- **Local Docker Compose** eliminates cloud spend completely and integrates directly with GitHub Actions' self-hosted Windows runner (`.github/workflows/ci.yml`), which builds, tests, validates Compose, deploys `docker compose up -d --build`, and probes `http://localhost:8000/health`.
- **Single Cloud VM** keeps PayLink's exact `compose.yaml` topology at minimal monthly cost (one compute instance + disk), avoiding separate hourly fees for managed PostgreSQL and managed RabbitMQ.
- **Managed Container Service** adds fixed baseline costs for managed PostgreSQL, managed RabbitMQ, NAT/load balancing, and container orchestration, making it uneconomical for university demos but standard for production fintech workloads.

### 2. Scaling
- **Local & Single VM** share one host for `app`, workers, `db`, and `rabbitmq`. Increasing `app` Uvicorn workers helps handle concurrent HTTP/SOAP I/O, yet all containers still share one host NIC, disk I/O, and CPU budget.
- **Managed Containers** decouple `app` (`uvicorn`) from `notifications-worker` and `reconciliation-worker` across separate nodes and connect them to a dedicated PostgreSQL server (`DATABASE_URL`) and RabbitMQ cluster (`RABBITMQ_URL`) with zero code changes—only environment variables and task definitions change.

### 3. Risk & Rollback
- **Local Compose** depends on host availability (if the Windows runner is offline, the `deploy` job in `.github/workflows/ci.yml` stalls) and local `pgdata` volume durability. Rollback relies on `git checkout <tag>` or re-tagging `paylink-app:<sha>` ([docs/rollback.md](rollback.md)).
- **Single Cloud VM** removes laptop/power outages and supports TLS termination (Caddy/Nginx), but leaves the database on a single VM volume without automatic failover or multi-AZ redundancy.
- **Managed Containers + Managed DB/Broker** isolates financial ledger durability (`ledger_entries`, `audit_logs`) inside automated multi-AZ PostgreSQL snapshots, keeps secrets (`ELECTROCO_SIGNING_SECRET`, `BILLER_CALLBACK_SECRET`) in a cloud secrets manager, and provides automated health-checked blue/green or rolling rollbacks.

## Recommendation
Keep **Local Docker Compose** for Phase 2 grading, CI verification, and local demos; use a **Single Cloud VM** as an inexpensive staging environment (`compose.yaml` as-is); and migrate to **Managed Containers + Managed PostgreSQL/RabbitMQ** before real customer traffic to satisfy high availability, automated backups, and `100 req/s` (`NFR-2`) horizontal scaling.
