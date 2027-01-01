/**
 * MSW Request Handlers
 * Define mock API responses for testing
 */

// import { http, HttpResponse } from 'msw'
import { leadHandlers } from "./leads";
import { pipelineHandlers } from "./pipeline";
import { authHandlers } from "./auth";
import { financeHandlers } from "./finance";
import { reviewOutcomeHandlers } from "./review-outcome";
import { reviewReasonHandlers } from "./review-reasons";
import { navigationHandlers } from "./navigation";

// Combine all handlers
export const handlers = [
  ...navigationHandlers,
  ...authHandlers,
  ...leadHandlers,
  ...pipelineHandlers,
  ...financeHandlers,
  ...reviewReasonHandlers,
  ...reviewOutcomeHandlers,
];
