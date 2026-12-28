import { useState } from "react";
import { analyze } from "./api";
import Alert from "./components/Alert";
import AnalyzeForm from "./components/AnalyzeForm";
import Card from "./components/Card";
import Header from "./components/Header";

export default function App() {
  // A network call has three possible outcomes, and the screen has to be able to show
  // each one, so each gets its own piece of state. Trying to squeeze them into a single
  // variable is where this usually goes wrong: you cannot tell "not started" apart from
  // "finished with nothing to show" if both are just `null`.
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [error, setError] = useState(null);
  const [analysis, setAnalysis] = useState(null);

  async function handleAnalyze(formValues) {
    // Clear the previous outcome before starting. Without this, a failed retry would
    // leave stale results from the last successful run sitting on screen next to a fresh
    // error message.
    setIsAnalyzing(true);
    setError(null);
    setAnalysis(null);

    try {
      const result = await analyze(formValues);
      setAnalysis(result);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      // `finally` runs on both paths. Put this only in `try` and any error leaves the
      // button spinning forever — the classic stuck-loading bug.
      setIsAnalyzing(false);
    }
  }

  return (
    <div className="min-h-screen">
      <Header />
      <main className="mx-auto max-w-5xl space-y-6 px-6 py-8">
        <Card
          title="Start here"
          caption="Upload a resume and give us the job posting."
        >
          <AnalyzeForm onAnalyze={handleAnalyze} isAnalyzing={isAnalyzing} />
        </Card>

        {error && <Alert variant="error">{error}</Alert>}

        {analysis?.warning && (
          <Alert variant="warning">{analysis.warning}</Alert>
        )}

        {analysis && (
          <Card
            title="Match score"
            caption="Step 6 replaces this with the full breakdown and keyword lists."
          >
            <p className="text-5xl font-semibold text-brand-600">
              {analysis.before_score.combined_score}%
            </p>
            <p className="mt-3 text-sm text-slate-600">
              {analysis.before_score.matched_keywords.length} keywords matched ·{" "}
              {analysis.before_score.missing_keywords.length} missing
            </p>
          </Card>
        )}
      </main>
    </div>
  );
}
