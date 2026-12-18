const VARIANTS = {
  error: {
    box: "border-red-200 bg-red-50 text-red-800",
    icon: "⚠️",
  },
  warning: {
    box: "border-amber-200 bg-amber-50 text-amber-800",
    icon: "ℹ️",
  },
};

/**
 * A message the user needs to read: a failed request, or a job URL we couldn't fetch.
 *
 * `role="alert"` is not decoration — it tells screen readers to announce this the moment
 * it appears, which matters because the text shows up after an action rather than being
 * on the page from the start.
 */
export default function Alert({ variant = "error", children }) {
  const styles = VARIANTS[variant];

  return (
    <div
      role="alert"
      className={`flex items-start gap-2.5 rounded-lg border px-4 py-3 text-sm ${styles.box}`}
    >
      <span aria-hidden="true">{styles.icon}</span>
      <p>{children}</p>
    </div>
  );
}
