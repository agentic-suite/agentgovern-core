# agentgovern.approval.job-lost.v2 changelog

## v2 - 0.1.0
- Supersedes agentgovern.approval.job-lost.v1 with two more causes, `publish_failed` and `request_unknown`, and a required `detail` (a fixed phrase, never job content). `request_id` is null when the job could not be read. v1 stays as published and is no longer written.
