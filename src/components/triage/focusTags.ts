export type FocusTag =
  | 'agentic_engineering'
  | 'llm_vlm_evaluation'
  | 'supply_chain_ai'
  | 'cv_vlm_ocr';

export const FOCUS_TAG_INFO: Record<FocusTag, { label: string; className: string }> = {
  agentic_engineering: {
    label: 'Agentic Eng',
    className: 'bg-purple-100 text-purple-800 border-purple-200',
  },
  llm_vlm_evaluation: {
    label: 'LLM/VLM Eval',
    className: 'bg-amber-100 text-amber-800 border-amber-200',
  },
  supply_chain_ai: {
    label: 'Supply Chain AI',
    className: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  },
  cv_vlm_ocr: {
    label: 'CV / VLM / OCR',
    className: 'bg-sky-100 text-sky-800 border-sky-200',
  },
};

export const ALL_FOCUS_TAGS = Object.keys(FOCUS_TAG_INFO) as FocusTag[];

export const tagLabel = (tag: string): string =>
  (FOCUS_TAG_INFO as Record<string, { label: string }>)[tag]?.label ?? tag;

export const tagClass = (tag: string): string =>
  (FOCUS_TAG_INFO as Record<string, { className: string }>)[tag]?.className ??
  'bg-gray-100 text-gray-700 border-gray-200';
