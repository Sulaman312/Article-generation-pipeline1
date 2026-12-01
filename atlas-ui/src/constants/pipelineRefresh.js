/** Fallback refresh pipeline steps — keep keys aligned with backend REFRESH_STEP_ORDER. */
export const REFRESH_PIPELINE_STEPS = [
  {
    key: "serp_research",
    label: "SERP Research",
    matrixLabel: "Search landscape",
    matrixCol: "SR",
    index: 1,
  },
  {
    key: "layout_research",
    label: "Layout Research",
    matrixLabel: "Page structure",
    matrixCol: "LY",
    index: 2,
  },
  {
    key: "research_delta",
    label: "Research Delta",
    matrixLabel: "Refresh gaps",
    matrixCol: "RD",
    index: 3,
  },
  {
    key: "refresh_brief",
    label: "Refresh Brief",
    matrixLabel: "Minimal edits",
    matrixCol: "RB",
    index: 4,
  },
  {
    key: "refresh_apply",
    label: "Apply Edits",
    matrixLabel: "Patch article",
    matrixCol: "RA",
    index: 5,
  },
  {
    key: "fact_check",
    label: "Fact Check (web + editor)",
    matrixLabel: "Review & accuracy",
    matrixCol: "FC",
    index: 6,
  },
  {
    key: "final_output",
    label: "Final Output",
    matrixLabel: "Ready to publish",
    matrixCol: "FO",
    index: 7,
  },
  {
    key: "content_to_cms",
    label: "Content to CMS",
    matrixLabel: "Send draft to CMS",
    matrixCol: "CMS",
    index: 8,
  },
];
