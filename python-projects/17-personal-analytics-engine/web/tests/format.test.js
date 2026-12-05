import { clock, count, error, minutes, percent, value, weekdayDate } from "../src/lib/format.js";

test("minutes are written as the command line writes them", () => {
  expect([0, 59.4, 59.6, 60, 125, 1439].map(minutes)).toEqual(["0 min", "59 min", "1 h 00 min", "1 h 00 min", "2 h 05 min", "23 h 59 min"]);
  expect([null, undefined, NaN].map(minutes)).toEqual(["–", "–", "–"]);
});

test("clock times past midnight say so", () => {
  expect(clock(9.5)).toBe("09:30");
  expect(clock(25.75)).toBe("01:45 (next day)");
  expect(clock(23.9999)).toBe("00:00 (next day)");
  expect(clock(0)).toBe("00:00");
  expect(clock(null)).toBe("–");
});

test("counts keep one decimal below ten and group thousands", () => {
  expect([3.5, 3, 12.4, 1234, 0.25].map(count)).toEqual(["3.5", "3", "12", "1,234", "0.3"]);
});

test("a value is written in its unit, and a clock error in minutes", () => {
  expect(value(90, "min")).toBe("1 h 30 min");
  expect(value(8.25, "clock")).toBe("08:15");
  expect(value(120.4, "words")).toBe("120 words");
  expect(value(7, "count")).toBe("7");
  expect(error(0.5, "clock")).toBe("30 min");
  expect(error(12, "min")).toBe("12 min");
  expect(error(null, "clock")).toBe("–");
});

test("percent and dates", () => {
  expect(percent(0.454)).toBe("45%");
  expect(percent(null)).toBe("–");
  expect(weekdayDate("2026-05-25")).toBe("Mon 2026-05-25");
  expect(weekdayDate("2026-05-24")).toBe("Sun 2026-05-24");
});
