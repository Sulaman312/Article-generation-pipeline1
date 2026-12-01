import { getPipelineSteps, getPipelineStepKeys } from "./pipelineRegistry";

export function stepsForPipeline(pipelineId = "article") {
  return getPipelineSteps(pipelineId);
}

export function stepKeysForPipeline(pipelineId = "article") {
  return getPipelineStepKeys(pipelineId);
}
