const VARIANTS = {
  primary:
    "bg-brand-600 text-white hover:bg-brand-700 disabled:bg-slate-300 disabled:text-slate-500",
  secondary:
    "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:text-slate-400",
};

/**
 * `...props` is JavaScript's rest syntax: it collects every prop we did NOT name above
 * into one object. Spreading it onto <button> means callers can pass `type="submit"`,
 * `onClick`, `aria-label` — anything — without this component listing them all.
 *
 * `disabled={disabled || loading}` matters more than it looks: a button that fires a
 * network call must lock itself while that call is in flight, or an impatient user
 * double-click sends the request twice.
 */
export default function Button({
  children,
  variant = "primary",
  loading = false,
  disabled = false,
  ...props
}) {
  return (
    <button
      disabled={disabled || loading}
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5
        text-sm font-medium transition-colors disabled:cursor-not-allowed
        ${VARIANTS[variant]}`}
      {...props}
    >
      {loading && (
        <span
          aria-hidden="true"
          className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent"
        />
      )}
      {children}
    </button>
  );
}
