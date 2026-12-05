import { useApi } from "./hooks.js";
import { href, useRoute } from "./router.js";
import { useTheme } from "./theme.js";
import Ask from "./components/Ask.jsx";
import Export from "./components/Export.jsx";
import Forecast from "./components/Forecast.jsx";
import Insights from "./components/Insights.jsx";
import Overview, { DEFAULT_PERIOD } from "./components/Overview.jsx";
import Shell from "./components/Shell.jsx";
import Suggest from "./components/Suggest.jsx";
import { ErrorNote, Loading } from "./components/Status.jsx";

export default function App() {
  const theme = useTheme();
  const { screen, arg } = useRoute();
  const { data: overview, error, loading } = useApi("/api/overview");
  let body;
  if (error) body = <ErrorNote error={error} />;
  else if (loading || !overview) body = <Loading what="your data" />;
  else if (!overview.data) {
    body = (
      <section>
        <h1>No data yet</h1>
        <p>Import a source first, for example <code>python -m src.cli import chrome path/to/History</code>, then start the server again.</p>
      </section>
    );
  } else if (screen === "insights") body = <Insights id={arg} />;
  else if (screen === "ask") body = <Ask />;
  else if (screen === "forecast") body = <Forecast metric={arg} theme={theme.name} />;
  else if (screen === "suggest") body = <Suggest />;
  else if (screen === "export") body = <Export />;
  else {
    body = <Overview period={arg || DEFAULT_PERIOD} theme={theme.name} data={overview.data}
      onPeriod={(p) => { window.location.hash = href("overview", p); }} />;
  }
  return <Shell screen={screen} overview={overview} theme={theme}>{body}</Shell>;
}
