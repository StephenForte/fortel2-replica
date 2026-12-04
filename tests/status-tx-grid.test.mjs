import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const htmlPath = join(dirname(fileURLToPath(import.meta.url)), "../gateway/status.html");
const html = readFileSync(htmlPath, "utf8");
const START = "/* TX_GRID_LOGIC_START */";
const END = "/* TX_GRID_LOGIC_END */";
const start = html.indexOf(START);
const end = html.indexOf(END);
if (start < 0 || end < start) throw new Error("tx grid logic markers missing");
const logic = html.slice(start + START.length, end);

const api = new Function(
  logic +
    `
return {
  TX_KINDS, TX_SYSTEM_FROM, TX_INITIAL_BLOCKS, TX_INITIAL_ROWS, TX_OLDER_CHUNK,
  TX_BATCH_SIZE, TX_SYSTEM_WINDOW, TX_DOM_CAP, TX_EXPLORER_PREFIX, TX_HASH_RE,
  TX_METHOD_RE, methodSelector,
  classifyTx, codeIsPresent, addressesNeedingCode, rowsFromBlocks, chunkList,
  createInitialScan, createOlderScan, runScanLoop, nextBlockBatch, forwardBlockBatch,
  sortRows, toggleSortDir, filterRows, selectRows, emptyMessage, explorerHref,
  formatEth, shortHex, scannedLabel, systemWindowNote, capNote, progressText,
  defaultKinds, inSystemWindow, retainRows,
  shouldRunInitial, settleInitial,
};
`,
)();

function functionBody(source, name) {
  const at = source.indexOf("function " + name);
  assert.ok(at > 0, name);
  const brace = source.indexOf("{", at);
  let depth = 0;
  for (let i = brace; i < source.length; i++) {
    if (source[i] === "{") depth++;
    else if (source[i] === "}") {
      depth--;
      if (depth === 0) return source.slice(brace + 1, i);
    }
  }
  throw new Error("unclosed " + name);
}

function row(over) {
  return {
    hash: "0x" + "11".repeat(32),
    kind: "Transfer",
    blockNumber: 1,
    timestamp: 1700000000,
    from: "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    to: "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    value: "0x0",
    index: 0,
    ...over,
  };
}

async function drive(scan, nonSystemPerBlock, stopAfterBatches) {
  let batches = 0;
  const blocks = [];
  const sizes = [];
  let fetches = 0;
  const previous = globalThis.fetch;
  globalThis.fetch = () => {
    fetches++;
    return Promise.reject(new Error("fetch"));
  };
  try {
    await api.runScanLoop(scan, {
      stop: () => stopAfterBatches != null && batches >= stopAfterBatches,
      hidden: () => false,
      waitVisible: async () => {},
      async ingest(batch) {
        assert.ok(batch.length <= api.TX_BATCH_SIZE);
        assert.ok(batch.length > 0);
        batches++;
        sizes.push(batch.length);
        blocks.push(...batch);
        let found = 0;
        for (const height of batch) found += nonSystemPerBlock(height);
        return found;
      },
    });
  } finally {
    if (previous === undefined) delete globalThis.fetch;
    else globalThis.fetch = previous;
  }
  assert.equal(fetches, 0);
  return { batches, blocks, sizes, scan };
}

test("page script parses and the logic block does not touch the network or html sinks", () => {
  const script = html.match(/<script>([\s\S]*)<\/script>/);
  assert.ok(script);
  new Function(script[1]);
  assert.equal(logic.includes("https://settlementos-explorer-ihgo.onrender.com"), false);
  for (const banned of ["fetch(", "rpcBatch", "XMLHttpRequest", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) {
    assert.equal(logic.includes(banned), false, banned);
  }
  for (const sink of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) {
    assert.equal(html.includes(sink), false, sink);
  }
});

test("classifies each kind, including mixed-case addresses and a null to", () => {
  const sys = api.TX_SYSTEM_FROM;
  const mixedSys = "0x" + "DeAd".repeat(8) + "DeAd0001";
  assert.equal(mixedSys.toLowerCase(), sys);
  assert.equal(sys.slice(2).length, 40);
  assert.equal(api.classifyTx({ type: "0x7e", from: sys, to: "0xabc" }, false), "System");
  assert.equal(api.classifyTx({ type: "0x7E", from: mixedSys, to: null }, true), "System");
  assert.equal(api.classifyTx({ type: 126, from: sys.toUpperCase(), to: "0xAbC" }, false), "System");
  assert.equal(api.classifyTx({
    type: "0x7e",
    from: "0xF8b8b3b58ebac9fc530d9244c22f391e90cc8ae2",
    to: "0x481175bc15ee6e22eab97176540a98ab6a2925ef",
  }, true), "Deposit");
  assert.equal(api.classifyTx({
    type: "0x2",
    from: "0xF8B8B3B58EBAC9FC530D9244C22F391E90CC8AE2",
    to: "0x481175BC15EE6E22EAB97176540A98AB6A2925EF",
  }, true), "dApp call");
  assert.equal(api.classifyTx({
    type: "0x2",
    from: "0xF8B8B3B58EBAC9FC530D9244C22F391E90CC8AE2",
    to: "0x481175BC15EE6E22EAB97176540A98AB6A2925EF",
  }, false), "Transfer");
  assert.equal(api.classifyTx({ type: "0x0", from: "0xabc", to: null }, true), "Contract creation");
  assert.equal(api.classifyTx({ type: "0x2", from: "0xabc" }, false), "Contract creation");
  assert.equal(api.codeIsPresent("0x"), false);
  assert.equal(api.codeIsPresent("0X"), false);
  assert.equal(api.codeIsPresent("0x60806040"), true);

  const codeTo = "0x481175BC15EE6E22EAB97176540A98AB6A2925EF";
  const block = {
    number: "0xa",
    timestamp: "0x65",
    transactions: [
      { hash: "0x" + "aa".repeat(32), type: "0x2", from: "0xABC", to: codeTo, value: "0x0", transactionIndex: "0x0" },
      { hash: "0x" + "bb".repeat(32), type: "0x0", from: "0xABC", to: null, value: "0x1", transactionIndex: "0x1" },
      { hash: "0x" + "cc".repeat(32), type: "0x7e", from: mixedSys, to: "0x4200000000000000000000000000000000000015", value: "0x0", transactionIndex: "0x2" },
    ],
  };
  const rows = api.rowsFromBlocks([block], (key) => key === codeTo.toLowerCase());
  assert.deepEqual(rows.map((r) => r.kind), ["dApp call", "Contract creation", "System"]);

  const cache = new Map([[codeTo.toLowerCase(), true]]);
  const need = api.addressesNeedingCode(block.transactions, cache);
  assert.deepEqual(need, []);
  const fresh = api.addressesNeedingCode(block.transactions, new Map());
  assert.deepEqual(fresh, [codeTo.toLowerCase()]);
});

test("explorer href is the split prefix plus a 32-byte hash", () => {
  const hash = "0x" + "ab".repeat(32);
  const upper = "0x" + "AB".repeat(32);
  assert.equal(api.TX_EXPLORER_PREFIX, "https:" + "//settlementos-explorer-ihgo.onrender.com/fortel2-sepolia/tx/");
  assert.equal(api.explorerHref(hash), api.TX_EXPLORER_PREFIX + hash);
  assert.equal(api.explorerHref(upper), api.TX_EXPLORER_PREFIX + upper);
  assert.equal(api.explorerHref("javascript:alert(1)"), null);
  assert.equal(api.explorerHref(hash + "<img>"), null);
  assert.equal(api.explorerHref("0x1234"), null);
  assert.equal(api.shortHex(hash), hash.slice(0, 10) + "…" + hash.slice(-6));
});

test("sort toggles, is stable, and filter does not call fetch", () => {
  let fetches = 0;
  const previous = globalThis.fetch;
  globalThis.fetch = () => {
    fetches++;
    return Promise.reject(new Error("fetch"));
  };
  try {
    const rows = [
      row({ kind: "Transfer", hash: "0x" + "aa".repeat(32), blockNumber: 3, index: 0, timestamp: 300, from: "0xaaa", to: "0xbbb", value: "0x2" }),
      row({ kind: "Transfer", hash: "0x" + "bb".repeat(32), blockNumber: 3, index: 1, timestamp: 300, from: "0xccc", to: "0xddd", value: "0x1" }),
      row({ kind: "Deposit", hash: "0x" + "cc".repeat(32), blockNumber: 2, index: 0, timestamp: 100, from: "0xAbCdEf", to: "0x111", value: "0x5" }),
    ];
    const before = fetches;
    const desc = api.sortRows(rows, "block", "desc");
    assert.deepEqual(desc.map((r) => r.hash), [rows[1].hash, rows[0].hash, rows[2].hash]);
    const flipped = api.toggleSortDir("block", "desc", "block");
    assert.deepEqual(flipped, { key: "block", dir: "asc" });
    const asc = api.sortRows(rows, flipped.key, flipped.dir);
    assert.deepEqual(asc.map((r) => [r.blockNumber, r.index]), [[2, 0], [3, 0], [3, 1]]);
    const toKind = api.toggleSortDir("block", "asc", "kind");
    assert.deepEqual(toKind, { key: "kind", dir: "desc" });
    const kindAsc = api.sortRows(rows, "kind", "asc");
    assert.equal(kindAsc[0].kind, "Deposit");
    assert.equal(kindAsc[1].hash, rows[0].hash);
    assert.equal(kindAsc[2].hash, rows[1].hash);
    const kindDesc = api.sortRows(rows, "kind", "desc");
    assert.equal(kindDesc[0].hash, rows[0].hash);
    assert.equal(kindDesc[1].hash, rows[1].hash);
    assert.equal(kindDesc[2].kind, "Deposit");
    assert.deepEqual(rows.map((r) => r.hash), [
      "0x" + "aa".repeat(32),
      "0x" + "bb".repeat(32),
      "0x" + "cc".repeat(32),
    ]);

    const kinds = api.defaultKinds();
    assert.equal(kinds.System, false);
    const view = { kinds, query: "abcdef", sortKey: "block", sortDir: "desc" };
    const filtered = api.selectRows(rows, view, 3);
    assert.equal(filtered.rows.length, 1);
    assert.equal(filtered.rows[0].kind, "Deposit");
    view.query = "no-such-tx";
    assert.equal(api.selectRows(rows, view, 3).rows.length, 0);
    assert.equal(fetches, before);
  } finally {
    if (previous === undefined) delete globalThis.fetch;
    else globalThis.fetch = previous;
  }
});

test("filter and sort handlers do not call rpc", () => {
  for (const name of ["onTxFilter", "onTxKind", "onTxSort", "renderTxBody"]) {
    const body = functionBody(html, name);
    assert.equal(/fetch|rpcBatch|XMLHttpRequest|eth_get/.test(body), false, name);
  }
  const follow = functionBody(html, "txFollowHead");
  assert.match(follow, /forwardBlockBatch/);
  assert.equal(/\bwhile\b/.test(follow), false);
});

test("system rows stay inside the newest 200 blocks and the dom cap is 1000", () => {
  const kinds = api.defaultKinds();
  kinds.System = true;
  const rows = [
    row({ kind: "System", blockNumber: 1000, hash: "0x" + "01".repeat(32) }),
    row({ kind: "System", blockNumber: 801, hash: "0x" + "02".repeat(32) }),
    row({ kind: "System", blockNumber: 800, hash: "0x" + "03".repeat(32) }),
    row({ kind: "Transfer", blockNumber: 1, hash: "0x" + "04".repeat(32) }),
  ];
  const view = api.selectRows(rows, { kinds, query: "", sortKey: "block", sortDir: "desc" }, 1000);
  assert.deepEqual(view.rows.map((r) => r.blockNumber), [1000, 801, 1]);
  assert.match(api.systemWindowNote(true), /newest 200 scanned blocks/);
  assert.equal(api.systemWindowNote(false), "");

  const many = [];
  for (let i = 0; i < 1001; i++) {
    many.push(row({
      kind: "Transfer",
      blockNumber: i,
      index: 0,
      hash: "0x" + i.toString(16).padStart(64, "0"),
    }));
  }
  const capped = api.selectRows(many, { kinds: api.defaultKinds(), query: "", sortKey: "block", sortDir: "desc" }, 5000);
  assert.equal(capped.rows.length, 1000);
  assert.equal(capped.matched, 1001);
  assert.equal(capped.capped, true);
  assert.equal(capped.rows[0].blockNumber, 1000);
  assert.equal(api.capNote(1001, true), "Showing the first 1,000 of 1,001 matching rows.");
  assert.equal(api.retainRows(rows, 1000).some((r) => r.blockNumber === 800), false);
});

test("empty copy names the scanned range", () => {
  const onlyDapp = { "dApp call": true };
  assert.equal(
    api.emptyMessage(onlyDapp, "", 2286253, 2292975),
    "No dApp calls in blocks 2,286,253–2,292,975. Scan older to look further back.",
  );
  assert.equal(
    api.emptyMessage(api.defaultKinds(), "  AbC ", 1, 2),
    'No transactions matching "AbC" in blocks 1–2. Scan older to look further back.',
  );
  assert.equal(api.scannedLabel(10, 20), "blocks 10–20 scanned");
  assert.equal(api.formatEth("0x11c37937e08000"), "0.005");
  assert.equal(api.formatEth("0x0"), "0");
  assert.equal(api.progressText("older", 1200, 5000, 2), "Scanning older… 1,200 / 5,000 blocks · 2 non-system rows");
});

test("initial scan stops at 25 non-system rows or 2000 blocks", async () => {
  const empty = await drive(api.createInitialScan(100000), () => 0);
  assert.equal(empty.blocks.length, api.TX_INITIAL_BLOCKS);
  assert.equal(empty.batches, 20);
  assert.deepEqual(empty.sizes, Array(20).fill(100));
  assert.equal(empty.blocks[0], 100000);
  assert.equal(empty.blocks[1999], 98001);

  const dense = await drive(api.createInitialScan(100000), () => 1);
  assert.equal(dense.batches, 1);
  assert.equal(dense.blocks.length, 100);
  assert.ok(dense.scan.rows >= api.TX_INITIAL_ROWS);

  const tiny = await drive(api.createInitialScan(10), () => 0);
  assert.deepEqual(tiny.blocks, [10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0]);
  assert.deepEqual(tiny.sizes, [11]);
});

test("one Scan older click requests 5000 blocks in batches of at most 100", async () => {
  const older = await drive(api.createOlderScan(80000), () => 0);
  assert.equal(older.blocks.length, 5000);
  assert.equal(older.batches, 50);
  assert.deepEqual(older.sizes, Array(50).fill(100));
  assert.equal(Math.max(...older.sizes) <= 100, true);
  assert.equal(older.blocks[0], 79999);
  assert.equal(older.blocks[older.blocks.length - 1], 75000);

  const near = await drive(api.createOlderScan(250), () => 0);
  assert.deepEqual(near.sizes, [100, 100, 50]);
  assert.equal(near.blocks.length, 250);
  assert.equal(near.blocks[0], 249);
  assert.equal(near.blocks[near.blocks.length - 1], 0);

  const tail = await drive(api.createOlderScan(30), () => 0);
  assert.deepEqual(tail.sizes, [30]);
  assert.equal(tail.blocks[0], 29);
  assert.equal(tail.blocks[tail.blocks.length - 1], 0);
  assert.equal(api.createOlderScan(0), null);

  const stopped = await drive(api.createOlderScan(10000), () => 0, 1);
  assert.equal(stopped.batches, 1);
  assert.equal(stopped.blocks.length, 100);
  assert.equal(stopped.blocks[0], 9999);
});

test("a failed initial scan retries, and stop does not stick", () => {
  const failed = {
    newest: null, oldest: null, initialSkipped: false, stop: false,
    started: false, mode: "initial", progress: "scanning",
  };
  api.settleInitial(failed, 100, false);
  assert.equal(failed.stop, false);
  assert.equal(failed.newest, null);
  assert.equal(failed.initialSkipped, false);
  assert.equal(api.shouldRunInitial(failed), true);
  assert.deepEqual(api.forwardBlockBatch(failed.newest, 100, 100), []);

  const halted = {
    newest: null, oldest: null, initialSkipped: false, stop: true,
    started: false, mode: "initial", progress: "scanning",
  };
  api.settleInitial(halted, 100, true);
  assert.equal(halted.stop, false);
  assert.equal(halted.initialSkipped, true);
  assert.equal(halted.oldest, 101);
  assert.equal(halted.started, true);
  assert.equal(api.shouldRunInitial(halted), false);

  const partial = {
    newest: 90, oldest: 80, initialSkipped: false, stop: true,
    started: true, mode: "older", progress: "scanning", error: "Replica returned / HTTP 429",
  };
  api.settleInitial(partial, 100, true);
  assert.equal(partial.stop, false);
  assert.equal(partial.newest, 90);
  assert.equal(partial.error, "Replica returned / HTTP 429");
  assert.equal(api.shouldRunInitial(partial), false);
  assert.match(functionBody(html, "txFollowHead"), /TX\.error = null/);
  assert.match(functionBody(html, "runOlder"), /TX\.stop = false/);
  const poll = functionBody(html, "pollL2");
  assert.match(poll, /if \(shouldRunInitial\(TX\)\) void txFollowHead\(/);
  assert.match(poll, /else await txFollowHead\(/);
});

function txRow(over) {
  return {
    hash: "0x" + "ab".repeat(32),
    type: "0x2",
    from: "0xf8b8b3b58ebac9fc530d9244c22f391e90cc8ae2",
    to: "0x481175bc15ee6e22eab97176540a98ab6a2925ef",
    value: "0x0",
    transactionIndex: "0x0",
    input: "0x",
    ...over,
  };
}

function oneRow(tx, hasCode) {
  const codeTo = "0x481175bc15ee6e22eab97176540a98ab6a2925ef";
  const block = { number: "0x22e1ad", timestamp: "0x65", transactions: [tx] };
  const rows = api.rowsFromBlocks([block], (key) => hasCode && key === codeTo);
  assert.equal(rows.length, 1);
  return rows[0];
}

test("dApp method is a 4-byte selector and other kinds stay blank", () => {
  assert.equal(String(api.TX_METHOD_RE), "/^0x[0-9a-fA-F]{8,}/");
  const codeTo = "0x481175bc15ee6e22eab97176540a98ab6a2925ef";
  const call = oneRow(txRow({ input: "0x8271B6ACdeadbeef" }), true);
  assert.equal(call.kind, "dApp call");
  assert.equal(call.method, "0x8271b6ac");
  assert.match(call.method, /^0x[0-9a-f]{8}$/);
  assert.equal(api.methodSelector("dApp call", "0xF08C5761"), "0xf08c5761");

  const transfer = oneRow(txRow({
    to: "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    input: "0x8271b6ac" + "00".repeat(16),
  }), false);
  assert.equal(transfer.kind, "Transfer");
  assert.equal(transfer.method, null);

  const created = oneRow(txRow({
    to: null,
    input: "0x60806040" + "ff".repeat(40),
  }), true);
  assert.equal(created.kind, "Contract creation");
  assert.equal(created.method, null);

  const deposit = oneRow(txRow({
    type: "0x7e",
    from: "0xf8b8b3b58ebac9fc530d9244c22f391e90cc8ae2",
    input: "0x8271b6ac" + "00".repeat(8),
  }), true);
  assert.equal(deposit.kind, "Deposit");
  assert.equal(deposit.method, null);

  const traps = [
    "0xzzzzzzzzzzzz",
    "0x8271b6",
    "0x<script>alert(1)</script>",
    "0x8271b6ac<img src=x onerror=alert(1)>",
    "0xf08c5761" + "ab".repeat(60000),
  ];
  assert.ok(traps[4].length >= 100 * 1024);
  for (const input of traps) {
    const row = oneRow(txRow({ to: codeTo, input }), true);
    assert.equal(row.kind, "dApp call");
    assert.equal(Object.hasOwn(row, "input"), false);
    if (row.method == null) {
      assert.equal(row.method, null);
    } else {
      assert.match(row.method, /^0x[0-9a-f]{8}$/);
    }
    assert.ok(JSON.stringify(row).length < 500, input.slice(0, 24));
    assert.equal(JSON.stringify(row).includes("<"), false);
  }
  assert.equal(oneRow(txRow({ to: codeTo, input: traps[0] }), true).method, null);
  assert.equal(oneRow(txRow({ to: codeTo, input: traps[1] }), true).method, null);
  assert.equal(oneRow(txRow({ to: codeTo, input: traps[2] }), true).method, null);
  assert.equal(oneRow(txRow({ to: codeTo, input: traps[3] }), true).method, "0x8271b6ac");
  const huge = oneRow(txRow({ to: codeTo, input: traps[4] }), true);
  assert.equal(huge.method, "0xf08c5761");
  assert.equal(huge.method.length, 10);
});

test("method column sorts with nulls last ascending and the filter matches the selector", () => {
  let fetches = 0;
  const previous = globalThis.fetch;
  globalThis.fetch = () => {
    fetches++;
    return Promise.reject(new Error("fetch"));
  };
  try {
    const rows = [
      row({ kind: "Transfer", method: null, hash: "0x" + "11".repeat(32), from: "0x1111111111111111111111111111111111111111", to: "0x2222222222222222222222222222222222222222" }),
      row({ kind: "dApp call", method: "0xf08c5761", hash: "0x" + "22".repeat(32), from: "0x3333333333333333333333333333333333333333", to: "0x4444444444444444444444444444444444444444" }),
      row({ kind: "dApp call", method: "0x8271b6ac", hash: "0x" + "33".repeat(32), from: "0x5555555555555555555555555555555555555555", to: "0x6666666666666666666666666666666666666666" }),
    ];
    const before = fetches;
    const asc = api.sortRows(rows, "method", "asc");
    assert.deepEqual(asc.map((r) => r.method), ["0x8271b6ac", "0xf08c5761", null]);
    const flipped = api.toggleSortDir("method", "asc", "method");
    assert.deepEqual(flipped, { key: "method", dir: "desc" });
    const desc = api.sortRows(rows, flipped.key, flipped.dir);
    assert.deepEqual(desc.map((r) => r.method), ["0xf08c5761", "0x8271b6ac", null]);
    const back = api.toggleSortDir(flipped.key, flipped.dir, "method");
    assert.deepEqual(back, { key: "method", dir: "asc" });
    assert.deepEqual(rows.map((r) => r.hash), [
      "0x" + "11".repeat(32),
      "0x" + "22".repeat(32),
      "0x" + "33".repeat(32),
    ]);

    const kinds = api.defaultKinds();
    const hit = api.filterRows(rows, kinds, "8271b6");
    assert.equal(hit.length, 1);
    assert.equal(hit[0].method, "0x8271b6ac");
    const upper = api.filterRows(rows, kinds, "F08C");
    assert.equal(upper.length, 1);
    assert.equal(upper[0].method, "0xf08c5761");
    assert.equal(fetches, before);
  } finally {
    if (previous === undefined) delete globalThis.fetch;
    else globalThis.fetch = previous;
  }

  const cols = html.slice(html.indexOf("const TX_COLS = ["), html.indexOf("];", html.indexOf("const TX_COLS = [")) + 2);
  assert.match(cols, /\["to", "To"\],\s*\["method", "Method"\],\s*\["value", "Value \(ETH\)"\]/);
  assert.match(html, /placeholder="hash, from, to, or method"/);
  const rowFn = functionBody(html, "renderTxRow");
  assert.match(rowFn, /cellText\(row\.method == null \? "–" : row\.method\)/);
  assert.equal(/innerHTML|outerHTML|insertAdjacentHTML/.test(rowFn), false);
});

function versionLogic(source) {
  const START = "/* VERSION_LOGIC_START */";
  const END = "/* VERSION_LOGIC_END */";
  const at = source.indexOf(START);
  const to = source.indexOf(END);
  assert.ok(at > 0 && to > at, "version logic markers");
  return source.slice(at + START.length, to);
}

function loadVersions(S, fetchImpl) {
  const CFG = {
    replica: "/",
    sequencer: "https://fortel2-sequencer-rpc.onrender.com",
  };
  return new Function(
    "S",
    "CFG",
    "fetch",
    '"use strict";\n' + versionLogic(html) + `
return {
  formatClientVersion, pollClientVersion, pollClientVersions,
  clientVersions, PIN_OP_NODE_VERSION, VERSION_UNAVAILABLE, VERSION_INTERVAL_MS,
};
`,
  )(S, CFG, fetchImpl);
}

test("client version parsing yields a name and version, or the unavailable dash", () => {
  const api = loadVersions({}, () => Promise.reject(new Error("unused")));
  const dash = api.VERSION_UNAVAILABLE;
  assert.equal(dash, "\u2013");
  assert.equal(api.formatClientVersion("op-reth/v2.10.0-65e80332/aarch64-macos"), "op-reth v2.10.0");
  assert.equal(api.formatClientVersion("op-reth/v2.10.0-65e80332/x86_64-linux"), "op-reth v2.10.0");
  for (const raw of ["noslash", "", null, undefined, 2, { result: "op-reth/v2.10.0" }]) {
    assert.doesNotThrow(() => api.formatClientVersion(raw));
    assert.equal(api.formatClientVersion(raw), dash);
  }
});

test("a rejected version read leaves health state unchanged and is limited per endpoint", async () => {
  const seq = { unsafe: { number: 3 }, safe: { number: 2 }, finalized: { number: 1 } };
  const rep = { latest: { number: 4 }, safe: { number: 2 }, finalized: { number: 1 } };
  const errors = { sequencer: "asleep" };
  const state = { seq, rep, errors };
  const before = structuredClone(state);
  const calls = [];
  const fetchImpl = (url, opts) => {
    calls.push({ url, body: JSON.parse(opts.body), signal: opts.signal });
    return Promise.reject(new Error("sequencer asleep"));
  };
  const api = loadVersions(state, fetchImpl);
  const logic = versionLogic(html);
  assert.equal(/\bS\s*[.=]/.test(logic), false);
  assert.equal(logic.includes("rpcBatch"), false);
  // A copied fetch() throws Illegal invocation in the browser. Call it directly.
  assert.match(logic, /await fetch\(/);
  assert.equal(/=\s*fetch\b/.test(logic), false);
  const poll = functionBody(html, "pollL2");
  assert.equal(poll.includes("web3_clientVersion"), false);
  assert.equal(poll.includes("pollClientVersion"), false);
  assert.equal(/clientVersions|web3_clientVersion|PIN_OP_NODE/.test(functionBody(html, "build")), false);
  const paint = functionBody(html, "paintVersion");
  assert.match(paint, /\.textContent\s*=/);
  assert.match(paint, /\.setAttribute\(\s*"title"/);
  assert.equal(/innerHTML|outerHTML|insertAdjacentHTML/.test(paint), false);
  assert.match(html, /id="seq-client"/);
  assert.match(html, /id="rep-client"/);
  assert.match(html, /id="rep-opnode"/);
  assert.match(html, /PIN_OP_NODE_VERSION \+ " \(pinned\)"/);
  assert.equal(/loop\(\s*pollClientVersions/.test(html), false);

  await api.pollClientVersions(1_000_000);
  assert.deepEqual(state, before);
  assert.equal(state.seq, seq);
  assert.equal(state.rep, rep);
  assert.equal(state.errors, errors);
  assert.equal(api.clientVersions.sequencer.text, api.VERSION_UNAVAILABLE);
  assert.equal(api.clientVersions.replica.text, api.VERSION_UNAVAILABLE);
  assert.equal(api.clientVersions.sequencer.raw, "");
  assert.equal(api.clientVersions.replica.raw, "");
  assert.equal(calls.length, 2);
  for (const call of calls) {
    assert.equal(Array.isArray(call.body), false);
    assert.equal(call.body.method, "web3_clientVersion");
    assert.deepEqual(call.body.params, []);
    assert.ok(call.signal);
  }
  assert.deepEqual(calls.map((c) => c.url).sort(), ["/", "https://fortel2-sequencer-rpc.onrender.com"]);

  await api.pollClientVersions(1_000_000 + api.VERSION_INTERVAL_MS - 1);
  assert.equal(calls.length, 2);
  await api.pollClientVersions(1_000_000 + api.VERSION_INTERVAL_MS);
  assert.equal(calls.length, 4);
  assert.deepEqual(state, before);
  assert.equal(state.errors, errors);

  const one = loadVersions(state, fetchImpl);
  const beforeOne = calls.length;
  await one.pollClientVersion("sequencer", "https://fortel2-sequencer-rpc.onrender.com", 50);
  await one.pollClientVersion("sequencer", "https://fortel2-sequencer-rpc.onrender.com", 50 + 1000);
  assert.equal(calls.length, beforeOne + 1);
  await one.pollClientVersion("replica", "/", 50 + 1000);
  assert.equal(calls.length, beforeOne + 2);
  assert.deepEqual(state, before);
});

test("an unexpected or failed version read keeps the last good value", async () => {
  const state = { seq: { n: 1 }, rep: { n: 2 }, errors: {} };
  const before = structuredClone(state);
  let mode = "good";
  const raw = "op-reth/v2.10.0-65e80332/aarch64-macos";
  const fetchImpl = () => {
    if (mode === "good") {
      return Promise.resolve({
        ok: true,
        json: async () => ({ jsonrpc: "2.0", id: 1, result: raw }),
      });
    }
    if (mode === "odd") {
      return Promise.resolve({
        ok: true,
        json: async () => ({ jsonrpc: "2.0", id: 1, result: "not-a-version" }),
      });
    }
    if (mode === "rpc-error") {
      return Promise.resolve({
        ok: true,
        json: async () => ({ jsonrpc: "2.0", id: 1, error: { code: -32601, message: "method not allowed" } }),
      });
    }
    if (mode === "http") {
      return Promise.resolve({ ok: false, status: 429, json: async () => ({}) });
    }
    return Promise.reject(new Error("timeout"));
  };
  const api = loadVersions(state, fetchImpl);
  await api.pollClientVersions(10_000);
  assert.equal(api.clientVersions.sequencer.text, "op-reth v2.10.0");
  assert.equal(api.clientVersions.replica.text, "op-reth v2.10.0");
  assert.equal(api.clientVersions.sequencer.raw, raw);
  for (const next of ["odd", "rpc-error", "http", "timeout"]) {
    mode = next;
    await api.pollClientVersions(10_000 + api.VERSION_INTERVAL_MS * (["odd", "rpc-error", "http", "timeout"].indexOf(next) + 1));
    assert.equal(api.clientVersions.sequencer.text, "op-reth v2.10.0", next);
    assert.equal(api.clientVersions.replica.text, "op-reth v2.10.0", next);
    assert.equal(api.clientVersions.sequencer.raw, raw, next);
  }
  assert.deepEqual(state, before);
  assert.equal(Object.keys(state.errors).length, 0);

  const fresh = loadVersions(structuredClone(before), fetchImpl);
  mode = "odd";
  await fresh.pollClientVersions(80_000);
  assert.equal(fresh.clientVersions.sequencer.text, fresh.VERSION_UNAVAILABLE);
  assert.equal(fresh.clientVersions.replica.raw, "");
});

const MEASURED_HOST_VERSIONS = {
  schema: 1,
  components: {
    "op-reth": {
      version: "v2.10.0",
      raw: "op-reth Version: 2.10.0 Commit SHA: 65e803329acd2bfd6fca0b3ff2012f7c55aa1bdf",
      started_at: 1796347956,
    },
    "op-node": {
      version: "v1.21.0",
      raw: "op-node version v1.21.0-2ad37990-1795437234",
      started_at: 1796347957,
    },
    "op-batcher": {
      version: "v1.18.1",
      raw: "op-batcher version v1.18.1-f73158e5-1793585300",
      started_at: 1796347957,
    },
    "op-proposer": {
      version: "v1.18.0",
      raw: "op-proposer version v1.18.0-cc9e7187-1795615638",
      started_at: 1796347957,
    },
  },
};

function loadHostVersions(S, fetchImpl) {
  const CFG = {
    replica: "/",
    sequencer: "https://fortel2-sequencer-rpc.onrender.com",
    l1: "https://ethereum-sepolia-rpc.publicnode.com",
  };
  return new Function(
    "S",
    "CFG",
    "fetch",
    '"use strict";\n' + versionLogic(html) + `
return {
  parseHostVersions, pollHostVersions, hostComponentVersions, clientVersions,
  HOST_VERSION_KEYS, VERSION_UNAVAILABLE, VERSION_INTERVAL_MS,
};
`,
  )(S, CFG, fetchImpl);
}

test("fortel2_versions parser accepts schema 1 versions and rejects the rest", () => {
  const api = loadHostVersions({}, () => Promise.reject(new Error("unused")));
  const dash = api.VERSION_UNAVAILABLE;
  const parsed = api.parseHostVersions(MEASURED_HOST_VERSIONS);
  assert.equal(parsed["op-node"].text, "v1.21.0");
  assert.equal(parsed["op-batcher"].text, "v1.18.1");
  assert.equal(parsed["op-proposer"].text, "v1.18.0");
  assert.equal(parsed["op-node"].raw, MEASURED_HOST_VERSIONS.components["op-node"].raw);
  assert.equal(parsed["op-batcher"].raw, MEASURED_HOST_VERSIONS.components["op-batcher"].raw);
  assert.equal(parsed["op-proposer"].raw, MEASURED_HOST_VERSIONS.components["op-proposer"].raw);
  assert.equal(parsed["op-reth"], undefined);

  const custom = api.parseHostVersions({
    schema: 1,
    components: {
      "op-node": { version: "custom", raw: "built locally" },
      "op-batcher": { version: "custom", raw: "" },
      "op-proposer": { version: "custom", raw: "custom" },
    },
  });
  assert.equal(custom["op-node"].text, "custom");
  assert.equal(custom["op-node"].raw, "built locally");
  assert.equal(custom["op-batcher"].text, "custom");
  assert.equal(custom["op-proposer"].text, "custom");

  const cases = [
    ["schema 2", { schema: 2, components: MEASURED_HOST_VERSIONS.components }],
    ["null", null],
    ["undefined", undefined],
    ["number", 1],
    ["string", "v1.21.0"],
    ["array", []],
    ["missing components", { schema: 1 }],
    ["null components", { schema: 1, components: null }],
    ["array components", { schema: 1, components: [] }],
  ];
  for (const [label, result] of cases) {
    let got;
    assert.doesNotThrow(() => {
      got = api.parseHostVersions(result);
    }, label);
    for (const key of api.HOST_VERSION_KEYS) {
      assert.equal(got[key].text, dash, label + " " + key);
      assert.equal(got[key].raw, "", label + " " + key);
    }
  }

  const mixed = api.parseHostVersions({
    schema: 1,
    components: {
      "op-node": null,
      "op-batcher": { version: "<b>x</b>", raw: "<b>x</b>" },
      "op-proposer": { version: "v1.18.0", raw: "ok" },
      "op-reth": { version: "<b>x</b>", raw: "<b>x</b>" },
    },
  });
  assert.equal(mixed["op-node"].text, dash);
  assert.equal(mixed["op-batcher"].text, dash);
  assert.equal(mixed["op-batcher"].raw, "");
  assert.equal(mixed["op-proposer"].text, "v1.18.0");
  assert.equal(mixed["op-reth"], undefined);

  const logic = versionLogic(html);
  assert.match(logic, /await fetch\(CFG\.sequencer,/);
  assert.match(logic, /method:\s*"fortel2_versions"/);
  assert.equal(/=\s*fetch\b/.test(logic), false);
  const reader = functionBody(html, "readHostVersions");
  assert.equal(reader.includes("CFG.replica"), false);
  assert.equal(reader.includes("CFG.l1"), false);
  assert.equal(/=\s*fetch\b/.test(reader), false);
  const render = functionBody(html, "renderVersions");
  assert.match(render, /paintVersion\("seq-opnode", hostComponentVersions\["op-node"\]\)/);
  assert.match(render, /paintVersion\("bat-opbatcher", hostComponentVersions\["op-batcher"\]\)/);
  assert.match(render, /paintVersion\("pro-opproposer", hostComponentVersions\["op-proposer"\]\)/);
  assert.match(render, /PIN_OP_NODE_VERSION \+ " \(pinned\)"/);
  assert.equal(render.includes("op-reth"), false);
  assert.equal(functionBody(html, "build").includes("fortel2_versions"), false);
  assert.equal(functionBody(html, "pollL2").includes("fortel2_versions"), false);
  assert.match(functionBody(html, "startVersionPolling"), /pollHostVersions\(/);
  assert.equal(/loop\(\s*pollHostVersions/.test(html), false);
  assert.match(html, /id="seq-opnode"/);
  assert.match(html, /id="bat-opbatcher"/);
  assert.match(html, /id="pro-opproposer"/);
  const paint = functionBody(html, "paintVersion");
  assert.match(paint, /\.textContent\s*=/);
  assert.match(paint, /\.setAttribute\(\s*"title"/);
  assert.equal(/innerHTML|outerHTML|insertAdjacentHTML/.test(logic), false);
});

test("a rejected fortel2_versions read leaves health state unchanged and is one sequencer read a minute", async () => {
  const seq = { unsafe: { number: 9 } };
  const rep = { latest: { number: 8 } };
  const errors = { sequencer: "asleep", l1_batcher: "no" };
  const state = { seq, rep, errors };
  const before = structuredClone(state);
  const calls = [];
  let mode = "down";
  const fetchImpl = (url, opts) => {
    const body = JSON.parse(opts.body);
    calls.push({ url, body });
    if (mode === "down") return Promise.reject(new Error("door down"));
    if (mode === "error") {
      return Promise.resolve({
        ok: true,
        json: async () => ({ jsonrpc: "2.0", id: 1, error: { code: -32601, message: "method not allowed" } }),
      });
    }
    if (mode === "odd") {
      return Promise.resolve({
        ok: true,
        json: async () => ({
          jsonrpc: "2.0",
          id: 1,
          result: { schema: 2, components: MEASURED_HOST_VERSIONS.components },
        }),
      });
    }
    return Promise.resolve({
      ok: true,
      json: async () => ({ jsonrpc: "2.0", id: 1, result: MEASURED_HOST_VERSIONS }),
    });
  };
  const api = loadHostVersions(state, fetchImpl);
  const clientsBefore = structuredClone(api.clientVersions);
  await api.pollHostVersions(30_000);
  assert.deepEqual(state, before);
  assert.equal(state.seq, seq);
  assert.equal(state.rep, rep);
  assert.equal(state.errors, errors);
  assert.deepEqual(api.clientVersions, clientsBefore);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://fortel2-sequencer-rpc.onrender.com");
  assert.equal(Array.isArray(calls[0].body), false);
  assert.equal(calls[0].body.method, "fortel2_versions");
  assert.deepEqual(calls[0].body.params, []);
  for (const key of api.HOST_VERSION_KEYS) {
    assert.equal(api.hostComponentVersions[key].text, api.VERSION_UNAVAILABLE);
    assert.equal(api.hostComponentVersions[key].raw, "");
  }

  await api.pollHostVersions(30_000 + api.VERSION_INTERVAL_MS - 1);
  assert.equal(calls.length, 1);
  await api.pollHostVersions(30_000 + api.VERSION_INTERVAL_MS);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].url, "https://fortel2-sequencer-rpc.onrender.com");
  assert.equal(calls[1].body.method, "fortel2_versions");
  assert.deepEqual(state, before);

  mode = "good";
  await api.pollHostVersions(30_000 + api.VERSION_INTERVAL_MS * 2);
  assert.equal(api.hostComponentVersions["op-node"].text, "v1.21.0");
  assert.equal(api.hostComponentVersions["op-batcher"].text, "v1.18.1");
  assert.equal(api.hostComponentVersions["op-proposer"].text, "v1.18.0");
  assert.equal(
    api.hostComponentVersions["op-node"].raw,
    MEASURED_HOST_VERSIONS.components["op-node"].raw,
  );
  assert.equal(api.hostComponentVersions["op-reth"], undefined);
  const shown = structuredClone(api.hostComponentVersions);
  for (const next of ["odd", "error", "down"]) {
    mode = next;
    await api.pollHostVersions(30_000 + api.VERSION_INTERVAL_MS * (["odd", "error", "down"].indexOf(next) + 3));
    assert.deepEqual(api.hostComponentVersions, shown, next);
    assert.deepEqual(state, before, next);
    assert.deepEqual(api.clientVersions, clientsBefore, next);
  }
  assert.equal(calls.every((call) => call.url === "https://fortel2-sequencer-rpc.onrender.com"), true);
  assert.equal(calls.every((call) => call.body.method === "fortel2_versions"), true);
});

test("head follow requests at most one batch and code lookups are chunked at 100", () => {
  assert.deepEqual(api.forwardBlockBatch(100, 103, 100), [101, 102, 103]);
  const gap = api.forwardBlockBatch(100, 250, 100);
  assert.equal(gap.length, 100);
  assert.equal(gap[0], 101);
  assert.equal(gap[99], 200);
  assert.deepEqual(api.forwardBlockBatch(100, 100, 100), []);
  const addrs = Array.from({ length: 250 }, (_, i) => "0x" + (i + 1).toString(16).padStart(40, "0"));
  assert.deepEqual(api.chunkList(addrs, 100).map((part) => part.length), [100, 100, 50]);
});
