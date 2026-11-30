from datetime import timedelta
from unittest.mock import patch
import pytest
from test_prediction_agent import event, NOW
from research import polymarket_themes as themes, polymarket as api


@pytest.mark.parametrize('theme,question',[
    ('chips','Will the AI bubble burst by 2028?'),
    ('chips','Will the S&P 500 crash this quarter?'),
    ('chips','Will Nvidia market capitalization exceed $5T?'),
    ('chips','Will NVIDIA beat earnings?'),
    ('policy','Will gold reach $5000?'),
    ('policy','Will WTI crude oil exceed $100?'),
    ('policy','Will the Strait of Hormuz close?'),
    ('policy','Will the U.S. impose tariffs?'),
    ('macro','Will the Fed cut interest rates?'),
    ('macro','Will the US enter a recession?'),
    ('macro','Will Treasury yields exceed 5%?'),
])
def test_financial_channels_are_explicit(theme,question):
    result=themes.discover(theme,[event(question,'fixture')],NOW)
    assert result and result['market_channels']


@pytest.mark.parametrize('question',[
    'Will a Republican win the presidential election?',
    'Who will control the House after the elections?',
    'Will Golden State Warriors win the NBA?',
    'Will the celebrity win an Oscar?',
    'Will football ticket revenue set a record?',
])
def test_unrelated_topics_cannot_enter_any_category(question):
    for theme in themes.THEMES:
        assert themes.discover(theme,[event(question,'fixture')],NOW) is None


def test_relevant_parent_cannot_smuggle_unrelated_question():
    row=event('Who will win the election?','fixture');row['title']='Gold and economic forecasts'
    assert all(themes.discover(t,[row],NOW) is None for t in themes.THEMES)


def test_long_dated_ai_bubble_is_not_discarded_by_short_event_horizon():
    row=event('Will the AI bubble burst by 2028?','fixture')
    row['markets'][0]['endDate']=(NOW+timedelta(days=730)).isoformat()
    assert themes.discover('chips',[row],NOW)
    row['markets'][0]['endDate']=(NOW-timedelta(days=1)).isoformat()
    assert themes.discover('chips',[row],NOW) is None


def test_ai_bubble_search_cannot_substitute_unrelated_ipo_market():
    rows=[event('Will SpaceX have the highest IPO market cap?','ipo'),
          event('Will the AI bubble burst in 2026?','ai-bubble')]
    assert [r['slug'] for r in themes.candidates('chips',rows,NOW,query='ai-bubble')]==['ai-bubble']


def test_discovery_rotates_all_required_topics_without_extra_network_budget():
    assert themes.THEMES['chips'][1]==('earnings','ai-bubble','stocks')
    assert themes.THEMES['policy'][1]==('trade-war','gold','crude-oil')
    for term in ('gold','crude-oil','ai-bubble','stocks'):
        with patch.object(api,'_get',return_value={'events':[]}) as get:
            assert api.list_events(term)==[]
            assert get.call_count==1
            args,kw=get.call_args
            assert args==(api.SEARCH,) and kw['q']==api.SEARCH_TERMS[term]
            assert kw['search_profiles']=='false' and kw['search_tags']=='false'
            assert kw['limit_per_type']==(3 if term=='ai-bubble' else 10)
