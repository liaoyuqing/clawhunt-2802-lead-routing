"""分配规则样例配置的结构校验：正向加载与六类负向缺陷。"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.rules import RuleConfigError, load_rules

REPO_ROOT = Path(__file__).resolve().parents[1]

BASE = {
    "version": "1.0.0",
    "direction_group_map": {"人工智能": "A"},
    "rules": [
        {
            "rule_id": "RULE-A-010",
            "priority": 10,
            "when": {"source_types": ["channel"]},
            "action": {"type": "fixed_owner", "role": "channel_owner"},
            "hit_reason_template": "命中渠道规则 {owner_name}",
        },
        {
            "rule_id": "RULE-POOL-999",
            "priority": 999,
            "when": {"fallback": True},
            "action": {"type": "public_pool"},
            "hit_reason_template": "进入公海：{reason}",
        },
    ],
}


def _write(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_shipped_config_loads_with_four_rules():
    config = load_rules(REPO_ROOT / "config" / "assignment_rules.json")
    assert config.rule_ids == (
        "RULE-CHANNEL-OWNER-010",
        "RULE-REFERRAL-TEAM-020",
        "RULE-DIRECTION-GROUP-030",
        "RULE-PUBLIC-POOL-999",
    )
    assert config.direction_group_map["人工智能"] == "A"
    assert config.direction_group_map["智能制造"] == "B"


def test_base_config_loads(tmp_path):
    config = load_rules(_write(tmp_path, copy.deepcopy(BASE)))
    assert config.rule_ids == ("RULE-A-010", "RULE-POOL-999")


def test_duplicate_rule_id_is_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"][1]["rule_id"] = "RULE-A-010"
    with pytest.raises(RuleConfigError, match="rule_id 重复"):
        load_rules(_write(tmp_path, payload))


def test_unsupported_action_is_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"][0]["action"] = {"type": "round_robin"}
    with pytest.raises(RuleConfigError, match="action.type 不受支持"):
        load_rules(_write(tmp_path, payload))


def test_two_fallback_rules_are_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"].append(
        {
            "rule_id": "RULE-POOL-1000",
            "priority": 1000,
            "when": {"fallback": True},
            "action": {"type": "public_pool"},
            "hit_reason_template": "再次进入公海：{reason}",
        }
    )
    with pytest.raises(RuleConfigError, match="必须且只能有一条 public_pool 兜底规则"):
        load_rules(_write(tmp_path, payload))


def test_fallback_must_use_the_largest_priority(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"][0]["priority"] = 1000
    payload["rules"][1]["priority"] = 5
    with pytest.raises(RuleConfigError, match="兜底规则必须使用最大 priority"):
        load_rules(_write(tmp_path, payload))


def test_unknown_template_field_is_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"][0]["hit_reason_template"] = "命中规则 {nobody}"
    with pytest.raises(RuleConfigError, match="未知字段"):
        load_rules(_write(tmp_path, payload))


def test_empty_rule_list_is_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload["rules"] = []
    with pytest.raises(RuleConfigError, match="缺少 rules 列表"):
        load_rules(_write(tmp_path, payload))


def test_missing_direction_map_is_rejected(tmp_path):
    payload = copy.deepcopy(BASE)
    payload.pop("direction_group_map")
    with pytest.raises(RuleConfigError, match="direction_group_map"):
        load_rules(_write(tmp_path, payload))

