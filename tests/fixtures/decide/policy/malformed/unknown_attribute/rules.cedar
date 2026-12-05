@id("allow.prod") @reason_code("policy_match")
permit (principal, action, resource)
when { context.enviroment == "prod" };
