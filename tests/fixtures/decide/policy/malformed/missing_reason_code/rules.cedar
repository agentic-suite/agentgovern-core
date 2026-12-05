@id("allow.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.read", resource);

@id("allow.lists")
permit (principal, action == Agentgovern::Action::"fs.list", resource);
