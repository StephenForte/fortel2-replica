# Decisions — fortel2-replica

Numbered, append-only. **Never renumber.** To reverse a decision, add a new one and edit the
old entry in place to read `SUPERSEDED by R-00NN (YYYY-MM-DD)` with the reason — do not delete
it. Later work cites these IDs instead of re-deciding.

`R-` numbers are local to this repo. `D-` numbers are ForteL2's
([StephenForte/ForteL2](https://github.com/StephenForte/ForteL2)) and are referenced, never
allocated from here.

---

## R-0001 — The public read URL is a second, diskless service

*2026-08-16 · implements ForteL2 D-0031, D-0032*

The live Oregon service `fortel2-replica` stays a **Private Service** with its 50 GB `/data`
disk. Public read RPC is published by a **separate diskless Web Service**
(`fortel2-replica-rpc`) that reverse-proxies to `http://fortel2-replica:10000`.

**Why.** Render cannot flip Private ↔ Web in place and cannot reattach `/data` to a new
service. Any route that produces a *new* replica costs a full L1 resync from rollup genesis
`11323401` plus a duplicate disk.

**Consequences.** SettlementOS keeps reading `http://fortel2-replica:10000` (D-0032) and is
unaffected by anything the gateway does. Both services must live in the **same Oregon
environment** — Render private DNS does not resolve across regions. Reverting the public door
means deleting or suspending `fortel2-replica-rpc` only; the replica is never recreated "to go
private again."

See `README.md` §"Going public" and §"Revert".

## R-0002 — The gateway is nginx

*2026-08-16*

`gateway/` is an nginx image using `limit_req`. Not Caddy, not a Python proxy.

**Why.** Caddy needs a third-party plugin and an `xcaddy` build for per-IP rate limiting.
A Python limiter was rejected separately — see R-0003.

## R-0003 — No rate limiter inside `rpc-method-filter.py`

*2026-08-16*

Per-IP limiting lives on the gateway. `rpc-method-filter.py` stays allowlist-only.

**Why.** The filter runs in the replica container on a memory-tight Standard (2 GB) box
alongside op-geth and op-node, and it is **vendored from ForteL2** `scripts/rpc-method-filter.py`
— divergence makes the "apply security fixes in both repos" rule unworkable. Already stated in
`README.md`; recorded here so it survives the file's next rewrite.

## R-0004 — The gateway upstream is a literal, never `fromService`

*2026-08-16* · **SUPERSEDED by R-0008 (2026-08-16)** — the gateway is not declared in
`render.yaml` at all, so there is no `fromService` decision left to make. The analysis below is
retained because it is *why* R-0008 goes further, and because the prohibition still binds
anyone who later proposes adding the gateway back to the Blueprint.

`render.yaml` sets `REPLICA_UPSTREAM: http://fortel2-replica:10000` as a literal `value:`.
**Do not** use `fromService`.

**Why.** `fromService` resolves only within the same Blueprint. The live `fortel2-replica` was
created from the Dashboard and is **unattached** to this Blueprint, so the reference does not
resolve to the live 50 GB replica — it resolves to whichever replica that same Blueprint apply
just created. That is the R-0001 / D-0031 failure mode reached through a config idiom rather
than an error: a second empty-disk node resyncing from `11323401`, with nothing visibly broken
until someone notices two nodes billing.

The literal is correct in both worlds — greenfield (the Blueprint names the replica
`fortel2-replica`) and live (that private hostname already resolves).

**Related:** `render.yaml`'s `sizeGB: 20` is the greenfield minimum, not the live disk. Raising
it to 50 resizes nothing; it only makes a *new* apply provision an empty 50 GB volume.

## R-0005 — Gateway environment contract

*2026-08-16*

Fixed names and defaults, shared by `gateway/` and `render.yaml`. Changing one of these is a
decision, not an implementation detail — supersede this entry rather than editing in place.

**Amended 2026-08-16 by R-0008:** the values are unchanged, but they are pasted into the
Dashboard as a checklist rather than synced from `render.yaml` — the gateway is not declared
there. `README.md` §"Going public" is the authoritative copy of this table.

**Amended 2026-08-16 by R-0010:** `RPC_REAL_IP_HEADER` default is `CF-Connecting-IP`, not
`X-Forwarded-For`. Render's edge is always Cloudflare.

| Key | Default | Meaning |
|---|---|---|
| `PORT` | Render-injected | nginx listen port (not declared in `render.yaml`) |
| `REPLICA_UPSTREAM` | `http://fortel2-replica:10000` | upstream origin, scheme included (R-0004) |
| `RPC_RATE` | `20r/s` | `limit_req_zone` rate |
| `RPC_BURST` | `40` | `limit_req` burst |
| `RPC_REAL_IP_HEADER` | `CF-Connecting-IP` | header carrying the client IP; `X-Forwarded-For` only if you need the chain (R-0006 / R-0010) |
| `RPC_MAX_BODY` | `1m` | `client_max_body_size`, matched to the filter's `MAX_BODY_BYTES` (1 MiB) |

Build: Dockerfile path `./gateway/Dockerfile`, context `./gateway`, no disk, region `oregon`,
health check `/healthz`.

## R-0006 — Rate limiting keys on a resolved client IP, and fails safe

*2026-08-16*

`limit_req_zone` must **not** key on bare `$remote_addr` / `$binary_remote_addr`. The key is
resolved through `RPC_REAL_IP_HEADER`, with an explicit non-empty fallback to `$remote_addr`
when the header is absent or unparseable. `limit_req_status 429`.

**Why.** Render terminates TLS at its edge, so the gateway's peer address is Render's proxy —
keying on it puts **every client on earth in one 20 r/s bucket**, a self-DoS that looks
perfectly healthy under single-client testing. Trusting the leftmost `X-Forwarded-For` entry
unconditionally is the opposite failure: any client spoofs its own key and bypasses the limit.
The chain also changes shape by deployment — behind Cloudflare, Render's peer is Cloudflare, so
XFF reads `client, cf-ip` and the *rightmost* entry is Cloudflare, not the client.

An **empty** `limit_req_zone` key disables limiting silently — hence the mandatory fallback.
`limit_req_status` is called out because nginx defaults to **503** while `README.md`'s smoke
test promises **429**.

**Open, by design:** the true chain shape can only be confirmed against the live deployment.
`gateway/README.md` carries the post-deploy verification (what to curl, what the access log
should show, how to tell "limiting the wrong key" from "working").

## R-0007 — First version limits HTTP requests per IP only

*2026-08-16*

No method-level or cost-aware limiting. `eth_getLogs`, `eth_call`, and `eth_getProof` stay
allowlisted and unweighted, and a JSON-RPC **batch counts as one HTTP request**.

**Why.** Ship the door before the tuning. Recorded as a known gap so it is documented as a gap
rather than implied to be covered — a client can still buy expensive work per request within
the rate limit. Revisit if the public endpoint sees real traffic.

## R-0008 — The gateway is not declared in `render.yaml`; the Blueprint stays single-service

*2026-08-16 · supersedes R-0004, amends R-0005 · AMENDED by R-0013 (2026-09-08) — Blueprint may declare the new Task 7 pserv + staging gateway; the live `fortel2-replica` entry is still never re-applied, and live `fortel2-replica-rpc` stays Dashboard-only.*

`render.yaml` continues to define **exactly one** service: the private replica. The gateway
(`fortel2-replica-rpc`) is created from the Dashboard — **New → Web Service** — and is
unattached to any Blueprint, like the live replica already is. Its configuration lives as a
paste-in checklist in `README.md` §"Going public" (R-0005 table + Dockerfile path
`./gateway/Dockerfile`, context `./gateway`, no disk, region `oregon`, health check
`/healthz`, plan Starter or higher).

**Why.** A Blueprint apply cannot add a service *into* the existing Oregon environment
alongside an unattached pserv — it creates its own services. So the Blueprint path can never
produce the gateway that is actually wanted: one that reaches the **live** 50 GB replica over
private DNS. It can only produce a second replica plus a gateway, which is the R-0001 /
D-0031 outcome. Declaring the gateway in a file whose own header says "do not apply this"
is a document that contradicts itself, and the contradiction is the kind that gets resolved
at 2am by clicking the button.

Both live services are therefore Dashboard-created and unattached, and that is the intended
steady state — not a temporary condition to be cleaned up later.

**Consequences.**

- `render.yaml` keeps its single-service greenfield-reference role: it is the canonical copy
  of the **replica's** env values, which `README.md`'s tables mirror. It is not a deployment
  mechanism for anything live.
- `README.md` should not present Blueprint as the *preferred* path. It is a reference for a
  hypothetical greenfield replica; every service that actually exists is created and
  configured by hand.
- Gateway env changes are made in the Dashboard and mirrored into `README.md` §"Going
  public". Nothing syncs them — drift between the two is a documentation bug that no tool
  will catch.
- `sizeGB: 20` in `render.yaml` stays as-is, unchanged and still not the live disk (R-0004).

## R-0009 — Public sequencer reads are a third diskless service, not the replica gateway

*2026-08-16*

The explorer needs chain-852 **tip** reads (a just-settled escrow hash in seconds). The
public replica (`fortel2-replica-rpc`) derives from L1 batches and lags ~3 minutes; pointing
the browser at `https://fortel2-write.ente.ltd` is wrong (Cloudflare Access 403 without
service-token headers, and it accepts `eth_sendRawTransaction`).

**Do this:** a new diskless Web Service (`fortel2-sequencer-rpc`) that runs
`sequencer-read/start.sh` → `rpc-method-filter.py` with:

- `L2_RPC_FILTER_UPSTREAM=https://fortel2-write.ente.ltd`
- `L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS=fortel2-write.ente.ltd` (exact hostname, https/443 only)
- `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET` copied from SettlementOS (`sync: false`)

The filter still drops `eth_sendRawTransaction`. Browsers never see the Access token.
SettlementOS **write** transports stay on `fortel2-write.ente.ltd` + Access; SettlementOS
**reads** stay on `http://fortel2-replica:10000`. Do not retarget `fortel2-replica-rpc` at
the sequencer — that would lose the L1-verified replica and put Access secrets on the
replica-lag gateway.

**Not this:** proxying the sequencer through the explorer Express app (explorer D32
declined: write-capable relay). A remote upstream is an **opt-in allowlist**; unset
`L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS` keeps the replica loopback-only.

**Rate limit.** R-0003 still forbids a limiter inside the filter. v1 ships without nginx
`limit_req` (Render platform DDoS only). If this door sees real traffic, put a copy of
`gateway/` in front the same way `fortel2-replica-rpc` sits in front of the replica — do
not add a token bucket to `rpc-method-filter.py`.

**Replica bounce.** This service can deploy from a feature branch. Merging the filter
change to `main` will rebuild `fortel2-replica` (auto-deploy on checks). That restart is
a catch-up lag event; do not merge until that bounce is acceptable.

See `README.md` §"Public sequencer reads".

## R-0010 — Gateway real-IP default is `CF-Connecting-IP`

*2026-08-16 · amends R-0005*

`RPC_REAL_IP_HEADER` defaults to `CF-Connecting-IP`, matching `gateway/Dockerfile`.
`X-Forwarded-For` is an override for when you need the chain, not the Render default.

**Why.** Every Render Web Service terminates through Cloudflare first (platform edge,
not optional orange-cloud). XFF's rightmost hop is therefore a CF PoP. The original
R-0005 default of `X-Forwarded-For` plus a private-only trust list keys every client
at that PoP into one 20 r/s bucket. `gateway/` already shipped the CF default and
trusts Cloudflare CIDRs; root docs had not caught up.

**Consequences.** `README.md` §"Going public" and this file's R-0005 table match
`gateway/README.md`. Operator orange-cloud in front of the `onrender.com` hostname
is a second CF hop — leave the default; their edge overwrites `CF-Connecting-IP`
with the same client.

## R-0011 — Gateway upstream DNS is per-request and search-qualified, confirmed live

*2026-08-17 · corrects R-0004's implicit assumption, supersedes the reverted G-2 (PR #32)*

**Amended 2026-11-22 by R-0035:** the resolver line is `resolver <nameservers from
/etc/resolv.conf> valid=30s`. The 30s window overrides the answer TTL. Search qualification
and re-resolution after that window are unchanged.

`fortel2-replica-rpc`'s nginx uses a variable `proxy_pass` + `resolver <nameservers from
/etc/resolv.conf> valid=30s` so it re-queries after the cache window, instead of the
original literal `proxy_pass` (resolved once at config load, cached for the process lifetime).
nginx caches the answer for 30s (R-0035), overriding the response TTL, then the next request
looks up again. A bare host with no dot is qualified with the first token
of `/etc/resolv.conf`'s `search` line before nginx resolves it; a host that already contains a
dot is left unchanged. Both the nameserver list and the search domain are read from the
container's own `/etc/resolv.conf` at startup — never hardcoded.

**Why — two incidents, in order:**

1. **2026-08-16, ~20:00 UTC.** Literal `proxy_pass` cached `fortel2-replica`'s IP at container
   start. After a replica redeploy, the gateway kept dialing the dead address —
   `upstream timed out (110: Operation timed out)` on every request for seven minutes, until the
   gateway was manually restarted. Root cause: nginx only re-resolves a `proxy_pass` address when
   it is a variable *and* a `resolver` directive is configured.
2. **2026-08-16, 20:36–21:37 UTC.** The first fix (PR #32) added a variable `proxy_pass` +
   `resolver` sourced from `/etc/resolv.conf` `nameserver` lines — correct nginx, but nginx's
   `resolver` directive does not apply `/etc/resolv.conf`'s `search` domain list the way the OS
   resolver (`getaddrinfo`, used by the literal form) does. Every request failed immediately:
   `fortel2-replica could not be resolved (3: Host not found)`, continuously, not just after a
   redeploy — worse than incident 1. Reverted (PR #34) back to the literal-`proxy_pass` state
   (incident 1's known, lesser bug) while a real fix was built.

**Confirmed live** (PR #35, deployed `dep-da15458u01pc73fk147g`, 2026-08-17T00:13Z): the
container's actual `/etc/resolv.conf` on Render is Kubernetes-style cluster DNS —

```
resolver=169.254.20.10 10.12.0.10 search=own-d98533l7vvec738vva9g.svc.cluster.local
upstream=http://fortel2-replica.own-d98533l7vvec738vva9g.svc.cluster.local:10000
```

— and a live `eth_chainId` request through the public gateway returned `result: "0x354"`,
HTTP 200, immediately after deploy. That is initial search-qualified resolution against real
Render DNS, not a replica-address change.

**Not yet reproduced live:** incident 1's original scenario — redeploying `fortel2-replica`
alone, without touching the gateway, so the gateway must pick up a new replica address.
`tests/test_gateway_config.py` does **not** simulate a DNS-address change without restart
(Docker embedded-DNS TTLs would make a same-name container swap a false failure). Coverage
stops at configuration plus initial search-qualified resolution. Do not treat failover as
tested — confirm on the next natural replica redeploy rather than forcing one, or add a real
DNS-address-change test. Until then this is open.

**Consequences.** Cache the upstream address for 30s (`valid=30s`, R-0035), then re-query.
Do not hardcode `169.254.20.10` / `10.12.0.10` / the `.svc.cluster.local` suffix
anywhere — they are read fresh from `/etc/resolv.conf` on every container start and are not
guaranteed stable across regions, plans, or Render infrastructure changes.

## R-0012 — Replica memory is Wave 1 on Standard; Wave 2 is a measured fallback

*2026-08-17*

Live `fortel2-replica` stays **Standard (2 GB)**. Catch-up OOM (exit 137) was op-node's
default `--l1.cache-size=900` (full L1 blocks + receipts) plus unbounded geth Pebble
handles, not a Python filter leak. Wave 1 (PR #39) is the live policy, already in
`entrypoint.sh` / `render.yaml` / the dashboard:

- `L1_CACHE_SIZE=128`, `L1_MAX_CONCURRENCY=2`, `L1_RPC_MAX_BATCH_SIZE=5`
- `GETH_FDLIMIT=4096`, `--cache.noprefetch`
- existing `GETH_CACHE_MB=128`, `GETH_GOMEMLIMIT=700MiB`, `OP_NODE_GOMEMLIMIT=768MiB`

**Measured 2026-08-17:** after the Wave 1 env restart, catch-up RSS sawtoothed **256–478 MB**
for 12+ hours of batch decode (Wave 0 peak was **2,125 MB**, then cgroup kill). Wave 2 is
**not** indicated.

**Wave 2** (dashboard env only — do not apply `render.yaml` as a new Blueprint, R-0008):
`GETH_CACHE_MB=64`, both `GOMEMLIMIT=512MiB`, `GOGC=50`. Use only if a later catch-up
window peaks **1,600–1,900 MB** with CPU under 70%. Revert if CPU pegs. A projected
climb toward 2 GB is not Wave 2 by itself — the daily scorer uses this peak band
only. Skip Wave 2 and go **Pro 4 GB** if peak ≥2,000 MB or exit 137 after Wave 1.

Do not set `L1_CACHE_SIZE=0` (op-node treats 0 as ~2400). Do not tighten `GOMEMLIMIT`
while the L1 cache is still 900.

**Daily check:** **Daily replica health** at 04:00 Pacific (skill
`.cursor/skills/daily-replica-health`). Scores last-24h replica RSS against the
Wave 2 table, QuickNode credits on **L2_Render** (replica) vs **L2_mini**
(sequencer / Mac mini), and the public `/status` page. Warn if either
endpoint or combined credits exceed ~3M/day. Preferred runner is a Grok Bot
routine (Cloud Render plus QuickNode). Do not run a local overnight loop.
The agent **suggests** Wave 2 — it does not change env or deploy.

See `README.md` §"Render".

## R-0013 — Task 7 Phase A: new op-reth replica on a new service/disk; live geth is frozen

*2026-09-08 · implements ForteL2 Task 7 / D-0109 / D-0110 / D-0114 / D-0122 · AMENDED by R-0014 (2026-09-10) — bootstrap is a stopped-EL snapshot, not a from-genesis metered derive*

The operated Render replica moves to **op-reth** on a **new** Private Service and a **new** disk. The live geth pserv `fortel2-replica` and its 50 GB `fortel2-replica-data` are never mutated. Public read and SOS private read stay on today's hostnames until Phase C.

**Image pin (immutable digest, Task 1 rule / D-0109).**

- `us-docker.pkg.dev/oplabs-tools-artifacts/images/op-reth:v2.3.3@sha256:eec35eaafb6f8b3d07c6844ff87c4f8af81fca088472b6a432435c53a36b8a4c`
- `us-docker.pkg.dev/oplabs-tools-artifacts/images/op-node:v1.19.2@sha256:3652c0faa7582e49c31a71f86bc5170167499aed7e382e92722f34beb233ef1a` — **SUPERSEDED by R-0021 (2026-10-06)**. Do not deploy this op-node digest. The op-reth line above is unchanged.

The container binary must report `Reth Version: 2.3.0-dev` commit `9384bc53d8c0c77e59cac83fdaaf3b372c6d2216`. `entrypoint-reth.sh` asserts that at start and **fails closed** otherwise. Do not grep the tag string `2.3.3` (absent) or a bare `2.3`.

**Role.** Verifier only: `op-reth --full` (prune mode — without it this is an archive on a 20 GB disk), `--rollup.disable-tx-pool-gossip`, no `--proofs-history`. op-node `--l2.enginekind=reth`, `--sequencer.enabled=false`, `--p2p.disable=true`. `--l1.rpckind` from `L1_RPC_KIND` (default `quicknode`).

**Binds.** Unchanged from today's replica: op-reth HTTP loopback only (`L2_GETH_HTTP_PORT`, default 8546); op-node loopback `:9545`; the method filter is the only listener on `PORT`. Allowlist is byte-identical (`tests/test_rpc_method_filter.py`). Fresh JWT is generated in-container on `/data` — never the Mac's, never the old replica's. The new Blueprint entry does **not** declare `JWT_SECRET`.

**New Render objects (operator-applied).**

| Object | Role |
|---|---|
| pserv `fortel2-replica-reth` | Oregon, plan **standard** to start. Memory is **measured in Phase B** before any plan change. |
| disk `fortel2-replica-reth-data` | 20 GB at `/data`. D-0122 sizing: `--full` state ≈1–2 GB, no proofs store. |
| web `fortel2-replica-reth-rpc` | Diskless staging gateway. `REPLICA_UPSTREAM=http://fortel2-replica-reth:10000` (literal, not `fromService`). Used **only** for pre-repoint verification. |

Existing `fortel2-replica`, its disk, and `fortel2-replica-rpc` stay as they are until Phase C.

**Do not re-apply the live Blueprint entry.** That first `services:` block is a frozen snapshot (R-0008). A new apply creates a second empty-disk replica named `fortel2-replica`. Add objects; never rewrite that entry.

**Two Dockerfiles (why `./Dockerfile` stays geth).** Live `fortel2-replica` is Dashboard-created and auto-deploys `./Dockerfile`. Replacing that file with an op-reth image would start reth against the 50 GB geth disk on the next main deploy — the R-0008 / empty-disk class of accident, reached through an image swap rather than a new Blueprint apply. `./Dockerfile` therefore stays **byte-identical to main's op-geth v1.101702.2 image**. The Task 7 image is `Dockerfile.reth` (digest-pinned op-reth + op-node); only `fortel2-replica-reth` points at it. Phase C is a routing flip + rename-swap, not a redeploy onto the old disk.

**Initial L1.** AMENDED by R-0014: do not finish the from-genesis metered derive (D-0123). Snapshot-restore the Mac sequencer datadir, then `L1_RPC_FORCE=public` for tip-follow. The original Phase A start (`L1_RPC_FORCE=metered`) remains the recorded first-boot path; it is paused at ~68 %, not deleted.

**Memory knobs (reth equivalents of `GETH_*`).** Pinned op-reth defaults `--engine.cross-block-cache-size` to **4096 MB** — that OOMs Render Standard. Starting values:

| Old (geth / R-0012) | New (reth) | Flag |
|---|---|---|
| `GETH_CACHE_MB` | `RETH_CROSS_BLOCK_CACHE_MB=256` | `--engine.cross-block-cache-size` |
| (unbounded RPC cache) | `RETH_RPC_CACHE_MAX_BLOCKS=256` | `--rpc-cache.max-blocks` |
| `GETH_GOMEMLIMIT` / `GETH_FDLIMIT` | *removed* | op-reth is Rust; those Go/geth knobs do nothing |
| `OP_NODE_GOMEMLIMIT=768MiB` | kept | op-node is still Go |
| `L1_CACHE_SIZE=128` etc. | kept | op-node L1 receipt cache |

Phase B measures RSS/disk over ≥6 h and recommends a plan. Do not upgrade the plan on a guess. Mini archive RSS was 1.4 GB (D-0122); this verifier is `--full`, not archive.

**Artifacts.** `config/genesis.json` + `config/rollup.json` are the same 852 files (`pack-replica-artifacts.sh` output). Entrypoint hash-checks `genesis.l2.hash == 0xe242b1a3312b509e7df1496847f0bd0b115cb66676b1e973a355296c99e2386d` and refuses chain 901.

**Phase C (operator window, recorded here so Phase A does not invent a third option).** Public read = flip `fortel2-replica-rpc`'s `REPLICA_UPSTREAM` to the new private host. SOS private read (`http://fortel2-replica:10000`, D-0032) is a **rename-swap**: old service → `fortel2-replica-geth`, new → `fortel2-replica`. Rollback = reverse both (env flip + rename); no disk is touched. Suspend the old service after a clean 24 h; do not delete it (Task 9). `rail-interface.json` `readRpcUrl` does not change (same public hostname).

**Q4 / Q5 (PRD §11) stay open** until Phase B measures: whether `--full` is enough for public RPC (D-0114 prune window: diskless gateway cannot serve state older than ~latest−256), and disk/RAM of a clean 852 `--full` sync under current RPC load.

**Not this decision.** Sequencer-tip / authenticated write; `fortel2-node` / `FRIENDS.md` (Task 8); deleting the old service or disk (Task 9); ForteL2 docs (planner-owned).

## R-0014 — Bootstrap the Render reth replica from a stopped-EL snapshot of the Mac sequencer

*2026-09-10 · implements ForteL2 D-0123 resume; amends R-0013 initial-L1*

Do not re-derive ~800k L2 blocks against a metered L1 provider. Publicnode prunes old receipts; Alchemy free is ≈340 CU per L1 block; Chainstack free has no history; QuickNode is declined (D-0123). Resume Task 7 by restoring `db/` + `static_files/` + `rocksdb/` captured from the Mac's live `$DATA_DIR/l2/op-reth` **while op-reth is stopped**. `rocksdb/` is a first-class datadir store (`--datadir.rocksdb`), not a cache — restoring MDBX + static_files without it leaves the node with no RocksDB or the stale paused-derive one next to a newer MDBX.

**Capture (Mac Mini, operator-supervised, daytime — not 23:45).** `scripts/snapshot-reth-state.sh` (this repo; also the ForteL2 landing for the same helper). Refuses if the op-reth pid is alive. Packs `db/` + `static_files/` + `rocksdb/` (the last two when present). Excludes `historical-proofs/` (sequencer-only, 15+ GB), `jwt.txt`, `exex/`, `blobstore/`, `reth.toml`, `discovery-secret`, `known-peers.json`, `invalid_block_hooks/`, logs, pids, and anything under `$DATA_DIR` outside `l2/op-reth`. Asserts the archive listing is clean before writing. Output: `fortel2-852-reth-snapshot-<L2head>.tar.zst` plus a SHA-256 manifest and metadata JSON (L2 head number/hash, safe/finalized hashes, capture time, pin commit `9384bc53…`) under `$DATA_DIR/snapshots/`. GitHub release assets cap at 2 GiB — measure; if larger, split or do not publish as one asset. Nothing secret enters the tarball.

**Restore (`entrypoint-reth.sh` only).** When `RETH_SNAPSHOT_URL` is set and the datadir has no `db/`, download, verify SHA-256 against `RETH_SNAPSHOT_SHA256` (refuse on mismatch), extract `db/` + `static_files/` + `rocksdb/` only into a staging dir, then continue the existing pin assert + 852 genesis hash-check (those already ran fail-fast before the download). Never restore over an existing `db/` unless `RETH_SNAPSHOT_FORCE=1` (operator-set, one-shot — replace `db/` + `static_files/` + `rocksdb/` **only after** download/hash/listing/extract succeed, keep `jwt.txt`, **unset FORCE after that boot**). A FORCE failure leaves the paused derive in place. Live `./Dockerfile` / `entrypoint.sh` stay the geth image and never grow this path.

**Verifier profile.** The restored node still runs `--full`. The Mini dry-run (restore into `$DATA_DIR/l2/spike-op-reth`, `start-op-reth-verifier.sh`, publicnode L1) must prove reth accepts an archive-captured datadir under prune-forward, and that op-node resumes from the snapshot's **safe** head (L1 origin near capture time — not genesis `11545587`). If either fails, report; do not silently keep archive on Render.

**Independence.** History in the tarball is a copy of the sequencer's state. Independent derivation of that history was already proven by Task 3 (genesis→safe head parity). From the snapshot onward the replica derives independently from L1. Planner records the matching PRD note; this decision is the replica-repo copy.

**Render first boot after restore.** Operator sets `RETH_SNAPSHOT_URL` + `RETH_SNAPSHOT_SHA256` on `fortel2-replica-reth`, `RETH_SNAPSHOT_FORCE=1` once to clear the paused 68 % disk, `L1_RPC_FORCE=public`. Logs must show pin ok → genesis ok → download → sha256 ok → restore ok → op-node deriving near tip (pin/genesis fail-fast before the download). Then Phase B (parity, gateway, restart, sizing) resumes. Do not FORCE the live geth disk.

**Not this decision.** Mini capture window (operator); publishing the GitHub release asset (operator); Phase C; Task 8 friend nodes (they reuse this tarball + restore path); any L1 provider change beyond `L1_RPC_FORCE=public`.

## R-0015 — `RETH_ARCHIVE=1` must defeat a stale `[prune]` config in `$DATA_DIR/reth.toml`

*2026-09-10 · amends R-0014 FORCE restore; ForteL2 D-0126 (Render reth replica is full archive)*

**What happened.** Deploy of `842c28d` on `fortel2-replica-reth` (2026-09-10T20:56Z) had all six dashboard keys set, including `RETH_ARCHIVE=1`. Logs:

```
snapshot: restore ok sha256=830d78f62526551d351c65d310c38c80972bffde7ffc0eb9be2cd546cf9c8027
op-reth: archive mode — retains historical receipts/logs (--full omitted)
Starting op-reth (verifier EL, archive) loopback :8546 (...)
INFO Pruning configuration is present in the config file, but no CLI arguments are provided. Using config from file.
INFO Configuration loaded path="/data/reth.toml"
INFO Loaded storage settings settings=StorageSettings { storage_v2: true } pruning_mode="full"
INFO Pruner initialized prune_config=PruneConfig { block_interval: 5, segments: PruneModes { sender_recovery: Some(Full), transaction_lookup: None, receipts: Some(Distance(10064)), account_history: Some(Distance(10064)), storage_history: Some(Distance(10064)), bodies_history: Some(Before(0)), receipts_log_filter: ReceiptsLogPruneConfig({}) }, minimum_pruning_distance: 10064 }
```

The entrypoint omitted `--full` correctly. reth still configured a full-node pruner. Cause: earlier `--full` runs on this disk wrote prune segments into `/data/reth.toml`. reth persists the effective config there and, with no CLI prune flags, reads it back. The snapshot tarball excludes `reth.toml`; FORCE restore kept it (it only replaced `db/`, `static_files/`, `rocksdb/`). The Mac archive sequencer's `reth.toml` has `[prune]` / `[prune.segments]` with empty segments (archive); the Render file carried `receipts` / `account_history` / `storage_history` = distance 10064. The operator suspended the service before any new L2 block was committed (pruner runs every 5 blocks); restored data is believed intact. Operator will re-restore with `RETH_SNAPSHOT_FORCE=1` after this lands.

**Rule.** Archive mode = omit `--full` **and** no persisted prune segments. With `RETH_ARCHIVE=1`, the entrypoint deletes `$DATA_DIR/reth.toml` if present (unconditionally — do not hand-write a replacement; reth's TOML schema drifts between versions) and logs `op-reth: removed stale prune config from $DATA_DIR/reth.toml (RETH_ARCHIVE=1)`. reth regenerates the file on start; an empty `[prune.segments]` after an archive boot is correct (do not "fix" it). `RETH_ARCHIVE` unset or `0` does not touch the file and still passes `--full`. Invalid values still exit 1 before any datadir change. The dangerous direction is a datadir that ever booted `--full`: prune segments stay in `reth.toml` forever, and omitting `--full` does not clear them.

**FORCE restore.** `RETH_SNAPSHOT_FORCE=1` drops `$DATA_DIR/reth.toml` along with `db/`, `static_files/`, `rocksdb/` — only after download → sha256 → listing → extract succeed. `jwt.txt` stays. A FORCE failure still leaves the paused derive and the existing toml in place.

**Not this decision.** Refuse-and-exit instead of auto-remove (specified: auto-remove-with-log). Re-running the Render restore (operator). README disk-size mismatch (service disk is 10 GB; planner). Phase B.

## R-0016 — Task 7 Phase B on the snapshot-restored archive replica: header/receipt parity, staging gateway, and sync lag pass; Q5 disk/RSS still pending

*2026-09-10 · implements ForteL2 D-0123 resume / D-0127 restore; amends R-0013 Phase B; evidence in `docs/2026-09-10-op-reth-phase-b.md`*

Phase B was re-run against `fortel2-replica-reth` after the D-0127 archive restore (snapshot 811872, `RETH_ARCHIVE=1`, `L1_RPC_FORCE=public`, `L1_RPC_KIND=standard`), not against the abandoned from-genesis Alchemy derive. Staging door is `https://fortel2-replica-reth-rpc.onrender.com`. Live geth `fortel2-replica` / `fortel2-replica-rpc` were not mutated. Receipt checks use the live geth gateway as the archive baseline (D-0125: header match is not receipt match).

**Passed (this worker, 2026-09-10 22:52–23:06Z, Mac sequencer EL `http://127.0.0.1:9545` read-only).**

- **Header parity** (`scripts/verify-reth-parity.sh`): 20 sampled overlap blocks plus 20 consecutive blocks at the overlap head, including pins `0,5,473031,473032,811872,811875`. Full match on number/hash/parentHash/stateRoot/receiptsRoot/txCount. First run (22:58Z): 20 sampled, candidate EL 823761 / sequencer EL 823901. Follow-up (23:36Z, after review comments): **39 blocks MATCH**, consecutive tip 824996–825015. Exit 0.
- **Receipt parity** (same script, vs `https://fortel2-replica-rpc.onrender.com`): first-tx `eth_getTransactionReceipt` MATCH on blockHash/status/logs/logsBloom for pins plus extras 100000, 400000, 700000 (8 receipts; genesis skipped — 0 txs). Block 5 tx `0xc3425ec1…` status `0x1` (the D-0125 `--full` null). A null candidate receipt is a named FAIL, not a crash.
- **Logs:** `eth_getLogs` 473031–483030 → 3 logs on both staging and live geth; every log MATCH (address, all topics, data, blockNumber, transactionHash, logIndex, transactionIndex). First log address `0x4200…0010`, topics[0] `0xb0444523…`, block 474217.
- **Gateway** (`scripts/allowlist-load-test.sh`, `LOAD_N=40`): `eth_sendRawTransaction`, `admin_nodeInfo`, `debug_traceTransaction`, `personal_listAccounts` all `-32601` `method not allowed`. Allowlisted `eth_blockNumber` n=40, errors=0, error_rate=0.000, p50=144 ms, **p95=184 ms**, max=215 ms.
- **Sync lag** (`scripts/replica-sync-check.sh`, three samples ≥5 min apart, `REPLICA_MAX_SAFE_LAG=12`): staging does not expose `optimism_syncStatus` (allowlist). Lag vs live `safe_l2` was **0**, **−156** (replica EL ahead of sequencer safe), **0**. All ≤ 12. Numbers in the evidence doc.

**Pending — planner+operator (R-0016 follow-up, not this PR).** PRD Q5: `du` of `/data/db`, `/data/static_files`, `/data/rocksdb` and `df /data` at 0 h / 6 h / 24 h; RSS over the same windows; restart check. 0 h RSS is the planner-measured 289–304 MB band (not reproduced here). Do not invent disk numbers. Do not start Phase C on a guess about growth.

**Phase C preconditions (operator decides; this entry does not start Phase C).**

| Gate | Status |
|---|---|
| Header parity vs sequencer (≥20 sampled overlap blocks + 20 consecutive at head, pins including 473031/473032 and snapshot 811872/811875) | **met** |
| Receipt + logs parity vs live geth gateway (archive property) | **met** |
| Staging gateway allowlist + p95/error-rate | **met** |
| Sync lag ≤ 12 vs live safe, three samples ≥5 min apart | **met** |
| RSS + disk over ≥6 h (Q5) | **pending** |
| Restart check | **pending** |

**Not this decision.** Whether Phase C may start (operator). Q5 6 h/24 h / restart. ForteL2 D-0125 pid-name collision and ForteL2's copy of the null-receipt crash. Any Render env, plan, or disk change.

Next free R-id is **R-0017**.

## R-0017 — Task 7 Phase C executed: env repoint (not rename-swap); Q5 answered; 24 h rollback

*2026-09-11 · implements ForteL2 D-0128; supersedes R-0013's rename-swap clause only. Planner-verified 2026-09-11.*

Phase C executed 17:16–17:25Z as **two env edits** to `http://fortel2-replica-reth:10000`:

1. `fortel2-replica-rpc` `REPLICA_UPSTREAM` — verified: `web3_clientVersion` `reth/v2.3.0-9384bc5` through the public hostname, tip 856809, block-5 receipt served, `/healthz` 200, `eth_sendRawTransaction` → `-32601`.
2. settlementos `FORTEL2_SEPOLIA_READ_RPC_URL` — deploy live 17:21Z, operator confirmed the balances UI.

**The R-0013 rename-swap does not work on Render.** Private hostnames are the immutable service slug, not the display name. After renaming `fortel2-replica`→`fortel2-replica-geth` and `fortel2-replica-reth`→`fortel2-replica`, the public gateway still answered Geth 2.5 min later and the service records kept `url: fortel2-replica:10000` on the geth service. The renames were reverted because Blueprint sync matches by name (a sync in the renamed state would create two new empty-disk services — R-0008). Names now equal slugs: `fortel2-replica` = geth (`srv-d9fsgi3rjlhs73ceh6tg`, 50 GB, `./Dockerfile`), `fortel2-replica-reth` = reth (`srv-dagquc7qj5pc73fdnjsg`, 10 GB, `Dockerfile.reth`).

**Supersedes R-0013's rename-swap clause:** repoint consumers by env value; service names must equal slugs so the Blueprint keeps matching.

**Consumers (from deployed env):** viewer → public gateway; SettlementOS → private slug hostname (`http://fortel2-replica-reth:10000`); SettlementExplorer → `https://fortel2-sequencer-rpc.onrender.com` (never the replica); ChainBank → Sepolia L1 only.

**Q5:** `/data` 1.1 → 1.2 GB over 18.1 h (db 107→110 MB, `static_files` 900→935 MB, rocksdb 74→166 MB) ≈ 170 MB/day; 10 GB disk ≈ 7 weeks headroom → grow to ≈25 GB before 2026-10-20. RSS peak 724 MB / avg 451 MB / last 519 MB of 2 GiB (09-10 23:49Z → 09-11 16:59Z); CPU 5-min avg peak 9.8 %. Plan stays Standard (1c-2g). Geth replica for comparison: 800–1,009 MB RSS, CPU spikes to 100 %.

**Rollback for 24 h:** both env values back to `http://fortel2-replica:10000`. On 2026-09-12 after 17:25Z the operator suspends `fortel2-replica` (geth) and `fortel2-replica-reth-rpc` (staging gateway, `srv-dagr42tbedkc73c5mp80`); neither is deleted before Task 9.

**Not this decision.** Suspending or deleting any service (operator, 2026-09-12); the disk grow (operator, before 2026-10-20); ForteL2 docs (planner, PR #214); Task 8 (`fortel2-node`) and Task 9 (geth removal).

Next free R-id is **R-0022**.

## R-0019 — Task 9: the geth EL path is deleted from the repo and from Render; the interlock it removed was replaced with a broader one

*2026-09-14 · implements ForteL2 op-reth migration Task 9 (repo side). Planner-verified 2026-09-14 (PR #56, main `1b2624b`).*

**What went.** `Dockerfile` (59 lines), `entrypoint.sh` (406), `healthcheck.sh` (23), and the `fortel2-replica` service + `fortel2-replica-data` disk blocks in `render.yaml`. Then the operator deleted, by hand, the two suspended Render services: `fortel2-replica` (`srv-d9fsgi3rjlhs73ceh6tg`, geth pserv, **50 GB** disk `dsk-d9g1mmsm0tmc73degtrg`) and the staging gateway `fortel2-replica-reth-rpc` (`srv-dagr42tbedkc73c5mp80`). Both confirmed absent from the workspace afterwards. op-geth has not been the live EL since 2026-09-02; the services had been suspended since 2026-09-12 (ForteL2 D-0129).

**Verified after the deletions, not before:** public read `https://fortel2-replica-rpc.onrender.com` answers `web3_clientVersion = reth/v2.3.0-9384bc5`, tip 982723; SettlementOS `/api/networks` 200. Nothing depended on either deleted service.

**The interlock question was the whole risk.** `tests/test_render_yaml.py::test_live_dockerfile_is_main_geth_pin` existed to stop a merge starting reth on that 50 GB disk (R-0013). Deleting it is correct here because the disk went in the same change **and** because `autoDeploy` was already `off` on that service — the door it guarded was shut before the PR. What matters is that its intent was replaced, and it was, by a guard that covers more ground than the original: `test_no_op_geth_image_pin_in_active_paths`, `test_no_service_points_at_retired_root_dockerfile`, `test_retired_geth_files_are_absent`, and `test_render_yaml_service_set` (an exact service set, so a stray service added later is caught — the old test only asserted one named block was present).

**Planner mutation results, six of them, three beyond what the worker ran.** Re-adding a pserv at `./Dockerfile` → 2 tests red. An op-geth pin in `docker-compose.yml` → red. **An op-geth pin in `Dockerfile.reth`** — the file that builds the live service — → 2 tests red. **Resurrecting the deleted files** → 2 tests red. **`--l2.enginekind=geth`** → red, caught by the pin test despite its name saying "image pin". Compose `L1_RPC_KIND` drifting from `.env.example` → red, keyed off both files so either side failing is caught. Gate: 118 tests, 3 failures, 6 skipped against a 115/3/6 baseline; the three are the `test_snapshot_reth_state` pid guard tripping on the live Mac sequencer, unrelated and green in CI.

**Also in #56:** `docker-compose.yml` resolved `${L1_RPC_KIND:-quicknode}` while `.env.example` shipped `standard` — the mismatch #53 fixed in the template, surviving in a second place for any friend who writes their own `.env`. Now aligned and tested. `render.yaml`'s `fortel2-replica-reth-data` was declared 20 GB against a live 10 GB; set to match live on the reasoning that the Blueprint is never applied (D-0128), so the value is documentation and should not document a size that does not exist.

**Task 9's own precondition was NOT met, and this is recorded rather than glossed.** Its Instructions say to end the window only "after Mac + Render observation and **at least one friend clean sync**". No friend has synced; there are two candidates expected the week of 2026-09-21, one of whom already has a Render account. Task 8's `Clean-room deploy` verification is likewise unrun, because no host in the loop has Docker — not the worker's, not the planner's. The operator decided to proceed on the repo side and then delete the services. That is a legitimate operator call on a learning chain whose geth fallback had been suspended for two days and was growing staler by the hour, but it is a deviation from the written gate, not satisfaction of it.

**Reversibility, stated plainly because it is now asymmetric.** The deleted files are recoverable from git at `3ffd56f`. The Render service and its 50 GB disk are not: if next week's friend sync exposes a reth-path problem, rollback means a new disk and a full resync from genesis or a snapshot, not reattaching what was there. Nothing about the reth path changed in this PR — the edits to `Dockerfile.reth` and `entrypoint-reth.sh` were comment-only, verified by diff, with no pin, digest, `COPY`, or restore logic moved.

**Found in review and fixed in this entry's PR (#57):** `gateway/Dockerfile` defaulted `REPLICA_UPSTREAM` to `http://fortel2-replica:10000` — the host deleted with the geth pserv. It was dormant, because every deployed gateway sets that env var explicitly (which is why the post-deletion probe returned reth), but the default is exactly what a deploy falls back to if the variable is ever lost, and a dangling host there would have taken public read down with a DNS error rather than anything legible. It now names `fortel2-replica-reth`, and `test_gateway_default_upstream_matches_blueprint` keys the default off the Blueprint's own `REPLICA_UPSTREAM` values so the two cannot drift apart; reverting the default to the deleted host turns it red. The original scoping error was the planner's — the brief for #56 put `gateway/` off-limits, when that default was part of the geth surface being retired.

**Also corrected here, because the repo outlived the facts by about an hour:** `AGENTS.md` and `README.md` still told operators the two Render services were suspended and awaiting hand deletion (Codex P1 on #57), and `render.yaml` still declared the deleted staging gateway `fortel2-replica-reth-rpc` as a service to create. The gateway block is kept, relabelled as a **reference** rather than current state — it is the only in-repo record of how a gateway is configured, since the live `fortel2-replica-rpc` is dashboard-created and not in the Blueprint — and the Blueprint is never applied (D-0128), so it creates nothing. README's live-EL line also still said 10 GB.

**The disk follow-up is closed, ahead of its date.** In the same dashboard session the operator resized `fortel2-replica-reth`'s disk (`dsk-dagqucfqj5pc73fdnkbg`, same id — resized, not replaced) from **10 GB to 50 GB**. R-0017 asked for ≈25 GB before **2026-10-20**; Render offers fixed sizes and 25 is not one, so 50 is the next step up. At the Q5 growth rate of ≈170 MB/day that is years of headroom rather than weeks, and the dated follow-up no longer needs tracking. Render disks cannot be shrunk, so the trade is a permanently larger disk line on the bill for never revisiting this. `render.yaml` is corrected to 50 in this entry's PR — it had drifted the moment the resize landed, hours after #56 set it to match a live 10 GB.

**Not this decision.** Growing or costing the reth disk; the `gateway/Dockerfile` default; ForteL2-side PRD and AGENTS updates (planner); friend onboarding instructions for the Render path (planner, next); recruiting.


## R-0018 — Friend path hardened: compose publishes loopback only, and the chain artifacts are published with hashes

*2026-09-14 · prepares ForteL2 op-reth migration Task 8. Planner-verified 2026-09-14 (PR #53, main `2f652bb`).*

**Task 8 does not need a new repo.** The ForteL2 PRD proposed extracting a thin `fortel2-node` for friends. That was reconciled against reality and dropped: `docker compose up -d` in this repo **is** the friend node — exactly one `op-reth --full` plus one `op-node` verifier, committed genesis/rollup, generated JWT, with the operator services behind the opt-in `render` profile or in `render.yaml`. Both repos are already public, so a third repo hides nothing from anyone; what it would add is a third copy of `config/genesis.json` / `config/rollup.json` to drift, plus its own CI, decisions log and review load. ForteL2 `tasks/prd-l2-learning-chain.md:499` had already settled in August that friends use "stock `fortel2-replica` compose either way"; the Task 8 text predates that and was never reconciled with it. Task 8 is therefore hardening this path, not extracting one.

**The live defect was the publish address.** `docker-compose.yml` published `"9545:8545"` and `"9547:9545"` with no host address, so Docker bound every interface — while `RUNNING.md:3` invites exactly the setup where that bites ("a laptop or **VPS**") and `:7` states plainly that local compose publishes raw op-reth / op-node with no method filter and no allowlist. A friend following the runbook on a VPS exposed an unauthenticated L2 JSON-RPC to the internet. This is the operator's own loopback policy (ForteL2 D-0045 / D-0047) being violated by the friend path, in a runbook already being handed out.

**Landed (#53).** Host publishes are `127.0.0.1:9545` and `127.0.0.1:9547`; the in-container `--http.addr` / `--authrpc.addr` / `--rpc.addr` stay `0.0.0.0`, which is required for op-node to reach op-reth on the compose network. `.env.example` sets `L1_RPC_KIND=standard` to match the PublicNode `L1_RPC_URL` it ships (the pair had said `quicknode`), keeping the existing note that PublicNode is smoke-test-only and can stall derivation. README gains a **Chain identity** table publishing `l2_chain_id` 852, `genesis.l2.hash`, `genesis.l1`, and the sha256 of both config files, with RUNNING.md telling a friend to verify their clone against it before starting. RUNNING.md also states what a healthy node looks like — origin advancing, L2 head advancing, tracking the public gateway — so "running" and "stalled" are now distinguishable without asking the operator.

**Planner verification, independent of the worker's report.** Hashes recomputed from the branch: `genesis.json` `f4f91c1a…61ac1`, `rollup.json` `e8bc0be9…c3c69`, both matching the published table; `852` → `0x354`. Gate in an isolated clone: **113 tests, 3 failures, 6 skipped** against a 104/3/6 baseline — the three are `test_snapshot_reth_state` asserting `an 'op-reth node' process is alive`, the pid guard tripping because the live sequencer runs on this Mac, and they pass in CI. Four mutations each produced **exactly one** failure, on four different tests, and crucially the loopback test and the in-container-address test fail **independently** — a suite where one change reddens both would not distinguish "published wide" from "container bind broken", which are the two failure modes here. Three further probes confirmed the loopback assertion is a property and not a string match: a brand-new third service publishing `"9999:9999"`, an explicit `0.0.0.0:` host address, and the long-form `target:`/`published:` syntax were all caught.

**The VPS opt-in is documentation, deliberately not a knob.** A friend who wants non-loopback access edits the two `ports:` lines. An env variable or a second compose file would be a second way to be world-open, which is what this change exists to remove.

**Open, found during review and not fixed here:** `docker-compose.yml:68,72` still resolve `L1_RPC_KIND` as `${L1_RPC_KIND:-quicknode}`. A friend following the runbook (`cp .env.example .env`) gets `standard` and is fine; a friend who writes their own `.env` without that key gets the original mismatch back — the same defect in a second place. Correctly out of scope for #53 (the brief scoped that file to the `ports:` publish), and it needs its own change.

**Not verified:** `docker compose config` was not run — no docker binary on either the worker's or the planner's host, and CI does not run it either. The compose file parses under the repository's own compose parser, which the new tests exercise including the long form; that is a partial substitute, not a replacement. The bind has not been proven against a live host: doing so means `lsof` showing `127.0.0.1:9545` and `:9547`, a localhost `curl` succeeding, and a non-loopback client failing.

**Not this decision.** ForteL2 `replica/FRIENDS.md` still describes friends running `op-geth` against a 50 GB disk — it must describe the fixed state, so it is a follow-up PR in that repo and Task 8 is not done until it lands. Also out: Task 9 (geth service, 50 GB disk, `./Dockerfile`, the frozen Blueprint entry, and the `render.yaml` `sizeGB: 20` drift), the disk grow to ≈25 GB before **2026-10-20**, and recruiting friends, which is operator-owned and has no candidates — the engineering half of Task 8 stands on its own as proof that the published artifacts are sufficient to reconstruct chain 852 without operator access.



## R-0020 — Friends get a Render path of their own, and a parity check that treats its reference as untrusted

*2026-09-14 · completes the friend half of ForteL2 op-reth migration Task 8. Planner-verified 2026-09-15 (PR #58, main `31dd360`).*

**This record is late, and that is the first thing worth saying.** #58 merged on 2026-09-14 with no decision entry, while ForteL2 prose was already citing "#58 / R-0020" as though the record existed. For four days the repo pointed at a number that resolved to nothing. The append-only rule at the top of this file makes a missing entry cheap to fix and a renumbered one expensive, so the citation was correct and the file was wrong. Written here from the merged diff and an independent re-run, not from the worker's report.

**The gap it closed.** R-0018 hardened the friend path for a laptop or VPS and published the chain artifacts with hashes, so a friend could reconstruct chain 852 without operator access. But `RUNNING.md` described exactly one deployment shape — `docker compose` on a machine you own — and one of the two candidate friends already has a Render account and no interest in running a laptop overnight. The choice was to tell that friend "not supported" or to write the path down. It is written down.

**Private Service, not Web Service, and the reasoning is R-0018's.** A Render Web Service publishes a public URL, and this image answers JSON-RPC with no method filter and no allowlist — the same unauthenticated-L2-RPC exposure that R-0018 removed from the compose publish, reintroduced at a different layer. A Private Service is reachable only from Dashboard Shell, logs, and the friend's own services, which makes it the Render equivalent of the loopback publish. `RUNNING.md` states plainly that the operator's public hostname is a diskless gateway in front of a Private Service and that the gateway is not this path, because the obvious friend mistake is to copy what the operator visibly runs.

**The disk number is 10 GB and it is reasoned, not copied.** D-0122 sizes `--full` state at ≈1–2 GB. Render offers fixed steps — 1, 10, 20, 50 (25 is not offered, R-0019) — so 1 GB is below the state and 10 GB is the next one that fits. The 20 and 50 GB figures in this repo are **archive** sizings and must not be reached for here. The same trap applies to growth: R-0017 Q5's ≈170 MB/day is an archive rate, `--full` growth after catch-up has never been measured, and `RUNNING.md` says so rather than quietly reusing the number. `RETH_ARCHIVE` stays unset, with the irreversibility stated where a friend will read it — a pruned `--full` datadir cannot be un-pruned.

**The parity check's whole design is one sentence: the reference is a comparator, not the chain.** A friend whose node disagrees with the operator's endpoint must not conclude their node is wrong, because the interesting case for a learning chain is the one where the operator's node is wrong. So a mismatch prints `DIVERGENCE: you and this reference disagree` and exits non-zero without issuing a verdict; the script is read-only, never writes the reference into a datadir, never feeds it into derivation, and never mentions `debug_setHead`. Ambiguity fails closed with a **named** cause rather than passing, and the exit codes are distinct so a caller can tell the cases apart: **2** unreachable, **3** null / malformed / no overlapping heights, **4** chain-id mismatch, **5** divergence. Names come in symmetric pairs — `REFERENCE_UNREACHABLE` / `REFERENCE_NULL` / `REFERENCE_CHAIN_ID` and the `NODE_*` equivalents when the subject is the problem — so a friend can tell "the comparator is broken" from "my node is broken" without reading the source. Verified in `scripts/check_friend_parity.py`: no branch reaching an unreachable, null, or wrong-chain reference can exit 0.

**Field drift was designed out rather than documented against.** `scripts/parity_compare.py` holds `FIELDS` (`number`, `hash`, `parentHash`, `stateRoot`, `receiptsRoot`, `txCount`) as the single definition, and the friend script and the operator script both compare on it. `tests/test_friend_render.py:438` regexes the `FIELDS = [...]` list out of `scripts/verify-reth-parity.sh` and asserts equality with `parity_compare.FIELDS`, so the two cannot drift apart silently. `verify-reth-parity.sh` itself changed by two comment lines only — its defaults and its receipt path stay operator-only, and the friend script is deliberately not a mode of it.

**Planner gate, re-run independently 2026-09-15 on `main` `31dd360`:** `python3 -m unittest discover -s tests` → **141 tests, 3 failures, 6 skipped**. The three failures are `test_snapshot_reth_state` asserting no `op-reth node` process is alive; they trip because the live Mac sequencer is running on this host, they are the same three R-0018 and R-0019 recorded, and they are green in CI.

**Two gaps left open, and the first one is the planner's error.** The brief for #58 put `Dockerfile.reth` off-limits, so `check-friend-parity.sh` is not baked into the image. A friend on Render therefore has to hand-copy three files — `check-friend-parity.sh`, `check_friend_parity.py`, `parity_compare.py` — into one directory in a Dashboard Shell before they can run the check, which is exactly the kind of step that does not survive contact with a real friend. The scoping was wrong: the image is part of the friend path this PR existed to build. Second, `RUNNING.md` §On Render warns that PublicNode is smoke-test only and cites D-0105, which is the **correctness** finding (receipts). It does not carry D-0136's **throughput** measurement — 0.35 L1 blocks/min against Sepolia's ~5, which means a friend on a free endpoint never recovers from their first restart. Both are follow-ups, both are friend-facing, and both should land before the week of 2026-09-21.

**One tension recorded rather than resolved.** `REFERENCE_RPC` defaults to `https://fortel2-replica-rpc.onrender.com` — the operator's own endpoint — in a script whose entire argument is that the reference is not authoritative. That is a convenience default doing the opposite of what the prose teaches, and the mitigation is wording and exit codes rather than mechanism. It was accepted because a check nobody runs teaches nothing, and a friend who must find a second RPC before the first command works will not run it. Revisit if a friend ever reports treating a divergence as their own fault.

**Not this decision.** Baking the parity script into `Dockerfile.reth`; the D-0136 throughput warning; ForteL2 `replica/FRIENDS.md`, which still describes friends running `op-geth` (R-0018 left it open and it is still open); recruiting friends, which is operator-owned; and Task 8's `Clean-room deploy` verification, which remains unrun because no host in the loop has Docker — a friend on a laptop is the cheapest way to close it, and a friend clean sync is also what retroactively satisfies the gate R-0019 recorded as skipped.

Next free R-id is **R-0022**.

## R-0021 — Glamsterdam: Render replica op-node moves to v1.19.8; the /data archive stays

*2026-10-06 · replica half of ForteL2 D-0147. The sequencer half already shipped (ForteL2 #251).*

Sepolia activated Glamsterdam at L1 block **11856337** (13:53:36 UTC). Headers from that block carry `blockAccessListHash` (EIP-7928) and `slotNumber` (EIP-7843). op-node v1.19.2 cannot hash them, so every new L1 head looks like a reorg, L1 origin lookups return not found, and derivation freezes at L1 11856336. The ForteL2 sequencer froze at unsafe 1930794 and recovered on op-node v1.19.8 commit `9f76a9d2`. This replica was still the R-0013 digest and froze at the same tip (safe head 1930755).

**Image pin (immutable digest), re-fetched 2026-10-06 from `us-docker.pkg.dev` with no credentials (HTTP 200).** Index `op-node:v1.19.8` is `sha256:adc6578b8b3c1cd065405c17bf593008ad21c3fc91cef6db72d370344432ba11`. The index contains linux/amd64 (`sha256:b30884be252f97b40071fdb5a893e943ab2a9f4bce72a1c7df13a4b7bc4ed3be`) and linux/arm64. `Dockerfile.reth` and `docker-compose.yml` pin that index digest. op-reth stays `v2.3.3` / `Reth Version: 2.3.0-dev` commit `9384bc53d8c0c77e59cac83fdaaf3b372c6d2216`, and its entrypoint assertion is unchanged.

**What `--version` prints.** Image config labels have no `org.opencontainers.image.version` or `revision`. The linux/amd64 layer was unpacked and `/usr/local/bin/op-node` (static ELF) was executed: stdout is exactly `op-node version v1.19.8-9f76a9d2-1790167011`. `entrypoint-reth.sh` fails closed unless that text contains `v1.19.8` with a non-digit after it (or at end of text) — `v1.19.80` does not pass — and contains commit `9f76a9d2`. The boot log line, printed next to op-node start, is `op-node pin ok: v1.19.8 commit 9f76a9d2`. Every flag this entrypoint already passes is still accepted by that binary's `--help`. No new flag was added.

**Deploy.** Resume from the existing `/data` archive. No datadir wipe, no `debug_setHead`, no Blueprint re-apply, no service rename. `L1_RPC_URL`, `L1_RPC_KIND`, and `L1_RPC_FORCE=metered` stay as they are (D-0124, D-0136).

The R-0013 op-node digest line is SUPERSEDED by this entry. The op-reth line of R-0013 stands.

Next free R-id is **R-0022**.

## R-0022 — op-reth v2.5.0 for the replica is PARKED

*2026-10-06 · replica half of ForteL2 D-0149. The sequencer half already shipped (ForteL2 #253, `5e484fd`). This entry does not move the replica image.*

**Image that was measured, and not adopted.** Re-fetched 2026-10-06 from `us-docker.pkg.dev` with no credentials (HTTP 200). Index `op-reth:v2.5.0` is `sha256:6a19f905d87a363eae26a7a79f7e08f95036f20589d239a2aeccd104530e7692`. linux/amd64 manifest is `sha256:e9fecc5cd200f157eb36e1f2df0559cd05f9c74c96512400a441ec473fdcf145`. One layer, `sha256:76a0c3350d392c3e1f6d8a6d4640a6bebbcff7ca25b5f93a55ae8c69f4214054`. The tag is an apko/melange build (`author: github.com/chainguard-dev/apko`), not the docker-bake recipe. `images/nexus/op-reth:v2.5.0` is manifest-unknown. The release notes name `images/op-reth:v2.5.0`, which is this apko image. `Dockerfile.reth` and `docker-compose.yml` stay on the R-0013 op-reth pin (`v2.3.3`).

**Why it is parked.** The linux/amd64 binary needs glibc 2.44. This repo's runtime is `ubuntu:24.04` (glibc 2.39). On the GitHub `ubuntu-latest` runner the loader failed. Verbatim stderr, run https://github.com/StephenForte/fortel2-replica/actions/runs/37557555586 :

```
/tmp/op-reth-pin-tq4r7i6k/bin/op-reth: /lib/x86_64-linux-gnu/libm.so.6: version `GLIBC_2.44' not found (required by /tmp/op-reth-pin-tq4r7i6k/bin/op-reth)
```

Exit 1 from the dynamic linker; the checker returned 3 and did not change the matcher. Changing the runtime base, or building op-reth from source, is not worth it for this bump. The replica's exposure to the two v2.5.0 advisories is negligible: rustls is TLS, and op-reth here serves plain HTTP behind the gateway; imbl is in the txpool, and the replica has gossip disabled and rejects writes. The sequencer, which benefits, already runs v2.5.0 (ForteL2 D-0149), and post-swap hashes matched the replica.

**What would unblock it.** A runtime with glibc ≥ 2.44, likely Wolfi, or a source build. Take that at the next forced upgrade (for example a hardfork), not as a standalone bump.

**CI gate.** `scripts/op-reth-pin-check.py` is the matcher `entrypoint-reth.sh` calls at boot (line 640, before `restore_reth_snapshot` at line 884 and `op-reth node` at line 915) and the job `.github/workflows/tests.yml` runs on every pull request. The job reads the op-reth digest from `Dockerfile.reth` only, fetches that image with curl, checks every blob sha256, runs `op-reth --version` on the Ubuntu runner, and applies this same checker. That catches this class of failure before Render: 51baa39 (bookworm's glibc too old for the v2.3.3 binary) and now GLIBC_2.44 (v2.5.0 on Ubuntu 24.04). Executed on GitHub ubuntu runner, run https://github.com/StephenForte/fortel2-replica/actions/runs/37559055838 , the v2.3.3 binary printed these whole lines (plus build timestamp, features, and profile):

```
Reth Version: 2.3.0-dev
Commit SHA: 9384bc53d8c0c77e59cac83fdaaf3b372c6d2216
```

The matcher requires those two lines exactly. A bare tag, `2.3.0-dev` followed by extra characters, a wrong commit, and the Mac v2.5.0 lines (`op-reth Version: 2.5.0`) all fail. The old substring check also accepts this executed output, so boot on the current image is unchanged.

R-0013's op-reth line stands. Next free R-id is **R-0023**.

## R-0023 — replica op-reth v2.6.0 on the Wolfi base

*2026-10-07 · lifts the R-0022 park. The runtime is now the pinned `op-reth:v2.6.0` image, which is Wolfi and already has glibc 2.44. v2.5.0 is not what this deploys.*

**Digests, re-fetched 2026-10-07 from `us-docker.pkg.dev` (HTTP 200) and resolved again by the image build.** Index `op-reth:v2.6.0` is `sha256:0bf70098c274127ecdf8bfb95851d646deb12622ab8319379b630434dcc61d6c`. linux/amd64 manifest is `sha256:a072764c2dfaacd52126f3d3c70b34ba65f793e55d13bf4b96830f83992439c9`. One layer, `sha256:39707d5d31163436fe20e7f7dea56999d9f42ff57f26344d620508bd1a3d4067`. `Dockerfile.reth` and `docker-compose.yml` pin that index digest. The final stage is `FROM reth`, so the digest stays the only copy. op-node stays the R-0021 pin (`v1.19.8`).

**What `--version` printed, and where.** GitHub Actions run https://github.com/StephenForte/fortel2-replica/actions/runs/37660829377 , job `Build op-reth image and boot-smoke`, 2026-10-07T17:40:25Z. The command was `op-reth --version` inside the built `linux/amd64` image, after apk, not on the Ubuntu host. Verbatim:

```
op-reth Version: 2.6.0
Commit SHA: da6d3252491754837a778061db0cc47236ec13c6
Build Timestamp: 1790802614
Build Features: unknown
Build Profile: maxperf
```

The matcher requires the first two lines exactly. The v2.3.3 lines (`Reth Version: 2.3.0-dev` / `Commit SHA: 9384bc53d8c0c77e59cac83fdaaf3b372c6d2216`), the Mac v2.5.0 lines (`op-reth Version: 2.5.0`), a trailing character, and a bare tag all fail. The same run is the red CI job: the image built, `id fortel2` was `uid=10001(fortel2) gid=10001(fortel2)`, the command inventory passed, and the pin check then failed because the checker still required the v2.3.3 lines. That red is the one that counts. Three earlier runs failed in `apk` while the local op-reth package purge deleted the binary (https://github.com/StephenForte/fortel2-replica/actions/runs/37659513708 , https://github.com/StephenForte/fortel2-replica/actions/runs/37660047861 , https://github.com/StephenForte/fortel2-replica/actions/runs/37660446848); those are build bugs, not the pin-mismatch red.

**Green run.** https://github.com/StephenForte/fortel2-replica/actions/runs/37661710168 . The copied checker printed `op-reth pin ok: op-reth Version: 2.6.0 / Commit SHA: da6d3252491754837a778061db0cc47236ec13c6`. `op-node --version` printed `op-node version v1.19.8-9f76a9d2-1790167011`. The unit job ran 160 tests, OK. The boot smoke, scratch `/data`, `L1_RPC_URL=https://example.invalid`, reached pin-ok, `genesis/rollup hash-check ok chain=852`, `Initializing op-reth datadir`, and `Starting op-reth` `version=2.6.0 (da6d3252)`. It then stopped, exit 1, because op-node gave up after 10 dials: `failed to dial L1 address (https://example.invalid)`. The last line was `Wrote network peers to file peers_file="/data/known-peers.json"`. That job accepted any exit after the startup lines. The follow-up fails the job unless the exit is the 240s timeout or that exact placeholder-L1 line.

**Base image overrides.** The Wolfi config sets `User` `0`, `Entrypoint` `["/usr/local/bin/op-reth"]`, `Cmd` null. `Dockerfile.reth` sets `USER fortel2`, `ENTRYPOINT ["/entrypoint.sh"]`, and `CMD []`. `HEALTHCHECK`, `VOLUME /data`, `EXPOSE 8545`, and the existing `ENV` block are unchanged. The base `SSL_CERT_FILE` stays.

**apk, pinned `pkg=version`, from that same build (85 MiB, 56 packages).** Direct pins: `curl=8.22.0-r4`, `libcurl-openssl4=8.22.0-r4`, `gnutar=1.35-r12`, `gnutar-rmt=1.35-r12`, `openssl-4.0=4.0.3-r4` (already in the base, so the transaction did not reinstall it; `apk info -e openssl-4.0` still listed it), `python-3.13-base=3.13.16_git20261002-r2`, `python3-as-3.13=0.1.0-r5`, `tzdata=2026e-r0`, `zstd=1.5.7-r10`. `gnutar` is required because busybox tar has no `--zstd`. Repositories are rewritten to `https://packages.wolfi.dev/os` only. apk purges the local `op-reth` package and removes `/usr/local/bin`; the binary is copied to `/opt/fortel2` first and put back after. Transitive packages that apk resolved, not pinned: `krb5-conf=1.0-r10`, `libcom_err=1.47.4-r2`, `keyutils-libs=1.6.3-r40`, `libverto=0.3.2-r8`, `krb5-libs=1.22.2-r5`, `libunistring=1.4.2-r3`, `libidn2=2.3.8-r9`, `libcrypto3=3.6.5-r1`, `gdbm=1.26-r6`, `ncurses-terminfo-base=6.6.20260926-r0`, `ncurses=6.6.20260926-r0`, `readline=8.3-r3`, `sqlite-libs=3.53.4-r2`, `heimdal-libs=7.8.0-r52`, `cyrus-sasl-heimdal-libs=2.1.28-r58`, `libssl3=3.6.5-r1`, `libldap=2.6.10-r5`, `libnghttp2-14=1.70.0-r5`, `nghttp3=1.18.0-r1`, `ngtcp2=1.25.0-r5`, `libpsl=0.23.3-r1`, `py3-pip-wheel=26.2.1-r2`, `libbz2-1=1.0.8-r24`, `libexpat1=2.9.0-r0`, `libffi=3.8.0-r1`, `xz=5.8.4-r0`, `mpdecimal=4.0.1-r4`, `libuuid=2.42.4-r0`. Those can drift between this CI build and a later Render build.

**uid.** `addgroup -g 10001` and `adduser -u 10001`. The live `/data` disk is owned by 10001. The inventory step printed `uid=10001(fortel2) gid=10001(fortel2) groups=10001(fortel2)`.

**Boot path.** The heredoc copy of the checker is gone. The image `COPY`s `scripts/op-reth-pin-check.py` to `/op-reth-pin-check.py`. `entrypoint-reth.sh` calls that file (lines 243–265) and exits 1 with `No heredoc fallback.` if it is missing. That is before `mkdir` of the datadir (line 335), before `restore_reth_snapshot` (line 507), and before `op-reth init` / `op-reth node`. The op-node pin check is lines 267–289; its pin-ok line is printed at line 698, next to op-node start. No busybox-flag edit was required in the entrypoint or the healthcheck: GNU tar supplies `--zstd`, and the inventory confirmed `tar --help` contains `--zstd`, `openssl rand` works, and `zoneinfo` has `America/Los_Angeles`.

**Canary, before any live change.** The operator created private service `fortel2-replica-canary` (`srv-db39ni6k1f9s738u906g`) in the dashboard, branch `chore/op-reth-v2.6.0-wolfi`, commit `2bf9648`, `Dockerfile.reth`. Its disk is a new 10 GB disk `dsk-db39ni6k1f9s738u90gg`, mounted at `/var/data`. The live disk `dsk-dagqucfqj5pc73fdnkbg` was not attached. The plan came up Starter (`0.5c-512mb`), and auto-deploy is on. The entrypoint stores the chain at `/data`, so the attached disk did not hold the snapshot. Render build `dep-db39niek1f9s738u91eg` fetched `https://packages.wolfi.dev/os/x86_64/APKINDEX.tar.gz` and finished `OK: 85 MiB in 56 packages`. Boot logged `op-reth pin ok: op-reth Version: 2.6.0 / Commit SHA: da6d3252491754837a778061db0cc47236ec13c6`, `op-node pin ok: v1.19.8 commit 9f76a9d2`, `snapshot: restore ok sha256=830d78f62526551d351c65d310c38c80972bffde7ffc0eb9be2cd546cf9c8027`, and `pruning_mode="archive"`. At 2026-10-07T19:23:45Z op-node was deriving (L2 unsafe 811875, advancing L1 origins). A loopback `eth_getBlockByNumber` of `0xc6360` on the canary returned hash `0x5af991c94b1f83fb50cd561eb8facc72f1d2b1e754edb2fc074a7a2fc23c8ada`. Memory at 19:25Z was about 174 MB of the 512 MB limit. QuickNode endpoint L2_Render showed 16,740 credits and 790 requests from 19:21Z to 19:28Z, shared with the live replica on that same endpoint. The operator suspended the canary at 2026-10-07T19:29:08Z (`suspended` by `user`). The service and disk remain; the operator will delete both after this PR merges. Live `fortel2-replica-reth` was still `not_suspended` on `main`, disk `dsk-dagqucfqj5pc73fdnkbg` at `/data`, last update 2026-10-07T02:02:56Z.

**Live plan.** Auto-deploy stays off (R-0022). After the canary evidence is in this entry, the operator merges and clicks Manual Deploy on `fortel2-replica-reth`. Same `/data`. No wipe, no `debug_setHead`, no Blueprint re-apply, no service rename (D-0128). `L1_RPC_FORCE=metered` stays (D-0136). Boot should log pin-ok, skip restore because `db/` exists, and log `pruning_mode="archive"`.

**Rollback.** Revert this PR, then Manual Deploy. That returns the Ubuntu `v2.3.3` image on the same `/data`. ForteL2 D-0150 records REPLICA-ROLLBACK-SAFE: v2.3.3 reopened a datadir v2.6.0 had opened.

R-0022's park is lifted. Next free R-id is **R-0024**.

## R-0024 — Snapshot metadata records the executed op-reth pin

*2026-10-07 · corrects the capture metadata in R-0014. The pin strings stay in `scripts/op-reth-pin-check.py` (R-0023). ForteL2 D-0152.*

`scripts/snapshot-reth-state.sh` hard-coded `reth_pin_version` `2.3.0-dev` and `reth_pin_commit` `9384bc53d8c0c77e59cac83fdaaf3b372c6d2216`. The Mac sequencer and the replica both run the R-0023 binary, whose `--version` text contains these whole lines:

```
op-reth Version: 2.6.0
Commit SHA: da6d3252491754837a778061db0cc47236ec13c6
```

A capture still ran, and the JSON named the old pin. Restore (`RETH_SNAPSHOT_URL` / `RETH_SNAPSHOT_SHA256` in `entrypoint-reth.sh`) checks only the archive SHA-256. The JSON is for humans and friends. Mislabeled metadata does not break a restore.

**What the script does now.** `--op-reth-bin PATH` is required. The script runs `PATH --version` and reads the expected whole lines by importing `VERSION_LINE` and `COMMIT_LINE` from `scripts/op-reth-pin-check.py`. It does not keep a second copy of those strings. If that file is missing, the import fails, or either line is missing or empty, the script exits before writing an archive. An empty expected line would match every binary. If the binary is missing, not executable, or its output does not contain both lines, it exits the same way. `--allow-pin-mismatch` is the opt-in: the archive is still written, `reth_pin_match` is false, and the script prints a WARN.

**Metadata.** The JSON no longer has `reth_pin_version` or `reth_pin_commit`. It records `reth_expected_version_line`, `reth_expected_commit_line`, `reth_version_text` (the `--version` output verbatim), `reth_pin_match`, and `op_reth_bin` (the path given).

**Unchanged.** The running-op-reth refusal, the `db/` + `static_files/` + `rocksdb/` allow-list, the 2 GiB asset warning, and the SHA-256 manifest. Restore behaviour is unchanged.

## R-0025 — The ETH bridge is a static TypeScript app inside the gateway image

*2026-10-08 · plan: `docs/2026-10-08-bridge-plan.md` · source PRD: "ForteL2 ETH Bridge in the Replica Gateway" (2026-10-08, operator-held)*

`/bridge` is a Sepolia → ForteL2 (852) native-ETH deposit page. The user's MetaMask signs `OptimismPortal.depositTransaction` on Sepolia. The page tracks the deposit with public reads. No server API, no database, no secret, no new Render service.

**Shape.**
- Source lives in `gateway/bridge/` (TypeScript, ethers v6 pinned exactly, esbuild, vitest + happy-dom, `package-lock.json` committed). `npm ci && npm run build` writes `gateway/bridge/dist/index.html` and `gateway/bridge/dist/assets/<name>-<hash>.{js,css}`. Asset URLs in the built HTML are absolute: `/bridge/assets/...`. The page is served at `/bridge`, without a trailing slash, so relative URLs would resolve to `/assets/` and fall through to the RPC proxy.
- `gateway/Dockerfile` gets a pinned Node build stage (exact tag plus digest). The runtime stays `nginxinc/nginx-unprivileged:1.30.4-alpine` with no Node, no volume, and no new env var. The build context stays `gateway/`.
- `gateway/bridge/bridge-config.json` is committed and generated from `config/rollup.json` by `scripts/gen-bridge-config.py`. `config/` is outside the gateway build context, so the file has to be committed. `tests/test_bridge_config.py` fails if the two disagree. `configVersion` is `852-sepolia-2026-10-08.1`. Bump it only with a chain reset or a contract change.
- nginx adds exact locations before `location /`: `= /bridge`, `= /bridge/` (301 to `/bridge`), `^~ /bridge/assets/` (files only; a missing file is 404 and never proxied), and `= /bridge-config.json`. These are GET/HEAD only. `POST /`, `/status`, and `/healthz` behave as before. CORS stays owned by the method filter.
- `/bridge` CSP: `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self' https://fortel2-sequencer-rpc.onrender.com https://sepolia.gateway.tenderly.co; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`. No inline script, no eval. The `/status` CSP is not changed.
- Browser journal: `localStorage` key `fortel2-bridge:v1:<l1ChainId>:<l2ChainId>:<l2GenesisHash>:<account lowercased>`, records `schemaVersion: 1`. A stored record is a hint. A success is shown only after the tracker re-reads the chain.

**Why spec-driven, not a port.** The PRD says to port the lab files (`site/lib/bridge-protocol.ts`, `funding.ts`, `bridge.ts`, `bridge-client.tsx`). On 2026-10-08 the planner could not find them on the operator's Mac (Spotlight) or in any StephenForte GitHub repo. Workers implement from the PRD and this entry. The derivation was falsified independently instead. The fixture L1 tx `0x57b64e5b…8fa3` was read from Tenderly: receipt status 1, `to` = DelegationManager `0xdb9b1e94…7db3`, Portal `TransactionDeposited` at block log index `0x4f`, block hash `0xa43b7375…a857`. Recomputing `sourceHash` and the 0x7e RLP hash with ethers v6 gave `0xe020a2de…4712` and L2 `0x6229a074…53b9`. The sequencer returned that tx with the same `sourceHash`, mint = value = `0x71afd498d0000` (0.002 ETH), gas `0x186a0`, input `0x`. The replica receipt was status 1 in block `0xb1cb4fbb…7b9f`, the same block as the sequencer. Actual L1 fee: `0x3154f × 0xa7068d47` = 0.000566225880050665 ETH, which matches the PRD. If the operator later supplies the lab code, it is reference only. This entry and the fixtures win.

**CORS, checked 2026-10-08** from origin `https://fortel2-replica-rpc.onrender.com`: Tenderly Sepolia and the sequencer door both answered preflight `204` with `access-control-allow-origin: *`. A real-browser check on the deployed origin is still a release gate (R-0026).

**Not changed.** Execution node, chain config, sequencer, Render service names and env, `render.yaml`, the write-method filter. Deploy only `fortel2-replica-rpc`. Rollback is to redeploy the previous gateway commit.

R-0026 records the bridge release-gate evidence.

---

## R-0026 — Bridge release gate G passed on Brave: a live MetaMask deposit on the deployed /bridge

*2026-10-09 · closes R-0025 and plan task G (`docs/2026-10-08-bridge-plan.md`). The gateway serves `bridge-fcfeeaeb.js` (B6 #76 plus B5-fix #79).*

**What shipped.** `https://fortel2-replica-rpc.onrender.com/bridge` is live on Sepolia testnet. B1 through B6 are merged as #68, #69, #72, #73, #74 and #76, and B5-fix is #79. Only the diskless gateway `fortel2-replica-rpc` was redeployed. No execution node, chain config, disk, service name or `render.yaml` changed.

**The defect found in the live test (fixed before this deposit).** On 2026-10-09 the first real-MetaMask Review on the deployed page stopped with "eth_maxPriorityFeePerGas unavailable". In the operator's console, MetaMask `inpage.js` returned `{code: -32601, message: 'The method "eth_maxPriorityFeePerGas" does not exist / is not available.'}`. The page failed closed and no ETH moved. Unit tests and the planner's browser probe had missed it because their mock wallets answered that method. B5-fix (#79) now reads the priority fee from wallet `eth_maxPriorityFeePerGas`, then wallet `eth_feeHistory` (median of the five p50 rewards), then the public L1 client. There is no constant fallback, and the source is shown in the review.

**Live deposit (the operator approved it in MetaMask, Brave desktop).** The planner checked every value below from chain reads on 2026-10-09, independently of the page.
- **L1** `0xcb0fe0be311df7066850dfa1b22dd31df59fad1d993517a9d50996469a140a09`, Sepolia block 11878324 (`0x347e039f…5475`), timestamp 2026-10-09T15:44:00Z, status 1, from `0xb849…d019`, nonce 4.
- **Call.** A direct Portal call (not the EIP-7702 wrapper): `to` = OptimismPortal `0xf8c7…3b54e`, selector `0xe9e05c42`, `depositTransaction(0xb849…D019, 5000000000000000, 100000, false, 0x)`, tx `value` `0x11c37937e08000` (0.005 ETH).
- **Gas and fees signed.** Gas limit `0x7a120` (500,000), the quoted floor. maxFeePerGas 1,000,000,015 and maxPriorityFeePerGas 999,999,985. That equals 2 × baseFee 15 + priority, so MetaMask signed the page's fee fields unchanged. A priority of ~1 gwei matches the live `eth_feeHistory` p50 (`0x3b9ac9f0`); MetaMask returns -32601 for `eth_maxPriorityFeePerGas`, and the public client's value that day was ~0.001 gwei. So the source was almost certainly wallet fee history. That is an inference from the value, not a screen reading.
- **Actual L1 fee.** gasUsed 128,891 × effectiveGasPrice 1,000,000,000 = **128,891,000,000,000 wei (0.000128891 ETH)**. The journal shows the same `actualL1FeeWei`, separately from the 0.005 ETH principal.
- **Receipt logs.** Two logs: an ETH-transfer `Transfer` from `0xff…fe` at block logIndex `0x5c`, then the Portal `TransactionDeposited` at `0x5d`. Recomputing with logIndex `0x5d` gives sourceHash `0xcc987884…0313` and **L2 `0x3b3489fbf3a6558c8d15a86ca3c735616aec905e1e7ae85d27b9cf144a8a6375`**. Those match the nodes, which they would not with the log's array position (1). That is the R-0025 / B1 "block-global logIndex" rule holding on real data.
- **L2.** Sequencer and replica both return type `0x7e`, the same sourceHash, from = to = `0xb849…d019`, mint = value = 0.005 ETH, gas 100000, input `0x`, receipt status 1, gasUsed 21000, in the same block `0x638d1c37…2e92` (2063703), timestamp 2026-10-09T15:44:54Z: 54 s after the L1 block by chain timestamps.
- **Browser-observed timings** (journal export, not consensus time): review→approve 9.0 s; approve→L1 included 13.0 s; →L2 received 64.3 s; →**Confirmed by replica 195.1 s**. The page's own tracker reached `replica-confirmed` (`replicaObservedAt` set).

**Second deposit, same session.** L1 `0x67dfd09f…7f04` (0.002 ETH, nonce 5, direct Portal call, gas 500,000, fee 129,047,000,000,000 wei) succeeded. Its L2 `0xe5091a42…c76a` had status 1 on the sequencer. Two minutes after approval the replica was 172 blocks behind the sequencer head (normal lag), and the export showed `l2-pending`.

**Deployed smoke, 2026-10-09.** `/healthz` 200. `/status` 200 and links `/bridge`. `/bridge` 200 with the exact R-0025 CSP. `/bridge/` → 301 `Location: /bridge`. The hashed JS returns 200 `application/javascript`, and a missing asset 404. `/bridge-config.json` is byte-identical to `main`. RPC `eth_chainId` returns `0x354`. `eth_sendRawTransaction` returns `-32601 method not allowed`. Real-browser CSP/CORS on the deployed origin: the operator's Brave session loaded the config, ran verifyConfig against Tenderly, the sequencer and the replica, quoted, submitted, and tracked to replica confirmation. Every one of those connect-src origins was exercised under the deployed CSP.

**Gaps, stated plainly.** MetaMask sent both deposits directly, so the EIP-7702 `redeemDelegations` wrapper path is covered only by the 2026-10-08 regression fixture (`0x57b6…8fa3`) and unit tests, not by a live deposit in this release. Desktop Chrome was not run live; only Brave was. Mobile is out of scope (PRD).

**Gate revision (operator decision, 2026-10-09).** The plan defined G as a hand check in Brave **and** Chrome (plan, "Real-browser e2e"), and PRD §3 names both as MVP wallet browsers. The operator uses Brave only and deferred the Chrome check, and a live wrapper-path deposit, until people other than the operator use the bridge. G is therefore passed on Brave only. Chrome is untested live, not verified. Revisit both items before inviting outside users. Raised by Codex on #81.

**Rollback.** Redeploy the previous gateway commit on `fortel2-replica-rpc`. On-chain deposits stay traceable by hash, and no chain state depends on the page.

---

## R-0027 — /status absorbs the public pipeline viewer; transactions by block scan, no index

*2026-10-14 · operator decision. Dispatched as task S1 (branch `status-tx-grid`). Supersedes the public deployment of ForteL2 `viewer/` (`https://fortel2-viewer.onrender.com`, ForteL2 D-0095).*

**Decision.** There is one public pipeline page: `https://fortel2-replica-rpc.onrender.com/status` (`gateway/status.html`). It gains a transaction grid. The `fortel2-viewer` Render static site is retired after S1 is live; the operator deletes it in the Render dashboard and records that in ForteL2 (planner-owned there, not edited from this repo).

**Why.** The two pages show the same six panels with the same verdict rules. The viewer adds only a recent-transactions list (10 rows, 128-block lookback, ForteL2 `viewer/lib.js` `RECENT_L2_TX_*`). `/status` adds the `/bridge` link and costs no extra Render service.

**No paging, no indexer (operator decision).** The public replica has no list-transactions method, so finding a transaction means reading blocks. Measured 2026-10-14 against the public replica at tip 2,292,975: the last 3,000 blocks held 3,000 transactions, all type `0x7e` from the L1 attributes depositor; the last 60,000 blocks (~33 h) held 5 non-system transactions, the newest ~6,700 blocks back; the 60,000-block scan took 141 s from one client in batches of 100 headers. That is one non-system transaction per ~12,000 blocks, so a real page of 25 would scan ~300,000 blocks, about 12 minutes at the measured rate (141 s per 60,000). Corrected from "~40,000" (an arithmetic error) after Codex review on #83. A sidecar indexer in `fortel2-replica-reth` was considered and declined. The grid instead loads a first window and offers a user-started **Scan older** button that walks backward in bounded chunks with visible progress and a stop control.

**Transaction kinds** (from block data plus `eth_getCode`, both on the public allowlist):
- **System** — type `0x7e` from `0xdeaddeaddeaddeaddeaddeaddeaddeaddead0001` (one L1 attributes deposit per block). Hidden by default.
- **Deposit** — type `0x7e` from any other sender (L1→L2, e.g. `/bridge`).
- **dApp call** — non-deposit tx whose `to` has code.
- **Transfer** — non-deposit tx whose `to` has no code.
- **Contract creation** — non-deposit tx with `to` null.

Sort and filter are client-side over the rows loaded so far. Filtering to dApp calls needs no server change.

**Not changed.** The `/status` CSP (`tests/test_gateway_config.py` `STATUS_CSP`): the grid reads only the replica (`'self'`). Explorer links are navigation, not fetches. Execution node, method filter, Render services and env, `render.yaml`. Deploy only `fortel2-replica-rpc`. Rollback is to redeploy the previous gateway commit.

## R-0028 — replica op-reth v2.6.1 (CVE-2026-111943)

*2026-10-22 · supersedes the R-0023 image pin. Same Wolfi base, same flags, same op-node (R-0021).*

**Why.** op-reth v2.6.1 (released 2026-10-22, tagged `op-reth/v2.6.1`) is marked strongly recommended for all operators. It fixes CVE-2026-111943 (compromised eMudhra certificate authority): `rustls-webpki` 0.103.15 → 0.103.16 (RUSTSEC-2026-0382) rejects the compromised intermediates on outbound TLS, `webpki-roots` 1.0.7 → 1.0.10 (RUSTSEC-2026-0381) drops the eMudhra roots, and the image's `ca-certificates-bundle` `20260909-r3` drops the emSign Root CA G3, C1 and C3. The base CA bundle matters here too: the entrypoint's `curl` (snapshot download) uses the image trust store. v2.7.0 is tagged but has no GitHub release yet; it is not adopted.

**Digests, fetched 2026-10-22 from `us-docker.pkg.dev` with no credentials (HTTP 200).** Index `op-reth:v2.6.1` is `sha256:3913266d5d303dd0e37e2478cd3a56ae2893c31c7ceddbba8b970dff08b65ab5` (body sha256 re-computed locally, matches). linux/amd64 manifest is `sha256:02be1f9c1eef42abadcf7b6440a311ee0d63fe6e7289e784e544d5cb5a4de473`, config `sha256:6639ffd50f7ccba24a6556eba482d544db2897994bcaef68d295ba69a3a3ae84` (User `0`, Entrypoint `/usr/local/bin/op-reth`, Cmd null, same Env as v2.6.0). One layer, `sha256:0b32c7ead885cfa05b29a5fe3cc03f4d7af73f3d61bd9b63259a5a971f62ff4a`. `Dockerfile.reth` and `docker-compose.yml` pin that index digest.

**Expected `--version` lines.** `scripts/op-reth-pin-check.py` now asserts:

```
op-reth Version: 2.6.1
Commit SHA: e16bffa18420c86dbab693097bc33117f74a5f7d
```

The commit is the peeled `op-reth/v2.6.1` tag. These lines were not executed locally (no Docker daemon on the authoring Mac); the CI `op-reth-image` job runs the binary and the copied checker and must be green before merge.

**Sequencer parity.** The Mini sequencer stays on v2.6.0 (ForteL2 D-0150) until ForteL2 bumps it; that is planner-owned and not edited from this repo. Until then `scripts/snapshot-reth-state.sh` (R-0024) refuses a Mini capture unless `--allow-pin-mismatch`. A v2.6.0-captured snapshot still restores (restore checks only the archive SHA-256).

**Deploy.** Manual Deploy of `fortel2-replica-reth` from `main` after merge. Do not re-apply `render.yaml`. Check the boot log for `op-reth pin ok: op-reth Version: 2.6.1`.

**Rollback.** Revert this PR, then Manual Deploy (patch release on the same datadir).

Next free R-id is **R-0030**.


## R-0029 — replica op-node v1.19.11 (CVE-2026-111943)

*2026-10-22 · supersedes the R-0021 op-node pin. Same op-reth v2.6.1 (R-0028), Wolfi runtime, flags, uid 10001 and env knobs.*

**Why.** [op-node v1.19.11](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.19.11), published 2026-10-22T02:51:39Z, is strongly recommended for all operators. Go 1.26.10 (from 1.26.8) rejects compromised eMudhra intermediates in `crypto/x509` (CVE-2026-111943); the included Go 1.26.9 fixes cover `crypto/tls`, `html/template`, `net/http`, `net/textproto` and `os`. op-node makes outbound TLS calls to L1, so the R-0028 runtime trust-store fix alone does not replace this binary update. This release includes the unpublished v1.19.10 changes, a sequencer L1-origin fix for block times >6s, beacon `SLOT_DURATION_MS` support and pruned-L1-genesis startup handling. The skipped [v1.19.9](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.19.9) changes sequencer publishing and removes `op_node_default_rpc_server_*` metrics; a repository search before this entry found no consumers of those metrics. This node remains a verifier.

**Digests, fetched 2026-10-22 from `us-docker.pkg.dev` without credentials (HTTP 200).** Index `op-node:v1.19.11` is `sha256:e9eb72b7f13847a953fcf7d798814f128e2fdaa9edbc83bcffa0b7e6e9427c00`. linux/amd64 manifest is `sha256:dc7a525974c88d0c369bcffaea0f735ca268e64a354507e688328f426c0c363a`, config `sha256:4bbc5dcf35dd356becf7fc34bc76ddf2f4df220f531d00b34d65584aac2eedc0`. One gzip layer: `sha256:5b9ed919c65bcec3685d75db188896cb1fabd83509ea42d52b43762f2280a9f8`. All four downloaded bodies were independently SHA-256 checked against these digests. `Dockerfile.reth` and `docker-compose.yml` pin the index, which also includes linux/arm64. Config labels contain no version or revision.

**Measured binary, before setting the guard.** On the authoring arm64 Mac, the existing Colima Linux VM executed the exact linux/amd64 image under its amd64 emulator:

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-node us-docker.pkg.dev/oplabs-tools-artifacts/images/op-node:v1.19.11@sha256:e9eb72b7f13847a953fcf7d798814f128e2fdaa9edbc83bcffa0b7e6e9427c00 --version
```

Verbatim stdout (exit 0):

```
op-node version v1.19.11-43c071cb-1792624643
```

The measured short commit matches the index revision / peeled tag `43c071cbff8ad7512581561aa2d43c990544b650`; the guard uses the executed measurement. The exact binary's `--help` includes all 20 flags passed by the single-container entrypoint. No flags changed. The entrypoint still refuses a digit after the pinned version and a wrong commit. Tests now refuse `v1.19.110`, the wrong-commit v1.19.11 line, and the former v1.19.8 binary and digest, while keeping the pre-Glamsterdam refusal.

**CI evidence.** [GitHub Actions run 39800313201](https://github.com/StephenForte/fortel2-replica/actions/runs/39800313201), `Build op-reth image and boot-smoke`, executed the built linux/amd64 image on the Linux runner. It printed `op-node version v1.19.11-43c071cb-1792624643`, matching the independent Colima measurement. The successful boot log printed these lines verbatim:

```
op-node pin ok: v1.19.11 commit 43c071cb
op-reth pin ok: op-reth Version: 2.6.1 / Commit SHA: e16bffa18420c86dbab693097bc33117f74a5f7d
```

The job also passed command inventory, uid 10001, genesis/rollup hash-check for chain 852, datadir initialization and op-reth start. It exited 1 only after `failed to dial L1 address (https://example.invalid)`, satisfying the unchanged smoke acceptance rule. Full PR-head CI must be green before merge. Local Python ran 189 tests (main: 188): five snapshot failures were the documented live-host `op-reth node` refusal, and one gateway Docker test errored because Colima cannot bind-mount this Mac's temporary path; no checks were weakened for these environmental limits. Local transaction-grid tests passed 13/13.

**Deploy and canary decision.** Operator chooses canary versus direct deploy; recommendation: canary against real Sepolia first, because CI uses a placeholder L1 and cannot prove derivation. No canary or Render change is made by this PR. After merge, operator Manual Deploys `fortel2-replica-reth` from `main`, resumes the existing `/data` archive, and checks both pin-ok lines and advancing L1 / L2 derivation. No datadir wipe, snapshot force, Blueprint re-apply, service rename, or environment change. The Mini sequencer is a separate operator thread.

**Rollback.** Revert this PR and Manual Deploy on the same `/data`, restoring the R-0021 op-node pin while retaining op-reth v2.6.1. This restores the vulnerable Go binary and is only an operational fallback; no execution-client or datadir format change is introduced here.

## R-0030 — replica op-reth v2.8.0

*2026-10-28 · supersedes the R-0028 image pin. Same Wolfi base, same flags, same op-node (R-0029), same uid 10001 and env knobs.*

**Why.** The ForteL2 Mac sequencer (chain 852) moved to op-reth v2.8.0, commit `d6620202d4e563957830e688007a0cab29bd80f3`, on 2026-10-28 at 10:59 PT (ForteL2 D-0155). The replica was still on v2.6.1 (R-0028). This bump restores sequencer parity. `scripts/snapshot-reth-state.sh` (R-0024) refuses a sequencer capture when the pin lines do not match. The published release is [op-reth v2.8.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.8.0) (2026-10-27T20:17:18Z). The annotated tag `op-reth/v2.8.0` peels to that commit. op-node stays at the R-0029 pin.

**Digests, re-fetched 2026-10-28 from `us-docker.pkg.dev` with no credentials.** Token from `https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/op-reth:pull`. Index fetch:

```sh
curl -fsSL -D index.headers -o index.json \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://us-docker.pkg.dev/v2/oplabs-tools-artifacts/images/op-reth/manifests/v2.8.0"
shasum -a 256 index.json
```

HTTP/2 200. `docker-content-digest: sha256:c843f5a906ebb931ac5215415608f411f09a5cdb8761443be76378e10af9776c`. Body sha256 is the same digest. Annotation `org.opencontainers.image.revision=d6620202d4e563957830e688007a0cab29bd80f3`. The index lists linux/amd64 `sha256:1a5118245d0b348c7a5efb65eabbce684279b95e9661728fb15447a43490944f` and linux/arm64 `sha256:393a99bb7435ad0f1f0e25a45ea4b9c190aa74683bf5367dab321abfe92f7f8a`.

linux/amd64 manifest fetch (Accept manifest v1, URL `.../manifests/sha256:1a5118245d0b348c7a5efb65eabbce684279b95e9661728fb15447a43490944f`): HTTP/2 200, `docker-content-digest` matched the body sha256 `1a5118245d0b348c7a5efb65eabbce684279b95e9661728fb15447a43490944f`. Config blob `sha256:e1ec8994d69793a977f68ec6bb0917a80115a32b04db636615f39af21eb9e557` (GET by digest, HTTP/2 200, `docker-content-digest` omitted, body sha256 matched). One layer `sha256:0c91752aa757768bf4af138f7435021e9dc3a4c4a741d6d26df1031de859df4d`, media type `application/vnd.oci.image.layer.v1.tar+gzip`, 55363473 bytes (HTTP/2 302 then 200, `docker-content-digest` omitted, body sha256 matched). Config: User `"0"`, Entrypoint `["/usr/local/bin/op-reth"]`, Cmd null, Env `PATH` plus `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`. `Dockerfile.reth` and `docker-compose.yml` pin the index digest. The runtime stage stays `FROM reth`.

**Base packages in that layer** (`usr/lib/apk/db/installed`): `busybox=1.38.0-r3` (the Dockerfile comment had said r2), `ca-certificates=20261020-r0`, `ca-certificates-bundle=20261020-r0`, `glibc-2.44=2.44-r10`. The nine `apk add` pins still resolve in `https://packages.wolfi.dev/os/x86_64/APKINDEX.tar.gz` fetched the same day (index sha256 `8a01044b1e1e51ccd78f68790e5dc22c7b374153b5f12cacf5d2d53b8b63f775`): `curl=8.22.0-r4`, `libcurl-openssl4=8.22.0-r4`, `gnutar=1.35-r12`, `gnutar-rmt=1.35-r12`, `openssl-4.0=4.0.3-r4`, `python-3.13-base=3.13.16_git20261002-r2`, `python3-as-3.13=0.1.0-r5`, `tzdata=2026e-r0`, `zstd=1.5.7-r10`. None were bumped. Repositories stay `https://packages.wolfi.dev/os` only. A local `docker build --platform linux/amd64 -f Dockerfile.reth` on 2026-10-28 downgraded the base `openssl-4.0` `4.0.3-r8` to the pinned `4.0.3-r4` and finished `OK: 85 MiB in 56 packages`.

**Expected `--version` lines.** Executed on the authoring arm64 Mac under Colima's linux/amd64 emulator (exit 0). Stdout, verbatim:

```
op-reth Version: 2.8.0
Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3
Build Timestamp: 1792673968
Build Features: unknown
Build Profile: maxperf
```

Stderr under QEMU only was the jemalloc `MADV_DONTNEED` notice. `scripts/op-reth-pin-check.py` asserts the first two lines as whole lines. A native linux/amd64 run (CI) must print those same two lines. If it does not, the matcher is not rewritten to fit the printer.

`node --help` on that same image lists every flag `entrypoint-reth.sh` passes. `--engine.persistence-threshold` shows `[default: 50]`. `--txpool.minimum-priority-fee` is still in the help ("Minimum priority fee required for transaction acceptance into the pool"), with no default line under it. The published release notes do not remove that flag. They say it now also applies to transactions submitted over RPC. This replica does not pass it.

**CI evidence.** [GitHub Actions run 40746782411](https://github.com/StephenForte/fortel2-replica/actions/runs/40746782411), `Build op-reth image and boot-smoke`, commit `794f67d`. Verbatim `op-reth --version` inside the built linux/amd64 image:

```
op-reth Version: 2.8.0
Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3
Build Timestamp: 1792673968
Build Features: unknown
Build Profile: maxperf
```

Those lines equal the Colima measurement above. The same job printed:

```
op-reth pin ok: op-reth Version: 2.8.0 / Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3
op-node pin ok: v1.19.11 commit 43c071cb
uid=10001(fortel2) gid=10001(fortel2)
genesis/rollup hash-check ok chain=852 hash=0xe242b1a3312b509e7df1496847f0bd0b115cb66676b1e973a355296c99e2386d
Initializing op-reth datadir (852; mid-chain rewind = wipe + re-derive, never debug_setHead)
Starting op-reth (verifier EL, --full) loopback :8546 (cross-block-cache=256MB rpc-cache-blocks=256; public filter :8545)
```

It then stopped because op-node gave up dialing the placeholder L1 (`failed to dial L1 address (https://example.invalid)`), which the smoke step accepted. The Python job on that run reported `Ran 192 tests` and `OK`. Recording this paragraph does not change the image.

**Change review** (op-reth v2.8.0 release notes, plus the executed help and a repository search):

- `eth_getLogs` with `fromBlock` past the head now returns `-32602` (v2.6.1 returned `[]`). The public gateway allowlists `eth_getLogs` (`rpc-method-filter.py`). In-repo callers use explicit past ranges: `scripts/verify-reth-parity.sh` defaults `LOGS_FROM=473031` and `LOGS_TO=483030`. Nothing in this repo polls at the head, so nothing here breaks. An external client polling at the head may see the new error.
- Flags the release notes call out: BAL flags (`--rpc-cache.max-bals`, `--rpc-cache.cache-computed-bals`, `--rpc-cache.prewarm-bals`, `--engine.disable-bal-parallel-execution`, `--engine.disable-bal-parallel-state-root`, `--engine.disable-bal-batch-io`, `--db.balstore-cache-size`) are absent from `node --help`. `--txpool.max-batch-size` is still in the help (`[default: 1]`; the notes say `0` is rejected at startup, not that the flag was deleted). `--db.rocksdb-block-cache-size` is still in the help (the notes say a configured value now takes effect). A search of `entrypoint-reth.sh` finds none of those flags passed. The compose `command:` list does not pass them either. `--txpool.minimum-priority-fee` remains, as above, and is not passed.
- `--engine.persistence-threshold` default 7 → 50. The replica does not set it and does not set `RETH_ENGINE_PERSISTENCE_THRESHOLD`. The default stays. The canary measures memory. The live service is Standard; R-0017 recorded a 724 MB RSS peak.
- v1 proofs storage removal: not applicable. The entrypoint comment says no `--proofs-history`, and the launch command does not pass it.
- Storage v1 end of support (2027-01-26; the release note says January 2027): not applicable. The planner read `storage_v2: true` in the Render boot log for D-0155. This repo does not select a storage layout.
- The proofs log line no longer prints `(v2)`. A search of this repo for `(v2)` found no parser of that line.

**Canary (D-0152 / R-0023 gate) — passed 2026-10-28.** Recorded by the planner from the operator's Render logs and Web Shell output. The operator created private service `fortel2-replica-canary-v280` (`srv-dbh4lvon74is73bjv3k0`) in the dashboard: branch `chore/op-reth-v2.8.0`, `Dockerfile.reth`, plan `1c-2g` (Standard, same as live), new 20 GB disk `dsk-dbh4m00n74is73bjv440` mounted at `/data`. The live disk `dsk-dagqucfqj5pc73fdnkbg` was not attached. Env was copied from `fortel2-replica-reth`.

- First boot failed in op-node flag parsing, `invalid value "metered" for flag -l1.rpckind: unknown rpc kind: "metered"`, because `L1_RPC_KIND` was set to `metered` by mistake. This was an env typo, not the image. Before op-node starts, that boot had already logged both pin-ok lines and completed the snapshot restore. The fix set `L1_RPC_KIND=standard`, the live value. README's env table says `quicknode`; the live service runs `standard`, so the table is stale.
- Boot log: `op-reth pin ok: op-reth Version: 2.8.0 / Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3`, `op-node pin ok: v1.19.11 commit 43c071cb`, `snapshot: restore ok sha256=830d78f62526551d351c65d310c38c80972bffde7ffc0eb9be2cd546cf9c8027` (the same archive as the R-0023 canary).
- Loopback `eth_getBlockByNumber` `0xc6360` (811872) returned `0x5af991c94b1f83fb50cd561eb8facc72f1d2b1e754edb2fc074a7a2fc23c8ada`, the R-0023 value.
- Derivation ran on metered L1, because `L1_RPC_FORCE=metered` came across with the copied env: `Starting op-node (… mode=metered … rpckind=standard …)`. Two `optimism_syncStatus` reads were taken about 30 min apart (L2 head age 4158604 s, then 4156807 s). The first read `current_l1 11675978`, `head_l1 12014403`, `unsafe_l2 811875`, `safe_l2 811322`. The second read `current_l1 11676218`, `head_l1 12014416`, `unsafe_l2 812847`, `safe_l2 812847`. v2.8.0 imported and made safe 1525 derived blocks on the restored datadir. QuickNode spend was not measured; the planner's estimate is about 240 L1 blocks × about 40 credits, roughly 10k credits, on the endpoint shared with live.
- Memory was 18% of the 2 GB plan (Render Metrics) during derivation. That is under the R-0017 live peak of 724 MB with the new `--engine.persistence-threshold` default of 50. This is one sample in a short window, not a sustained-load measurement.
- Restart: the operator set `L1_RPC_FORCE=public` and saved, which redeployed onto the same disk. The log showed `snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)` and `Starting op-node (… mode=public … rpckind=standard …)`. Block 811872 again returned `0x5af991c94b1f83fb50cd561eb8facc72f1d2b1e754edb2fc074a7a2fc23c8ada`. Derivation on public L1 after the restart was not measured; D-0105 says publicnode may return no receipts for old L1 blocks, and that limit belongs to the provider, not to v2.8.0.

The operator suspends the canary, then deletes the service and its disk after the live deploy.

**Deploy.** After the canary passes, the operator Manual Deploys `fortel2-replica-reth` from `main`, on the same `/data`, and checks the boot log for `op-reth pin ok: op-reth Version: 2.8.0`. Do not re-apply `render.yaml`. No service rename, no datadir wipe, no `debug_setHead`, no `L1_RPC_FORCE` change. Whether the canary uses public or metered L1, and whether to canary at all before that deploy, stays with the operator.

**Rollback.** Revert this PR and Manual Deploy. unverified — rollback after v2.8.0 has opened the datadir may require the snapshot path.

## R-0031 — replica op-node v1.20.0

*2026-10-29 · supersedes the R-0029 op-node pin. Same op-reth v2.8.0 (R-0030), Wolfi runtime, flags, uid 10001 and env knobs.*

**Why.** Sequencer parity. The ForteL2 Mac sequencer moved to op-node v1.20.0 on 2026-10-29 at 10:13 PT (ForteL2 D-0158, #272). This bump closes ForteL2 OD-3. The replica was still on v1.19.11 (R-0029). The published release is [op-node v1.20.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.20.0) (2026-10-27T20:17:08Z). It keeps the v1.19.11 security fixes and is built with the same Go 1.26.10 toolchain. op-reth stays at the R-0030 pin. This node remains a verifier.

**Digests, re-fetched 2026-10-29 from `us-docker.pkg.dev` with no credentials.** Token from `https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/op-node:pull`. Index fetch, the R-0030 method:

```sh
curl -fsSL -D index.headers -o index.json \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://us-docker.pkg.dev/v2/oplabs-tools-artifacts/images/op-node/manifests/v1.20.0"
shasum -a 256 index.json
```

HTTP/2 200. `docker-content-digest: sha256:47436354176f58444c78df3ca8f48c3bab8104e201e6f0fefa42d5d4fa1726ea`. Body sha256 is the same digest. Annotation `org.opencontainers.image.revision=d6620202d4e563957830e688007a0cab29bd80f3`. The index lists linux/amd64 `sha256:7117337b7382f5362f7086f84394a2921e19afc63a74a4ecdc6b183bd0533c1a` and linux/arm64 `sha256:4c5c617513c5f3667d764b1fd933e9458ec1ac5f8943c62c368781592e6ba190`.

linux/amd64 manifest fetch (Accept manifest v1, URL `.../manifests/sha256:7117337b7382f5362f7086f84394a2921e19afc63a74a4ecdc6b183bd0533c1a`): HTTP/2 200, `docker-content-digest` matched the body sha256 `7117337b7382f5362f7086f84394a2921e19afc63a74a4ecdc6b183bd0533c1a`. Config blob `sha256:11bd38863a5d749c73e780d7daff0eafe42e2a9ab86110d19dbb93df74efcee1` (GET by digest, HTTP/2 200, `docker-content-digest` omitted, body sha256 matched). One layer `sha256:834c3522b2ca0608e34554919d70acab5e4448e45c59ed4622c3f59209d01165`, media type `application/vnd.oci.image.layer.v1.tar+gzip`, 34501006 bytes (HTTP/2 302 then 200, `docker-content-digest` omitted, body sha256 matched). Config: User `"0"`, Entrypoint null, Cmd `["op-node"]`, Env `PATH` plus `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`. Config labels are `created`, `source`, and `title` only: no version and no revision. linux/arm64 manifest fetch: HTTP/2 200, `docker-content-digest` matched the body sha256 `4c5c617513c5f3667d764b1fd933e9458ec1ac5f8943c62c368781592e6ba190`. `Dockerfile.reth` and `docker-compose.yml` pin the index digest. These digests match the planner's 2026-10-29 measurement.

**Measured binary, before setting the guard.** On the authoring arm64 Mac, Colima's Linux VM executed the exact linux/amd64 image under its amd64 emulator:

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-node us-docker.pkg.dev/oplabs-tools-artifacts/images/op-node:v1.20.0@sha256:47436354176f58444c78df3ca8f48c3bab8104e201e6f0fefa42d5d4fa1726ea --version
```

Verbatim stdout (exit 0):

```
op-node version v1.20.0-d6620202-1792673968
```

The measured short commit matches the index revision `d6620202d4e563957830e688007a0cab29bd80f3`, the same commit as the op-reth v2.8.0 pin. The guard uses the executed measurement. Docker's pull progress was the client stderr; the container stdout was that one line.

**Flags.** `--help` on that same image (exit 0, stderr empty) lists every flag `entrypoint-reth.sh` passes at the op-node launch. All 20 are present:

- `--l1`
- `--l1.rpckind`
- `--l1.trustrpc`
- `--l1.http-poll-interval`
- `--l1.rpc-rate-limit`
- `--l1.cache-size`
- `--l1.max-concurrency`
- `--l1.rpc-max-batch-size`
- `--l1.beacon.ignore`
- `--l1.beacon.slot-duration-override`
- `--l2`
- `--l2.jwt-secret`
- `--l2.enginekind`
- `--rollup.config`
- `--sequencer.enabled`
- `--verifier.l1-confs`
- `--p2p.disable`
- `--rpc.addr`
- `--rpc.port`
- `--log.level`

No flags changed. `--p2p.sync.req-resp` does not appear in that help (the release marks it hidden). This replica does not pass it.

**Change review** ([op-node v1.20.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.20.0) release notes, plus the executed help and a repository search on `cd0b315` before this entry):

- GIWA Sepolia embedded config (`--network giwa-sepolia`, chain ID 91342, #23511). The release says this adds no new activation, and no other chain's activation times or rollup parameters change. Chain 852 is not GIWA. This replica passes `--rollup.config` (`entrypoint-reth.sh`, `docker-compose.yml`) and `config/rollup.json` has `"l2_chain_id": 852`. A search of `*.sh` and `*.yml` finds no `--network` flag on op-node.
- Req/Resp P2P sync server and its metrics removed (#21499). `--p2p.sync.req-resp` is a hidden no-op and is not in `--help`. This replica already passes `--p2p.disable=true` (`entrypoint-reth.sh`, `docker-compose.yml`). Before this entry, this command returned no hits (exit 1):

```sh
git grep -n -e 'req-resp' -e 'op_node_default_p2p_req_duration_seconds' -e 'op_node_default_p2p_req_total' -e 'op_node_default_p2p_payload_by_number' -e 'genesis l2'
```

- `op-node genesis l2` refuses L2 chain ID 10 and writes `osakaTime` for chains that schedule Karst (#23450, #23359). This replica does not run `op-node genesis l2`. The same grep found no `genesis l2`. Chain 852 is not chain ID 10. The baked `config/genesis.json` and `config/rollup.json` are unchanged.
- Same Go 1.26.10 and CA trust store as v1.19.11 (#23546). No new trust-store change in this image. The op-reth Wolfi base, apk pins, and uid 10001 are untouched.

The entrypoint used to check the version and the commit in two `case` blocks, which accept `v1.20.0-rc.1-d6620202-…`. One `case` now matches the whole prefix `op-node version v1.20.0-d6620202-` followed by a digit. Tests refuse `v1.20.0-rc.1-d6620202-1792673968`, `v1.20.00-d6620202-1792673968`, `v1.20.0-43c071cb-1792624643`, the v1.19.11 line `v1.19.11-43c071cb-1792624643`, and the existing v1.19.2 and v1.19.8 lines. Tests accept the measured line above. The pin-ok line is still printed immediately before `Starting op-node`.

**CI evidence.** [GitHub Actions run 40927216915](https://github.com/StephenForte/fortel2-replica/actions/runs/40927216915), `Build op-reth image and boot-smoke`, commit `ca9f9fc`. Verbatim `op-node --version` inside the built linux/amd64 image:

```
op-node version v1.20.0-d6620202-1792673968
```

That line equals the Colima measurement above. The boot log printed these lines verbatim:

```
op-node pin ok: v1.20.0 commit d6620202
op-reth pin ok: op-reth Version: 2.8.0 / Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3
```

The job also passed command inventory, uid 10001, genesis/rollup hash-check for chain 852, datadir initialization and op-reth start. It then stopped because op-node gave up dialing the placeholder L1 (`failed to dial L1 address (https://example.invalid)`), which the smoke step accepted. The Python job on that run reported `Ran 194 tests` and `OK`. Local `python3 -m unittest discover -s tests -v` reported `Ran 194 tests` and `FAILED (failures=5, errors=1)`: five snapshot failures are the live-host `op-reth node` refusal, and one gateway Docker test errored because Colima cannot bind-mount this Mac's temporary path. No checks were weakened. Recording this paragraph does not change the image.

**Deploy and canary decision — no canary.** The operator chose a direct Manual Deploy of `fortel2-replica-reth` after merge, skipping the D-0152 / R-0023 throwaway canary for this bump. This is a recorded exception for an op-node-only bump; it does not change D-0152. Reasons:

- op-node keeps no derivation state on the live disk here (no `--safedb` flags, P2P disabled), so revert plus Manual Deploy returns v1.19.11 on the same `/data` with no datadir risk. This differs from an op-reth bump, where R-0030 left rollback unverified. A search of `*.sh`, `*.yml`, and `*.py` for `safedb` found no hits. Both launch sites pass `--p2p.disable=true`.
- v1.20.0 changes no activation times for chain 852. The removed Req/Resp sync server is already disabled here (`--p2p.disable=true`). The `genesis l2` changes do not apply.
- The op-node tag is the same commit (`d6620202`) as the op-reth v2.8.0 pin, which passed a derivation canary in R-0030. That canary ran op-node v1.19.11, so it is not evidence for this binary.
- Priority is low: the replica derives the same L2 either way, and a canary costs about 10k QuickNode credits (planner estimate from R-0030, unmeasured).
- What is given up: CI uses a placeholder L1 and cannot prove derivation, so the live deploy is the first real derivation run of v1.20.0 on this replica. The post-deploy checks below are the gate.

**Post-deploy checks:** the boot log shows `op-node pin ok: v1.20.0 commit d6620202` and `op-reth pin ok: op-reth Version: 2.8.0 / Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3`; restore is skipped because `db/` exists; two `optimism_syncStatus` reads show `current_l1` advancing; the L2 head *age* is recorded (not the tip number); `/status` returns 200. If derivation stalls, revert and Manual Deploy. No env change: `L1_RPC_FORCE=metered` stays (D-0136). No wipe, `debug_setHead`, Blueprint re-apply or rename (D-0128).

**Deploy — 2026-10-29, passed.** Recorded by the planner from the Render API and logs. After PR #90 merged (main `5469e1a`, 11:23 PT), the planner triggered deploy `dep-dbhp0qmc6qcc738001p0` on `fortel2-replica-reth` (`srv-dagquc7qj5pc73fdnjsg`, disk `dsk-dagqucfqj5pc73fdnkbg` at `/data`) at 11:28:58 PT; it was `live` at 11:29:42 PT. Boot log, verbatim: `op-reth pin ok: op-reth Version: 2.8.0 / Commit SHA: d6620202d4e563957830e688007a0cab29bd80f3`, `snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)`, `pruning_mode="archive"`, `op-node pin ok: v1.20.0 commit d6620202`, and `Starting op-node (… mode=metered … rpckind=standard …)`. No env change.

- Derivation: `Advancing bq origin … originBehind=false` stepped L1 12021306 → 12021328 between 11:31:48 and 11:32:53 PT (op-node at the L1 tip). The first derived burst after restart was at 11:33:19 PT. Before the deploy, bursts landed about every 5 min (10:52 … 11:23 PT log times on the previous instance).
- Public replica (`fortel2-replica-rpc`) `latest`, sampled from the planner's Mac: 11:33:36 PT block 2932744 age 34 s; 11:36:41 PT same block, age 225 s; 11:42:25 PT block 2932924, age 209 s. The sequencer tip at 11:33 was 17 blocks ahead. Head age moves in batch-sized steps, as before.
- `/status` returned 200.
- Not new: one `Invalid JWT: Authorization header is missing or invalid` at boot, also present on the 2026-10-28 v2.8.0 boot. `L1 head signal indicates a possible L1 re-org` warnings, which show a 2-block jump per 24 s poll, were also present before the deploy.
- `optimism_syncStatus` was not read: op-node RPC is loopback only (Web Shell). The evidence above is from logs and the public RPC.

**Rollback.** Revert this PR and Manual Deploy on the same `/data`, restoring the R-0029 op-node pin while retaining op-reth v2.8.0. This repo passes no `--safedb` flags and passes `--p2p.disable=true`. The only op-node write seen on `/data` in this repo's record is `known-peers.json` in the R-0023 boot log. unverified — this entry does not inspect the live disk, so it does not prove that file is the only op-node write there.

## R-0032 — replica op-reth v2.8.1 + op-node v1.20.1

*2026-11-06 · supersedes the R-0030 op-reth and R-0031 op-node pins. Same flags, uid 10001, genesis, ports, env knobs and memory settings.*

**Why.** Parity with the ForteL2 Mac mini sequencer, which has run op-node v1.20.1 and op-reth v2.8.1 since 2026-11-06 12:57 PT (ForteL2 D-0165, #286, merge `41c69e2`). The parity has a correctness reason. op-reth v2.8.1 moves its reth dependency from `op-v2.6.0-1` to `op-v2.6.0-2`, which carries `fix(trie): tighten iterator seek boundary` (upstream #28264, `crates/trie/trie/src/node_iter.rs`). The release notes do not mention it. ForteL2 D-0165 records that the old code could drop an inserted leaf from an incremental state-root calculation, so a replica on v2.8.0 could disagree with the sequencer on a block if that path triggers. Planner correction: the R-0032 brief told the worker that neither release fixes a defect on this replica. That was taken from the release notes alone and was wrong for op-reth. The op-node release is still parity only.

**Digests, independently re-fetched 2026-11-06 without credentials.** Obtain a token from `https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/<image>:pull`, then fetch each tag index:

```sh
curl -fsSL -D index.headers -o index.json \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://us-docker.pkg.dev/v2/oplabs-tools-artifacts/images/$IMAGE/manifests/$TAG"
shasum -a 256 index.json
```

For `IMAGE=op-reth TAG=v2.8.1`, HTTP 200, index header and body both `sha256:de259416ff0cdb922bb89803534e9a9a24d5b3377a071ecbccd1d39cf0218dc3`; revision `722072949ce583f361424a160082186ee14cac71`; linux/amd64 `sha256:e01d3c5a0a281de1aba59aa7280ae9337c08eaa3f25d4f46432ab1e6420cd7e4`; linux/arm64 `sha256:dae7e34f33951c8a77b2c4f48bc2f3b0a3ed6fdba12630ec7218752ea76c9c34`.

For `IMAGE=op-node TAG=v1.20.1`, HTTP 200, index header and body both `sha256:b78cf0897b391e19a93df56dc522f7083375c2d9eb411841871cea188c5080e0`; revision `f73158e5e2437f879801cdc21c63a2baccdc28e7`; linux/amd64 `sha256:dc36705a42927df583bda0694d0558472a81e62f4b48aaad75e57ac427146858`; linux/arm64 `sha256:32399dc763ea8550733b8dd8ca6a291f44687d834f66a5ec2d92e109a854c5df`.

Both amd64 manifest headers matched their body hashes and index descriptors. Fetch `.../manifests/<amd64 digest>` with Accept `application/vnd.oci.image.manifest.v1+json`, then `.../blobs/<config digest>`. Config GETs returned 200 with no digest header; body hashes matched descriptors: op-reth `sha256:d933c94c35ed30bba94de88128bbdad8c2d2507a1bfe03a92b428cbf0f26f18e`, op-node `sha256:8190e746301a1c5dcd5682e6c63881a9a2d2564d3184bd782846a8df363b9284`. op-reth config remains User `"0"`, Entrypoint `["/usr/local/bin/op-reth"]`, Cmd absent (null), Env PATH and SSL_CERT_FILE. op-node is User `"0"`, Entrypoint absent, Cmd `["op-node"]`. Dockerfile and Compose pin the indexes.

GitHub git-ref/tag API independently peeled `op-reth/v2.8.1` through annotated tags `b3570a4e` and `359b1f4f` to `72207294`, and `op-node/v1.20.1` through `2f6d67cb` and `09314139` to `f73158e5`. GitHub compare reports the latter is 40 commits behind the former, with zero behind in the forward comparison. Different binary commits are intentional.

**Measured binaries before setting guards.** The arm64 authoring Mac initially had no colima context and a stopped existing VM. Starting Colima restored it; QEMU executed both exact linux/amd64 images (Rosetta is unavailable). Commands, each exit 0:

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-reth us-docker.pkg.dev/oplabs-tools-artifacts/images/op-reth:v2.8.1@sha256:de259416ff0cdb922bb89803534e9a9a24d5b3377a071ecbccd1d39cf0218dc3 --version
docker --context colima run --rm --platform linux/amd64 --entrypoint op-node us-docker.pkg.dev/oplabs-tools-artifacts/images/op-node:v1.20.1@sha256:b78cf0897b391e19a93df56dc522f7083375c2d9eb411841871cea188c5080e0 --version
```

Verbatim stdout:

```
op-reth Version: 2.8.1
Commit SHA: 722072949ce583f361424a160082186ee14cac71
Build Timestamp: 1793851100
Build Features: unknown
Build Profile: maxperf
op-node version v1.20.1-f73158e5-1793585300
```

op-reth stderr contained only the QEMU jemalloc MADV_DONTNEED notice. The op-reth guard compares whole lines; op-node keeps the existing single-case whole-prefix match with a timestamp digit, without pinning the timestamp.

**Flags and packages.** Exact-image op-node `--help` includes all 20 flags passed by both entrypoint and Compose: `--l1`, `--l1.rpckind`, `--l1.trustrpc`, `--l1.http-poll-interval`, `--l1.rpc-rate-limit`, `--l1.cache-size`, `--l1.max-concurrency`, `--l1.rpc-max-batch-size`, `--l1.beacon.ignore`, `--l1.beacon.slot-duration-override`, `--l2`, `--l2.jwt-secret`, `--l2.enginekind`, `--rollup.config`, `--sequencer.enabled`, `--verifier.l1-confs`, `--p2p.disable`, `--rpc.addr`, `--rpc.port`, `--log.level`. Linux `python3 scripts/op-reth-pin-check.py fetch-and-check` passed the new binary's version and all entrypoint flags (Compose uses a subset). On macOS the same command downloads and verifies the image but cannot execute the Linux ELF (`Exec format error`); the unchanged checker was therefore run successfully inside the built amd64 image with the repository mounted read-only.

Local amd64 Docker build passed all nine existing apk version pins; none changed. Base package inspection found busybox `1.38.0-r3`, CA packages `20261020-r0`, glibc `2.44-r13` (comment updated from r10). User 10001 and loopback RPC settings remain intact.

**Change review.** Official [op-reth v2.8.1](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.8.1) fixes advertised history below Bedrock in `eth_capabilities`; chains with Bedrock at genesis are unaffected. `config/genesis.json` has bedrockBlock 0; no filter, gateway, sequencer-read, test or script caller uses that method. Official [op-node v1.20.1](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.20.1) is optional, removes `--sequencer.max-safe-lag` and built-in Holesky L1 config, and updates brotli to v1.2.7 for CVE-2026-111497. Go bounds checks already prevented exposure; derivation results are unchanged. The replica uses Sepolia and verifier settings. Baseline search finds no removed flag/env or Holesky reference. `REPLICA_MAX_SAFE_LAG` is an unrelated monitoring threshold and is unchanged.

**Coverage.** Accepted fixtures now use measured versions. Two added methods reject previous op-reth v2.8.0 and op-node v1.20.0 binaries. Existing rejection properties now target v1.20.1 rc, v1.20.10, old d6620202 commit, and op-reth 2.8.10; older rejection cases remain. Both previous digests are explicitly refused in both image files. Test count is 196 (baseline 194 plus two). No check is weakened.

**CI evidence.** [GitHub Actions run 42286422554](https://github.com/StephenForte/fortel2-replica/actions/runs/42286422554), commit `9826252`, passed all three jobs: Build op-reth image and boot-smoke, Python and Docker tests (196 tests, OK), and bridge-node (typecheck, tests, build, bundle). The transaction-grid check passed 13/13. Semgrep and Trivy passed in the companion security workflow. Verbatim versions inside the built native linux/amd64 image match the independent Colima measurements:

```
op-reth Version: 2.8.1
Commit SHA: 722072949ce583f361424a160082186ee14cac71
Build Timestamp: 1793851100
Build Features: unknown
Build Profile: maxperf
op-node version v1.20.1-f73158e5-1793585300
```

Verbatim pin lines from that run:

```
op-reth pin ok: op-reth Version: 2.8.1 / Commit SHA: 722072949ce583f361424a160082186ee14cac71
op-node pin ok: v1.20.1 commit f73158e5
```

The job also confirmed uid 10001, command inventory, tar/zstd, all apk pins, unchanged genesis/rollup hash, datadir initialization and op-reth startup. It exited 1 after `failed to dial L1 address (https://example.invalid)`, accepted by the unchanged smoke rule. Boot smoke proves initialization/startup only, **no derivation**.

After fetching and rebasing onto hand-back `origin/main` `89d6ce87ce9738050ec3528cc3f11ff85b543056`, the required local suite, Linux fetch-and-check and stale-pin grep were repeated. Local Python ran 196 tests: 190 passed, five snapshot tests failed because the live-host `op-reth node` process guard refuses capture, and one gateway Docker integration errored on Colima's Mac temporary-file bind mount, matching R-0031's environmental limitations. No checks were weakened. Direct macOS fetch-and-check verifies digests but cannot execute ELF; the Linux-container invocation passed. The initial sandboxed suite lacked socket/process permissions and was superseded by the full-access run. The stale-pin grep returned only rejection fixtures/assertNotIn lists; there were no other hits. Historical decision entries are byte-for-byte unchanged. The final evidence-only commit must also have green CI before hand-back.

**Deploy and canary decision — no canary.** The operator chose a direct Manual Deploy of `fortel2-replica-reth` on 2026-11-06, waiving the D-0152 / R-0023 canary for this bump. This is a recorded exception and does not change D-0152. It is the first op-reth bump to skip the canary, so the live deploy is the first real derivation run of both binaries on this replica, on the Render linux/amd64 image. Merge condition met: the ForteL2 mini bump merged first. No env change.

**Post-deploy checks.** Operator checks both new pin-ok lines, existing db restore-skip, uid 10001, unchanged chain 852 genesis hash, two advancing `optimism_syncStatus.current_l1` samples (Web Shell, op-node RPC is loopback only), L2 head age, and HTTP 200 `/status`. Because no canary ran, also compare block hash and state root against the sequencer on blocks derived after the deploy, and read service memory against the Standard plan. No wipe, snapshot force, Blueprint re-apply, service rename, or env change. CI's placeholder L1 cannot substitute for real derivation evidence.

**Deploy — 2026-11-06, passed.** Recorded by the planner from the Render API and logs and from public RPC samples. After PR #92 merged (main `a80b7aa`, 13:24 PT), the planner triggered deploy `dep-dbn4c2bncjis73e47350` on `fortel2-replica-reth` (`srv-dagquc7qj5pc73fdnjsg`, disk `dsk-dagqucfqj5pc73fdnkbg` at `/data`) at 13:26:33 PT, on the operator's go. It was `live` at 13:27:35 PT. Boot log, verbatim: `op-reth pin ok: op-reth Version: 2.8.1 / Commit SHA: 722072949ce583f361424a160082186ee14cac71`, `snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)`, `pruning_mode="archive"`, `storage_v2: true`, `op-node pin ok: v1.20.1 commit f73158e5`, and `Starting op-node (… mode=metered … rpckind=standard …)`. No env change.

- Derivation: `Advancing bq origin … originBehind=false` stepped L1 12079235 → 12079245 between 13:31:13 and 13:33:37 PT.
- Public replica `latest`: 13:26:14 PT block 3283378 (age 330 s, before the deploy); 13:29:47 PT block 3283558 (age 183 s); 13:33:30 PT block 3283738 (age 46 s). The sequencer tip was 3283762 right after the last sample.
- Parity: block hash and state root match `fortel2-sequencer-rpc` at blocks 3283379, 3283558, 3283737 and 3283738, all derived after the deploy. 0 mismatches. These are 4 samples, not a full-range comparison.
- Memory: 180 MB rising to 275 MB in the first 6 minutes of a 2 GiB limit. The previous instance read 948 MB at its end, so this is not yet a steady-state figure.
- `/status` returned 200.
- Not new: one `Invalid JWT: Authorization header is missing or invalid` at boot, also on the R-0030 and R-0031 boots. `Beacon client online, but no consensus updates received` warnings appear between batches, and were also present on the previous instance at 13:14, 13:19 and 13:24 PT. No error-level lines after 13:27:40 PT through 13:33:53 PT.
- `optimism_syncStatus` was not read: op-node RPC is loopback only (Web Shell). The evidence above is from logs and the public RPC.

**Rollback.** The op-node half reverts plus Manual Deploy on the same `/data` as in R-0031 (no safedb flags, P2P disabled; live disk contents not inspected). The op-reth half is **unverified once v2.8.1 has opened the live datadir**, as in R-0030. Do not promise an in-place downgrade. ForteL2 D-0165 records a worker hand-run v2.8.0 → v2.8.1 → v2.8.0 on one Mac datadir with block 811872 unchanged at each step. That is encouraging, but it is a different platform and datadir, the ForteL2 planner did not re-run it, and it does not prove the live disk. If v2.8.1 fails on `/data`, try revert plus Manual Deploy first, then the snapshot path. No datadir wipe is performed here.

Next free R-id is **R-0033**.

## R-0033 — replica op-reth v2.8.2

*2026-11-11 · supersedes the R-0032 op-reth pin only. op-node stays v1.20.1, byte-identical; same flags, uid 10001, loopback RPC, genesis, env knobs and nine apk pins.*

**Why.** Sequencer parity: ForteL2 PR #291 (`a8724ea47a86afdd79d1ea022bdac574fc76181d`) moved the Mac mini to v2.8.2 at 11:45 PT on 2026-11-11 (D-0168). The operator's dispatch reports matching block hash and state root on 13/13 sampled blocks 3496520..3496595 at the swap; this worker did not repeat those live samples. Official [op-reth v2.8.2](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.8.2), published 2026-11-10T00:03:43Z, is the release, not rc.1.

**Digests, independently re-measured 2026-11-11.** Used the R-0032 credential-free token method: GET `https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/op-reth:pull`, then GET `https://us-docker.pkg.dev/v2/oplabs-tools-artifacts/images/op-reth/manifests/v2.8.2` with Bearer token and Accept `application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json`. HTTP 200; `docker-content-digest` and body SHA-256 both `sha256:c5ac919eef39f7ddabda6d7175623ccbfc94547b6bbf30efd937290d676a5466`. Revision annotation `969931cdf14fc219598f0aa44d869e718236df7f`; linux/amd64 `sha256:826e2d062c6dcd1928b79a3a1c5e2da4b3b6de70eeac2d93fd991879c7aa4f80`; linux/arm64 `sha256:49905765139183c129904b9964d9f00141e1f94767cecccc19417b38d56b28fa`. Both image files pin the release index, not an rc image or floating tag.

**Tag peel chain.** GitHub git-ref/tag API independently returned `op-reth/v2.8.2` → annotated tag `5994f674e70daf9661e573324528115d39f1c7f6` → annotated rc tag `d836dc6ed1611429b32ea81631d6c75b3c74bdbe` → commit `969931cdf14fc219598f0aa44d869e718236df7f`. Compare from v2.8.1 reports 18 ahead, 0 behind. The rc and release share a commit, so commit matching alone cannot distinguish them.

**Measured binary, before setting guards.** Colima QEMU on the arm64 authoring Mac executed (exit 0):

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-reth us-docker.pkg.dev/oplabs-tools-artifacts/images/op-reth:v2.8.2@sha256:c5ac919eef39f7ddabda6d7175623ccbfc94547b6bbf30efd937290d676a5466 --version
```

Verbatim stdout:

```
op-reth Version: 2.8.2
Commit SHA: 969931cdf14fc219598f0aa44d869e718236df7f
Build Timestamp: 1794221480
Build Features: unknown
Build Profile: maxperf
```

Stderr after image pull contained only the expected QEMU jemalloc MADV_DONTNEED notice. The checker still requires both complete lines exactly.

**Change review.** Read the [full upstream comparison](https://github.com/ethereum-optimism/optimism/compare/op-reth/v2.8.1...op-reth/v2.8.2), including the Rust patches, independently of the release notes. The notes describe only the interop txpool `endpoint.up` metric fix (#23951); the replica configures no interop. Unlisted #23994 also changes txpool admission: initialize its block gas limit from `provider.latest_header()`, enforce the shared operator gas budget, and reject a transaction's Jovian DA footprint above that budget. `OpGasLimitConfig` moves to reth-optimism-txpool. The payload builder's `gas_limit_config.cap` is an equivalent min-limit refactor. The new startup header read fails with `no latest header` if absent and therefore needs the native boot evidence below. `rust/Cargo.toml` changes only lint-key spellings; no reth dependency revision moves. Cargo.lock adds dependencies for the new tests; this is not a reth revision change.

The admission changes have no transaction ingress here: `rpc-method-filter.py:114`–116 subtracts `eth_sendRawTransaction` from the allowlist; `entrypoint-reth.sh:541`–544 disables txpool gossip and discovery, binds P2P to loopback and sets max peers to zero. Compose likewise uses `--disable-discovery` and `--max-peers=0` (`docker-compose.yml:47`–48). op-node P2P remains disabled (`entrypoint-reth.sh:708`, `docker-compose.yml:88`). These files and flags are unchanged.

**Coverage.** Baseline current origin/main `6d77faa` has 196 tests, confirmed in a clean archive of that commit. Updated suite has 198: added previous-v2.8.1 refusal and rc.1-with-release-commit refusal. The accepted fixture is the independently measured stdout above; existing near-miss coverage now rejects 2.8.20, and wrong-commit and trailing-character checks remain. Both image files assert the new release digest and explicitly refuse the previous v2.8.1 digest. No existing check was weakened or removed. Stale-pin grep outside decision history returns only deliberate refusal tests.

**Local verification.** Both `docker build --platform linux/amd64 -f Dockerfile.reth` and `DOCKER_DEFAULT_PLATFORM=linux/amd64 docker compose --profile render build replica-reth` passed; all nine apk pins are unchanged. Compose was initially unavailable, so official Compose v5.7.1 was downloaded into scratch, its published SHA-256 verified, and used with the existing Homebrew Buildx. Placeholder `L1_RPC_URL=https://example.invalid` was used for interpolation; no secret file was created. Clean baseline has five snapshot failures from its live-host process guard and one gateway Docker bind-mount error, the R-0032 host limitations. Local amd64 boot reaches pin-ok and the 852 genesis check, then MDBX init fails under this Colima/QEMU host with `Operation not supported (95)`; this does not prove pool startup. Native CI must supply that evidence.

**Local suite result.** Updated suite: 198 tests, 192 passed, five failures and one error, matching the clean baseline (196 tests, 190 passed). The five are `SnapshotRethStateTests.test_allow_pin_mismatch_records_false`, `test_appledouble_sibling_is_not_packed`, `test_matching_stub_records_verbatim_pin`, `test_packs_db_and_static_files_excludes_secrets`, and `test_stale_pidfile_does_not_block`; the error is `GatewayDockerTests.test_search_qualified_short_name_resolves`. The initial baseline invocation overlapped file editing and was superseded by the clean immutable baseline run. CI is authoritative for these host-dependent cases.

**Supplementary Linux verification.** An immutable scratch archive of PR commit `48ac077` ran the full suite directly in the existing Colima Linux VM, with Bash, Docker and the host zstd prerequisite: `Ran 198 tests in 83.889s`, `OK`, no skips. This removes the six macOS-only failures above. The unchanged Linux `fetch-and-check` helper also independently fetched/verified the release and passed all entrypoint flags.

**CI evidence — blocked on GitHub Actions infrastructure.** Initial PR run [43095064108](https://github.com/StephenForte/fortel2-replica/actions/runs/43095064108) has successful image build, inventory, pin-check and boot-smoke step details, but its job summaries remain pending, Python remains queued, and job-log retrieval returns HTTP 502. These step statuses are not a substitute for the required native pool-startup log. Fresh PR runs on `343a66c` also remain queued. Direct dispatches on that same SHA, [Tests 43097922517](https://github.com/StephenForte/fortel2-replica/actions/runs/43097922517) and [Security 43097925383](https://github.com/StephenForte/fortel2-replica/actions/runs/43097925383), ended with `startup_failure`, zero jobs, and GitHub's internal “An unexpected error has occurred” annotation. Support request IDs: `539eef5a-de11-11f1-8883-9caee20d49a9` (Tests), `5e021297-de11-11f1-8379-c20a6513e85a` (Security). Normal cancel, force-cancel and rerun requests were rejected with inconsistent completed/running state messages; no check was bypassed. The workflow files are byte-identical to main. Native CI, its verbatim pin/pool-startup evidence, and merge readiness remain unverified pending recovery. Boot smoke proves initialization/startup only, not derivation.

The final full Linux run on code head `343a66c`, with refreshed `origin/main` still `6d77faa5d5327f73eb4c9875fb97c723916ae4f6`, passed `Ran 198 tests in 80.867s`, `OK`, no skips. Curl re-resolution returned HTTP/2 200 and byte-identical release index JSON. Automated reviews posted no findings; the current-head security review passed. The subsequent commit records evidence only.

**Deploy and canary decision — no canary.** On 2026-11-11 the operator chose a direct Manual Deploy of `fortel2-replica-reth` and waived the D-0152 / R-0023 canary. The waiver covers this bump only and does not change D-0152. The reason: v2.8.2 has no execution or derivation change for this replica (Change review above), and the Mac sequencer had already been building blocks on the same binary since 11:45 PT.

**CI note.** The PR-triggered runs from 12:17 to 12:51 PT were stranded by the GitHub Actions outage of 2026-11-11. The board hazard `a1038a60` has the details. Once Actions recovered, the operator dispatched Tests run [43111289057](https://github.com/StephenForte/fortel2-replica/actions/runs/43111289057) on head `1e14736`. All three jobs passed: Python `Ran 198 tests … OK`, boot-smoke `op-reth pin ok: op-reth Version: 2.8.2 / Commit SHA: 969931cd…`, then `Transaction pool initialized (interop filter enabled = false)`, then `op-node pin ok: v1.20.1 commit f73158e5`. The operator then closed and reopened the PR to re-trigger the required checks, and merged it.

**Deploy — 2026-11-11, passed.** The planner recorded this from the Render API and logs and from public RPC samples. PR #95 merged as main `4bed18c` at 14:34 PT. The operator triggered deploy `dep-dbqf0kui0phs73cfupv0` on `fortel2-replica-reth` (`srv-dagquc7qj5pc73fdnjsg`, same `/data` disk) at 14:46:43 PT, and it was `live` at 14:47:47 PT. Boot log, verbatim: `op-reth pin ok: op-reth Version: 2.8.2 / Commit SHA: 969931cdf14fc219598f0aa44d869e718236df7f`, `genesis/rollup hash-check ok chain=852 hash=0xe242b1a3…2386d`, `snapshot: datadir already has db/; skipping restore`, `pruning_mode="archive"`, `storage_v2: true`, `Transaction pool initialized (interop filter enabled = false)`, `op-node pin ok: v1.20.1 commit f73158e5`, `Starting op-node (… mode=metered … rpckind=standard …)`. No env change.

- Derivation: `Advancing bq origin … originBehind=false` stepped through L1 12114674 → 12114703 between 14:48:59 and 14:49:16 PT while catching up.
- Public replica `latest`: 14:49:47 PT block 3501845 (age 409 s, catching up). 14:50:38 PT block 3501995 (age 160 s). It then held at 3501995 until 14:52:19 PT while waiting for the next batch, which is normal batch cadence (R-0032 recorded ages up to 330 s). `web3_clientVersion` returns `op-reth/v2.8.2-969931cd/x86_64-linux`.
- Parity: block hash and state root match `fortel2-sequencer-rpc` at blocks 3501846, 3501880, 3501920, 3501950, 3501975, 3501994 and 3501995, all derived after the restart. 0 mismatches. These are 7 samples, not a full-range comparison.
- Memory: 175 MB to 197 MB in the first two minutes, against a 2 GiB limit. The previous instance read 1.09 GB at its end. This is not yet a steady-state figure.
- `/status` returned 200.
- Error search from 14:47 to 14:49:16 PT found only derivation progress lines and no error-level lines. This was a text search, not a full log read.

**Rollback.** Revert this PR and Manual Deploy. An in-place downgrade after v2.8.2 has opened the live datadir is unverified; do not promise disk compatibility. Use the existing snapshot recovery path if needed. No datadir wipe or live service change is performed by this work.

Next free R-id is **R-0034**.

## R-0034 — replica op-reth v2.9.0 + op-node v1.20.2

*2026-11-19 · supersedes the R-0033 op-reth pin and the op-node half of R-0032. Same uid 10001, loopback RPC, genesis, memory and L1 knobs, and nine apk pins. Adds `--rpc.gascap=60000000` on both op-reth starts.*

**Why.** Sequencer parity with ForteL2 D-0173: the Mac mini sequencer moved to op-reth v2.9.0 and op-node v1.20.2 at 2026-11-17 08:45 PT. Both release tags and both image revision annotations are commit `72fcf9479ea7ee1105b823d23da8bf58ba58136d`. Official [op-reth v2.9.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.9.0) (published 2026-11-16T17:47:37Z, not a prerelease) and [op-node v1.20.2](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.20.2) (published 2026-11-16T17:49:33Z, not a prerelease).

**Digests, independently re-measured 2026-11-19.** Used the R-0032 credential-free token method: GET `https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/<name>:pull`, then GET the tag manifest with Bearer token and Accept `application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json`.

For `op-reth` tag `v2.9.0`, HTTP 200, `docker-content-digest` and body SHA-256 both `sha256:8a3a7dba2beb6a4446b570b0c55cae83c7406bcd7e5c6492b0de9559f94e96de`. Media type `application/vnd.oci.image.index.v1+json`. Revision annotation `org.opencontainers.image.revision` = `72fcf9479ea7ee1105b823d23da8bf58ba58136d`. linux/amd64 `sha256:994838a5815b180fec9bbaaadb1ee453c6274bff3238bd221eac117ae56366ad` (manifest header and body agree; config blob `sha256:8627f63a63ca18a05163ddd369fb98b9c9a938140f8e1a3bdbbb1fbe1bcb06f9`; User `0`, Entrypoint `/usr/local/bin/op-reth`, Cmd null). linux/arm64 `sha256:dfae0c7e410555b0b001635da5e6d5d851eb5f38913dbdbf4ad280445489f4dd`.

For `op-node` tag `v1.20.2`, HTTP 200, header and body both `sha256:5403cf20728c7d92ce2dadd50eea9629ea01deaa55415f24dfe4d0ed56f0fbaa`. Same revision annotation `72fcf9479ea7ee1105b823d23da8bf58ba58136d`. linux/amd64 `sha256:a0912d7ffe3066487db4941a446519a3d647d4f51291fa8ffb24b3f1df1150b2` (header and body agree). linux/arm64 `sha256:57f6306af8e3effe734ab74392f78aaca56a4139e6c9dcfe5522e082acc6b937`.

The rc tags are different indexes with the same revision, so a commit match cannot tell them apart. `op-reth:v2.9.0-rc.1` index is `sha256:9c45165b3309e25173ddbdc2455ec487700f659921b868f325d73e56da5e265c`. `op-node:v1.20.2-rc.1` index is `sha256:aa0dc383edc03c6d5cb2f8e65db9659782bb95f38f2f9e58d72b4073303d3b19`. Both image files pin the release indexes, not an rc image, a child digest, or a floating tag.

**Tag peel chain.** GitHub git-ref/tag API, fetched independently of the images:

`op-reth/v2.9.0` ref → annotated tag `2d6eae5ae5c1571581938ae1c2e9979bb77df4c0` (tag `op-reth/v2.9.0`) → annotated tag `5eb85ebe5d0bbdb70b2abd6b95d2c3580c0a9e2c` (tag `op-reth/v2.9.0-rc.1`) → commit `72fcf9479ea7ee1105b823d23da8bf58ba58136d`.

`op-node/v1.20.2` ref → annotated tag `df1a290bca5b201c6ef9c9e574a4eaaad15307e7` (tag `op-node/v1.20.2`) → annotated tag `a99b4868c99b294a899d39bb7f87f74ba5b7a860` (tag `op-node/v1.20.2-rc.1`) → the same commit `72fcf9479ea7ee1105b823d23da8bf58ba58136d`.

The rc tag objects are annotated, not lightweight. Image revision annotations match that commit. GitHub compare `op-reth/v2.8.2...op-reth/v2.9.0` reports 50 ahead, 0 behind. Compare `op-node/v1.20.1...op-node/v1.20.2` reports 108 ahead, 0 behind. Those counts are monorepo commits between the tags, not a count of replica-facing changes. The compare file list is capped at 300 and was not treated as complete.

**Measured binaries, before setting guards.** Colima on the arm64 authoring Mac, QEMU `linux/amd64` (Rosetta is not installed; binfmt `qemu-x86_64` is). Both exits 0.

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-reth us-docker.pkg.dev/oplabs-tools-artifacts/images/op-reth:v2.9.0@sha256:8a3a7dba2beb6a4446b570b0c55cae83c7406bcd7e5c6492b0de9559f94e96de --version
```

Verbatim stdout:

```
op-reth Version: 2.9.0
Commit SHA: 72fcf9479ea7ee1105b823d23da8bf58ba58136d
Build Timestamp: 1794432498
Build Features: unknown
Build Profile: maxperf
```

Stderr was only the QEMU jemalloc notice (`MADV_DONTNEED does not work`). The checker requires the two version lines as whole lines. It does not require the jemalloc lines, which are absent on native amd64.

```sh
docker --context colima run --rm --platform linux/amd64 --entrypoint op-node us-docker.pkg.dev/oplabs-tools-artifacts/images/op-node:v1.20.2@sha256:5403cf20728c7d92ce2dadd50eea9629ea01deaa55415f24dfe4d0ed56f0fbaa --version
```

Verbatim stdout (stderr empty):

```
op-node version v1.20.2-72fcf947-1794432498
```

The same measurement on the rc indexes prints different banners with the same commit: `op-reth Version: 2.9.0-rc.1` and `op-node version v1.20.2-rc.1-72fcf947-1794432498`. Both fail the guards.

**eth_estimateGas cap.** Official op-reth v2.9.0 release notes: "`--rpc.gascap` now also caps `eth_estimateGas` (#24024). The default stays at 50,000,000 gas. Estimates that need more gas than the cap now fail. Operators of chains whose block gas limit is above the cap, or whose users estimate large transactions, should raise `--rpc.gascap` to match." Measured `op-reth node --help` on the pinned amd64 image: `--rpc.gascap <GAS_CAP>` "Maximum gas limit for `eth_call`, `eth_estimateGas`, and call tracing RPC methods" `[default: 50000000]`. `config/rollup.json` `gasLimit` is `60000000`. `rpc-method-filter.py` still allows `eth_estimateGas`. Both `entrypoint-reth.sh` and `docker-compose.yml` pass `--rpc.gascap=60000000`. The flag name and default match the release notes; nothing here was guessed.

**Change review.** op-reth v2.9.0 updates reth to v2.7.0 (`cf59c4e9`, #24024), pinned in-tree to fork tag `op-v2.7.0-0`. Release notes say no flags are removed. Measured `node --help` still has every flag `entrypoint-reth.sh` passes, including the new `--rpc.gascap`. Three other RPC limit flags reject `0` (`--rpc.max-tracing-requests` default 2, `--rpc.max-blocking-io-requests` default 256, `--rpc.proof-permits` default 25). This replica does not set them. A pruned-history state query now fails with code `4444` and `pruned history unavailable` instead of `-32603`. The live pserv runs archive mode (dashboard `RETH_ARCHIVE=1`, D-0126 / R-0015). The 2026-11-19 boot log below shows `pruning_mode="archive"`, so the new error is not expected on its historical state reads. A `--full` friend replica (`RETH_ARCHIVE` unset) would see it. The method allowlist is unchanged. Upstream `--rpc-cache.max-blocks` default drops from 5000 to 1000 and `--rpc-cache.max-receipts` from 2000 to 500. This replica still sets `--rpc-cache.max-blocks` from `RETH_RPC_CACHE_MAX_BLOCKS` (default 256) and does not set `--rpc-cache.max-receipts`, so the receipts-cache default becomes 500. `--engine.sender-recovery-cache` is now on by default; this replica does not pass it. New cache byte-cap flags are left at upstream defaults. The interop `endpoint.up` metric fix (#23964) does not apply: no interop is configured. The hidden release note on executor-routing / Lagoon SDM replay says Lagoon is not active on any registry chain.

op-node v1.20.2's operator-facing change is the static-peer reconnect fix (#23946). This replica passes `--p2p.disable=true`, so it does not use static peers. Measured `op-node --help` still contains every flag the entrypoint and compose pass (`--l1`, `--l1.rpckind`, `--l1.trustrpc`, `--l1.http-poll-interval`, `--l1.rpc-rate-limit`, `--l1.cache-size`, `--l1.max-concurrency`, `--l1.rpc-max-batch-size`, `--l1.beacon.ignore`, `--l1.beacon.slot-duration-override`, `--l2`, `--l2.jwt-secret`, `--l2.enginekind`, `--rollup.config`, `--sequencer.enabled`, `--verifier.l1-confs`, `--p2p.disable`, `--rpc.addr`, `--rpc.port`, `--log.level`). `--sequencer.max-safe-lag` is still absent and is not reintroduced. Release notes also add sepolia-devnet-4/5/6 chain configs and say no other chain's config or activation times change. Monorepo commits in the tag range also parse `settlement_chain_id` and carry optional genesis system-config keys; the release notes say op-node does nothing with the settlement id and that no registry chain at this pin sets the new keys. This replica keeps its own `rollup.json`.

**Local verification.** Unsandboxed macOS: `Ran 200 tests in 95.421s`, `FAILED (failures=5, errors=1)`, no skips. The five failures are the snapshot tests that refuse while a live `op-reth node` process is on the host (`test_allow_pin_mismatch_records_false`, `test_appledouble_sibling_is_not_packed`, `test_matching_stub_records_verbatim_pin`, `test_packs_db_and_static_files_excludes_secrets`, `test_stale_pidfile_does_not_block`). The error is `GatewayDockerTests.test_search_qualified_short_name_resolves`. Those are the six platform-only cases R-0033 recorded. Colima Linux (Python 3.12.3, in the VM): `Ran 200 tests in 83.452s`, `OK`, no skips. The count moves from R-0033's 198 by two added methods, `test_refuses_v282_executed_lines` and `test_refuses_previous_v1201_op_node_pin`. No existing method was removed. The host Docker CLI has no compose plugin, so official Compose v5.7.1 (`docker-compose-darwin-aarch64`, SHA-256 `5a9aa8b5fb5b1e3cd83f39c80e570ae30aafd74cd9b47264fbe4ff7e6e6251ca`, matched the published checksum) ran `DOCKER_DEFAULT_PLATFORM=linux/amd64 docker compose --profile render build replica-reth` against the Colima socket. Interpolation used placeholder `L1_RPC_URL=https://example.invalid`; no secret file was written. The build exited 0 and produced `fortel2-replica-replica-reth`. apk resolved the same nine pins, including the purge of the image's local op-reth package. Boot smoke is CI's job: this Colima/QEMU host is not treated as proof of pool startup or derivation.

**Rollback.** Rolling back means reverting to the R-0033 pins (`op-reth:v2.8.2@sha256:c5ac919e…`, `op-node:v1.20.1@sha256:b78cf089…`) and redeploying. ForteL2's Mini evidence, cited by the operator, is that T8 G1 proved v2.8.2 reopens a datadir v2.9.0 has opened. That was the Mini's datadir, not the Render disk `dsk-dagqucfqj5pc73fdnkbg`. The Render-disk reopen is unproven until someone needs it. v2.9.0 has opened the live datadir since the 2026-11-19 07:10 PT deploy below, so an in-place downgrade to v2.8.2 on this disk is unverified. If one fails, use the existing snapshot recovery path. No datadir wipe or live service change is performed by this work.

**CI.** On head `4fd29c0`, Tests run [44547682575](https://github.com/StephenForte/fortel2-replica/actions/runs/44547682575) passed: Python `Ran 200 tests in 118.283s` then `OK`, and boot-smoke printed `op-reth pin ok: op-reth Version: 2.9.0 / Commit SHA: 72fcf9479ea7ee1105b823d23da8bf58ba58136d`, then `Transaction pool initialized (interop filter enabled = false)`, then `op-node pin ok: v1.20.2 commit 72fcf947`. Boot smoke proves startup only, not derivation. Security scans run [44547683248](https://github.com/StephenForte/fortel2-replica/actions/runs/44547683248) passed (Semgrep and Trivy). Codex review of `4fd29c0` completed with no findings. Cursor Bugbot, the Cursor Security Agent, and patchhog also reported none.

**Deploy and canary decision — no canary.** On 2026-11-19 the operator chose a direct Manual Deploy of `fortel2-replica-reth` and waived the D-0152 / R-0023 canary. The waiver covers this bump only and does not change D-0152. The reason is sequencer parity: the Mac sequencer has run the same commit `72fcf947` since 2026-11-17 08:45 PT (ForteL2 D-0173).

**Deploy — 2026-11-19, passed.** The planner recorded this from the Render API (deploys, events, logs, metrics) and from public RPC samples. PR #97 merged as main `573090a` at 07:08:35 PT. The operator triggered deploy `dep-dbvh2cuc6qcc73b8h710` on `fortel2-replica-reth` (`srv-dagquc7qj5pc73fdnjsg`, same `/data` disk) at 07:09:39 PT. The build ended at 07:10:03 and the deploy was `live` at 07:10:49 PT. Render events show `envUpdated: false`, no `server_failed` or restart events, and the R-0033 deploy `dep-dbqf0kui0phs73cfupv0` deactivated. Boot log of instance `-2db4t`, verbatim: `op-reth pin ok: op-reth Version: 2.9.0 / Commit SHA: 72fcf9479ea7ee1105b823d23da8bf58ba58136d`, `genesis/rollup hash-check ok chain=852 hash=0xe242b1a3312b509e7df1496847f0bd0b115cb66676b1e973a355296c99e2386d`, `snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)`, `Starting op-reth (verifier EL, archive) loopback :8546 (cross-block-cache=256MB rpc-cache-blocks=256; public filter :10000)`, `Loaded storage settings settings=StorageSettings { storage_v2: true } pruning_mode="archive"`, `Transaction pool initialized (interop filter enabled = false)`, `op-node pin ok: v1.20.2 commit 72fcf947`, `Starting op-node (L1 derivation / verifier; mode=metered … rpckind=standard poll=24s rpc-rate-limit=5 l1-cache=128 max-concurrency=2 rpc-max-batch=5 gomemlimit=768MiB)`.

- Derivation: `Advancing bq origin … originBehind=true` began at L1 12169019 (07:11:21 PT) while catching up.
- Public replica `latest`: 07:25:53 PT block 3834195 (age 275 s). 07:30:37 PT block 3834375 (age 199 s). 08:12:29 PT block 3835545 (age 371 s, between batches). `web3_clientVersion` returns `op-reth/v2.9.0-72fcf947/x86_64-linux`.
- Parity: block hash and state root match `fortel2-sequencer-rpc` at blocks 3833900, 3833967, 3834034, 3834101, 3834168, 3834235, 3834302, 3834375, 3834400, 3834781, 3835162 and 3835545. Their L2 timestamps run from 07:11:28 to 08:06:18 PT, all after the restart. 0 mismatches. These are 12 samples, not a full-range comparison.
- `eth_estimateGas` (the method `--rpc.gascap=60000000` exists for): at 07:30:38 PT, a 0-value transfer between two fixed addresses returned `0x5208` from both the replica and the sequencer read, and so did the same call with `"gas":"0x3473bc0"` (55,000,000, above the 50M default). This shows the method works through the gateway and matches the sequencer. A simple transfer does not show which cap op-reth applied.
- Memory, from Render metrics at 5-minute resolution: 232 MB at 07:15 PT, 283 MB at 07:30, 298 MB at 07:50, and 327 MB at 08:10 PT, against a 2 GiB limit. It was still rising slowly at the end of the hour, so it is not yet steady-state. The previous instance read 948 MB at 07:10 PT, just before it was replaced. R-0017 Q5 recorded a 724 MB RSS peak.
- `/status` returned 200 at 07:30 and 08:12 PT.
- Error-level search from 07:09:30 to 08:12 PT found one line: `ERROR Invalid JWT: Authorization header is missing or invalid` at 07:10:46 PT, before op-node started. Warning-level lines are startup notices (`Unknown env var … OP_NODE_GOMEMLIMIT`, the `syncmode.offset-el-safe` and blob-endpoint notices, one `Deriver system is resetting`), one `Dropping past span batch` during catch-up, and recurring `L1 head signal indicates a possible L1 re-org` every 24 s poll. The same `Invalid JWT` line and the same re-org warning cadence appear in the v2.8.2 boot of 2026-11-11 (instance `-kk9qd`), so neither is new in v2.9.0. This was a level and text search, not a full log read.

Next free R-id is **R-0035**.

## R-0035 — Gateway DNS cache is 30s so a Render resolver timeout can reuse the last good reth address

*2026-11-22 · amends R-0011's "no `valid=`" rule. Does not change reth, `render.yaml`, or `RETH_CROSS_BLOCK_CACHE_MB`.*

**Symptoms.** Public gateway `fortel2-replica-rpc` (`srv-da107mflk1mc738u5p10`, `https://fortel2-replica-rpc.onrender.com`, Docker build `./gateway`, health check `/healthz`) proxies JSON-RPC to private `fortel2-replica-reth`. From 2026-11-19T22:30:10Z through 2026-11-22T22:30:09Z its app log has 43 lines of `fortel2-replica-reth.own-d98533l7vvec738vva9g.svc.cluster.local could not be resolved (110: Operation timed out)`. The same window's request log has a 502 for each, `responseTimeMS` 5001–5010, body 298 bytes when there is no Referer and 343 bytes when there is. 29 of those fall in 2026-11-20T23:30Z–2026-11-22T22:30Z (Nov 20 3:30 PM PT through Nov 22 2:30 PM PT). The same query for `could not be resolved` from 2026-11-16T00:00Z to 2026-11-19T16:44Z returned none. All 43 lines are instance `srv-da107mflk1mc738u5p10-fps8k`.

`/healthz` does not resolve the upstream, so the platform health check stays green. reth instance `srv-dagquc7qj5pc73fdnjsg-2db4t` logged `Starting op-reth` once, at 2026-11-19T15:10:33Z (the v2.9.0 deploy), and not again through 2026-11-22T23:00Z.

The hourly client is `User-Agent: Python-urllib/3.15`, `POST /`, no Referer, at minute :30. It 502'd at 07:30Z and 08:30Z on Nov 20 (11:30 PM and 12:30 AM PT, Nov 19/20) and at 21:30Z and 22:30Z on Nov 22 (1:30 PM and 2:30 PM PT). Those are the two pairs that page. Other :30 hits in the same span were isolated and did not page.

**What did not change in git.** `gateway/nginx.conf.template` and `gateway/Dockerfile` are identical from `6d77faa` (2026-11-06) through `d62dbbb` (PR #98). PR #98 is the R-0034 deploy write-up. Merging it auto-deployed the gateway anyway (`autoDeploy: yes` on commit): `dep-dbvieqrbc2fs738gmc5g`, live 2026-11-19T16:44:43Z, which is instance `fps8k`. The nginx template on that instance is the R-0011 resolver with no `valid=` and `resolver_timeout 5s`. The step-up in timeouts is not a diff in this repo.

**Root cause.** Render's internal DNS did not answer the search-qualified reth name before nginx's resolver gave up. Errno 110 and the ~5005 ms latency are `resolver_timeout 5s` (nginx's own default is 30s). The error text is `could not be resolved`, which is name lookup, not a connect to reth and not an upstream HTTP failure. nginx 1.30.4 (`nginxinc/nginx-unprivileged:1.30.4-alpine`) caches a successful answer for the DNS TTL when `valid` is unset (`ngx_resolver.c`: `rn->valid = ngx_time() + (r->valid ? r->valid : rn->ttl)`). A later request inside that window does not query. When the window has elapsed, the next request frees the cached address and sets `valid` to 0 before it queries. A timeout then returns `NGX_RESOLVE_TIMEDOUT` and does not restore the address it just freed. With no `valid=` override, a short Render TTL (or a quiet gap longer than the TTL) makes every such request a live query, and a query that hits a timeout becomes this 502.

**Change.** `resolver ${NGINX_LOCAL_RESOLVERS} valid=30s;` with `resolver_timeout 5s` left as it is. `valid=30s` replaces the answer TTL. For 30 seconds after a success, that worker does not query, so a timeout inside the window cannot 502. Variable `proxy_pass` is unchanged, so the next request after 30 seconds queries again and a reth private-IP change is picked up then. 30s is the short end of the approved 30–60s range, and it is the example in the nginx `resolver` docs. A longer window would only extend how long a dead reth IP can still be dialed.

**Tradeoff.** After reth gets a new private IP, a worker that resolved the old IP keeps dialing it until its 30s window ends. Connects to that address fail at `proxy_connect_timeout 10s` (the incident 1 signature, bounded to 30s rather than until someone restarts the gateway). A lookup that is itself the refresh still waits 5s and 502s if DNS times out; the following request queries again. The cache is per worker. `/status` polls the replica every 4s while the tab is visible (`gateway/status.html` `poll.l2Ms`), which keeps the worker that receives those polls warm. An hourly request on a worker with no success in the last 30s is still a live query.

**Watcher.** Not in this repo. Searched `scripts/`, `.github/workflows/`, `.cursor/skills/`, `healthcheck-reth.sh`, `sequencer-read/`, and GitHub code search for the alert text and for `Python-urllib`. The hourly client shows up only as those request logs. This change does not add a retry. Two consecutive cold misses will still page until that client retries once, a few seconds later, before it counts the run failed.

**How to tell it worked.** After the gateway deploy, `nginx -T` shows `valid=30s` on the `resolver` line and `resolver_timeout 5s`. The 5005 ms `could not be resolved (110: Operation timed out)` lines should stop for requests that follow a success on the same worker by less than 30s, including `/status` polls while that tab is open. A cold miss during a timeout can still 502 once. `/healthz` remains a local 200 and is not evidence either way.

**Not done here.** No `proxy_next_upstream` (one upstream; a retry would block on the same resolver timeout). `resolver_timeout` stays 5s so a miss stays a 5s 502. No reth env change.

Next free R-id is **R-0036**.

## R-0036 — replica op-reth v2.10.0 + op-node v1.21.0

*2026-11-30 · supersedes the R-0034 op-reth pin and the op-node half of R-0034. Same uid 10001, loopback RPC, genesis, rollup config, memory and L1 knobs, `--rpc.gascap=60000000`, and nine apk pins. PR ready, not deployed.*

**Why.** The Mac sequencer is moving to op-reth v2.10.0 and op-node v1.21.0. The replica follows so both ends run the same code. This change is the image pin only. The deploy waits for the Mac swap. Official [op-reth v2.10.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.10.0) (published 2026-11-25T13:20:22Z, not a prerelease) and [op-node v1.21.0](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.21.0) (published 2026-11-25T13:20:06Z, not a prerelease). The two tags are not the same commit. op-reth is `65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf`. op-node is `2ad37990e12cc9d023008aeab2c036427157efdd`, two commits ahead (`36c7366b` image-build pin, then `2ad37990` go-ethereum bump). Chain 852 is a custom chain with forks through `jovian_time: 0`. It is not in the Lagoon schedule. `config/rollup.json` and `config/genesis.json` are unchanged. Neither file gained `lagoon_time` or `karst_time`.

**Digests, measured 2026-11-30 without Docker.** Credential-free token, then the tag manifest. The command, with `<name>` of `op-reth` or `op-node` and `<tag>` of `v2.10.0` or `v1.21.0`:

```
curl -fsSL "https://us-docker.pkg.dev/v2/token?service=us-docker.pkg.dev&scope=repository:oplabs-tools-artifacts/images/<name>:pull"
curl -fsSL -D - -o body \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  "https://us-docker.pkg.dev/v2/oplabs-tools-artifacts/images/<name>/manifests/<tag>"
```

Header `docker-content-digest` and the SHA-256 of the body agreed for each index. Both media types are `application/vnd.oci.image.index.v1+json`.

For `op-reth` tag `v2.10.0`, HTTP 200, index `sha256:885007dce21382f44269734c7b02f065c8cbc12c7b18c3aeb35e1e93cc045997`. Revision annotation `org.opencontainers.image.revision` = `65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf`. linux/amd64 `sha256:2ab7631ca125c3fc5b62fb29153427d508a7312a944114705a890288e8a910a7` (manifest header and body agree; config blob `sha256:f23607e78d23870260644b777738a7e401820eace15e335d91cc2840b0996c46`; User `0`, Entrypoint `/usr/local/bin/op-reth`, Cmd null). linux/arm64 `sha256:35bc3f3049ae83bb2b8ed94c82c5b834d8f2f7ec1b7f47221c2c1d8410472801`. One gzip layer, `sha256:94fe8f3242c810f70fcc039d2fb85843d90ff3631f8a8c9c20eadfe0d9ad6e5e`.

For `op-node` tag `v1.21.0`, HTTP 200, index `sha256:edd773e1351823b8ec950b59c5382b11d4032d3f8503dfc11caa5f23924e3b84`. Revision annotation `2ad37990e12cc9d023008aeab2c036427157efdd`. linux/amd64 `sha256:34f5d15565f822f57c6ee11d86b973351b1ee74d5ed683151a9b95c59b1bfecd` (header and body agree; config blob `sha256:dba9f61287eb554277017040066dd891ca72342629aaeaf3092911edae23089c`; User `0`, Entrypoint null, Cmd `op-node`). linux/arm64 `sha256:d6f40e7fb8e15b0a9f1640a32b61a89e5eb9154c2ff98d70613f19cc713bdf69`. One gzip layer, `sha256:229d496db560a269c3a6b10d6fa5f7e5dbdc6e41ccfdd03ac6181ef6631e2a22`.

The rc tags are different indexes with the same revision, so a commit match cannot tell them apart. `op-reth:v2.10.0-rc.4` index is `sha256:8b9f999fdb2414e9faf9f6081887f042c43bf60ac82c39effa847385bb435a49`, same revision `65e80332…`. `op-node:v1.21.0-rc.4` index is `sha256:2ede61eda13a597b8729d842c71051faf1ae4dbb4ef57a658588aa5844739add`, same revision `2ad37990…`. `Dockerfile.reth` and `docker-compose.yml` pin the release indexes, not an rc image, a child digest, or a floating tag. Compose carries the same index strings because the existing digest tests require both image files to name the release pin. `--rpc.gascap=60000000`, the `/data` mount, and the rest of compose are unchanged.

**Tag peel.** GitHub git tag API, fetched independently of the images. These are sibling annotated tags on one commit, not a release tag that points at the rc tag.

`op-reth/v2.10.0` annotated tag `d5052544f4dd5d0a5734519495d2ca0df4a8e73e` → commit `65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf`. `op-reth/v2.10.0-rc.4` annotated tag `5325f20e92df11cb6a4abac91ae52be055429522` → the same commit.

`op-node/v1.21.0` annotated tag `8ffe293ad9aefcbaeb35ad919acffc84bfcc1bc3` → commit `2ad37990e12cc9d023008aeab2c036427157efdd`. `op-node/v1.21.0-rc.4` annotated tag `dbd347a5aa8c6f483161320f0e1942c5e3a2971e` → the same commit.

Image revision annotations match those commits. GitHub compare `op-reth/v2.9.0...op-reth/v2.10.0` reports 152 ahead, 0 behind. Compare `op-node/v1.20.2...op-node/v1.21.0` reports 154 ahead, 0 behind. Compare `65e80332…...2ad37990…` reports 2 ahead, 0 behind. Those counts are monorepo commits between the tags, not a count of replica-facing changes. The compare file list is capped at 300 and was not treated as complete.

**Version lines, from the binaries and their printers. `--version` was not executed here.** This host is arm64 and has no amd64 interpreter (`exec format error`). Docker was not run. The linux/amd64 blobs were downloaded with the same token method and extracted.

op-node buildinfo (`go version -m` on the extracted binary, which reads the build note and does not run the program) includes:

```
-X main.GitCommit=2ad37990e12cc9d023008aeab2c036427157efdd -X main.GitDate=1795437234 -X github.com/ethereum-optimism/optimism/op-node/version.Version=v1.21.0 -X github.com/ethereum-optimism/optimism/op-node/version.Meta=
```

`op-service.FormatVersion` keeps eight commit characters and appends the date when meta is empty. urfave prints `{name} version {version}`. The line the entrypoint requires is `op-node version v1.21.0-2ad37990-1795437234`. The same shape with op-reth's commit (`v1.21.0-65e80332-…`) or with `v1.21.0-rc.4-2ad37990-…` does not match. The Go toolchain reported by that buildinfo is `go1.26.11`. The CI job does not run `go version`; that reading is local.

op-reth v2.10.0 calls `try_init_version_metadata` before clap parses, with `name_client` `op-reth` and `long_version` from `op_version` (`Version: {version}`, then `Commit SHA:`, `Build Timestamp:`, `Build Features:`, `Build Profile:`). Clap 4.6.1 `_render_version` prints `{name} {long_version}`. The prefix lands on the first line only, so `--version` starts with `op-reth Version:` plus the release version. The binary does not contain the rodata literal `v2.10.0`; the compiler materializes `2.10.0` with immediate stores (`mov` of `2.10` and `.0`). The whole-line pin is `op-reth Version: 2.10.0` and `Commit SHA: 65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf`. That rejects `2.10.0-rc.4`, `2.10.00`, `2.10.1`, and `2.1.0`, and it rejects op-node's commit on an otherwise right version line. The binary also contains reth's own default block `Version: 2.7.0` / the same commit / timestamp `1970-01-01T00:00:00.000000000Z` / features `asm_keccak,jemalloc,keccak_cache_global,otlp` / profile `build`. That is the embedded reth metadata, not the line clap prints after the override. CI run [46534568813](https://github.com/StephenForte/fortel2-replica/actions/runs/46534568813) printed the override, not the embedded 2.7.0 block. Verbatim `op-reth --version`:

```
op-reth Version: 2.10.0
Commit SHA: 65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf
Build Timestamp: 1795212678
Build Features: unknown
Build Profile: maxperf
```

Verbatim `op-node --version`:

```
op-node version v1.21.0-2ad37990-1795437234
```

**What the release notes change, and what this replica does not.** op-reth v2.10.0 is a required upgrade for registry chains with a Lagoon time, and recommended for historical proofs and subblocks. Chain 852 uses its own rollup file, not the embedded registry. Lagoon times in the notes (`1796918401` for the Sepolia registry chains, `1799683201` for mainnet) were not copied in. op-node v1.21.0 rejects `lagoon_time` without `karst_time`; this file has neither. The notes' L1 `blobSchedule` cleanup does not apply: this replica derives from Sepolia's built-in L1 config. The notes say an OP Stack chain used as L1 is no longer supported; this replica's L1 is Sepolia. `eth_getProof` requests over 1,024 storage keys now error on proofs-history nodes. This replica does not configure a proofs store. `--txpool.enforce-tracked-nonce` stays off; the replica does not pass it. `--rpc.gascap=60000000` is unchanged. Help text was not re-measured on this host. The image job's boot smoke is what fails if a flag the entrypoint passes has gone.

The runtime base stays the pinned OP Labs Wolfi image (`FROM reth`). `ubuntu:24.04` is not reintroduced.

**Rollback.** Rolling back means reverting to the R-0034 pins (`op-reth:v2.9.0@sha256:8a3a7dba…`, `op-node:v1.20.2@sha256:5403cf20…`) and redeploying. Whether v2.9.0 reopens a datadir that v2.10.0 has opened is unproven on the Render disk. If a downgrade fails, use the existing snapshot recovery path. This work does not wipe a datadir and does not change a live service.

**CI.** On head `285eb3e`, Tests run [46534568813](https://github.com/StephenForte/fortel2-replica/actions/runs/46534568813) passed. Python `Ran 208 tests in 115.843s` then `OK`. The image job took 1m37s (23:13:06Z–23:14:43Z) and printed the two version blocks above, then `op-reth pin ok: op-reth Version: 2.10.0 / Commit SHA: 65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf` and `op-node pin ok: v1.21.0 commit 2ad37990`. Boot smoke proves startup only, not derivation. The job does not run `go version`; that toolchain was not checked in CI. A local `go version -m` of the extracted op-node binary reported `go1.26.11`. Security scans run [46534568696](https://github.com/StephenForte/fortel2-replica/actions/runs/46534568696) passed (Semgrep and Trivy).

**Deploy.** Not done. No Render deploy, no env change, no Blueprint apply, no canary. D-0152 still requires the operator to choose the canary after the Mac swap.

**Deployed 2026-11-30 (update to the paragraph above).** PR #100 merged at `f23c313e`. The Mac sequencer moved to the same versions at 15:36 PT (ForteL2 D-0175). The operator waived the D-0152 canary for this bump, as for R-0034, and ran Manual Deploy on `fortel2-replica-reth` from the dashboard; auto-deploy is off (operator statement). Same `/data` disk, no env change, no Blueprint apply.

Planner checks from the Mac, through the public read `fortel2-replica-rpc`:

- 15:54 PT: `web3_clientVersion` = `op-reth/v2.10.0-65e80332/x86_64-linux`. Before the merge it was `op-reth/v2.9.0-72fcf947/x86_64-linux`.
- The replica came back at 4324673, the height it had before the deploy, so the disk was reused.
- Block hash and state root match the sequencer at 811872 (`0x5af991c9…`), 4324263 (the Mac swap point), 4324623 and 4324673.
- 15:57:09 PT: the head advanced to 4324853, hash matching the sequencer, head age 35 s. That equals the sequencer's safe head at the time; the replica follows the safe head.
- `eth_sendRawTransaction` through the public read still returns `-32601 method not allowed`. `fortel2-sequencer-rpc` answers 200.

Not checked: the Render boot log (`skipping restore`, the two `pin ok` lines), a manual restart after the deploy, and SettlementOS `/api/networks`.

**Boot log, 2026-11-30 (operator, from the Render dashboard; closes the first item above).**

```
snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)
op-reth pin ok: op-reth Version: 2.10.0 / Commit SHA: 65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf
op-node pin ok: v1.21.0 commit 2ad37990
```

Still not checked: a manual restart after the deploy, and SettlementOS `/api/networks`.


Next free R-id is **R-0037**.

## R-0037 — replica op-reth v2.11.0 + op-node v1.22.0

*2026-12-04 · supersedes the R-0036 image pins.*

**Why.** The sequencer moved to these releases at 08:47 Pacific on December 4 (ForteL2 D-0180). The verifier follows with the same chain 852 genesis and rollup file. The gateway displays the new op-node pin.

**Registry measurements.** Using the anonymous pull token and OCI index GET described in R-0036, all four tags returned HTTP 200. Each index body’s SHA-256 matched its Docker-Content-Digest header. Each index carried revision `f3c48c1da1119dcacdd824798737b26e3998a1e2`. The linux/amd64 descriptor is listed separately from the multi-platform index used in both image files.

| Tag | Index SHA-256 | linux/amd64 SHA-256 | Annotated Git tag object |
| --- | --- | --- | --- |
| op-reth:v2.11.0 | f0c8d8932848b4ea5f970c77989c26e4753cbba714479cad018b1b711350db0c | 4e43712cfc725d1d3fec797d24f62a65bdf3d3ac05ecccaf245d626cb5b73813 | 24cb801a8b9473e6e20908099e72faa97771b7a2 |
| op-node:v1.22.0 | 78aca3c5c2f9f075199a17c2bb12f116d89a14a71812aa0367aa5994ea42c88f | 1b7c79aee34f3226a02b965629aaf9726c5236f7f131c3187664c8504cc81e80 | 0452c554450aeb23cfad671b5a40a5c1438a4ca7 |
| op-reth:v2.11.0-rc.1 | 6ba9790d902f701546fc998355987dfa9210e08c8785fdbb6551330a00e181e9 | 8c41dd2f426ff5e3c59c1b10b95a519bc94adf0488df0d55482a6eb0081a2c13 | cd830eb933cafb494e0f9ff1b37bf1373d646523 |
| op-node:v1.22.0-rc.2 | 8dc4c833d20f33bae41a6e6f1813a6e595438c4179dc8dd5398f29fb31f2f518 | 85492845cb97c6ad324dddde4dd59488237530b68406dce5bc5b2dc57d1ef6ba | 361e1e14c54f06024877dcb23ed9bd15425d6110 |

Independent `git ls-remote --tags` reads of the Optimism repository peeled all four objects to the revision above. The reth linux/amd64 manifest and config body hashes matched their descriptors. The config’s user, entrypoint, command and environment are recorded in Dockerfile.reth. Both startup checks require a release version as well as a commit because each candidate shares its release commit.

**Release review.** Chain 852 uses custom files. The Lagoon schedules, OP/Unichain interop pairs, supernode follow requirement and removal of the Boba/Celo built-in genesis specs do not apply. Neither Lagoon nor Karst is scheduled here. [op-reth release](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.11.0) · [op-node release](https://github.com/ethereum-optimism/optimism/releases/tag/op-node/v1.22.0)

- op-reth updates the OP fork of reth to op-v2.8.1-0, inheriting networking, storage, trie and RPC fixes. Inspection of the entrypoint, Compose and Render configuration found no `--ws.origins` or `--txpool.minimum-priority-fee`. The new origin checks and legacy/EIP-2930 fee-floor enforcement require those options.
- Both starts pass `--rpc.gascap=60000000`. Calls omitting gas now honor that cap. The binary changes JavaScript tracer timeouts and cancellation, empty-account output and Parity trace results. Public reads use the method filter. The single-container EL binds loopback, where reth now serves uncompressed HTTP responses.
- Metrics now cap concurrent requests at four, support gzip and rename trie cursor duration histograms. Neither start requests the metrics endpoint. Both omit `--engine.storage-worker-count` and `--engine.account-worker-count`, so proof workers use automatic per-block sizing. Startup does not invoke the offline prune, stage drop or db clear commands that now fail on unreadable configuration.
- The three configuration sources omit all four rejected flags (`--snap.v2`, `--cpu-cores`, `--engine.prewarm-reuse`, `--debug.lazy-kzg-settings`) and the prewarm environment override. The engine retries an Isthmus withdrawals-root storage failure via an error response. Neither start sets a custom prune minimum distance for the storage-v2 restart panic case or enables conditional transaction submission, whose expiry handling changed.
- op-node handles a missing engine payload, null L1 receipt log, null follow-source sync status, missing Isthmus withdrawals root in an output-root query, and missing L1 base fee as errors. The verifier derives from Sepolia and omits `--l2.follow.source`. Both starts disable P2P. The libp2p 0.52.0 and pubsub 0.18.0 updates require no new flags.

**Rollback.** Revert the pin change to restore the R-0036 release indexes, then use the operator’s manual deployment procedure. Downgrade compatibility with a disk already opened by v2.11.0 is unverified. Use the existing snapshot recovery procedure if the older client cannot reopen it.

**CI.** On implementation commit `b5b6ef3`, all three [Tests jobs](https://github.com/StephenForte/fortel2-replica/actions/runs/47382973640) and both [security scans](https://github.com/StephenForte/fortel2-replica/actions/runs/47382973908) passed. The image job took 1m39s (17:04:25–17:06:04 UTC), built all nine existing exact apk pins, and booted against the placeholder L1. The release layer’s installed package database reports Wolfi glibc-2.44 version 2.44-r31. Verbatim binary output and startup checks:

```text
op-reth Version: 2.11.0
Commit SHA: f3c48c1da1119dcacdd824798737b26e3998a1e2
Build Timestamp: 1795708719
Build Features: unknown
Build Profile: maxperf

op-node version v1.22.0-f3c48c1d-1795708719

op-reth pin ok: op-reth Version: 2.11.0 / Commit SHA: f3c48c1da1119dcacdd824798737b26e3998a1e2
op-node pin ok: v1.22.0 commit f3c48c1d
```

The smoke exercises startup on a scratch volume. Live derivation and reuse of the Render disk require a separate deployment.

**Deploy.** Not done. The operator owns the D-0152 canary decision and deployment after review.

**Deployed 2026-12-04 (update to the paragraph above).** PR #106 merged at `e0330ff5` (09:17:33 PT). The Mac sequencer moved to the same versions at 08:47 PT (ForteL2 D-0180). The operator waived the D-0152 canary for this bump, as for R-0033, R-0034 and R-0036, and ran Manual Deploy on `fortel2-replica-reth`: deploy `dep-dc9fbsvavr4c73b4gvlg`, trigger `manual`, started 09:18:43 PT, live 09:19:50 PT (Render API). Auto-deploy is off on that service. Same `/data` disk, no env change, no Blueprint apply. The gateway `fortel2-replica-rpc` auto-deployed the merge commit (`dep-dc9fbc0ae00c739fta9g`, trigger `new_commit`, live 09:17:57 PT), so `/status` showed the new pinned op-node about two minutes before the replica ran it.

Boot log, read through the Render API (app logs of `fortel2-replica-reth`, from 09:17 PT):

```text
op-reth pin ok: op-reth Version: 2.11.0 / Commit SHA: f3c48c1da1119dcacdd824798737b26e3998a1e2
snapshot: datadir already has db/; skipping restore (set RETH_SNAPSHOT_FORCE=1 to replace)
op-node pin ok: v1.22.0 commit f3c48c1d
```

Planner checks from the Mac, through the public read `fortel2-replica-rpc`:

- 09:20:52 PT: `web3_clientVersion` = `op-reth/v2.11.0-f3c48c1d/x86_64-linux`. Before the deploy it was `op-reth/v2.10.0-65e80332/x86_64-linux`.
- Block hash and state root match the sequencer (`op-reth/v2.11.0-f3c48c1d/aarch64-macos`) at 811872 (`0x5af991c9…`), 4484780 (the Mac swap point), 4484801, 4485351 and 4485550.
- The head advanced twice after the deploy: 4485551 (age 463 s at 09:20:52) → 4485731 at 09:22:07 → 4485911 at 09:26:09 with head age 59 s. 4485911 equalled the sequencer's safe head at that moment; hash and state root match at 4485910 and 4485911. The replica follows the safe head, which moves about every six minutes with the batcher, so a head age of several minutes between batches is normal.
- `eth_sendRawTransaction` through the public read returns `-32601 method not allowed`. `eth_chainId` is `0x354` on both `fortel2-replica-rpc` and `fortel2-sequencer-rpc`.
- `/status` returns 200 and serves `PIN_OP_NODE_VERSION = "v1.22.0"`. The page was not opened in a browser.

Not verified: a downgrade to v2.10.0 on this disk, and memory use on the Standard plan after the bump.

Next free R-id is **R-0038**.

## R-0038 — replica op-reth v2.12.0 (op-node unchanged)

*2026-12-10 · supersedes the op-reth pin in R-0037.*

The sequencer switched to op-reth v2.12.0 at 07:06 Pacific (ForteL2 D-0181). Both replica image consumers pin the release index below. The op-node v1.22.0 pin remains at `f3c48c1da1119dcacdd824798737b26e3998a1e2`.

**Registry measurements.** Anonymous OCI GETs returned index bodies whose SHA-256 matched Docker-Content-Digest. The linux/amd64 manifest, config and release layer body hashes matched their descriptors. Both indexes carry revision `1f6ece6047a088756618670394508505591cfcc6`. Git independently peeled the annotated tag objects below to that commit.

| op-reth tag | Index SHA-256 | linux/amd64 manifest SHA-256 | linux/amd64 config SHA-256 | Git tag object |
| --- | --- | --- | --- | --- |
| v2.12.0 | 3e192984391b0d8226c567c37621c820baf5d0a78420b34c37b4db5ec9841ce9 | bf3e702c169ae0f1f011c68b26da7bceaa400fe3dacdada4328f5cdd31194f59 | aee82c8247ecbbcfc6eab6deeb1a8c3b88a427a565b6fb00de668746ec57ebfb | 4f5cb465c96e00394efb3390d77abf63be138bf1 |
| v2.12.0-rc.1 | 1159bc11043ad530113109bfc7a4417affd60ccfd62f8f07dd2c1a08b3cf1bbf | 78b6403eb4d3fac963dc4ab2f4c5f7996c400608670f19aa42b871b65b8bcc19 | 290af53eb3a5ad0d7c11f9bbfb2e58eccba7df48e997b82379134780ec8e4702 | d1e717447814ee0f29c9fe4af0d29a06c5bfc6fb |

**Runtime.** Both releases use Wolfi. Compared with v2.11.0, the config retains user 0, entrypoint `/usr/local/bin/op-reth`, absent Cmd, and the PATH and SSL_CERT_FILE values recorded in Dockerfile.reth. The release layer's apk database shows the following package changes. Package names and all other package versions match.

| Base packages | v2.11.0 | v2.12.0 |
| --- | --- | --- |
| ca-certificates, ca-certificates-bundle | 20261020-r1 | 20261118-r0 |
| glibc-2.44, glibc-2.44-locale-posix, ld-linux-2.44, libcrypt1-2.44 | 2.44-r31 | 2.44-r32 |
| openssl-4.0, openssl-4.0-libcrypto, openssl-4.0-libssl | 4.0.3-r8 | 4.0.4-r1 |
| openssl-provider-legacy-allowed | 4.1.0-r1 | 4.1.1-r0 |

**Release review.** On chains scheduling Lagoon, a node without an interop filter rejects interop transactions from its pool. Case-insensitive inspection of chain 852's genesis and rollup JSON found zero Lagoon, interop or Karst entries. The verifier keeps its existing flags, including the 60M RPC gas cap. The release also changes interop pool validation, shortens sequencer-forwarding transport errors and fixes peer bans for empty responses during sync. [Upstream release](https://github.com/ethereum-optimism/optimism/releases/tag/op-reth/v2.12.0)

**Image gate.** The linux/amd64 build and scratch-volume boot passed on `e3113d3`. The job printed the following version block and startup lines. [Build op-reth image and boot-smoke](https://github.com/StephenForte/fortel2-replica/actions/runs/48579399398/job/149268670200)

```text
op-reth Version: 2.12.0
Commit SHA: 1f6ece6047a088756618670394508505591cfcc6
Build Timestamp: 1796678324
Build Features: unknown
Build Profile: maxperf

op-reth pin ok: op-reth Version: 2.12.0 / Commit SHA: 1f6ece6047a088756618670394508505591cfcc6
op-node pin ok: v1.22.0 commit f3c48c1d
```

**Deployment.** The operator owns the D-0152 canary or waiver and deployment after review. Scratch-volume CI covers startup. Live derivation, reuse of the Render disk and downgrade compatibility require separate evidence.

**Deployment (2026-12-10).** PR #108 merged at `8a327c6b`. The operator ran Manual Deploy without a canary service. Render API: deploy `dep-dcdd76rm8hqs73a33sj0`, trigger `manual`, live 08:31:26 PT. The boot log shows `op-reth pin ok: op-reth Version: 2.12.0 / Commit SHA: 1f6ece6047a088756618670394508505591cfcc6`, `snapshot: datadir already has db/; skipping restore`, and `op-node pin ok: v1.22.0 commit f3c48c1d`. It has no `Interop is scheduled` line. Planner checks through the public read:

- 08:34:12 PT: `web3_clientVersion` = `op-reth/v2.12.0-1f6ece60/x86_64-linux`.
- Block hash and state root match the ForteL2 sequencer at 811872, 4741003, 4743293, 4743492, 4743493, 4743600 and 4743673.
- The head equalled the sequencer's safe head (4743493, age 179 s at 08:34:12) and advanced to 4743673 with the next batch (age 38 s at about 08:38 PT).

The existing disk was reused; live derivation continues on it. Not verified: a downgrade to v2.11.0 on this disk. ForteL2 record: D-0181 update.

Next free R-id is **R-0039**.

## R-0039 — Public RPC filter caps upstream replies and drops log/block filters

*2026-12-25*

`rpc-method-filter.py` is the public replica door and the sequencer-read door. Two unauthenticated request shapes could exhaust memory on those processes.

**Upstream replies.** Inbound bodies stay capped at `MAX_BODY_BYTES` (1 MiB). `_forward` now streams the upstream body with an 8 MiB `MAX_RESPONSE_BYTES` budget, including the `HTTPError` path. A declared `Content-Length` over that budget is rejected without reading. An oversize reply is HTTP 502 with JSON-RPC `-32000`; the filter does not return a truncated body as success. Mixed-batch assembly uses the same budget. 8 MiB is larger than the request cap because a small request (`eth_getLogs`, a full block, a batch) can produce a larger reply, and live chain-852 blocks are only a few kilobytes.

**Filter methods.** `eth_newFilter`, `eth_newBlockFilter`, `eth_getFilterChanges`, `eth_getFilterLogs`, and `eth_uninstallFilter` leave the public allowlist. They stay in the T5-D1 source set and are subtracted the same way as `eth_sendRawTransaction`. Clients that need logs use `eth_getLogs`. JSON-RPC notifications (no `id`) are never forwarded, including allowlisted methods, so a caller cannot create EL work without a correlated response.

This is an allowlist and buffering change in the vendored filter. It is not a rate limiter (R-0003). R-0007 still holds: `eth_getLogs`, `eth_call`, and `eth_getProof` stay unweighted, and a batch still counts as one HTTP request. ForteL2 `scripts/rpc-method-filter.py` needs the same security fix.

Next free R-id is **R-0040**.

## R-0040 — Filter rejects a short Content-Length upstream body

*2026-12-25*

R-0039 streams upstream replies with `HTTPResponse.read(n)`. That call returns `b""` on premature EOF and does not raise `IncompleteRead`. If the upstream declared `Content-Length` and closed after fewer bytes, the filter could return HTTP 200 with truncated JSON. After EOF, `read_upstream_bounded` now requires the declared length. A short body is HTTP 502 with JSON-RPC `-32000` `upstream response truncated`. The 8 MiB cap is unchanged.

## R-0041 — Default to standard L1 receipts on QuickNode

On December 26, 2026, the ForteL2 sequencer stalled at block 5,449,022. The Mac mini's QuickNode Sepolia endpoint rejected `debug_getRawReceipts` with HTTP 403 and RPC error `-32612`. The same endpoint returned all 247 receipts for Sepolia block 12,419,785 via `eth_getBlockReceipts`. The reason for the rejection remains unconfirmed. See [ForteL2 D-0183](https://github.com/StephenForte/ForteL2/pull/325).

Switching the sequencer to `standard` restored production. Render followed the recovery batch without intervention and matched the sequencer's safe block 5,454,931 by hash. Previous Render boot logs recorded `rpckind=standard`, but the replica image fallback and Blueprint still specified `quicknode`.

Use `standard` in both places to match Compose and `.env.example`. Explicit `L1_RPC_KIND` overrides still take precedence. This changes the receipt method for unconfigured starts and leaves L1 routing alone. Do not re-apply the Blueprint.

Next free R-id is **R-0042**.

## R-0042 — The method filter bounds concurrency and duration; it still has no rate limiter

*2026-12-30 · implements ForteL2 D-0188 (RPC-2) · amends R-0003 · corrects R-0009's "Rate limit" note*

`fortel2-sequencer-rpc` is public and forwards to the live sequencer. With fakes, 150 parallel calls all reached the EL at once, and one denied method plus 200 allowed calls became 200 origin requests, because this copy unrolls a mixed batch. The origin cannot see that, so this door needs its own limits.

| Limit | Value | Door |
|---|---|---|
| POSTs with forwarded work in flight | 4 (`L2_RPC_FILTER_MAX_INFLIGHT`) | remote upstream only |
| Wait for a slot, then HTTP 503 + `Retry-After: 1` | 5 s, at most 64 waiting | remote upstream only |
| Forwarded work per POST | 40 s total | remote upstream only |
| Sending another item of a mixed batch | only with at least 30 s of the 40 s left | remote upstream only |
| Batch items | 100 | both |
| Reading a request body | 15 s total, then close | both |
| Idle connection | 120 s | both |

**Amends R-0003.** A concurrency bound is allowed inside `rpc-method-filter.py`. A per-IP limiter, a token bucket or any other rate limiter still is not; those stay on the gateway.

**Corrects R-0009.** Its "Rate limit" note is still right that this door has no rate limiter, and that `gateway/` goes in front if real traffic appears. It no longer means the door is unbounded.

**The loopback door is not capped.** SettlementOS reads the replica through it and that traffic was not measured. It keeps the 60 s per-forward timeout.

**Do not change one number alone.** 40 s stays above the origin's 30 s, otherwise this door frees a slot while the origin is still working. 100 is a floor, because `gateway/status.html` sends exactly 100. The cap is per process, so a second instance or a deploy overlap doubles it. Do not raise it without raising the origin's.

**A mixed batch stops sending once less than 30 s is left** (operator decision, 2026-12-30). A mixed batch is sent one item at a time and the origin starts a new 30 s for each. A late item could therefore still be running at the origin after this door had answered and freed its slot. In a scaled run with fakes, a cap of 4 peaked at 8 calls at the origin without this rule and 4 with it. Results already received are kept; unsent items get `-32000` `not executed: request deadline exceeded`. The cost is that a mixed batch still running after 10 s is cut short. Single calls and all-allowed batches are one forward, so the rule does not affect them. The two numbers move together: this one must not be lower than the origin's deadline.

**Remaining edges.** The 40 s covers connecting, TLS, sending and the whole reply, but Python cannot interrupt a name lookup, so a slow one is only noticed afterwards. The origin's own wait for a slot (up to 5 s) does not count against its 30 s. If all 12 origin slots are busy, an item sent with just over 30 s left could still outlast this door's slot by up to about 5 s.

One client can still take all four slots. Tip reads then return 503 and the explorer falls back to the replica. Method cost stays unweighted (R-0007).

ForteL2 RPC-1 adds the origin limits after this merges. That order is a one-time exception to the "ForteL2 first" rule, set by D-0188.

Next free R-id is **R-0043**.

## R-0043 — Refuse upstream redirects on the public sequencer door

*2026-12-31 · ForteL2 D-0188 (RPC-4) · follows R-0009 and R-0042*

The remote door sends Cloudflare Access credentials to one approved origin. Following a redirect can send those headers to another host or return a login page as a successful RPC response. Refuse every remote 3xx before urllib parses `Location`, even for the same host. Close the response without reading its body, following the redirect or logging the target. Loopback behavior is unchanged.

Return HTTP 502 with JSON-RPC `-32000` `upstream redirect refused`. Keep the caller's ID for a single request and return one error with a null ID for an all-allowed batch. In a mixed batch, keep the first non-2xx status, attach the error to the affected ID and continue under R-0042's deadline rules.

**R-0042 remaining edges.** ForteL2 RPC-1 closed the slot-wait edge. The origin now counts its wait for a slot against its 30 s. The operator confirmed RPC-1 live on 2026-12-31 (`max_inflight=12` in the origin filter's startup log). A slow name lookup can still outlast the deadline.

Next free R-id is **R-0044**.
