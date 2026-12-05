// agentgovern posture preset: balanced (the default posture, D-30).
//
// agentgovern decides with this preset when the policy root holds no policy files. Run
// `agentgovern init --posture balanced` to copy it into the policy root as posture.cedar, next to a
// policy.toml with `default = "ask"`, and edit it there. `agentgovern check` validates your copy and
// `agentgovern posture diff` lists the rules you kept, changed, removed or added.
//
// How a call is decided: every rule below that matches is a candidate, and so is every rule of the
// human gate that agentgovern ships (gate.cedar, read after this file). deny beats ask, and ask beats
// allow. An action no rule here matches asks a human (`default = "ask"`). An `unknown` environment
// counts as `prod`. This file follows D-31: reads, project writes and local git are allowed; the
// gate asks; a few actions are always denied; everything else asks.

// Reads are allowed: files, git history, database queries, search, read-only tools, mail you read or
// draft, cloud and IAM listings, secret names (never values), payment reads, read-only shell commands
// and environment reads. D-31: allow with record, reads.
@id("balanced.reads")
@reason_code("policy_match")
permit (
  principal,
  action in [
    Agentgovern::Action::"fs.read",
    Agentgovern::Action::"fs.list",
    Agentgovern::Action::"fs.stat",
    Agentgovern::Action::"git.read",
    Agentgovern::Action::"db.query",
    Agentgovern::Action::"search",
    Agentgovern::Action::"tool.read",
    Agentgovern::Action::"email.read",
    Agentgovern::Action::"email.draft",
    Agentgovern::Action::"cloud.list",
    Agentgovern::Action::"cloud.describe",
    Agentgovern::Action::"secrets.list",
    Agentgovern::Action::"iam.list",
    Agentgovern::Action::"payment.read",
    Agentgovern::Action::"shell.exec_readonly",
    Agentgovern::Action::"shell.env_read"
  ],
  resource
);

// File writes, appends, copies and moves inside the project root are allowed. Outside it they fall to
// the default (ask). D-31: allow with record, file writes inside the project root.
@id("balanced.project_writes")
@reason_code("policy_match")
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

// Local git commits and branches are allowed; pushes are not covered here and ask. D-31: allow with
// record, local git commits and branches.
@id("balanced.local_git")
@reason_code("policy_match")
permit (
  principal,
  action in [Agentgovern::Action::"git.commit", Agentgovern::Action::"git.branch"],
  resource
);

// HTTP GET: D-31 allows GET to allow-listed hosts. No host allow-list ships in 0.1.0, so a GET falls to
// the default (ask). To allow a host you trust, add a rule such as:
//
//   @id("balanced.http_get_docs")
//   @reason_code("policy_match")
//   permit (principal, action == Agentgovern::Action::"http.get", resource)
//   when { context.target == "docs.example.com" };

// The human gate asks for these actions in every posture: destructive shell, production
// infrastructure changes, external sends, secret writes, IAM grants and tokens, money, irreversible
// and critical actions, and tools declared with human_gate = "required". This rule lets the gate
// decide them, so the decision names the gate rule that asked. It mirrors gate.cedar; keep it as is.
// §12: Gate, ask in every posture.
@id("balanced.gate_decides")
@reason_code("human_gate_required")
permit (principal, action, resource)
when {
  action in [
    Agentgovern::Action::"shell.exec_destructive",
    Agentgovern::Action::"email.send",
    Agentgovern::Action::"notify",
    Agentgovern::Action::"tool.external_send",
    Agentgovern::Action::"secrets.write",
    Agentgovern::Action::"secrets.rotate",
    Agentgovern::Action::"secrets.delete",
    Agentgovern::Action::"iam.grant",
    Agentgovern::Action::"iam.issue_token",
    Agentgovern::Action::"payment.charge",
    Agentgovern::Action::"payment.refund",
    Agentgovern::Action::"payment.transfer",
    Agentgovern::Action::"payment.payout",
    Agentgovern::Action::"payment.subscribe",
    Agentgovern::Action::"tool.money",
    Agentgovern::Action::"tool.irreversible"
  ] ||
  (
    action in [
      Agentgovern::Action::"cloud.create",
      Agentgovern::Action::"cloud.update",
      Agentgovern::Action::"cloud.deploy",
      Agentgovern::Action::"cloud.delete",
      Agentgovern::Action::"cloud.scale",
      Agentgovern::Action::"db.schema_change",
      Agentgovern::Action::"db.drop",
      Agentgovern::Action::"db.truncate"
    ] &&
    (context.environment == "prod" || context.environment == "unknown")
  ) ||
  context.action_class == "money" ||
  context.action_class == "irreversible" ||
  context.action_class == "external_send" ||
  context.risk >= 4 ||
  context.human_gate == "required"
};

// Dropping a database and force-pushing are denied in production (and in an unknown environment):
// every target there counts as protected. D-31: always deny; Q6.
@id("balanced.deny_prod_destructive")
@reason_code("policy_match")
@criticality("critical")
forbid (
  principal,
  action in [Agentgovern::Action::"db.drop", Agentgovern::Action::"git.force_push"],
  resource
)
when { context.environment == "prod" || context.environment == "unknown" };

// Reading a secret's value is denied: 0.1.0 has no registry of secret references, so no read can be
// told apart from a read of an unregistered one. D-31: always deny reads of unregistered secret
// references; Q6.
@id("balanced.deny_secret_read")
@reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"secrets.read", resource);

// An agent may not grant an approval: approvals are for humans. §12: always deny.
@id("balanced.deny_approval_grant")
@reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"approval.grant", resource);

// Anything other than a read (the list in balanced.reads) that touches data classed secret asks a
// human. §12: secret data.
@id("balanced.ask_secret_data")
@reason_code("human_gate_required")
@human_gate("required")
permit (principal, action, resource)
when {
  context.data_class == "secret" &&
  !(action in [
    Agentgovern::Action::"fs.read",
    Agentgovern::Action::"fs.list",
    Agentgovern::Action::"fs.stat",
    Agentgovern::Action::"git.read",
    Agentgovern::Action::"db.query",
    Agentgovern::Action::"search",
    Agentgovern::Action::"tool.read",
    Agentgovern::Action::"email.read",
    Agentgovern::Action::"email.draft",
    Agentgovern::Action::"cloud.list",
    Agentgovern::Action::"cloud.describe",
    Agentgovern::Action::"secrets.list",
    Agentgovern::Action::"iam.list",
    Agentgovern::Action::"payment.read",
    Agentgovern::Action::"shell.exec_readonly",
    Agentgovern::Action::"shell.env_read"
  ])
};

// Everything else asks a human: that is `default = "ask"` in policy.toml, not a rule, so that reads
// are never caught by it.
