import json
from unittest.mock import Mock
import pytest
from openalex_api import versions_full as f, version_progress, version_resume
from openalex_api.semantics import digest
from pathlib import Path


def test_progress_set_reduction_is_equivalent():
    for mask in range(512):
        features={i for i in range(3) if mask & (1<<i)}
        members={i for i in range(3) if mask & (1<<(i+3))}
        coverage={i for i in range(3) if mask & (1<<(i+6))}
        assert features & members & coverage == features & members & (coverage & members)
    b=Mock();b.ch.return_value=[{'n':2}]
    m=dict(release='test',feature_database='oa_features',counts={'covered_works':3},expected_works=4)
    assert version_progress.compute(m,b)['associated_records']==2
    assert 'coverage FINAL\n        WHERE id IN' in b.ch.call_args.args[0]
    b.ch.return_value=[{'n':4}]
    with pytest.raises(RuntimeError,match='reconciliation'):version_progress.compute(m,b)


@pytest.mark.parametrize('stratum',[None,'02_broad_interdisciplinary'])
def test_selection_preserves_limits_and_order_and_spills(stratum):
    m=dict(feature_database='oa_features',seed=42,pilot_size=2,batch_size=3,stratum=stratum)
    q=f.sample_selection_sql(m,dict(schema=2,release='parent'))
    assert 'LEFT ANTI JOIN' in q and 'NOT IN' not in q
    assert "join_algorithm='grace_hash'" in q and 'max_memory_usage=8589934592' in q
    assert ('ORDER BY f.id LIMIT 3' if stratum else "ORDER BY sipHash64(concat(f.id,'42')) LIMIT 2") in q
    assert 'LEFT ANTI JOIN' not in f.sample_selection_sql(m,dict(schema=1))


def test_rc10_registry_is_exact_and_requires_receipt(tmp_path,monkeypatch):
    known=json.loads((Path(version_resume.__file__).parent/'resources/version-implementation-compatibility.json').read_text())
    signature='b2830045a71a3411d4826b1becce1be83da11af81e123de12cf642ef34b705ff'
    assert digest(known[signature]['files'])==signature
    monkeypatch.setattr(f,'ROOT',tmp_path);p=f.path('old');p.mkdir(parents=True)
    proof=dict(passed=True,signature=signature)
    m=dict(schema=2,release='old',signature=signature,state='published',validation=proof)
    (p/'release.json').write_text(json.dumps(m));(p/'validation.json').write_text(json.dumps(proof))
    assert version_resume.historical_read('old')==m
    (p/'validation.json').write_text(json.dumps(proof|{'passed':False}))
    with pytest.raises(RuntimeError,match='validation'):version_resume.historical_read('old')
