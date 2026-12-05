// Owner rules for the loader and check tests (design/decide.md §9).

@id("allow.reads") @reason_code("policy_match") @criticality("low")
permit (principal, action in [Agentgovern::Action::"fs", Agentgovern::Action::"search"], resource)
when { context.action_class == "read" || context.risk <= 1 };

// A semicolon inside a string or a comment does not end a rule; this one is "a;b".
@id("deny.prod_db_drop") @reason_code("irreversible_action") @criticality("critical")
forbid (principal, action == Agentgovern::Action::"db.drop", resource)
when { context.environment == "prod" || context.target == "a;b" };

@id("ask.refunds") @reason_code("human_gate_required") @human_gate("required") @owner("payments")
permit (principal, action == Agentgovern::Action::"payment.refund", resource);
