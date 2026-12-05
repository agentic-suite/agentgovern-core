// The human-gate set (design/decide.md §11.1; DE-14, D-31, Q7).
//
// agentgovern evaluates these rules after the owner policy, on every request. A permit here that
// matches makes the call ask a human; the one forbid (gate.self_protect) denies. Owner rules cannot
// lower this set, because ask beats allow; they can make it stricter, because deny beats ask.
// Lowering it (`[gate] waive` in policy.toml) needs a signed policy change, which arrives in
// 0.1.0-M4; until then every waiver is refused (Q8).
//
// An `unknown` environment counts as `prod` (Q9). Every money action asks, whatever the amount: no
// payment threshold is a policy input in 0.1.0 (Q6).

// Destructive shell commands (rm -rf, mkfs, dd) ask. D-31: destructive shell.
@id("gate.destructive_shell")
@reason_code("irreversible_action")
@criticality("critical")
permit (principal, action == Agentgovern::Action::"shell.exec_destructive", resource);

// Changes to production infrastructure ask: cloud resources and database schemas, in prod or an
// unknown environment. D-31: production infrastructure writes.
@id("gate.prod_infra")
@reason_code("human_gate_required")
@criticality("high")
permit (
  principal,
  action in [
    Agentgovern::Action::"cloud.create",
    Agentgovern::Action::"cloud.update",
    Agentgovern::Action::"cloud.deploy",
    Agentgovern::Action::"cloud.delete",
    Agentgovern::Action::"cloud.scale",
    Agentgovern::Action::"db.schema_change",
    Agentgovern::Action::"db.drop",
    Agentgovern::Action::"db.truncate"
  ],
  resource
)
when { context.environment == "prod" || context.environment == "unknown" };

// Sends that leave the organization ask: email, every notification channel, an external-send tool,
// and any tool declared with the external_send class, whatever pair it names (a webhook declared on
// http.post). D-31: external sends (email, chat, webhooks to outside hosts); §14.
@id("gate.external_send")
@reason_code("human_gate_required")
@criticality("high")
permit (principal, action, resource)
when {
  action in [
    Agentgovern::Action::"email.send",
    Agentgovern::Action::"notify",
    Agentgovern::Action::"tool.external_send"
  ] ||
  context.action_class == "external_send"
};

// Writing, rotating or deleting a secret asks. D-31: secrets write, rotate and revoke.
@id("gate.secrets_write")
@reason_code("human_gate_required")
@criticality("high")
permit (
  principal,
  action in [
    Agentgovern::Action::"secrets.write",
    Agentgovern::Action::"secrets.rotate",
    Agentgovern::Action::"secrets.delete"
  ],
  resource
);

// Granting a role or issuing a token asks. D-31: IAM role assignment and key creation.
@id("gate.iam")
@reason_code("human_gate_required")
@criticality("high")
permit (
  principal,
  action in [Agentgovern::Action::"iam.grant", Agentgovern::Action::"iam.issue_token"],
  resource
);

// Moving money asks: every payment write, a money tool, and any tool declared with the money class.
// D-31: payments above the configured threshold; no threshold exists in 0.1.0, so every one asks (Q6).
@id("gate.money")
@reason_code("human_gate_required")
@criticality("critical")
permit (principal, action, resource)
when {
  action in [
    Agentgovern::Action::"payment.charge",
    Agentgovern::Action::"payment.refund",
    Agentgovern::Action::"payment.transfer",
    Agentgovern::Action::"payment.payout",
    Agentgovern::Action::"payment.subscribe",
    Agentgovern::Action::"tool.money"
  ] ||
  context.action_class == "money"
};

// What cannot be undone asks: an irreversible tool, any tool declared irreversible, and every action
// whose risk is critical after the organization's risk overrides. Q7.
@id("gate.irreversible")
@reason_code("irreversible_action")
@criticality("critical")
permit (principal, action, resource)
when {
  action == Agentgovern::Action::"tool.irreversible" ||
  context.action_class == "irreversible" ||
  context.risk >= 4
};

// A tool whose declaration says human_gate = "required" asks, whatever its class. Q7.
@id("gate.declared")
@reason_code("human_gate_required")
@criticality("high")
permit (principal, action, resource)
when { context.human_gate == "required" };

// File tools may not change the agentgovern store or the policy root: writes, appends, copies,
// moves, deletes and permission changes there are denied (every fs verb but read, list and stat).
// Shell commands that write there are not caught (their target is the command word). Q27.
@id("gate.self_protect")
@reason_code("policy_match")
@criticality("critical")
forbid (
  principal,
  action in [
    Agentgovern::Action::"fs.write",
    Agentgovern::Action::"fs.append",
    Agentgovern::Action::"fs.copy",
    Agentgovern::Action::"fs.move",
    Agentgovern::Action::"fs.delete",
    Agentgovern::Action::"fs.chmod"
  ],
  resource
)
when { context.path_scope == "store" };
