import { PIPELINE_STEPS as FALLBACK_ARTICLE_STEPS } from "./pipeline";
import { REFRESH_PIPELINE_STEPS as FALLBACK_REFRESH_STEPS } from "./pipelineRefresh";

const fallbackById = {
  article: FALLBACK_ARTICLE_STEPS,
  refresh: FALLBACK_REFRESH_STEPS,
};

let activeById = {
  article: FALLBACK_ARTICLE_STEPS,
  refresh: FALLBACK_REFRESH_STEPS,
};

/** Current pipeline steps (hydrated from API when available). */
export function getPipelineSteps(pipelineId = "article") {
  const id = pipelineId === "refresh" ? "refresh" : "article";
  return activeById[id] || fallbackById[id];
}

export function getPipelineStepKeys(pipelineId = "article") {
  return getPipelineSteps(pipelineId).map((step) => step.key);
}

function mergeSteps(remoteSteps, fallbackSteps) {
  const fallbackByKey = Object.fromEntries(
    fallbackSteps.map((step) => [step.key, step])
  );
  return remoteSteps.map((remote) => {
    const fallback = fallbackByKey[remote.key] || {};
    return {
      key: remote.key,
      index: remote.index ?? fallback.index,
      label: remote.label || fallback.label || remote.key,
      matrixLabel: remote.matrixLabel || fallback.matrixLabel || remote.label,
      matrixCol: remote.matrixCol || fallback.matrixCol || "",
    };
  });
}

/** Load canonical step order from the API; keep local fallback on failure. */
export async function hydratePipelineSteps(api) {
  try {
    const [article, refresh] = await Promise.all([
      api.getPipelineSteps("article"),
      api.getPipelineSteps("refresh"),
    ]);
    if (Array.isArray(article?.steps) && article.steps.length > 0) {
      activeById.article = mergeSteps(article.steps, FALLBACK_ARTICLE_STEPS);
    }
    if (Array.isArray(refresh?.steps) && refresh.steps.length > 0) {
      activeById.refresh = mergeSteps(refresh.steps, FALLBACK_REFRESH_STEPS);
    }
  } catch {
    activeById = { ...fallbackById };
  }
  return activeById.article;
}

/** Reset to bundled fallback (tests). */
export function resetPipelineStepsForTests() {
  activeById = {
    article: FALLBACK_ARTICLE_STEPS,
    refresh: FALLBACK_REFRESH_STEPS,
  };
}
