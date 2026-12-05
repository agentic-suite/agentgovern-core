// Comments that hold the characters the splitter looks for: ; " and //.
// permit (principal, action, resource);
permit (principal, action, resource) // a trailing comment; with "a quote
  when { context.risk > 0 }; // after the end; "still a comment"
// forbid (principal, action, resource);
forbid (principal, action, resource)
  unless { context.declared }; //;;;
