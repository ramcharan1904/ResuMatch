import { useState } from "react";
import Button from "./Button";

/**
 * Collects the three inputs the old Streamlit page collected, and hands them up to the
 * parent when submitted.
 *
 * The form owns its own state rather than the parent owning it. Nothing outside this
 * component needs to know what the user has half-typed — the parent only cares about
 * the finished values, which arrive via the onAnalyze callback. Keeping state as close
 * as possible to where it is used is the default you should reach for.
 */
export default function AnalyzeForm({ onAnalyze, isAnalyzing }) {
  // useState returns a pair: the current value, and the only function allowed to change
  // it. `const` is correct even though the value changes — we never reassign these
  // variables, we ask React for a fresh render that recreates them with new values.
  const [resumeFile, setResumeFile] = useState(null);
  const [jobUrl, setJobUrl] = useState("");
  const [jobText, setJobText] = useState("");

  // Derived, not stored. This is recomputed on every render from state that already
  // exists, so it can never disagree with the inputs. A fourth useState for "is the form
  // valid" would be a second source of truth waiting to drift out of sync.
  const hasJobDescription = jobUrl.trim() !== "" || jobText.trim() !== "";
  const canAnalyze = resumeFile !== null && hasJobDescription;

  function handleSubmit(event) {
    // A <form> submit reloads the page by default — which in a single-page app throws
    // away all our state. This cancels that default and lets React handle it instead.
    event.preventDefault();
    if (!canAnalyze) return;
    onAnalyze({ resumeFile, jobUrl: jobUrl.trim(), jobText: jobText.trim() });
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="grid gap-6 md:grid-cols-2">
        <div>
          <label
            htmlFor="resume"
            className="block text-sm font-medium text-slate-700"
          >
            Your resume
          </label>

          {/* The native file input is ugly and near-impossible to style, so it is
              visually hidden (sr-only keeps it reachable by screen readers and keyboard)
              and the styled <label> acts as the clickable surface. Clicking a label with
              htmlFor="resume" activates the input with id="resume" — that is plain HTML
              behaviour, not a React trick. */}
          <input
            id="resume"
            type="file"
            accept=".pdf,.docx"
            className="sr-only"
            onChange={(event) => setResumeFile(event.target.files[0] ?? null)}
          />
          <label
            htmlFor="resume"
            className="mt-1.5 flex h-32 cursor-pointer flex-col items-center justify-center
              rounded-lg border-2 border-dashed border-slate-300 bg-slate-50 px-4 text-center
              transition-colors hover:border-brand-500 hover:bg-brand-50"
          >
            {resumeFile ? (
              <>
                <span className="text-sm font-medium text-slate-900">
                  {resumeFile.name}
                </span>
                <span className="mt-1 text-xs text-slate-500">
                  {(resumeFile.size / 1024).toFixed(0)} KB · click to replace
                </span>
              </>
            ) : (
              <>
                <span className="text-sm font-medium text-slate-700">
                  Click to upload
                </span>
                <span className="mt-1 text-xs text-slate-500">
                  PDF or DOCX, up to 5 MB
                </span>
              </>
            )}
          </label>
        </div>

        <div className="space-y-4">
          <div>
            <label
              htmlFor="job-url"
              className="block text-sm font-medium text-slate-700"
            >
              Job posting URL
            </label>
            <input
              id="job-url"
              type="url"
              placeholder="https://..."
              value={jobUrl}
              onChange={(event) => setJobUrl(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm
                outline-none placeholder:text-slate-400 focus:border-brand-500
                focus:ring-2 focus:ring-brand-100"
            />
          </div>

          <div>
            <label
              htmlFor="job-text"
              className="block text-sm font-medium text-slate-700"
            >
              Or paste the job description
            </label>
            <textarea
              id="job-text"
              rows={4}
              placeholder="Paste the full job description here..."
              value={jobText}
              onChange={(event) => setJobText(event.target.value)}
              className="mt-1.5 w-full resize-y rounded-lg border border-slate-300 px-3 py-2
                text-sm outline-none placeholder:text-slate-400 focus:border-brand-500
                focus:ring-2 focus:ring-brand-100"
            />
            <p className="mt-1.5 text-xs text-slate-500">
              Many job boards block automated fetching. If the URL fails, we fall back
              to whatever you paste here.
            </p>
          </div>
        </div>
      </div>

      <div className="flex items-center justify-end gap-3">
        {!canAnalyze && (
          <p className="text-sm text-slate-500">
            Add a resume and a job description to continue.
          </p>
        )}
        <Button type="submit" disabled={!canAnalyze} loading={isAnalyzing}>
          {isAnalyzing ? "Analyzing..." : "Analyze"}
        </Button>
      </div>
    </form>
  );
}
