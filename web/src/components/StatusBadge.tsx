import { CheckCircle2, MinusCircle, ShieldAlert, XCircle } from "lucide-react";

interface StatusBadgeProps {
  status: "PASS" | "FAIL" | "BLOCKED" | "SKIP";
  label?: string;
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  const isPass = status === "PASS";
  const isFail = status === "FAIL" || status === "BLOCKED";
  const text = label ?? (status === "BLOCKED" ? "Blocked" : status === "PASS" ? "Pass" : status === "FAIL" ? "Fail" : "Skipped");

  const style: React.CSSProperties = isPass
    ? {
        color: "var(--color-pass-fg)",
        backgroundColor: "var(--color-pass-bg)",
        borderColor: "var(--color-pass-border)",
      }
    : isFail
      ? {
          color: "var(--color-fail-fg)",
          backgroundColor: "var(--color-fail-bg)",
          borderColor: "var(--color-fail-border)",
        }
      : {
          color: "var(--color-warn-fg)",
          backgroundColor: "var(--color-warn-bg)",
          borderColor: "var(--color-warn-border)",
        };

  return (
    <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap border px-2 py-0.5 text-xs font-medium tracking-wide"
      style={{ ...style, borderRadius: "var(--radius-badge)" }}
    >
      {isPass ? (
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      ) : status === "BLOCKED" ? (
        <ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      ) : isFail ? (
        <XCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      ) : (
        <MinusCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      )}
      <span>{text}</span>
    </span>
  );
}
