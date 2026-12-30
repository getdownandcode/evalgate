/**
 * Intentional local-only builder for EvalCase JSONL. No inference, file reads,
 * credentials, evaluation requests, or persistence happens here.
 */
export type LabelMode = "contract" | "answer" | "source" | "abstain";
export const MAX_DATASET_CASES = 100;
export const DATASET_FILENAME = "custom-eval.jsonl";
export const REVIEW_FILENAME = "custom-human-review.jsonl";
export const REPORT_FILENAME = "reports/custom-eval.json";
export const LOCAL_RUN_COMMAND = [
  "uv run python -m evalgate run --workspace-live",
  '  --workspace-id "YOUR_WORKSPACE_ID"',
  '  --target-url "YOUR_RAG_URL"',
  `  --dataset "${DATASET_FILENAME}"`,
  "  --judge-provider none",
  `  --output "${REPORT_FILENAME}"`,
].join(" \\\n");

export interface DraftCase {
  key: number;
  id: string;
  question: string;
  mode: LabelMode;
  expectedAnswer: string;
  filename: string;
  page: string;
  section: string;
  requireSemantic: boolean;
}
type DraftField = "id" | "question" | "expectedAnswer" | "filename" | "page" | "section";
export type RowErrors = Partial<Record<DraftField, string>>;

interface SourceSpec {
  filename: string;
  page?: number;
  section?: string;
}
interface DatasetCase {
  id: string;
  question: string;
  expected_answer?: string;
  answerable?: boolean;
  expected_sources?: SourceSpec[];
  require_semantic?: boolean;
}
interface ValidationResult {
  valid: boolean;
  rowsValid: number;
  issues: Record<number, RowErrors>;
  dataset: DatasetCase[];
}

export function newDraft(key: number, existingIds: string[] = []): DraftCase {
  const used = new Set(existingIds.map(id => id.trim().toLowerCase()));
  let next = key;
  while (used.has(`q${next}`)) next += 1;
  return {
    key, id: `q${next}`, question: "", mode: "contract", expectedAnswer: "",
    filename: "", page: "", section: "", requireSemantic: false,
  };
}

export function validateDataset(rows: DraftCase[]): ValidationResult {
  const issues: Record<number, RowErrors> = {};
  const dataset: DatasetCase[] = [];
  const idCounts = new Map<string, number>();
  for (const row of rows) {
    const id = row.id.trim().toLowerCase();
    idCounts.set(id, (idCounts.get(id) ?? 0) + 1);
  }
  for (const row of rows) {
    const id = row.id.trim(), question = row.question.trim();
    const expectedAnswer = row.expectedAnswer.trim();
    const filename = row.filename.trim(), page = row.page.trim(), section = row.section.trim();
    const errors: RowErrors = {};
    const needsSource = row.mode === "source";
    const supportsSource = row.mode === "answer" || needsSource;
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(id)) {
      errors.id = "Use 1–64 letters, numbers, dots, hyphens or underscores; start with a letter or number.";
    } else if ((idCounts.get(id.toLowerCase()) ?? 0) > 1) {
      errors.id = "Case IDs must be unique.";
    }
    if (!question || question.length > 1000) errors.question = "Enter a question of 1–1,000 characters.";
    if (row.mode === "answer" && (!/[\p{L}\p{N}_]/u.test(expectedAnswer) || expectedAnswer.length > 1000)) {
      errors.expectedAnswer = "Enter a verified answer phrase of up to 1,000 characters.";
    }
    if (supportsSource) {
      if ((needsSource || page || section || row.requireSemantic) && !filename) {
        errors.filename = "Enter the exact uploaded filename for this expected source.";
      } else if (filename && (filename.length > 255 || /[\/\\\u0000-\u001f\u007f]/.test(filename) || filename === "." || filename === "..")) {
        errors.filename = "Use the filename only, not a path (max 255 characters).";
      }
      if (page && (!/^[1-9]\d*$/.test(page) || !Number.isSafeInteger(Number(page)))) {
        errors.page = "Use a positive whole page number, or leave blank.";
      }
      if (section.length > 200 || /[\u0000-\u001f\u007f]/.test(section)) {
        errors.section = "Use a section heading of up to 200 characters.";
      }
    }
    if (Object.keys(errors).length) {
      issues[row.key] = errors;
      continue;
    }
    const item: DatasetCase = { id, question };
    // Contract-only deliberately omits every ground-truth field.
    if (row.mode === "abstain") item.answerable = false;
    else if (supportsSource) {
      item.answerable = true;
      if (row.mode === "answer") item.expected_answer = expectedAnswer;
      if (filename) {
        item.expected_sources = [{
          filename,
          ...(page ? { page: Number(page) } : {}),
          ...(section ? { section } : {}),
        }];
        if (row.requireSemantic) item.require_semantic = true;
      }
    }
    dataset.push(item);
  }
  return {
    valid: rows.length > 0 && rows.length <= MAX_DATASET_CASES && dataset.length === rows.length,
    rowsValid: dataset.length,
    issues, dataset,
  };
}

export function generateDatasetFiles(rows: DraftCase[]): { dataset: string; review: string } {
  const validation = validateDataset(rows);
  if (!validation.valid) throw new Error("Complete and correct every case before downloading.");
  const jsonl = (values: object[]) => values.map(value => JSON.stringify(value)).join("\n") + "\n";
  return {
    dataset: jsonl(validation.dataset),
    // This is an intentionally UNREVIEWED pre-run template. Actual run ID and
    // human verdicts cannot be known until after the user runs the evaluation.
    review: jsonl(validation.dataset.map(({ id }) => ({
      id, calibrated_run_id: null, human_pass: null, reviewed_by: null, notes: "",
    }))),
  };
}
