type Props = { title: string; description: string; phase: string }

/** Temporary page body until the feature lands in its plan.md phase. */
export function Placeholder({ title, description, phase }: Props) {
  return (
    <section>
      <h1 className="text-2xl font-semibold text-slate-900">{title}</h1>
      <p className="mt-2 max-w-2xl text-slate-600">{description}</p>
      <p className="mt-6 inline-block rounded-md bg-slate-100 px-3 py-1.5 text-sm text-slate-500">
        Coming in {phase}
      </p>
    </section>
  )
}
