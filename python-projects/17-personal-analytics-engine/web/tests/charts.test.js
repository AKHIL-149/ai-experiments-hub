import { forecastFigure, rgba, themed } from "../src/lib/charts.js";
import { FIXTURES, clone } from "./helpers.js";

const THEMES = FIXTURES.report.themes;

test("rgba", () => {
  expect(rgba("#257de0", 0.18)).toBe("rgba(37, 125, 224, 0.18)");
});

test("each trace takes its role's colour from the theme, and the figure passed in is left alone", () => {
  const fig = FIXTURES.report.figures.time;
  const before = JSON.stringify(fig);
  const light = themed(fig, THEMES.light);
  const dark = themed(fig, THEMES.dark);
  expect(JSON.stringify(fig)).toBe(before);
  expect(light.data.map((t) => t.marker.color)).toEqual(["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]);
  expect(dark.data.map((t) => t.marker.color)).toEqual(["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b"]);
  expect(dark.data[0].marker.line.color).toBe("#191919");
  expect(dark.layout.paper_bgcolor).toBe("#191919");
  expect(dark.layout.xaxis.gridcolor).toBe("#303030");
  expect(dark.layout.yaxis.tickfont.color).toBe("#9c9c9c");
  expect(dark.layout.legend.font.color).toBe("#9c9c9c");
});

test("the heatmap takes the theme's ramp and greys stay grey", () => {
  const dark = themed(FIXTURES.report.figures.rhythm, THEMES.dark);
  expect(dark.data[0].colorscale).toEqual(THEMES.dark.ramp);
  const weeks = themed(FIXTURES.report.figures.weeks, THEMES.dark);
  expect(weeks.data.map((t) => t.marker.color)).toEqual(["#338ced", "#474747"]);
});

test("a colour follows the role, not the order", () => {
  const fig = clone(FIXTURES.report.figures.sites);
  const roles = fig.data.map((t) => t.meta.role);
  fig.data.reverse();
  const out = themed(fig, THEMES.light);
  expect(out.data.map((t) => t.marker.color)).toEqual(roles.reverse().map((r) => THEMES.light[r]));
});

test("the forecast chart: what happened, the 80% band and the forecast, on one axis", () => {
  const m = FIXTURES.forecast.metrics.find((x) => x.metric === "last_hour");
  const fig = forecastFigure(m);
  expect(fig.data.map((t) => t.name)).toEqual(["What happened", "80% range", "Forecast (kept method)"]);
  const [past, band, next] = fig.data;
  expect(past.x).toHaveLength(28);
  expect(band.x).toEqual([...m.forecast.map((d) => d.date), ...m.forecast.map((d) => d.date).reverse()]);
  expect(band.y).toEqual([...m.forecast.map((d) => d.high), ...m.forecast.map((d) => d.low).reverse()]);
  expect(band.fill).toBe("toself");
  expect(next.customdata[0]).toMatch(/^\d\d:\d\d.* \(80%: .* to .*\)$/);
  expect(Object.keys(fig.layout).filter((k) => /^[xy]axis/.test(k))).toEqual(["xaxis", "yaxis"]);
  expect(fig.layout.showlegend).toBe(true);
  expect(fig.layout.yaxis.rangemode).toBe("normal");
  const themedFig = themed(fig, THEMES.light);
  expect(themedFig.data[1].fillcolor).toBe("rgba(244, 114, 48, 0.18)");
  expect(themedFig.data[2].line.color).toBe("#f47230");
  expect(themedFig.data[0].line.color).toBe("#257de0");
});

test("a dropped method's forecast says it is the baseline, and totals start at zero", () => {
  const m = clone(FIXTURES.forecast.metrics[0]);
  m.kept = false;
  const fig = forecastFigure(m);
  expect(fig.data[2].name).toBe("Forecast (baseline)");
  expect(fig.layout.yaxis.rangemode).toBe("tozero");
});
