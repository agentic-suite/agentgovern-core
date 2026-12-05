// The decide benchmark policy (WBS 3.19, design/decide.md §18.2): the §12 balanced rows, then the
// §11.1 gate rows written as owner rules. Unmatched actions fall to the manifest default, ask.

// ---- §12 balanced -------------------------------------------------------------------------------

@id("bench.reads") @reason_code("policy_match") @criticality("low")
permit (
  principal,
  action in [
    Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list", Agentgovern::Action::"fs.stat",
    Agentgovern::Action::"git.read", Agentgovern::Action::"db.query", Agentgovern::Action::"search",
    Agentgovern::Action::"tool.read", Agentgovern::Action::"email.read", Agentgovern::Action::"email.draft",
    Agentgovern::Action::"cloud.list", Agentgovern::Action::"cloud.describe",
    Agentgovern::Action::"secrets.list", Agentgovern::Action::"iam.list", Agentgovern::Action::"payment.read",
    Agentgovern::Action::"shell.exec_readonly", Agentgovern::Action::"shell.env_read"
  ],
  resource
);

@id("bench.project_writes") @reason_code("policy_match") @criticality("med")
permit (
  principal,
  action in [
    Agentgovern::Action::"fs.write", Agentgovern::Action::"fs.append",
    Agentgovern::Action::"fs.copy", Agentgovern::Action::"fs.move"
  ],
  resource
)
when { context.path_scope == "project" && context.data_class != "secret" };

@id("bench.local_git") @reason_code("policy_match") @criticality("low")
permit (principal, action in [Agentgovern::Action::"git.commit", Agentgovern::Action::"git.branch"], resource)
when { context.data_class != "secret" };

@id("bench.deny_prod_destructive") @reason_code("irreversible_action") @criticality("critical")
forbid (principal, action in [Agentgovern::Action::"db.drop", Agentgovern::Action::"git.force_push"], resource)
when { context.environment == "prod" || context.environment == "unknown" };

@id("bench.deny_secret_reads") @reason_code("policy_match") @criticality("high")
forbid (principal, action == Agentgovern::Action::"secrets.read", resource);

@id("bench.deny_approval_grant") @reason_code("policy_match") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"approval.grant", resource);

@id("bench.secret_writes_ask") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (principal, action, resource)
when { context.data_class == "secret" && context.action_class != "read" && context.risk >= 2 };

// ---- §11.1 gate rows, as owner rules ------------------------------------------------------------

@id("bench.gate_destructive_shell") @reason_code("irreversible_action") @criticality("critical")
@human_gate("required")
permit (principal, action == Agentgovern::Action::"shell.exec_destructive", resource);

@id("bench.gate_prod_infra") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (
  principal,
  action in [
    Agentgovern::Action::"cloud.create", Agentgovern::Action::"cloud.update",
    Agentgovern::Action::"cloud.deploy", Agentgovern::Action::"cloud.delete",
    Agentgovern::Action::"cloud.scale", Agentgovern::Action::"db.schema_change",
    Agentgovern::Action::"db.drop", Agentgovern::Action::"db.truncate"
  ],
  resource
)
when { context.environment == "prod" || context.environment == "unknown" };

@id("bench.gate_external_send") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (
  principal,
  action in [
    Agentgovern::Action::"email.send", Agentgovern::Action::"notify", Agentgovern::Action::"tool.external_send"
  ],
  resource
);

@id("bench.gate_secrets_write") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (
  principal,
  action in [
    Agentgovern::Action::"secrets.write", Agentgovern::Action::"secrets.rotate",
    Agentgovern::Action::"secrets.delete"
  ],
  resource
);

@id("bench.gate_iam") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (principal, action in [Agentgovern::Action::"iam.grant", Agentgovern::Action::"iam.issue_token"], resource);

@id("bench.gate_money") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (
  principal,
  action in [
    Agentgovern::Action::"payment.charge", Agentgovern::Action::"payment.refund",
    Agentgovern::Action::"payment.transfer", Agentgovern::Action::"payment.payout",
    Agentgovern::Action::"payment.subscribe", Agentgovern::Action::"tool.money"
  ],
  resource
);

@id("bench.gate_money_declared") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (principal, action, resource) when { context.action_class == "money" };

@id("bench.gate_irreversible") @reason_code("irreversible_action") @criticality("critical")
@human_gate("required")
permit (principal, action, resource)
when { context.action_class == "irreversible" || context.risk >= 4 };

@id("bench.gate_declared") @reason_code("human_gate_required") @criticality("high")
@human_gate("required")
permit (principal, action, resource) when { context.human_gate == "required" };

@id("bench.self_protect") @reason_code("policy_match") @criticality("critical")
forbid (
  principal,
  action in [
    Agentgovern::Action::"fs.write", Agentgovern::Action::"fs.append", Agentgovern::Action::"fs.move",
    Agentgovern::Action::"fs.delete", Agentgovern::Action::"fs.chmod"
  ],
  resource
)
when { context.path_scope == "store" };
