# Soul

Self-hosted agents, AI gateway and integrations. Managed from pAIring as an engine, and usable on its own through
its API. Database layout: [docs/storage.md](docs/storage.md).

## Run
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
bash scripts/start.sh            # http://127.0.0.1:8430 in the background (status.sh, stop.sh, restart.sh)
                                 # start at boot instead: scripts/soul.service (systemd; steps inside)
.venv/bin/pytest -q              # the MySQL tests run when SOUL_TEST_MYSQL_URL is set
```

On first start Soul writes an API token to `data/api_token`. Calls need `Authorization: Bearer <token>`, except
`GET /api/health`. Then set up the vault once with `POST /api/vault/initialize {"passphrase": "..."}`, and keep the
recovery key it returns. After every restart, unseal it with `POST /api/vault/unseal`.

## On a server
Soul runs as the `pairing` user, from `/opt/soul`, like pAIring and Matricxon: one user for every BytePenny service,
so support works as that user without sudo. Steps: [scripts/soul.service](scripts/soul.service). Keep its safety in
Soul itself, not in the Linux user:
- **Unseal** with the passphrase (pAIring's "unseal all") or Vault transit. `data/unseal.key` opens the vault for
  anything that can read it, pAIring included: use it only when the customer chooses restarts without a person.
- **Database:** its own MySQL user, with rights on the `soul` database only.
- **Port 8430:** keep `SOUL_HOST=127.0.0.1` on a single server; open it only between the nodes of a ring.

## Settings (environment)
| Variable | Default | |
|---|---|---|
| `SOUL_DATABASE_URL` | SQLite in `data/` | `mysql+aiomysql://soul:…@localhost:3306/soul` |
| `SOUL_PORT` / `SOUL_HOST` | `8430` / `127.0.0.1` | |
| `SOUL_WORKER_CONCURRENCY` | `16` | jobs this process runs at once; `0` = API only |
| `SOUL_API_TOKEN` | from `data/api_token` | |
| `SOUL_DATA_DIR` | `data/` | |
| `SOUL_PUBLIC_URL` | `http://<host>:<port>` | how pAIring reaches this node (node list, "unseal all") |
| `SOUL_NODE_NAME` | `<hostname>:<port>` | this node's name in the node list |
| `SOUL_UNSEAL_KEY_FILE` | `data/unseal.key` | auto-unseal with a key file: copy it to every node |
| `SOUL_TRANSIT_TOKEN` | | auto-unseal with OpenBao / Vault transit: a token on every node, never in the database |
| `SOUL_PRIVATE_URLS` | `allow` | addresses workflows give (HTTP request, web page, feed) on private networks: `allow` (on-premises) or `block` (hosted). This server and link-local (cloud metadata) are always refused. Tenant-set AI provider and MCP server addresses are checked too: link-local always refused; this server and private networks only with `block` (on-premises keeps local models) |

**Several nodes:** point them at one MySQL, give them all the same `SOUL_API_TOKEN`, and set each one's
`SOUL_PUBLIC_URL`. A sealed node takes no work (the others do it). pAIring's Soul > Overview lists the nodes and
unseals every sealed one with one passphrase, or turn on auto-unseal there.

## License

[GNU AGPL-3.0](LICENSE): you're free to run it, change it and self-host it. If you offer a changed version as a
service over a network, share your changes under the same licence.
