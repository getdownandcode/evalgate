import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import type { CaseRunResult } from "../types";
import { formatCategoryLabel, fmtLatency, fmtRatio } from "../lib/format";
import { StatusBadge } from "./StatusBadge";

interface CasesViewProps {
  cases: CaseRunResult[];
  onInspectCase: (item: CaseRunResult) => void;
}

export function CasesView({ cases, onInspectCase }: CasesViewProps) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "pass" | "fail">("all");

  const categories = useMemo(() => {
    const unique = Array.from(new Set(cases.map((c) => c.category)));
    return ["all", ...unique];
  }, [cases]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return cases.filter((item) => {
      if (category !== "all" && item.category !== category) return false;
      if (statusFilter === "pass" && !item.passed) return false;
      if (statusFilter === "fail" && item.passed) return false;
      if (!needle) return true;
      return (
        item.case_id.toLowerCase().includes(needle) ||
        item.question.toLowerCase().includes(needle) ||
        item.category.toLowerCase().includes(needle) ||
        item.answer.toLowerCase().includes(needle)
      );
    });
  }, [cases, category, statusFilter, query]);

  const hasFilters = query.trim() !== "" || category !== "all" || statusFilter !== "all";
  const failedCount = cases.filter((c) => !c.passed).length;

  return (
    <div className="motion-enter space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1
            className="text-2xl font-medium tracking-tight"
            style={{ color: "var(--color-text-primary)", letterSpacing: "-0.02em", lineHeight: 1.2 }}
          >
            Case explorer
          </h1>
          <p className="mt-1 text-sm" style={{ color: "var(--color-text-secondary)" }}>
            Inspect expected answers, cited pages, tool arguments, and failure reasons for all {cases.length} cases ({failedCount} failing).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by result">
          {(["all", "fail", "pass"] as const).map((mode) => {
            const active = statusFilter === mode;
            const text = mode === "all" ? `All (${cases.length})` : mode === "fail" ? `Fail (${failedCount})` : `Pass (${cases.length - failedCount})`;
            return (
              <button
                key={mode}
                type="button"
                aria-pressed={active}
                onClick={() => setStatusFilter(mode)}
                className="pressable border px-3 py-1.5 text-xs font-medium"
                style={{
                  borderRadius: "var(--radius-control)",
                  backgroundColor: active ? "var(--color-bg-hover)" : "var(--color-bg-surface)",
                  borderColor: active ? "var(--color-border-strong)" : "var(--color-border-hairline)",
                  color: active ? "var(--color-text-primary)" : "var(--color-text-secondary)",
                }}
              >
                {text}
              </button>
            );
          })}
        </div>
      </div>

      <section className="surface-card p-4" aria-label="Search and category filters">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_220px]">
          <label className="relative block">
            <span className="sr-only">Search cases</span>
            <Search
              className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2"
              style={{ color: "var(--color-text-muted)" }}
              strokeWidth={1.5}
              aria-hidden="true"
            />
            <input
              type="search"
              name="case-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search q17, goodwill, Apple…"
              className="w-full border py-2 ps-9 pe-3 text-base sm:text-sm"
              style={{
                borderRadius: "var(--radius-control)",
                backgroundColor: "var(--color-bg-elevated)",
                borderColor: "var(--color-border-input)",
                color: "var(--color-text-primary)",
              }}
            />
          </label>

          <label className="block">
            <span className="sr-only">Filter by category</span>
            <select
              name="case-category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full border px-3 py-2 text-base sm:text-sm"
              style={{
                borderRadius: "var(--radius-control)",
                backgroundColor: "var(--color-bg-elevated)",
                borderColor: "var(--color-border-input)",
                color: "var(--color-text-primary)",
              }}
            >
              {categories.map((cat) => (
                <option key={cat} value={cat}>
                  {formatCategoryLabel(cat)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      <div role="status" className="sr-only">
        Showing {filtered.length} of {cases.length} cases
      </div>

      {filtered.length === 0 ? (
        <section className="surface-card p-8 text-center">
          <p className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
            No matching cases
          </p>
          <p className="mt-1 text-sm" style={{ color: "var(--color-text-muted)" }}>
            {query.trim()
              ? `No results for “${query.trim()}” under the current filters.`
              : "No cases match the active category and status filter."}
          </p>
          {hasFilters && (
            <button
              type="button"
              onClick={() => {
                setQuery("");
                setCategory("all");
                setStatusFilter("all");
              }}
              className="pressable mt-4 border px-3.5 py-1.5 text-xs font-medium"
              style={{
                borderRadius: "var(--radius-control)",
                borderColor: "var(--color-border-strong)",
                backgroundColor: "var(--color-bg-elevated)",
                color: "var(--color-text-primary)",
              }}
            >
              Clear filters
            </button>
          )}
        </section>
      ) : (
        <section className="surface-card overflow-hidden">
          <div className="scroll-region" tabIndex={0} role="region" aria-label="Evaluation cases table">
            <table className="w-full border-collapse text-start text-sm">
              <thead>
                <tr style={{ borderBottom: "1px solid var(--color-border-hairline)", color: "var(--color-text-muted)" }}>
                  <th scope="col" className="px-4 py-2.5 text-start text-xs font-medium">ID</th>
                  <th scope="col" className="px-3 py-2.5 text-start text-xs font-medium">Question</th>
                  <th scope="col" className="px-3 py-2.5 text-start text-xs font-medium">Category</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">Recall@5</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">Tools</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">Latency</th>
                  <th scope="col" className="px-4 py-2.5 text-end text-xs font-medium">Result</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((item) => (
                  <tr
                    key={item.case_id}
                    className="transition-colors duration-150 hover:bg-white/[0.025]"
                    style={{ borderBottom: "1px solid var(--color-border-hairline)" }}
                  >
                    <td className="font-mono-num px-4 py-3 text-xs font-medium" style={{ color: "var(--color-accent-solid)" }}>
                      {item.case_id}
                    </td>
                    <td className="max-w-md px-3 py-3">
                      <button
                        type="button"
                        onClick={() => onInspectCase(item)}
                        className="line-clamp-2 text-start text-sm font-normal underline-offset-4 hover:underline"
                        style={{ color: "var(--color-text-primary)" }}
                      >
                        {item.question}
                      </button>
                    </td>
                    <td className="whitespace-nowrap px-3 py-3 text-xs" style={{ color: "var(--color-text-secondary)" }}>
                      {formatCategoryLabel(item.category)}
                    </td>
                    <td className="font-mono-num px-3 py-3 text-end text-xs" style={{ color: "var(--color-text-secondary)" }}>
                      {fmtRatio(item.scores.recall_at_5, 2)}
                    </td>
                    <td className="font-mono-num px-3 py-3 text-end text-xs" style={{ color: "var(--color-text-secondary)" }}>
                      {item.scores.right_tool === null ? `${item.scores.step_count}` : item.scores.right_tool ? `OK (${item.scores.step_count})` : `Miss (${item.scores.step_count})`}
                    </td>
                    <td className="font-mono-num px-3 py-3 text-end text-xs" style={{ color: "var(--color-text-muted)" }}>
                      {fmtLatency(item.latency_ms)}
                    </td>
                    <td className="px-4 py-3 text-end">
                      <StatusBadge status={item.passed ? "PASS" : "FAIL"} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
