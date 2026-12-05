// Kept: the preset's rule with other comments and spacing is the same rule.
@id("balanced.reads") @reason_code("policy_match")
permit (principal, action in [
  Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list", Agentgovern::Action::"fs.stat",
  Agentgovern::Action::"git.read", Agentgovern::Action::"db.query", Agentgovern::Action::"search",
  Agentgovern::Action::"tool.read", Agentgovern::Action::"email.read", Agentgovern::Action::"email.draft",
  Agentgovern::Action::"cloud.list", Agentgovern::Action::"cloud.describe",
  Agentgovern::Action::"secrets.list", Agentgovern::Action::"iam.list", Agentgovern::Action::"payment.read",
  Agentgovern::Action::"shell.exec_readonly", Agentgovern::Action::"shell.env_read"
], resource);

// Kept: copied unchanged.
@id("balanced.local_git")
@reason_code("policy_match")
permit (
  principal,
  action in [Agentgovern::Action::"git.commit", Agentgovern::Action::"git.branch"],
  resource
);

// Overridden: project writes now ask instead of being allowed.
@id("balanced.project_writes")
@reason_code("human_gate_required")
@human_gate("required")
permit (
  principal,
  action in [
    Agentgovern::Action::"fs.write",
    Agentgovern::Action::"fs.append",
    Agentgovern::Action::"fs.copy",
    Agentgovern::Action::"fs.move"
  ],
  resource
)
when { context.path_scope == "project" };

// Overridden: also denied in staging.
@id("balanced.deny_prod_destructive")
@reason_code("policy_match")
@criticality("critical")
forbid (
  principal,
  action in [Agentgovern::Action::"db.drop", Agentgovern::Action::"git.force_push"],
  resource
)
when { context.environment == "prod" || context.environment == "unknown" || context.environment == "staging" };

// Missing: balanced.gate_decides, balanced.deny_secret_read, balanced.deny_approval_grant and
// balanced.ask_secret_data were removed.
