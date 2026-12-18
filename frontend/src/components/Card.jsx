/**
 * A plain white panel with a title and an optional caption.
 *
 * Two things to notice about the parameter list. First, a component receives exactly one
 * argument — an object of everything the caller passed. `{ title, caption, children }`
 * is just JavaScript destructuring, pulling three named values out of that object.
 *
 * Second, `children` is special: React fills it with whatever sits *between* the opening
 * and closing tags at the call site. That is what lets Card wrap arbitrary content
 * without knowing anything about it.
 */
export default function Card({ title, caption, children }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      {/* `{condition && <jsx/>}` is the standard way to render something only sometimes.
          If title is empty the expression evaluates to a falsy value, and React renders
          nothing — there is no `if` statement available inside JSX. */}
      {title && <h2 className="text-lg font-semibold text-slate-900">{title}</h2>}
      {caption && <p className="mt-1 text-sm text-slate-500">{caption}</p>}
      <div className={title ? "mt-5" : ""}>{children}</div>
    </section>
  );
}
