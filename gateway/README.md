# Public RPC gateway

Diskless nginx reverse proxy for the ForteL2 replica's public read URL.
No geth, no op-node, no volume. Per-IP HTTP rate limiting lives here;
the replica method filter stays limiter-free.

Build context is this directory:

```bash
docker build -f gateway/Dockerfile -t fortel2-gw:test gateway/
docker run --rm fortel2-gw:test nginx -t
```

Listen port is `$PORT` (Render injects it; default `10000` locally).
Upstream is `$REPLICA_UPSTREAM` (default `http://fortel2-replica:10000`).

`GET /healthz` is answered locally (200, `ok\n`) and is not rate-limited.
`GET /` still proxies through to the filter's `{"ok":true,...}` body.

`GET /status` is a static live pipeline-health page (`status.html`). It
shows the same panels as ForteL2 `data/pipeline-health.json` (sequencer,
batcher, proposer, aggregate, dev sleep), plus a replica panel, and
updates every few seconds. The browser does all the polling:

| Source | Origin | Used for |
|---|---|---|
| replica | this gateway, `POST /` | replica head / safe / finalized, plus the execution client version |
| sequencer | `https://fortel2-sequencer-rpc.onrender.com` | unsafe / safe / finalized, last 15 blocks, the execution client version, and `fortel2_versions` |
| L1 | `https://ethereum-sepolia-rpc.publicnode.com` | batcher posts (60-block scan), dispute-game factory |

The Sequencer and Replica cards show that execution client version from
their own `web3_clientVersion` POST, not from the block-height batch.
The sequencer card reads the sequencer origin; the replica card reads
this gateway (`POST /`). The visible text is the client name and version
(for example `op-reth v2.10.0`); the full raw string is the hover title.
A failed, timed-out, or unrecognised read shows `–` or the last good
value and does not change the pill, the other fields, or the errors
panel. Each of those two endpoints is asked at most once a minute. The
Replica card also shows the op-node version pinned in `entrypoint-reth.sh`
(`PIN_OP_NODE_VERSION`), labelled `(pinned)`. That line is not a live read.

The Sequencer card has an op-node row, the Batcher card an op-batcher
row, and the Proposer card an op-proposer row. Those three come from one
`fortel2_versions` POST to the sequencer origin, at most once a minute.
They report what was last started on the sequencer host. The visible
text is `vX.Y.Z` or the literal `custom`; the hover title is the raw
string. The op-reth field in that reply is not shown, because the Client
row already covers the execution client. A reply whose schema is not 1,
a null component, an unrecognised version, an error, a timeout, or a
down door shows `–` or the last good value. That read does not change a
pill, any other field, or the errors panel.

The page never uses QuickNode, so it costs no L1 credits. Polling stops
while the tab is hidden. `txpool_status` is not public, so the mempool
field is always unavailable. The `Content-Security-Policy` on
`location = /status` lists these origins; change it together with the
`CFG` block in `status.html` (a test checks they match).

The header links to the same-origin deposit page (`Bridge ETH`) and
labels the chain `Sepolia testnet`. That link does not add an origin
and does not change the `/status` policy or its polling.

## Bridge (`/bridge`)

The image builds `bridge/` in a Node 22 stage (`npm ci`, then
`npm run build`) and copies the output into the nginx stage. The
runtime image stays `nginxinc/nginx-unprivileged:1.30.4-alpine`: no
Node, no volume, and no new environment variable.
`package.json` and `package-lock.json` are copied before the rest of
`bridge/` so the install layer caches. `.dockerignore` excludes
`bridge/node_modules` and `bridge/dist`, so a build on the host cannot
enter the image. The build context is still this directory.

| Route | Methods | What it serves |
|---|---|---|
| `/bridge` | GET, HEAD | Built `index.html`. `Cache-Control: no-cache`. Bridge `Content-Security-Policy` (script and style are `'self'` only). |
| `/bridge/` | GET, HEAD | `301` with `Location: /bridge`. The location is a path. nginx would otherwise emit `http://<host>:10000/bridge`, which is dead behind Render's TLS. The redirect is issued after the method check and the rate limit; any other method is `405`. |
| `/bridge/assets/` | GET, HEAD | Hashed files only. `Cache-Control: public, max-age=31536000, immutable`. `.js` is `application/javascript`, `.css` is `text/css`. A missing file is 404 and is not proxied. |
| `/bridge-config.json` | GET, HEAD | Committed `bridge/bridge-config.json`. `application/json`. `Cache-Control: no-cache`. |

Any other method on those routes is `405` and does not reach the
replica. `POST /`, `/status`, `/healthz`, the per-request resolver,
the rate limits, and CORS (still only from the method filter) are
unchanged.

Rollback is a redeploy of the previous gateway commit. The replica
disk, sequencer, and rollup config are not part of this image, so
chain state is unaffected.

## Env (contract)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `10000` (Render injects) | nginx listen port |
| `REPLICA_UPSTREAM` | `http://fortel2-replica:10000` | upstream origin, scheme included |
| `RPC_RATE` | `20r/s` | `limit_req_zone` rate |
| `RPC_BURST` | `40` | `limit_req` burst (`nodelay`) |
| `RPC_REAL_IP_HEADER` | `CF-Connecting-IP` | header carrying the client IP. Render Web Services always terminate through Cloudflare first, so this is the default — not an optional override. Set to `X-Forwarded-For` only if you need the chain; CF CIDRs are already trusted so the walk skips PoPs |
| `RPC_MAX_BODY` | `1m` | `client_max_body_size` — matches the filter's 1 MiB cap |

Do not rename these. The default for `RPC_REAL_IP_HEADER` is
`CF-Connecting-IP` because Render's edge is always Cloudflare (R-0010).

`NGINX_LOCAL_RESOLVERS`, `NGINX_SEARCH_DOMAIN`, and
`NGINX_REPLICA_UPSTREAM` are **not** operator keys. A startup script
reads this container's `/etc/resolv.conf` and envsubst injects the
derived values. Do not set them in the Dashboard, and do not point
`resolver` at `8.8.8.8` / `1.1.1.1` — `fortel2-replica` is a Render
private name and public DNS does not know it.

## Upstream DNS (replica redeploys)

A literal `proxy_pass http://fortel2-replica:10000` is resolved **once**,
at nginx config load, and cached for the life of the process. After
`fortel2-replica` redeploys it gets a new private IP; the gateway keeps
dialing the old one and every request 504s (`upstream timed out`) until
someone restarts `fortel2-replica-rpc`. That happened on 2026-08-16
(incident 1).

This image uses a variable `proxy_pass` plus `resolver` so nginx
re-queries the container's own nameserver. `valid=30s` overrides the
answer TTL (R-0035). For 30 seconds after a successful lookup, that
nginx worker serves the cached address and does not query DNS. A brief
Render resolver timeout in that window cannot 502 the request. When the
window ends, the next request queries again, so a reth redeploy's new
private IP is picked up then. The refresh clears the previous address
before the query; a timeout on that query does not fall back to it.
Each worker keeps its own cache. `resolver_timeout` stays `5s`, so a
miss still fails in about 5 seconds.

nginx's `resolver` does **not** apply `/etc/resolv.conf` `search`
domains (unlike `getaddrinfo`, which a literal `proxy_pass` uses).
G-2 (PR #32) shipped the variable form without qualifying the host
and every request failed immediately with `Host not found` (incident 2)
until it was reverted. The startup script now takes the first `search`
domain and, when `REPLICA_UPSTREAM`'s host has no dot, writes
`NGINX_REPLICA_UPSTREAM` as `scheme://host.search:port`. A host that
already contains a dot (FQDN, IPv4, operator override) is copied
through unchanged — do not double-suffix. No `search` line is not a
startup failure; the bare name is used as-is.

`GET /healthz` is still local. Real-IP / `limit_req` are unchanged.

## Real-IP scheme

The container's TCP peer is Render's proxy, not the client. The limiter
key is therefore **not** bare `$remote_addr` / `$binary_remote_addr`.

1. `real_ip_header` reads `RPC_REAL_IP_HEADER` (default `CF-Connecting-IP`).
2. `set_real_ip_from` trusts RFC1918, loopback, link-local, CGNAT, **and
   Cloudflare's published CIDRs**. Render's edge is always Cloudflare
   (platform DDoS, not the optional operator orange-cloud). Without those
   CIDRs, an `X-Forwarded-For` walk stops on the CF PoP and every client
   at that PoP shares one 20 r/s bucket.
3. `real_ip_recursive on` walks `X-Forwarded-For` from the **right** and
   takes the first address that is not trusted. Leftmost is ignored
   because Render **appends** to XFF and a client can spoof the left side.
4. After that rewrite, `$remote_addr` is mapped to `$rpc_limit_key`.
   An empty value becomes `0.0.0.0` so `limit_req` never sees an empty
   key (empty keys disable the limiter silently).
5. If the header is absent or the peer is not in the trust list, the
   key falls back to the TCP peer. Still limited; possibly one shared
   bucket. That is fail-safe, not fail-open.

Operator orange-cloud in front of the `onrender.com` hostname is a
**second** Cloudflare hop. Leave `RPC_REAL_IP_HEADER=CF-Connecting-IP`
(their edge overwrites it with the same client). Do not treat
"Cloudflare is off" as the Render default — it never is.

## Post-deploy verification

The true chain can only be confirmed on the live Web Service. After
`fortel2-replica-rpc` is up, do this before pointing a custom domain
at it. Platform Cloudflare is already in the path.

### 1. Local health (no replica, no limiter)

```bash
curl -sS -D- https://<gateway-host>/healthz
# HTTP/2 200
# body: ok
```

A 502 here means the gateway process is down, not the replica.

### 2. Proxy through to the filter

```bash
curl -sS https://<gateway-host>/
# {"ok":true,"upstream":"http://127.0.0.1:8546","allowed":...}
```

```bash
curl -sS https://<gateway-host> -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}'
# result: "0x354"
```

### 3. Read the access log (Render → Logs)

Each proxied request logs:

```
<resolved> key=<limit-key> peer=<tcp-peer> POST / 200 xff="..." cf="..."
```

| Field | What it is |
|---|---|
| first column / `key=` | the rate-limit bucket (post-`real_ip`, never empty) |
| `peer=` | the TCP hop nginx actually accepted (`$realip_remote_addr`) |
| `xff=` | raw `X-Forwarded-For` |
| `cf=` | raw `CF-Connecting-IP` (always set on a Render Web Service) |

### Working vs wrong key vs limiter off

**Working.** Two requests from two networks show two different `key=`
values. `key=` matches `cf=` (a public client IP), not a `10/8` Render
hop and **not** a Cloudflare PoP (`104.16.0.0/13`, `172.64.0.0/13`,
`162.158.0.0/15`, …). `peer=` is the Render proxy and stays the same
across clients. A single client bursting well past `RPC_BURST` gets
HTTP **429**; a second client on a different IP is unaffected.

**Limiting the wrong key (shared bucket).** Every request has the same
`key=`, and that value equals `peer=` (a Render address). Two ordinary
users together trip 429s at ~20 r/s combined. Single-client smoke tests
still look fine. Typical cause: the real-IP header is missing and the
peer is not in the trust list. Do not "fix" this by trusting `0.0.0.0/0`
(that takes the spoofable leftmost XFF entry).

**Limiting the Cloudflare PoP (the easy miss).** `key=` is a public IP
that does **not** match `cf=`, and matches the rightmost `xff=` entry
(a CF edge such as `104.22.x.x`). Many clients at one PoP share a
bucket; two users on different ISPs in the same city can trip 429s
together. This is the default-`X-Forwarded-For` + private-only trust
list failure. This image defaults to `CF-Connecting-IP` and trusts CF
CIDRs so an XFF override still walks past the PoP. If you still see
this, the running config is stale or CF republished ranges.

**Limiter silently off.** `key=` is empty or `-`. A burst never 429s.
This image maps empty → `0.0.0.0`, so this should not happen. If it
does, the running config is not this template.

### 4. Burst (expect 429)

```bash
# well past RPC_BURST=40; some responses must be HTTP 429
for i in $(seq 1 80); do
  curl -sS -o /dev/null -w '%{http_code}\n' https://<gateway-host> \
    -H 'content-type: application/json' \
    -d '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' &
done
wait
```

### 5. Resolver + search qualification (after every gateway deploy)

Shell into `fortel2-replica-rpc` and confirm nginx is using this
container's nameserver **and** a search-qualified upstream — not a
public resolver, and not the bare short name G-2 queried:

```bash
cat /etc/resolv.conf
nginx -T 2>&1 | grep -E 'resolver |proxy_pass |set \$replica_upstream'
```

| What you see | Meaning |
|---|---|
| `resolver` lists the `nameserver` address(es) from `resolv.conf` and `valid=30s` | correct; not `8.8.8.8`; the 30s cache override is on (R-0035) |
| `resolver` with no `valid=` | TTL-only cache; a brief DNS timeout 502s again |
| `set $replica_upstream http://fortel2-replica.<search>:10000;` where `<search>` is the first `search` token | search applied; this is the G-3 success shape |
| `set $replica_upstream http://fortel2-replica:10000;` (bare, no dot in host) | search line missing or unused — the G-2 failure shape if Render needs search |
| `set $replica_upstream http://fortel2-replica.<search>.<search>:10000;` | double-qualified; a dotted host was suffixed again |
| `proxy_pass $replica_upstream$request_uri;` | per-request re-resolve is on |
| `proxy_pass http://fortel2-replica:10000;` (literal, no variable) | incident 1 is back; this image is not running |

Then curl the public URL. `result: "0x354"` is success.

| Live failure | Likely cause |
|---|---|
| `502` + `Host not found` in the error log | nginx queried a name the resolver does not know — search missing, wrong, or double-suffixed (incident 2) |
| `502` in ~5005 ms + `could not be resolved (110: Operation timed out)` | Render DNS timed out on a cache miss (`resolver_timeout 5s`). A lookup still inside `valid=30s` does not query and cannot hit this. A request more than 30s after the last success on that worker still can (R-0035) |
| `504` + `upstream timed out ... while connecting to upstream, upstream: "http://<old-ip>:10000/"` | resolver is not re-querying; literal `proxy_pass` or no `resolver` (incident 1). For up to 30s after a reth IP change, a still-valid cache dials the previous address the same way |
| `200` / `429` through a replica-only redeploy, gateway not restarted | both incidents actually fixed |

Then, **without restarting the gateway**, redeploy only `fortel2-replica`
and curl the public URL through that window. Expect `200` / `429` —
not `504`, and no `upstream timed out` in the gateway error log. A
manual gateway restart "fixing" it is the old bug, not a success.

A request already in flight to the old IP can still fail at the moment
of switchover. After that, the residual window is `valid=30s`: nginx
keeps dialing the cached address until that window ends, then the next
request resolves again. A reth private-IP change is therefore visible
within 30 seconds. During those 30 seconds a connect to the old IP can
504 (`proxy_connect_timeout` is 10s). That is the cost of surviving a
DNS timeout; 30s is the short end of the 30–60s range so the stale-IP
window stays small.

## DNS timeouts (R-0035)

From 2026-11-19 22:30Z through 2026-11-22 22:30Z the live gateway
(instance `fps8k`, started by the PR #98 auto-deploy; the nginx template
in that deploy was unchanged) logged
`fortel2-replica-reth.<search> could not be resolved (110:
Operation timed out)`. The matching access line is HTTP 502 in ~5005 ms
with a 298-byte (no `Referer`) or 343-byte HTML body. `/healthz` stays
200 because it never resolves the upstream. reth did not restart.
`resolver_timeout 5s` is the 5 seconds. `valid=30s` makes a worker reuse
its last good address for 30 seconds so a timeout inside that window
does not 502.

How to tell the deploy worked: `nginx -T` shows `valid=30s` on the
`resolver` line and `resolver_timeout 5s`. While `/status` is open it
polls the replica every 4 seconds, which keeps that worker's cache warm,
and those polls should stop producing the 5005 ms 502 during a blip that
falls inside the window. A request on a worker whose last success is
older than 30 seconds still queries DNS and can still 502 once. The
hourly `Python-urllib/3.15` watcher is not in this repo, so this image
does not retry that client.

## Local run (dummy upstream)

nginx re-resolves via the container resolver and **does not read
`/etc/hosts`**. `host.docker.internal` from `--add-host` will 502.
Use the numeric host-gateway IP (an IPv4 literal has a dot, so the
startup script will not append a search suffix):

```bash
# terminal 1 — stand-in for the replica filter
python3 -m http.server 18080
# terminal 2
docker build -f gateway/Dockerfile -t fortel2-gw:test gateway/
HOST_IP=$(docker run --rm --add-host=host.docker.internal:host-gateway \
  fortel2-gw:test awk '$2=="host.docker.internal"{print $1; exit}' /etc/hosts)
docker run --rm -p 10000:10000 \
  --add-host=host.docker.internal:host-gateway \
  -e REPLICA_UPSTREAM=http://${HOST_IP}:18080 \
  fortel2-gw:test
curl -sS http://127.0.0.1:10000/healthz   # ok
```

On Linux, `--add-host=host.docker.internal:host-gateway` is what makes
that `HOST_IP` line work if the upstream is on the host.
