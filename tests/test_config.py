"""0.5 Layered strict config (X-1, D-30, PRD 19 §5, design/base.md §7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentgovern import config, decision
from agentgovern.canonical import digest
from agentgovern.config import explain, load_config, load_default
from agentgovern.errors import AgentgovernError, ExitCode, envelope

from .canary import CANARIES, assert_no_canary

pytestmark = pytest.mark.req("X-1")

LAYERS = ("system", "user", "project", "env", "flags")


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def posture_value(layer: str, posture: str, tmp_path: Path) -> dict[str, object]:
    """Keyword arguments for ``load_config`` that set ``policy.posture`` in one layer."""
    kwargs: dict[str, object] = {"system": None, "user": None, "project": None, "env": {}, "flags": {}}
    if layer == "env":
        kwargs["env"] = {"AGENTGOVERN_POLICY__POSTURE": posture}
    elif layer == "flags":
        kwargs["flags"] = {"policy.posture": posture}
    else:
        kwargs[layer] = write(tmp_path / f"{layer}.toml", f'[policy]\nposture = "{posture}"\n')
    return kwargs


def load(**kw: object) -> config.EffectiveConfig:
    base: dict[str, object] = {"system": None, "user": None, "project": None, "env": {}, "flags": {}}
    base.update(kw)
    return load_config(**base)  # type: ignore[arg-type]


def expect_usage(reason: str, **kw: object) -> AgentgovernError:
    with pytest.raises(AgentgovernError) as info:
        load(**kw)
    err = info.value
    assert err.code is ExitCode.USAGE
    assert err.reason == reason
    # three sentences (X-9)
    assert err.message.count(". ") + 1 == 3
    return err


# ---------------------------------------------------------------- defaults


def test_defaults_match_prd19_table() -> None:
    cfg = load().config
    assert cfg.capture.privacy == "metadata-only"
    assert cfg.capture.enforce is False
    assert cfg.capture.capture_prompts is False
    assert cfg.capture.capture_arguments is False
    assert cfg.policy.posture == "balanced"
    assert cfg.policy.on_error == "deny"
    assert cfg.policy.signing.required_signers == 2
    assert {k: v.ttl for k, v in cfg.approval.class_.items()} == {
        "irreversible": 300,
        "external-send": 900,
        "bulk": 1800,
    }
    assert all(v.warning_s == 60 for v in cfg.approval.class_.values())
    assert (cfg.approval.flood.burst, cfg.approval.flood.per_minute, cfg.approval.flood.window_s) == (
        20,
        10,
        30,
    )
    assert cfg.ledger.checkpoint_every == 1000
    assert cfg.ledger.durability == "per-record"
    assert (cfg.retention.activity_days, cfg.retention.activity_mb, cfg.retention.evidence_days) == (
        30,
        1024,
        90,
    )
    assert cfg.export.enabled is False
    assert (cfg.service.bind, cfg.service.health_port) == ("127.0.0.1", 9100)
    assert cfg.log.level == "INFO"
    assert cfg.clock.skew_tolerance_s == 60
    assert cfg.agent.name is None
    assert cfg.vocabulary.disabled_domains == []
    assert cfg.vocabulary.risk == {}
    assert cfg.redaction.extra_key_names == []


def test_missing_files_are_fine(tmp_path: Path) -> None:
    eff = load(system=tmp_path / "nope" / "a.toml", user=tmp_path / "b.toml", project=tmp_path / "c.toml")
    assert eff.config.policy.posture == "balanced"
    assert eff.provenance["policy.posture"].layer == "defaults"


def test_only_sections_zero_one_zero_reads_exist() -> None:
    # Q9: later-release sections are unknown keys until their release reads them.
    with pytest.raises(AgentgovernError) as info:
        load(flags={"credentials.backend": "keychain"})
    assert info.value.reason == "config_unknown_key"


# ---------------------------------------------------------------- precedence


@pytest.mark.parametrize(
    ("low", "high"),
    [(a, b) for i, a in enumerate(LAYERS) for b in LAYERS[i + 1 :]],
)
def test_precedence_matrix_every_layer_pair(low: str, high: str, tmp_path: Path) -> None:
    (tmp_path / "lo").mkdir()
    (tmp_path / "hi").mkdir()
    lo = posture_value(low, "strict", tmp_path / "lo")
    hi = posture_value(high, "permissive", tmp_path / "hi")
    merged = {k: lo[k] or hi[k] for k in lo}
    eff = load(**merged)
    assert eff.config.policy.posture == "permissive"
    prov = eff.provenance["policy.posture"]
    assert prov.layer == high
    # and the other way round: the lower layer alone is visible when the higher is absent
    assert load(**lo).config.policy.posture == "strict"
    assert [h[0].layer for h in eff.history["policy.posture"]] == ["defaults", low, high]


def test_deep_merge_is_per_key(tmp_path: Path) -> None:
    user = write(tmp_path / "u.toml", "[retention]\nactivity_days = 7\nevidence_days = 400\n")
    project = write(tmp_path / "p.toml", "[retention]\nactivity_days = 14\n")
    eff = load(user=user, project=project)
    assert eff.config.retention.activity_days == 14
    assert eff.config.retention.evidence_days == 400
    assert eff.config.retention.activity_mb == 1024
    assert eff.provenance["retention.evidence_days"].layer == "user"
    assert eff.provenance["retention.activity_days"].layer == "project"


def test_flags_win_over_everything(tmp_path: Path) -> None:
    project = write(tmp_path / "p.toml", '[policy]\nposture = "strict"\n')
    eff = load(
        project=project,
        env={"AGENTGOVERN_POLICY__POSTURE": "permissive"},
        flags={"policy.posture": "balanced", "log.level": None},
    )
    assert eff.config.policy.posture == "balanced"
    assert eff.config.log.level == "INFO"  # a None flag means "not given"
    assert eff.provenance["policy.posture"].layer == "flags"


# ---------------------------------------------------------------- environment


def test_env_mapping_scalars_nested_and_lists() -> None:
    eff = load(
        env={
            "AGENTGOVERN_POLICY__POSTURE": "strict",
            "AGENTGOVERN_CAPTURE__ENFORCE": "true",
            "AGENTGOVERN_SERVICE__HEALTH_PORT": "9200",
            "AGENTGOVERN_APPROVAL__CLASS__IRREVERSIBLE__TTL": "120",
            "AGENTGOVERN_APPROVAL__CLASS__CUSTOM__TTL": "45",
            "AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS": "3",
            "AGENTGOVERN_VOCABULARY__DISABLED_DOMAINS": '["mail", "chat"]',
            "AGENTGOVERN_VOCABULARY__RISK__SHELL": "high",
            "AGENTGOVERN_AGENT__NAME": '"build-bot"',
        }
    )
    c = eff.config
    assert c.policy.posture == "strict"
    assert c.capture.enforce is True
    assert c.service.health_port == 9200
    assert c.approval.class_["irreversible"].ttl == 120
    assert c.approval.class_["custom"].ttl == 45
    assert c.policy.signing.required_signers == 3
    assert c.vocabulary.disabled_domains == ["mail", "chat"]
    assert c.vocabulary.risk == {"shell": "high"}
    assert c.agent.name == "build-bot"
    assert eff.provenance["approval.class.custom.ttl"].layer == "env"


def test_env_excluded_and_unrelated_variables_are_ignored() -> None:
    eff = load(
        env={
            "AGENTGOVERN_HOME": "/somewhere",
            "AGENTGOVERN_POLICY_PATH": "/policy",
            "AGENTGOVERN_RUN_ID": "r1",
            "PATH": "/bin",
            "OTHER__KEY": "x",
        }
    )
    assert eff.config.policy.posture == "balanced"


def test_env_unknown_key_and_bad_value_fail_closed() -> None:
    err = expect_usage("config_unknown_key", env={"AGENTGOVERN_POLICY__NOPE": "1"})
    assert "policy.nope" in err.message
    expect_usage("config_invalid", env={"AGENTGOVERN_SERVICE__HEALTH_PORT": "9100.5"})
    expect_usage("config_invalid", env={"AGENTGOVERN_POLICY__POSTURE": "1\nfoo = 2"})
    expect_usage("config_invalid", env={"AGENTGOVERN_POLICY____POSTURE": "strict"})


# ---------------------------------------------------------------- fail closed


def test_unknown_key_names_file_and_key(tmp_path: Path) -> None:
    f = write(tmp_path / "project.toml", '[policy]\nposture = "strict"\nposture_typo = 1\n')
    err = expect_usage("config_unknown_key", project=f)
    assert "policy.posture_typo" in err.message
    assert str(f) in err.message


def test_unknown_section_and_unknown_nested_key(tmp_path: Path) -> None:
    f = write(tmp_path / "u.toml", "[mystery]\nx = 1\n")
    assert "`mystery`" in expect_usage("config_unknown_key", user=f).message
    g = write(tmp_path / "g.toml", "[approval.flood]\nbrust = 1\n")
    assert "approval.flood.brust" in expect_usage("config_unknown_key", user=g).message


def test_invalid_toml(tmp_path: Path) -> None:
    f = write(tmp_path / "bad.toml", "[policy\nposture = \n")
    err = expect_usage("config_invalid", system=f)
    assert str(f) in err.message


def test_unreadable_and_non_utf8_files(tmp_path: Path) -> None:
    expect_usage("config_invalid", user=tmp_path)  # a directory where a file should be
    bad = tmp_path / "bin.toml"
    bad.write_bytes(b"\xff\xfe\x00")
    expect_usage("config_invalid", user=bad)


@pytest.mark.parametrize(
    "body",
    [
        '[service]\nhealth_port = "9100"\n',  # str for int: no coercion
        "[capture]\nenforce = 1\n",  # int for bool
        "[retention]\nactivity_days = true\n",  # bool for int
        "[retention]\nactivity_days = 1.5\n",  # no floats
        "[retention]\nactivity_days = 0\n",  # below minimum
        '[policy]\nposture = "reckless"\n',
        '[log]\nlevel = "info"\n',
        '[capture]\nprivacy = "everything"\n',
        '[vocabulary.risk]\nshell = "extreme"\n',
        '[agent]\nname = "has space"\n',
        "[policy]\nsigning = 3\n",
        'vocabulary = "x"\n',
        '[vocabulary]\ndisabled_domains = "mail"\n',
    ],
)
def test_type_errors_fail_closed(body: str, tmp_path: Path) -> None:
    f = write(tmp_path / "c.toml", body)
    err = expect_usage("config_invalid", project=f)
    assert str(f) in err.message


def test_flag_type_error_names_the_flag_layer() -> None:
    err = expect_usage("config_invalid", flags={"service.health_port": "x"})
    assert "flags" in err.message


def test_on_error_allow_is_rejected_everywhere(tmp_path: Path) -> None:
    f = write(tmp_path / "c.toml", '[policy]\non_error = "allow"\n')
    err = expect_usage("config_invalid", user=f)
    assert "never" in err.message
    expect_usage("config_invalid", env={"AGENTGOVERN_POLICY__ON_ERROR": "allow"})
    expect_usage("config_invalid", flags={"policy.on_error": "allow"})
    assert load(flags={"policy.on_error": "ask"}).config.policy.on_error == "ask"


def test_secret_literal_rejected_without_echo(tmp_path: Path) -> None:
    for i, canary in enumerate(c for c in CANARIES if c.cls not in {"email", "phone", "credit-card", "iban"}):
        text = json.dumps(canary.text)
        body = f"[agent]\nname = {text}\n[vocabulary]\ndisabled_domains = [{text}]\n"
        f = write(tmp_path / f"s{i}.toml", body)
        with pytest.raises(AgentgovernError) as info:
            load(project=f)
        err = info.value
        assert err.reason == "config_secret_literal", canary.cls
        assert err.code is ExitCode.USAGE
        assert "agent.name" in err.message or "disabled_domains" in err.message
        assert str(f) in err.message
        for text in (err.message, str(err), envelope(err), err.hint or ""):
            assert_no_canary(text)


def test_secret_literal_via_env_and_flags() -> None:
    secret = "sk-ant-api03-CANARYenv0abcdefghijklmnopqrstu"  # noqa: S105
    for kw in ({"env": {"AGENTGOVERN_SERVICE__BIND": f'"{secret}"'}}, {"flags": {"service.bind": secret}}):
        with pytest.raises(AgentgovernError) as info:
            load(**kw)
        assert info.value.reason == "config_secret_literal"
        assert "CANARYenv0" not in envelope(info.value)


def test_plain_host_is_not_a_secret_literal() -> None:
    # Only secret-kind redactor hits are rejected; a bind host is not personal data either way.
    assert load(flags={"service.bind": "localhost"}).config.service.bind == "localhost"


# ---------------------------------------------------------------- digest


def test_digest_stable_across_key_and_file_order(tmp_path: Path) -> None:
    a = write(tmp_path / "a.toml", '[policy]\nposture = "strict"\non_error = "ask"\n[log]\nlevel = "DEBUG"\n')
    b = write(tmp_path / "b.toml", '[log]\nlevel = "DEBUG"\n[policy]\non_error = "ask"\nposture = "strict"\n')
    ea, eb = load(user=a), load(user=b)
    assert ea.digest == eb.digest
    assert ea.digest == digest(ea.as_dict())
    assert ea.digest.startswith("sha256:")
    # same effective values reached through different layers: same digest
    ec = load(
        env={"AGENTGOVERN_LOG__LEVEL": "DEBUG"}, flags={"policy.posture": "strict", "policy.on_error": "ask"}
    )
    assert ec.digest == ea.digest
    assert load().digest != ea.digest


def test_digest_changes_with_any_value(tmp_path: Path) -> None:
    assert load(flags={"retention.activity_days": 31}).digest != load().digest
    assert load(flags={"vocabulary.risk.shell": "high"}).digest != load().digest


def test_as_dict_is_plain_json() -> None:
    d = load().as_dict()
    assert json.loads(json.dumps(d)) == d
    assert "class" in d["approval"]


# ---------------------------------------------------------------- provenance and explain


def test_provenance_and_line_numbers(tmp_path: Path) -> None:
    f = write(
        tmp_path / "project.toml",
        '# comment\nlog.level = "DEBUG"\n[policy]\n\nposture = "strict"  # trailing\n'
        "[approval.class.bulk]\nttl = 99\n"
        '[vocabulary.risk]\n"odd name" = "low"\n',
    )
    eff = load(project=f)
    p = eff.provenance["policy.posture"]
    assert (p.layer, p.file, p.key, p.line) == ("project", str(f), "policy.posture", 5)
    assert eff.provenance["approval.class.bulk.ttl"].line == 7
    assert eff.provenance["approval.class.bulk.warning_s"].layer == "defaults"
    assert eff.provenance["approval.class.bulk.warning_s"].file is None
    assert eff.provenance["approval.class.bulk.warning_s"].line is None
    # dotted key at the top level of a file
    assert eff.config.log.level == "DEBUG"
    assert eff.provenance["log.level"].line == 2
    assert eff.provenance['vocabulary.risk."odd name"'].line == 9


def test_line_is_none_when_not_found(tmp_path: Path) -> None:
    # arrays of tables and inline tables are not located; the value still has the right layer
    f = write(tmp_path / "p.toml", 'agent = { name = "inline" }\n[ledger]\ncheckpoint_every = 5\n')
    eff = load(project=f)
    assert eff.provenance["agent.name"].layer == "project"
    assert eff.provenance["agent.name"].line is None
    assert eff.provenance["ledger.checkpoint_every"].line == 3


def test_explain_rows(tmp_path: Path) -> None:
    user = write(tmp_path / "u.toml", '[policy]\nposture = "strict"\n')
    project = write(tmp_path / "p.toml", '[policy]\nposture = "permissive"\n')
    eff = load(user=user, project=project, env={"AGENTGOVERN_POLICY__POSTURE": "balanced"})
    (row,) = explain(eff, "policy.posture")
    assert (row.key, row.value, row.layer, row.file, row.line) == (
        "policy.posture",
        "balanced",
        "env",
        None,
        None,
    )
    assert [(o.layer, o.value) for o in row.overrode] == [
        ("project", "permissive"),
        ("user", "strict"),
        ("defaults", "balanced"),
    ]
    assert row.overrode[0].file == str(project)
    assert row.overrode[0].line == 2


def test_explain_section_and_all(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", "[retention]\nactivity_days = 7\n")
    eff = load(project=f)
    rows = explain(eff, "retention")
    assert [r.key for r in rows] == [
        "retention.activity_days",
        "retention.activity_mb",
        "retention.evidence_days",
    ]
    first = rows[0]
    assert (first.layer, first.file, first.line, first.value) == ("project", str(f), 2, 7)
    everything = explain(eff)
    assert len(everything) > len(rows)
    assert [r.key for r in everything] == sorted(r.key for r in everything)


def test_explain_unknown_key_is_a_usage_error() -> None:
    with pytest.raises(AgentgovernError) as info:
        explain(load(), "no.such.key")
    assert info.value.reason == "config_unknown_key"
    assert info.value.code is ExitCode.USAGE


def test_explain_values_pass_the_redactor() -> None:
    eff = load(flags={"redaction.extra_key_names": ["password"]})
    (row,) = explain(eff, "redaction.extra_key_names")
    assert row.value == ["password"]


# ---------------------------------------------------------------- default paths


def test_load_default_resolves_layers_via_layout(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".agentgovern").mkdir(parents=True)
    write(home / ".agentgovern" / "config.toml", "[retention]\nactivity_days = 11\nevidence_days = 12\n")
    proj = tmp_path / "work" / "sub"
    (tmp_path / "work" / ".agentgovern").mkdir(parents=True)
    proj.mkdir()
    write(tmp_path / "work" / ".agentgovern" / "config.toml", "[retention]\nactivity_days = 13\n")
    sys_file = write(tmp_path / "sys.toml", "[retention]\nevidence_days = 99\nactivity_mb = 5\n")
    eff = load_default(cwd=proj, home=home, env={}, flags={}, system=sys_file)
    r = eff.config.retention
    assert (r.activity_days, r.evidence_days, r.activity_mb) == (13, 12, 5)
    assert eff.provenance["retention.activity_days"].layer == "project"
    assert eff.provenance["retention.evidence_days"].layer == "user"
    assert eff.provenance["retention.activity_mb"].layer == "system"


def test_load_default_home_env_and_flag_and_no_double_read(tmp_path: Path) -> None:
    custom = tmp_path / "custom"
    custom.mkdir()
    write(custom / "config.toml", '[log]\nlevel = "ERROR"\n')
    eff = load_default(cwd=tmp_path, home=tmp_path / "h", env={"AGENTGOVERN_HOME": str(custom)}, flags={})
    assert eff.provenance["log.level"].layer == "user"
    flagged = tmp_path / "flagged"
    flagged.mkdir()
    write(flagged / "config.toml", '[log]\nlevel = "WARNING"\n')
    eff2 = load_default(
        cwd=tmp_path, home=tmp_path / "h", env={"AGENTGOVERN_HOME": str(custom)}, flags={}, home_flag=flagged
    )
    assert eff2.config.log.level == "WARNING"
    # cwd inside the user store itself: the one file is the user layer, not read again as project
    home = tmp_path / "home2"
    (home / ".agentgovern").mkdir(parents=True)
    write(home / ".agentgovern" / "config.toml", '[log]\nlevel = "DEBUG"\n')
    eff3 = load_default(cwd=home, home=home, env={}, flags={}, system=tmp_path / "none.toml")
    assert eff3.provenance["log.level"].layer == "user"
    assert [h[0].layer for h in eff3.history["log.level"]] == ["defaults", "user"]


def test_array_of_tables_is_skipped_by_the_locator_and_unknown(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[[triggers]]\nname = "a"\n[policy]\nposture = "strict"\n')
    assert "`triggers`" in expect_usage("config_unknown_key", project=f).message


def test_empty_table_does_not_wipe_a_lower_layer(tmp_path: Path) -> None:
    user = write(tmp_path / "u.toml", '[vocabulary.risk]\nshell = "high"\n')
    project = write(tmp_path / "p.toml", "[vocabulary.risk]\n")
    assert load(user=user, project=project).config.vocabulary.risk == {"shell": "high"}


# ---------------------------------------------------------------- M0-CR-04: dotted keys


def test_dotted_risk_key_loads_from_a_file(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[vocabulary.risk]\n"fs.delete" = "high"\n')
    eff = load(project=f)
    assert eff.config.vocabulary.risk == {"fs.delete": "high"}
    prov = eff.provenance['vocabulary.risk."fs.delete"']
    assert (prov.layer, prov.file, prov.line) == ("project", str(f), 2)


def test_dotted_approval_class_name_loads(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[approval.class."a.b"]\nttl = 5\n')
    eff = load(project=f)
    assert eff.config.approval.class_["a.b"].ttl == 5
    assert eff.provenance['approval.class."a.b".ttl'].layer == "project"


def test_dotted_key_error_names_the_right_layer_and_file(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[vocabulary.risk]\n"fs.delete" = "extreme"\n')
    err = expect_usage("config_invalid", project=f)
    assert str(f) in err.message
    assert "built-in defaults" not in err.message
    assert 'vocabulary.risk."fs.delete"' in err.message


def test_dotted_key_flag_uses_a_quoted_segment() -> None:
    eff = load(flags={'vocabulary.risk."fs.delete"': "low"})
    assert eff.config.vocabulary.risk == {"fs.delete": "low"}
    assert eff.provenance['vocabulary.risk."fs.delete"'].layer == "flags"


def test_dotted_key_is_distinct_from_nested_key(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[vocabulary.risk]\n"a.b" = "low"\n')
    eff = load(project=f, flags={"vocabulary.risk.a": "high"})
    assert eff.config.vocabulary.risk == {"a.b": "low", "a": "high"}


def test_explain_selects_a_dotted_key(tmp_path: Path) -> None:
    f = write(tmp_path / "p.toml", '[vocabulary.risk]\n"fs.delete" = "high"\n')
    eff = load(project=f)
    (row,) = explain(eff, 'vocabulary.risk."fs.delete"')
    assert (row.value, row.layer, row.line) == ("high", "project", 2)


def test_malformed_flag_key_is_a_usage_error() -> None:
    expect_usage("config_invalid", flags={'vocabulary.risk."open': "low"})


def test_criticality_is_the_decision_enum() -> None:
    assert vars(config)["Criticality"] is decision.Criticality


# ---------------------------------------------------------------- M0-CR-12: env names fail closed


@pytest.mark.parametrize(
    "name", ["AGENTGOVERN_LOG_LEVEL", "AGENTGOVERN_POLICY_ON_ERROR", "AGENTGOVERN_SOMETHING"]
)
def test_unknown_env_name_is_refused_and_value_not_shown(name: str) -> None:
    err = expect_usage("config_unknown_key", env={name: "sentinel-value-123"})
    assert name in err.message
    assert "sentinel-value-123" not in err.message
