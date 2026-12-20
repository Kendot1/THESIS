"use strict";
// This preloader guards compiler and offline Node fixtures. One existing
// deadline test uses an owned localhost listener; no real upstream is needed.
const net = require("node:net");
const local = new Set(["127.0.0.1","::1","[::1]","::ffff:127.0.0.1","localhost"]);
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function(...given) {
  const args = Array.isArray(given[0]) ? given[0] : given;
  const first = args[0];
  const host = typeof first === "number" ? (typeof args[1] === "string" ? args[1] : "localhost")
    : first && typeof first === "object" && !first.path ? first.host ?? first.hostname ?? "localhost" : undefined;
  if (!local.has(host)) throw new Error("Offline QA refused a non-loopback socket");
  return connect.apply(this,given);
};
const fetchOriginal = globalThis.fetch;
globalThis.fetch = function(input,...rest) {
  const target = new URL(typeof input === "string" ? input : input.url ?? input.href);
  if (!local.has(target.hostname)) throw new Error("Offline QA refused a non-loopback URL");
  return fetchOriginal(input,...rest);
};
