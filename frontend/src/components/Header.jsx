export default function Header() {
  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-5xl items-center gap-3 px-6 py-5">
        <span className="grid size-9 place-items-center rounded-lg bg-brand-600 text-lg">
          📄
        </span>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">
            ResuMatch
          </h1>
          <p className="text-sm text-slate-500">
            Score your resume against a job description, then tailor it.
          </p>
        </div>
      </div>
    </header>
  );
}
