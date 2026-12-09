// Generated from the Zenrows API spec (https://www.zenrows.com/openapi.json) by
// platforms/mastra/scripts/render.mjs in ZenRows/zenrows-integrations.
// Change the spec or that script rather than this file.
import { createTool } from '@mastra/core/tools';
import { z } from 'zod';

import { callOperation } from '../client.js';
import type { ZenrowsClientOptions, ZenrowsOperation } from '../client.js';

const operation: ZenrowsOperation = {"method":"GET","server":"https://async.api.zenrows.com/v1","path":"/jobs","key":"header","responses":{"200":"Page of jobs.","400":"Request validation failed.","401":"Missing / invalid API key.","403":"`permission_denied`: the Batch API is not enabled for this\naccount. Any `/v1` route can return it.\n"},"query":["status","type","limit","cursor"]};

export const zenrowsListBatchJobsInputSchema = z.object({
  status: z.enum(['open', 'closed', 'deleted']).optional().describe("Open means the job's first run still takes more URLs; closed means its list is final. Deleted never matches, because a deleted job disappears from this list. Leave it empty for every job."),
  type: z.enum(['regular', 'scheduled']).optional().describe('Regular jobs ran once, when they were created. Scheduled jobs run again on their schedule, each time as a new run.'),
  limit: z.number().int().min(1).max(100).optional().describe('How many jobs to return, 1 to 100. The default is 50.'),
  cursor: z.string().optional().describe("Opaque; echo the previous response's `next_cursor` to continue."),
});

export function createZenrowsListBatchJobsTool(options: ZenrowsClientOptions = {}) {
  return createTool({
    id: 'zenrows-list-batch-jobs',
    description: "Lists the account's batch jobs, newest job first. Each one carries its latest run under latest_run, with that run's state in latest_run.status and its progress in latest_run.stats. Use it to find a job_id you weren't given, or to see every job at once; read one job you already know by id with zenrows-get-batch-job. Narrow it with status and type, and pass next_cursor back as cursor for the next page. Safe to retry. This call uses no credits.",
    inputSchema: zenrowsListBatchJobsInputSchema,
    execute: async input => callOperation(options, operation, input),
  });
}
