// agentgovern posture preset: permissive.
//
// agentgovern decides with this preset when the policy root holds no policy files and the posture is
// permissive. Run `agentgovern init --posture permissive` to copy it into the policy root as
// posture.cedar, next to a policy.toml with `default = "ask"`, and edit it there. `agentgovern check`
// validates your copy and `agentgovern posture diff` lists the rules you kept, changed, removed or
// added.
//
// How a call is decided: every rule below that matches is a candidate, and so is every rule of the
// human gate that agentgovern ships (gate.cedar, read after this file). deny beats ask, and ask beats
// allow. An `unknown` environment counts as `prod`. Compared with balanced (D-31): everything the
// gate does not ask for and no rule here denies or asks is allowed, through the catch-all rule below.

// Every action is allowed unless another rule here or the human gate says otherwise: reads, file
// writes anywhere, git, HTTP to any host, and the rest. The gate still asks for destructive shell,
// production infrastructure changes, external sends, secret writes, IAM grants and tokens, money,
// irreversible and critical actions, and tools declared with human_gate = "required". `default` in
// policy.toml stays "ask", because an "allow" default is refused: allowing everything else takes this
// explicit rule. Remove it and what no rule matches asks. §12: everything else, allow in permissive.
@id("permissive.allow_all")
@reason_code("policy_match")
permit (principal, action, resource);

// Dropping a database and force-pushing are denied in production (and in an unknown environment):
// every target there counts as protected. D-31: always deny; Q6.
@id("permissive.deny_prod_destructive")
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
@id("permissive.deny_secret_read")
@reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"secrets.read", resource);

// An agent may not grant an approval: approvals are for humans. §12: always deny.
@id("permissive.deny_approval_grant")
@reason_code("policy_match")
forbid (principal, action == Agentgovern::Action::"approval.grant", resource);

// Anything other than a read that touches data classed secret asks a human. Reads are files, git
// history, database queries, search, read-only tools, mail you read or draft, cloud and IAM listings,
// secret names, payment reads, read-only shell commands and environment reads. §12: secret data.
@id("permissive.ask_secret_data")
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
