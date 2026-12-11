// The app's first trigger, so a Zap can start from Zenrows rather than only sit
// in the middle of one. It is a polling trigger. Zapier calls perform on a
// schedule, dedupes what comes back on each item's id, and starts a Zap for
// every id it has not seen before.
//
// Hand-written, not generated. The generated creates are one API operation each,
// and this is a read of /jobs reshaped into the list of events Zapier's contract
// asks for.
const { zenrowsClient } = require('../common/client');

// The two reads, as descriptors common/client.js takes. The server comes from
// the published API spec; the key goes in the X-API-Key header, which is the
// only scheme these operations accept. Both are free, so polling either on
// Zapier's schedule costs the account nothing.
const LIST_JOBS = {
  method: 'GET',
  server: "https://async.api.zenrows.com/v1",
  path: '/jobs',
  key: 'header',
  query: ['limit'],
};

// One job by id, for a Zap that names the job it watches. Same server and the
// same operation the Get Batch Job action reads.
const ONE_JOB = {
  method: 'GET',
  server: LIST_JOBS.server,
  path: '/jobs/{job_id}',
  key: 'header',
};

// The largest page the operation serves. A larger value is not an error; the
// API caps it here.
const PAGE_SIZE = 100;

// A run in one of these has ended and will not change again.
const TERMINAL_RUN_STATUSES = ['completed', 'failed', 'stopped'];

// Date.parse reads the API's RFC 3339 timestamps and drops the sub-millisecond
// digits. Comparing the strings instead would get ".1Z" and ".12Z" the wrong way
// round, and a missing or unparseable value would poison the sort with NaN.
const finishedAt = (job) => Date.parse(job.latest_run.updated_at) || 0;

// Watching the account: /jobs is ordered by when each job was created, and this
// reads one page of it, so a run that ends on a job older than the 100 newest
// never reaches Zapier and its Zap never starts. An account with fewer than 100
// jobs is unaffected. Paging to the end would read every job on the account on
// every poll, so what would fix it here is the API offering an order by run
// completion. Naming the job in Job ID avoids the window altogether, which is
// what a Zap watching one scheduled job should do.
const newestJobs = async (z, bundle) => {
  const paged = { ...bundle, inputData: { ...bundle.inputData, limit: PAGE_SIZE } };
  const page = await zenrowsClient.callOperation(z, paged, LIST_JOBS);
  return Array.isArray(page.jobs) ? page.jobs : [];
};

// Watching one job: the read answers with the job itself rather than a page of
// them, and a body that is not a job leaves nothing to emit rather than an item
// the filter below would have to recognise as broken.
const oneJob = async (z, bundle) => {
  const job = await zenrowsClient.callOperation(z, bundle, ONE_JOB);
  return job && job.job_id ? [job] : [];
};

const perform = async (z, bundle) => {
  const jobId = (bundle.inputData || {}).job_id;
  const jobs = jobId ? await oneJob(z, bundle) : await newestJobs(z, bundle);
  return jobs
    .filter((job) => job.latest_run && job.latest_run.run_id && TERMINAL_RUN_STATUSES.includes(job.latest_run.status))
    // The run's id, not the job's. A scheduled job that runs again keeps its
    // job_id and gets a new run_id, and that is what lets its second run start
    // the Zap as well.
    .map((job) => ({ ...job, id: job.latest_run.run_id }))
    // Zapier reads the first item as the newest. The API's order is by job
    // creation, so the run that ended last is not the first job in the page.
    .sort((a, b) => finishedAt(b) - finishedAt(a));
};

module.exports = {
  display: {
    description: "Triggers when a batch job's run ends (completed, failed or stopped). A scheduled job triggers again on each run. Name a job in Job ID to watch that one, or leave it empty to watch the 100 jobs you created most recently.",
    hidden: false,
    label: 'Batch Job Finished',
  },
  key: 'job_finished',
  noun: 'Job',
  operation: {
    type: 'polling',
    inputFields: [
      {
        key: 'job_id',
        label: 'Job ID',
        type: 'string',
        helpText:
          'The job to watch. Leave it empty to watch the 100 jobs you created most recently, which is the only way to catch a job the Zap cannot name in advance. Set it for a scheduled job, which then triggers on every run however many newer jobs the account has.',
        required: false,
      },
    ],
    sample: {
      created_at: '2026-12-04T14:30:34.101397798Z',
      format: 'html',
      id: '01M90QDJVNE3TDYABJM49GWVJK',
      job_id: '01M90QDJVNWZHCPMN4EW1V93VF',
      latest_run: {
        created_at: '2026-12-04T14:30:34.101397798Z',
        job_id: '01M90QDJVNWZHCPMN4EW1V93VF',
        last_batch_received: false,
        run_id: '01M90QDJVNE3TDYABJM49GWVJK',
        run_sequence: 1,
        stats: {
          completed: 2,
          failed: 0,
          spend: {
            cost: 0.000844444444,
            credits: 2,
          },
          successful: 2,
          total: 2,
        },
        status: 'completed',
        trigger: 'manual',
        updated_at: '2026-12-04T14:30:35.129941853Z',
      },
      name: 'zapier sample capture',
      status: 'closed',
      type: 'regular',
      updated_at: '2026-12-04T14:30:34.101397798Z',
      zenrows_params: {
        js_render: 'false',
      },
    },
    perform: perform,
  },
};
