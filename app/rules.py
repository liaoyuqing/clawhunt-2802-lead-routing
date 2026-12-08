"""Assignment-rule loader and structural validation.

The sample rule configuration lives in config/assignment_rules.json. Rules are
evaluated in ascending priority; the last one (public_pool) is the fallback.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RULE_ID_PATTERN = re.compile(r"^RULE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
SUPPORTED_ACTIONS = ("fixed_owner", "referral_group", "direction_group", "public_pool")
ALLOWED_TEMPLATE_FIELDS = frozenset(
    {
        "rule_id",
        "priority",
        "source",
        "direction",
        "channel_name",
        "referral_name",
        "group_name",
        "owner_name",
        "employee_no",
        "load",
        "reason",
        "supervisor_name",
    }
)


class RuleConfigError(ValueError):
    """Raised when the sample rule configuration is structurally invalid."""


@dataclass(frozen=True)
class Rule:
    rule_id: str
    priority: int
    when: dict[str, Any]
    action: dict[str, Any]
    hit_reason_template: str

    @property
    def action_type(self) -> str:
        return str(self.action["type"])


@dataclass(frozen=True)
class RuleConfig:
    version: str
    direction_group_map: dict[str, str]
    rules: tuple[Rule, ...]

    def get(self, rule_id: str) -> Rule:
        for rule in self.rules:
            if rule.rule_id == rule_id:
                return rule
        raise KeyError(rule_id)

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.rule_id for rule in self.rules)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuleConfigError(message)


def load_rules(path: str | Path) -> RuleConfig:
    """Parse and validate the JSON rule file, raising RuleConfigError on defects."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    _require(isinstance(payload, dict), "规则文件必须是 JSON 对象")

    version = payload.get("version")
    _require(isinstance(version, str) and bool(version.strip()), "缺少 version")

    direction_map = payload.get("direction_group_map")
    _require(isinstance(direction_map, dict) and bool(direction_map), "缺少 direction_group_map")
    for direction, group_code in direction_map.items():
        _require(isinstance(direction, str) and bool(direction.strip()), "direction_group_map 存在空方向")
        _require(
            isinstance(group_code, str) and bool(group_code.strip()),
            f"方向 {direction} 的归属组编码为空",
        )

    raw_rules = payload.get("rules")
    _require(isinstance(raw_rules, list) and bool(raw_rules), "缺少 rules 列表")

    parsed: list[Rule] = []
    seen_ids: set[str] = set()
    seen_priorities: set[int] = set()
    for item in raw_rules:
        _require(isinstance(item, dict), "rules 元素必须是对象")
        rule_id = item.get("rule_id")
        _require(isinstance(rule_id, str) and bool(rule_id), "存在 rule_id 为空的规则")
        _require(
            RULE_ID_PATTERN.match(rule_id) is not None,
            f"rule_id 不符合 RULE-* 命名规范: {rule_id}",
        )
        _require(rule_id not in seen_ids, f"rule_id 重复: {rule_id}")
        seen_ids.add(rule_id)

        priority = item.get("priority")
        _require(isinstance(priority, int) and not isinstance(priority, bool), f"{rule_id} 缺少整数 priority")
        _require(priority > 0, f"{rule_id} 的 priority 必须为正整数")
        _require(priority not in seen_priorities, f"priority 重复: {priority}")
        seen_priorities.add(priority)

        when = item.get("when")
        _require(isinstance(when, dict) and bool(when), f"{rule_id} 缺少 when 条件")

        action = item.get("action")
        _require(isinstance(action, dict), f"{rule_id} 缺少 action")
        action_type = action.get("type")
        _require(
            action_type in SUPPORTED_ACTIONS,
            f"{rule_id} 的 action.type 不受支持: {action_type}",
        )

        template = item.get("hit_reason_template")
        _require(
            isinstance(template, str) and bool(template.strip()),
            f"{rule_id} 缺少 hit_reason_template",
        )
        used_fields = set(re.findall(r"\{(\w+)\}", template))
        unknown = used_fields - ALLOWED_TEMPLATE_FIELDS
        _require(not unknown, f"{rule_id} 的 hit_reason_template 含未知字段: {sorted(unknown)}")

        parsed.append(
            Rule(
                rule_id=rule_id,
                priority=priority,
                when=dict(when),
                action=dict(action),
                hit_reason_template=template,
            )
        )

    parsed.sort(key=lambda rule: rule.priority)
    fallbacks = [rule for rule in parsed if rule.action_type == "public_pool"]
    _require(len(fallbacks) == 1, "必须且只能有一条 public_pool 兜底规则")
    _require(
        parsed[-1].rule_id == fallbacks[0].rule_id,
        "public_pool 兜底规则必须使用最大 priority",
    )

    return RuleConfig(version=version, direction_group_map=dict(direction_map), rules=tuple(parsed))

