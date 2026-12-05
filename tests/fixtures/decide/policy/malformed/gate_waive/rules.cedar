@id("allow.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.read", resource);
