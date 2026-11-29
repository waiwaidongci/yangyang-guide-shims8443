"""工地编号更正（别名合并）的领域规则。

同一工地在不同台账里可能换过编号。更正只保存编号之间的串联关系，
原始台账行始终照存，不做物理改写；分析时按当前生效的串联把多个编号
视为同一工地（规范工地）。

关键规则：
- 别名可串联合并：A-B、B-C 串联后 A/B/C 同属一个规范工地，撤销 B-C
  后又恢复为两组，原始记录不受影响。
- 留出是整工地语义：一个规范工地里只要有任何编号原本属于 holdout，
  整组都退出训练，两种模型都按原留出批次重新评分。
- 名单是否变化用「有效名单指纹」判断：训练名单真正变化（含待备料工地
  重新分组）时指纹才变，纯训练工地之间的合并不影响训练名单。
"""

import hashlib
import json
from dataclasses import dataclass

from .records import Record
from .spec import SPLITS


@dataclass(frozen=True, slots=True)
class SiteLink:
    """一条工地编号串联更正（site_a < site_b，便于去重和约束）。"""

    site_a: str
    site_b: str


@dataclass(frozen=True, slots=True)
class EffectiveRow:
    """套用更正后的台账行：原始行照存，只追加有效工地和有效分区。"""

    record: Record
    site_id: str
    split: str

    @property
    def id(self) -> str:
        return self.record.id

    @property
    def building_id(self) -> str:
        return self.record.building_id

    @property
    def features(self) -> tuple[int, int]:
        return self.record.features

    @property
    def rail_support_points(self) -> int:
        return self.record.rail_support_points

    @property
    def survey_flagged_points(self) -> int:
        return self.record.survey_flagged_points

    @property
    def actual_shims(self) -> int | None:
        return self.record.actual_shims


@dataclass(frozen=True, slots=True)
class EffectiveLedger:
    rows: tuple[EffectiveRow, ...]
    # 规范工地 -> 组内的原始工地编号（排序后）。
    groups: dict[str, tuple[str, ...]]
    fingerprint: str


def normalize_link(site_a: str, site_b: str) -> SiteLink:
    """校验并规整一条串联关系，两个编号按字典序排列。"""
    for key, value in (("site_a", site_a), ("site_b", site_b)):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80 or not value.strip().isprintable():
            raise ValueError(f"{key} 必须填写 1 到 80 个可打印字符。")
    left, right = sorted((site_a.strip(), site_b.strip()))
    if left == right:
        raise ValueError("不能把工地编号与自身串联。")
    return SiteLink(left, right)


def _union_find(sites: list[str], links: list[SiteLink]) -> dict[str, str]:
    parent = {site: site for site in sites}

    def find(site: str) -> str:
        root = site
        while parent[root] != root:
            root = parent[root]
        while parent[site] != root:
            parent[site], site = root, parent[site]
        return root

    for link in links:
        if link.site_a not in parent or link.site_b not in parent:
            raise ValueError(f"工地 {link.site_a} 或 {link.site_b} 不在台账中，无法串联。")
        root_a, root_b = find(link.site_a), find(link.site_b)
        if root_a != root_b:
            # 让字典序最小的编号当规范工地，保证结果稳定可复现。
            parent[max(root_a, root_b)] = min(root_a, root_b)
    return {site: find(site) for site in sites}


def build_ledger(records: list[Record], links: list[SiteLink]) -> EffectiveLedger:
    """按生效串联把原始记录映射为带规范工地和有效分区的台账。"""
    if not records:
        raise ValueError("备料台账至少需要一行数据。")
    raw_sites = sorted({row.site_id for row in records})
    canonical = _union_find(raw_sites, links)

    members: dict[str, set[str]] = {}
    raw_split: dict[str, str] = {}
    for row in records:
        root = canonical[row.site_id]
        members.setdefault(root, set()).add(row.site_id)
        raw_split[row.site_id] = row.split

    group_holdout: dict[str, bool] = {}
    for root, member_sites in members.items():
        group_holdout[root] = any(raw_split[site] == "holdout" for site in member_sites)

    def effective_split(row: Record, root: str) -> str:
        # 待备料批次没有实耗，始终留在 pending；只对历史批次套用整组留出。
        if row.split == "pending":
            return "pending"
        return "holdout" if group_holdout[root] else "train"

    rows = tuple(
        EffectiveRow(record=row, site_id=canonical[row.site_id],
                     split=effective_split(row, canonical[row.site_id]))
        for row in records
    )
    groups = {root: tuple(sorted(member_sites)) for root, member_sites in sorted(members.items())}
    return EffectiveLedger(rows=rows, groups=groups, fingerprint=roster_fingerprint(rows))


def roster_fingerprint(rows: list[EffectiveRow]) -> str:
    """有效名单指纹：批次 -> （有效分区，待备料归属工地）。

    历史批次只按 train/holdout 归属参与指纹：纯训练工地之间的合并不改变
    训练矩阵，指纹保持不变，报告不受影响；整组退出训练（归属翻转）或待备料
    批次的采购分组（规范工地）变化时，指纹才变化，相关结果必须重算重签。
    """
    payload = sorted(
        (row.id, row.split, row.site_id if row.split == "pending" else "")
        for row in rows
    )
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def split_sites(rows: list[EffectiveRow]) -> dict[str, list[str]]:
    sites = {split: set() for split in SPLITS}
    for row in rows:
        sites[row.split].add(row.site_id)
    return {split: sorted(group) for split, group in sites.items()}
