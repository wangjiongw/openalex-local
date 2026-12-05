from unittest.mock import Mock
import pytest
from openalex_api import official, exports, api

INDEXED = {'generation': 'demo', '_search_build': {'engine': 'manticore'}}

@pytest.mark.parametrize('params,expected', [
    ({}, 'manticore'),
    ({'filter': 'authorships.author.id:A1'}, 'manticore'),
    ({'filter': 'publication_year:2020'}, 'manticore'),
    ({'filter': 'doi:10.1234/example'}, 'metadata'),
    ({'filter': 'id:W1|W2'}, 'metadata'),
    ({'filter': 'id:!W1'}, 'manticore'),
    ({'filter': 'id:W1,publication_year:2020'}, 'manticore'),
    ({'search_scope': 'metadata', 'filter': 'authorships.author.id:A1'}, 'metadata'),
    ({'search_scope': 'available', 'filter': 'id:W1'}, 'manticore'),
])
def test_works_routing(params, expected):
    assert official.works_query_mode(INDEXED, params, official.split_filters(params.get('filter',''))) == expected


def test_metadata_text_and_scope_boundaries():
    assert official.works_query_mode({'generation':'demo'}, {}, []) == 'metadata'
    assert official.works_query_mode({'generation':'demo'}, {'search_scope':'available'}, []) == 'manticore'
    assert official.works_query_mode(INDEXED, {}, [], legacy_cursor=True) == 'metadata'
    for params in ({'search_scope':'metadata','search':'weather'}, {'search_scope':'metadata','filter':'title.search:weather'}, {'search_scope':'bad'}):
        with pytest.raises(ValueError):
            official.works_query_mode(INDEXED, params, official.split_filters(params.get('filter','')))


def test_default_listing_uses_existing_search_without_metadata_scan(monkeypatch):
    monkeypatch.setattr(official, 'read_generation', lambda g: {'expected':{'works':{'records':100}}})
    monkeypatch.setattr(api, 'require_search', lambda *a: None)
    listing=Mock(return_value={'meta':{},'results':[]})
    monkeypatch.setattr(api, 'search_listing', listing)
    b=Mock()
    official.execute(b, INDEXED, 'works', {'filter':'author.id:A1'})
    b.ch.assert_not_called()
    assert listing.call_args.kwargs['search_scope'] == 'available'
    with pytest.raises(ValueError, match='metadata'):
        official.execute(b, INDEXED, 'works', {'filter':'authors_count:2'})
    with pytest.raises(ValueError, match='metadata'):
        official.execute(b, INDEXED, 'works', {'group_by':'publication_year'})


def test_metadata_export_remains_explicit_and_pinned():
    plan=exports.prepare({'query':{'route':'/works','params':{'search_scope':'metadata','filter':'author.id:A1'}}}, INDEXED)
    assert plan['kind']=='metadata' and plan['search_scope']=='metadata' and plan['search_build'] is None
    assert 'authorships' in plan['where']
