import { describe, test } from "node:test";
import assert from "node:assert/strict";

import { countdown, date, dateTime, money, orderStatus, variantLabel } from "../src/lib/format.js";

describe("money", () => {
  test("formats pounds with two decimal places", () => {
    assert.equal(money(12.5), "£12.50");
    assert.equal(money(1234.5), "£1,234.50");
  });

  test("accepts the decimal strings the API sends", () => {
    assert.equal(money("19.99"), "£19.99");
    assert.equal(money("1500.00"), "£1,500.00");
  });

  test("zero is still a price", () => {
    assert.equal(money(0), "£0.00");
    assert.equal(money("0.00"), "£0.00");
  });

  test("missing values show nothing", () => {
    assert.equal(money(null), "");
    assert.equal(money(undefined), "");
    assert.equal(money(""), "");
  });

  test("negative amounts such as refunds keep their sign", () => {
    assert.equal(money(-5), "-£5.00");
  });
});

describe("dates", () => {
  // Midday UTC is the same calendar day in every time zone from UTC-11 to UTC+11.
  const MIDDAY = "2026-11-18T12:00:00Z";

  test("date shows day, short month and year", () => {
    assert.equal(date(MIDDAY), "18 Nov 2026");
  });

  test("dateTime shows day, short month and a 24-hour time", () => {
    assert.match(dateTime(MIDDAY), /^18 Nov,? \d{2}:\d{2}$/);
  });
});

describe("orderStatus", () => {
  test("every known status has a customer-friendly label", () => {
    assert.equal(orderStatus("reserving"), "Checking stock");
    assert.equal(orderStatus("pending_payment"), "Awaiting payment");
    assert.equal(orderStatus("paid"), "Paid");
    assert.equal(orderStatus("shipped"), "Shipped");
    assert.equal(orderStatus("delivered"), "Delivered");
    assert.equal(orderStatus("cancelled"), "Cancelled");
  });

  test("an unknown status is shown as it is rather than hidden", () => {
    assert.equal(orderStatus("refunded"), "refunded");
  });
});

describe("countdown", () => {
  test("minutes and zero-padded seconds", () => {
    assert.equal(countdown(754), "12:34");
    assert.equal(countdown(65), "1:05");
  });

  test("edges of a minute", () => {
    assert.equal(countdown(0), "0:00");
    assert.equal(countdown(59), "0:59");
    assert.equal(countdown(60), "1:00");
  });

  test("a full hold of 15 minutes and more than an hour", () => {
    assert.equal(countdown(900), "15:00");
    assert.equal(countdown(3725), "62:05");
  });
});

describe("variantLabel", () => {
  test("joins colour and size", () => {
    assert.equal(variantLabel({ colour: "Navy", size: "M" }), "Navy, M");
  });

  test("leaves out whichever part is missing", () => {
    assert.equal(variantLabel({ colour: "Navy", size: "" }), "Navy");
    assert.equal(variantLabel({ colour: null, size: "UK 9" }), "UK 9");
    assert.equal(variantLabel({}), "");
  });
});
