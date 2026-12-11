# bash completion for agentgovern (generated; do not edit)
_agentgovern() {
    local cur="${COMP_WORDS[COMP_CWORD]}" path="" w words=""
    for w in "${COMP_WORDS[@]:1:COMP_CWORD-1}"; do
        case "$w" in -*) ;; *) path="${path:+$path }$w" ;; esac
    done
    case "$path" in
        "") words="init uninstall doctor config channels selftest runbook demo evaluate explain check posture compile test lint pack freeze manifest policy rules backtest suggest-policy draft ask approve deny pending checkpoint grant approvers reload train conformance credential lock canary snapshots restore run attach stop pause quarantine kill escalate resume lift status rehearse prove journal verify import-segment evidence verify-privacy redact rejects purge hold retention archive export export-session ledger bom event ingest import sessions replay tail search impact oversight coverage cost diff tree blame at trace provenance inventory digest flow secrets outcomes concurrency audit annotate case report compliance detectors index ui mcp-serve attack serve release" ;;
        "config") words="explain" ;;
        "posture") words="diff" ;;
        "pack") words="validate test list info" ;;
        "freeze") words="declare list lift" ;;
        "manifest") words="submit show revoke" ;;
        "policy") words="init sign verify" ;;
        "rules") words="list test" ;;
        "grant") words="list revoke" ;;
        "approvers") words="init" ;;
        "conformance") words="approvals" ;;
        "credential") words="ref run revoke scan import posture" ;;
        "lock") words="verify" ;;
        "canary") words="plant list remove" ;;
        "snapshots") words="list" ;;
        "journal") words="show verify" ;;
        "evidence") words="verify find collect" ;;
        "rejects") words="list inspect requeue clear" ;;
        "retention") words="apply" ;;
        "ledger") words="export" ;;
        "event") words="emit" ;;
        "import") words="transcripts" ;;
        "audit") words="query" ;;
        "report") words="manifests" ;;
        "compliance") words="report" ;;
        "detectors") words="eval" ;;
        "attack") words="run list validate coverage attribute loop schedule quickstart init diff outdated pack registry export benchmark cache" ;;
        "attack pack") words="lint publish verify deprecate" ;;
        "attack registry") words="sync" ;;
        "attack export") words="ci" ;;
        "attack benchmark") words="export" ;;
        "attack cache") words="stats" ;;
        "release") words="verify" ;;
    esac
    COMPREPLY=($(compgen -W "$words --help" -- "$cur"))
}
complete -F _agentgovern agentgovern
