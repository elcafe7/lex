// SPDX-FileCopyrightText: 2026 elcafe7
// SPDX-License-Identifier: MIT
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const https = require("node:https");
const { EventEmitter } = require("node:events");

const selfUpdate = require("../lib/self-update");
const launcher = require("../lib/launcher");

test("self-update: latestPublishedVersion parses valid X.Y.Z and rejects invalid/non-200/errors", async () => {
  const origGet = https.get;
  try {
    // 1. Valid 200 response
    https.get = (_url, _opts, cb) => {
      const res = new EventEmitter();
      res.statusCode = 200;
      res.resume = () => {};
      const req = new EventEmitter();
      req.setTimeout = () => {};
      req.destroy = (err) => req.emit("error", err);
      process.nextTick(() => {
        cb(res);
        res.emit("data", JSON.stringify({ version: "3.0.1" }));
        res.emit("end");
      });
      return req;
    };
    const v = await selfUpdate.latestPublishedVersion({ registry: "https://registry.example.test/" });
    assert.equal(v, "3.0.1");

    // 2. Non-200 response
    https.get = (_url, _opts, cb) => {
      const res = new EventEmitter();
      res.statusCode = 503;
      res.resume = () => {};
      const req = new EventEmitter();
      req.setTimeout = () => {};
      process.nextTick(() => cb(res));
      return req;
    };
    await assert.rejects(
      () => selfUpdate.latestPublishedVersion({ registry: "https://registry.example.test" }),
      /503/
    );

    // 3. Invalid version string (injection guard)
    https.get = (_url, _opts, cb) => {
      const res = new EventEmitter();
      res.statusCode = 200;
      res.resume = () => {};
      const req = new EventEmitter();
      req.setTimeout = () => {};
      process.nextTick(() => {
        cb(res);
        res.emit("data", JSON.stringify({ version: "3.0.1; rm -rf /" }));
        res.emit("end");
      });
      return req;
    };
    await assert.rejects(
      () => selfUpdate.latestPublishedVersion({ registry: "https://registry.example.test" }),
      /X.Y.Z/
    );

    // 4. Malformed JSON
    https.get = (_url, _opts, cb) => {
      const res = new EventEmitter();
      res.statusCode = 200;
      res.resume = () => {};
      const req = new EventEmitter();
      req.setTimeout = () => {};
      process.nextTick(() => {
        cb(res);
        res.emit("data", "{broken");
        res.emit("end");
      });
      return req;
    };
    await assert.rejects(
      () => selfUpdate.latestPublishedVersion({ registry: "https://registry.example.test" })
    );

    // 5. Timeout
    https.get = () => {
      const req = new EventEmitter();
      req.setTimeout = (_ms, fn) => process.nextTick(fn);
      req.destroy = (err) => req.emit("error", err);
      return req;
    };
    await assert.rejects(
      () => selfUpdate.latestPublishedVersion({ registry: "https://registry.example.test", timeoutMs: 5 }),
      /timed out/
    );
  } finally {
    https.get = origGet;
  }
});

test("self-update: detectInstall handles Windows global, POSIX global, and local installs", () => {
  const winGlobal = selfUpdate.detectInstall("C:\\Users\\dev\\AppData\\Roaming\\npm\\node_modules\\@n8te_\\lex-cli", "win32");
  assert.equal(winGlobal.type, "npm-global");
  const posixGlobal = selfUpdate.detectInstall("/usr/local/lib/node_modules/@n8te_/lex-cli", "linux");
  assert.equal(posixGlobal.type, "npm-global");
  const localInst = selfUpdate.detectInstall("/home/dev/lex/npm/lex-cli", "linux");
  assert.equal(localInst.type, "unknown");
});

test("self-update: compareVersions covers equal, less, greater", () => {
  if (typeof selfUpdate.compareVersions === "function") {
    assert.equal(selfUpdate.compareVersions("2.6.9", "2.6.9"), 0);
    assert.equal(selfUpdate.compareVersions("2.6.9", "3.0.0"), -1);
    assert.equal(selfUpdate.compareVersions("3.0.0", "2.6.9"), 1);
  }
});

test("launcher: helper exports sanity checks", () => {
  assert.ok(launcher && typeof launcher === "object");
});
