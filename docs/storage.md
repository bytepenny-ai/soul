# Storage: how Soul talks to its database

Soul starts on **MySQL 8**. A large SaaS version may need PostgreSQL, a distributed SQL database or a cloud
database later. The code is laid out so that switching touches one folder.

## The layers

```
services/, engine/, vault/   use only the interfaces in storage/ports.py
        │
storage/ports.py             TenantStore, WorkflowStore, RunStore, StepJournal, JobQueue,
        │                    VaultStore, ConnectionStore, AuditLog, and Storage (all of them together)
        │
storage/sql/                 the SQL implementation: MySQL 8 first, SQLite for tests
  tables.py                  the schema: engine, vault, audit (SQLAlchemy Core, no ORM)
  platform_tables.py         the schema: flow control, triggers, AI gateway (same MetaData)
  database.py                the connection pool and transactions
  record_stores.py           tenants, workflow versions, connections, vault keys
  run_stores.py              runs and the step journal
  job_queue.py               the queue (SELECT … FOR UPDATE SKIP LOCKED)
  audit_log.py               the audit log (one locked head row per tenant keeps the chain in order)
  storage.py                 SqlStorage, plus SchemaMigrator (runs Alembic at start)
migrations/versions/         Alembic migrations of tables.py
storage/factory.py           picks the backend from the database URL
```

Domain objects (`app/domain/`) are plain dataclasses. Each store maps them to rows by hand, so every read and write
is visible in one place. There is no ORM magic to trace.

## Rules every backend keeps
- **The tenant id is part of every lookup.** One tenant can never read another's rows.
- **Ids are UUIDv7 strings** (`domain/ids.py`). They sort by time, so lists page with `before_id`, and new rows go to
  the end of indexes.
- **Times are UTC.** They go in as aware datetimes and come back as aware datetimes.
- **The queue's `claim` never gives one job to two workers**, and takes back jobs whose lease ran out.
- **The audit log's appends for one tenant are serialized**, so the hash chain never forks. The hashing itself is in
  `domain/audit_chain.py` and is the same for every backend.
- **Secrets arrive encrypted** (`vault/`). Storage never sees a plaintext secret.

## Changing the schema
1. Edit `storage/sql/tables.py` or `platform_tables.py`.
2. Make a migration:
   `.venv/bin/alembic -x url=sqlite:///data/dev.db revision --autogenerate -m "what changed"`. Check the file: custom
   types need `import app.storage.sql.tables`.
3. Soul applies it at the next start.

## Adding another database
- **PostgreSQL:** probably no new code. The tables use only portable types, and SKIP LOCKED works the same. Add
  `asyncpg` and `psycopg`, point `SOUL_DATABASE_URL` at `postgresql+asyncpg://…`, and run the tests.
- **Not SQL** (e.g. a distributed key-value or cloud database):
  1. Write `storage/<name>/` with classes that implement every interface in `ports.py`.
  2. Add a branch in `storage/factory.py`.
  3. Run the same tests against it.
  4. Consider moving the queue to a dedicated queue service at the same time. `JobQueue` is its own interface for
     that reason.

## A MySQL database for Soul
Run once as a MySQL admin, using your own password in place of `<password>`:

```sql
CREATE DATABASE soul CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE soul_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;  -- for tests/test_mysql.py
CREATE USER 'soul'@'localhost' IDENTIFIED BY '<password>';
GRANT ALL PRIVILEGES ON soul.* TO 'soul'@'localhost';
GRANT ALL PRIVILEGES ON soul_test.* TO 'soul'@'localhost';
```

Then set `SOUL_DATABASE_URL=mysql+aiomysql://soul:<password>@localhost:3306/soul`. For the MySQL tests, also set
`SOUL_TEST_MYSQL_URL=mysql+aiomysql://soul:<password>@localhost:3306/soul_test`.
