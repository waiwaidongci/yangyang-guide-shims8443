"""工地别名（编号更正）的领域规则测试。"""

import pytest

from src.domain.aliases import SiteLink, build_ledger, normalize_link
from src.domain.evaluation import analyze
from src.domain.fixtures import demo_rows
from src.domain.records import parse_rows


@pytest.fixture()
def records():
    return parse_rows(demo_rows())


def test_normalize_link_orders_and_validates():
    link = normalize_link('HY-XL', 'HY-WS')
    assert link == SiteLink('HY-WS', 'HY-XL')
    with pytest.raises(ValueError):
        normalize_link('HY-WS', 'HY-WS')
    with pytest.raises(ValueError):
        normalize_link(' HY-WS ', '  ')


def test_chained_merge_then_revoke_restores_groups(records):
    links = [SiteLink('HY-WS', 'HY-XL')]
    ledger = build_ledger(records, links)
    # 两个留出工地串成一个规范工地 HY-WS。
    assert ledger.groups['HY-WS'] == ('HY-WS', 'HY-XL')

    # 两个都是留出工地：没有批次发生 train/holdout 翻转，也不涉及待备料分组，
    # 训练名单指纹保持不变；但撤销串联后分组恢复为两个独立工地。
    baseline = build_ledger(records, [])
    assert ledger.fingerprint == baseline.fingerprint
    reverted = build_ledger(records, [])
    assert 'HY-XL' in reverted.groups and 'HY-WS' in reverted.groups

    # 含训练工地的串联会翻转归属，指纹才变化。
    changed = build_ledger(records, [SiteLink('HY-FJ', 'HY-WS')])
    assert changed.fingerprint != baseline.fingerprint


def test_holdout_site_pulls_whole_group_out_of_training(records):
    # 训练工地 HY-FJ 与留出工地 HY-WS 合并：整组退出训练。
    ledger = build_ledger(records, [SiteLink('HY-FJ', 'HY-WS')])
    group_rows = [row for row in ledger.rows if row.site_id == 'HY-FJ']
    assert {row.split for row in group_rows} == {'holdout'}
    sites = {row.site_id: row.split for row in ledger.rows}
    assert sites['HY-FJ'] == 'holdout'
    # 未参与合并的训练工地仍在训练分区。
    assert all(row.split == 'train' for row in ledger.rows if row.site_id == 'HY-HW')


def test_train_only_merge_keeps_roster_fingerprint(records):
    baseline = build_ledger(records, [])
    # 两个纯训练工地合并：有效训练名单不变，指纹应保持一致。
    merged = build_ledger(records, [SiteLink('HY-FJ', 'HY-HW')])
    assert merged.fingerprint == baseline.fingerprint
    assert all(row.split == 'train' for row in merged.rows if row.site_id == 'HY-FJ')


def test_analyze_refits_both_models_without_holdout_group(records):
    baseline = analyze(records, {})
    result = analyze(records, {}, [SiteLink('HY-FJ', 'HY-WS')])
    # HY-FJ 的 12 条批次随整组退出训练，两种模型都在缩小后的矩阵上重算。
    assert result['metrics']['train_rows'] == baseline['metrics']['train_rows'] - 12
    assert result['metrics']['holdout_rows'] == baseline['metrics']['holdout_rows'] + 12
    # 原留出批次仍按原始工地编号出现在留出评分里。
    holdout_sites = {item['site_id'] for item in result['details']['holdout_by_site']}
    assert {'HY-WS', 'HY-XL'} <= holdout_sites
    predictions = {item['id']: item for item in result['details']['holdout_predictions']}
    sample = next(item for item in predictions.values() if item['original_site_id'] == 'HY-WS')
    assert 'huber_predicted_pieces' in sample and 'ols_predicted_pieces' in sample
    # 原始台账哈希不随更正改变（原始记录照存）。
    assert result['details']['ledger_sha256'] == baseline['details']['ledger_sha256']
    assert result['details']['roster_fingerprint'] != baseline['details']['roster_fingerprint']


def test_pending_site_merge_changes_fingerprint(records):
    baseline = build_ledger(records, [])
    # 待备料工地并入历史训练工地：待备料行始终保留 pending 且不进训练矩阵，
    # 采购分组归属虽变，但单工地并入后该组仍是一个采购工地，需结合采购分组判断；
    # 这里用两个待备料工地互并，确定会改变采购分组，指纹必须变化。
    merged = build_ledger(records, [SiteLink('HY-CB', 'HY-LF')])
    assert merged.fingerprint != baseline.fingerprint
    pending = [row for row in merged.rows if row.split == 'pending']
    assert {row.site_id for row in pending} == {'HY-CB'}
    # 待备料并入训练工地不会把无实耗批次推进训练分区。
    into_train = build_ledger(records, [SiteLink('HY-CB', 'HY-FJ')])
    assert all(row.split == 'pending' for row in into_train.rows if row.record.split == 'pending')
    assert all(row.split == 'train' for row in into_train.rows
               if row.record.site_id == 'HY-FJ' and row.record.split == 'train')


def test_unknown_site_link_rejected(records):
    with pytest.raises(ValueError):
        build_ledger(records, [SiteLink('HY-FJ', 'NO-SUCH-SITE')])
