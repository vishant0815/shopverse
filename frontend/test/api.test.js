import { afterEach, beforeEach, describe, test } from "node:test";
import assert from "node:assert/strict";

import { api, ApiError, queryString, refreshAccessToken, setAccessToken, setSessionEndedHandler } from "../src/lib/api.js";

// A fake fetch: answers come from a queue, and every call is recorded.
let calls;
let answers;
const realFetch = globalThis.fetch;

function json(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  calls = [];
  answers = [];
  globalThis.fetch = async (path, init) => {
    calls.push({ path, init });
    const next = answers.shift();
    if (!next) throw new Error(`unexpected fetch to ${path}`);
    return typeof next === "function" ? next() : next;
  };
  setAccessToken(null);
  setSessionEndedHandler(() => {});
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe("api requests", () => {
  test("sends JSON with the access token", async () => {
    setAccessToken("token-1");
    answers.push(json(201, { id: 7 }));

    const data = await api("/api/v1/cart/items/", { method: "POST", body: { sku: "TSHIRT-M", quantity: 2 } });

    assert.deepEqual(data, { id: 7 });
    const { path, init } = calls[0];
    assert.equal(path, "/api/v1/cart/items/");
    assert.equal(init.method, "POST");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.headers.Authorization, "Bearer token-1");
    assert.equal(init.headers["Content-Type"], "application/json");
    assert.equal(init.body, JSON.stringify({ sku: "TSHIRT-M", quantity: 2 }));
  });

  test("public calls never send the token, and GETs have no body", async () => {
    setAccessToken("token-1");
    answers.push(json(200, []));

    await api("/api/v1/products/", { auth: false });

    assert.equal(calls[0].init.headers.Authorization, undefined);
    assert.equal(calls[0].init.body, undefined);
    assert.equal(calls[0].init.headers["Content-Type"], undefined);
  });

  test("204 No Content gives null, and non-JSON text is returned as text", async () => {
    answers.push(new Response(null, { status: 204 }), new Response("pong", { status: 200 }));

    assert.equal(await api("/api/v1/cart/items/3/", { method: "DELETE" }), null);
    assert.equal(await api("/health"), "pong");
  });
});

describe("token refresh", () => {
  test("a 401 refreshes the token once and retries with the new one", async () => {
    setAccessToken("expired");
    answers.push(json(401, { detail: "Token expired" }), json(200, { access: "fresh" }), json(200, { email: "a@b.com" }));

    const me = await api("/api/v1/users/me/");

    assert.deepEqual(me, { email: "a@b.com" });
    assert.deepEqual(calls.map((c) => c.path), ["/api/v1/users/me/", "/api/v1/auth/refresh/", "/api/v1/users/me/"]);
    assert.equal(calls[2].init.headers.Authorization, "Bearer fresh");
  });

  test("when the refresh fails the session ends and the 401 is raised", async () => {
    let ended = 0;
    setSessionEndedHandler(() => ended++);
    setAccessToken("expired");
    answers.push(json(401, { detail: "Token expired" }), json(401, { detail: "Refresh token invalid" }));

    await assert.rejects(api("/api/v1/orders/"), (error) => error instanceof ApiError && error.status === 401);
    assert.equal(ended, 1);

    // The dead token is gone: the next call goes out without it.
    answers.push(json(200, []));
    await api("/api/v1/products/");
    assert.equal(calls.at(-1).init.headers.Authorization, undefined);
  });

  test("a second 401 after the retry does not refresh again", async () => {
    answers.push(json(401, {}), json(200, { access: "fresh" }), json(401, { detail: "Still no" }));

    await assert.rejects(api("/api/v1/orders/"), /Still no/);
    assert.equal(calls.filter((c) => c.path === "/api/v1/auth/refresh/").length, 1);
  });

  test("parallel refreshes share one request, because the refresh token rotates", async () => {
    let release;
    answers.push(() => new Promise((resolve) => { release = () => resolve(json(200, { access: "shared" })); }));

    const first = refreshAccessToken();
    const second = refreshAccessToken();
    release();

    assert.deepEqual(await Promise.all([first, second]), ["shared", "shared"]);
    assert.equal(calls.length, 1);
  });
});

describe("error messages", () => {
  async function errorFor(status, body) {
    answers.push(typeof body === "string" ? new Response(body, { status }) : json(status, body));
    return api("/x", { auth: false }).then(
      () => assert.fail("expected an ApiError"),
      (error) => error,
    );
  }

  test("each error shape the services use becomes one readable sentence", async () => {
    assert.equal((await errorFor(400, { detail: "Out of stock" })).message, "Out of stock");
    assert.equal((await errorFor(409, { detail: { detail: "Coupon expired", code: "coupon_expired" } })).message, "Coupon expired");
    assert.equal((await errorFor(422, { detail: [{ msg: "Quantity too high." }, { msg: "Size missing." }] })).message, "Quantity too high. Size missing.");
    assert.equal((await errorFor(400, { non_field_errors: ["Wrong email or password."] })).message, "Wrong email or password.");
    assert.equal((await errorFor(400, { postal_code: ["Enter a valid postcode."] })).message, "postal code: Enter a valid postcode.");
    assert.equal((await errorFor(502, "Bad gateway")).message, "Bad gateway");
  });

  test("an empty or unknown body still gives a message with the status", async () => {
    assert.equal((await errorFor(500, {})).message, "Request failed (500)");
    assert.equal((await errorFor(503, "")).message, "Request failed (503)");
  });

  test("the error keeps the status, the body and any error code", async () => {
    const flat = await errorFor(409, { detail: "Sold out", code: "sold_out" });
    assert.equal(flat.status, 409);
    assert.equal(flat.code, "sold_out");
    assert.deepEqual(flat.data, { detail: "Sold out", code: "sold_out" });

    const nested = await errorFor(409, { detail: { detail: "Coupon expired", code: "coupon_expired" } });
    assert.equal(nested.code, "coupon_expired");
  });
});

describe("queryString", () => {
  test("builds a query and skips empty values", () => {
    assert.equal(queryString({ q: "red shoes", category: "", brand: null, page: undefined, sort: "price" }), "?q=red+shoes&sort=price");
  });

  test("keeps zero, which is a real value", () => {
    assert.equal(queryString({ min_price: 0 }), "?min_price=0");
  });

  test("gives nothing at all when there is nothing to send", () => {
    assert.equal(queryString({}), "");
    assert.equal(queryString({ q: "" }), "");
  });
});
