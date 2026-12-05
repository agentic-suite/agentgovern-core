// Owner rules for the golden decision tests (design/decide.md §17; WBS 3.21, 3.24).
// Every pair these rules name is outside the shipped human-gate set (§11.1) and below critical risk,
// so the gate rules (WBS 3.9) do not change what the sample golden set expects.

@id("sample.allow_reads") @reason_code("policy_match") @criticality("low")
permit (principal, action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list"], resource);

// The planted flip (G17) turns this forbid into a permit.
@id("sample.deny_secret_reads") @reason_code("policy_match") @criticality("high")
forbid (principal, action == Agentgovern::Action::"secrets.read", resource);

@id("sample.project_writes") @reason_code("policy_match") @criticality("med")
permit (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.path_scope == "project" };

@id("sample.probation_no_writes") @reason_code("agent_probation") @criticality("med")
forbid (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.session.agent_status == "probation" };

@id("sample.subagents_read_only") @reason_code("policy_match") @criticality("med")
forbid (principal, action == Agentgovern::Action::"fs.write", resource)
when { context.session.is_subagent };

@id("sample.declared_reads") @reason_code("policy_match") @criticality("low")
permit (principal, action == Agentgovern::Action::"tool.read", resource)
when { context.declared && context.action_class == "read" };

@id("sample.no_prod_posts") @reason_code("policy_match") @criticality("high")
forbid (principal, action == Agentgovern::Action::"http.post", resource)
when { context.environment == "prod" || context.environment == "unknown" };

@id("sample.dev_posts") @reason_code("policy_match") @criticality("med")
permit (principal, action == Agentgovern::Action::"http.post", resource)
when { context.environment == "dev" };
