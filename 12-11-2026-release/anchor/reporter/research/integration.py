"""Report-service bridge. Its result never enters the frozen fusion or orders."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sqlite3
import time
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit
from zoneinfo import ZoneInfo
from debate import run
from research.community_input import collect as collect_community
from b_evidence import supplement
from research.moomoo_evidence import evidence as moomoo_evidence
from research.breaking_news import collect as collect_breaking_news
from research.news_evidence import collect as collect_news
from research.holdings_focus import focus as holdings_focus, issuer_rows, merge_focus
from research.holdings_technicals import collect as collect_technicals
from research.macro_gap import records as macro_records
from research.cross_market import records as cross_market_records
from research.prediction_agent import execute as prediction_agent
from research.risk_facts import facts as risk_facts
from etf.calendar import ET
from report_calendar import scheduled
from ledger import read_seal,digest
from model import CodexResearch
from sources import CachedEvidenceClient


def consolidate_news(records):
    """Admit a single evidence row for an identical article or same-day syndicated headline."""
    articles = {}
    headlines = {}
    output = []
    for row in records:
        story = row['facts']
        url = urlsplit(row['source_url'])
        query = sorted((k, v) for k, v in parse_qsl(url.query) if not k.lower().startswith('utm_'))
        article = (url.netloc.lower(), url.path.rstrip('/'), urlencode(query))
        title = ' '.join(unicodedata.normalize('NFKC', story['title']).casefold().split())
        headline = (title, story['published_at'][:10])
        prior = articles.get(article)
        if prior is None and len(title) >= 16:
            prior = headlines.get(headline)
        if prior is None:
            prior = dict(row, scope=list(row['scope']))
            output.append(prior)
        else:
            prior['scope'] = sorted(set(prior['scope']) | set(row['scope']))
        articles[article] = prior
        headlines[headline] = prior
    return output


def morning_result(root,day,slot):
    """The day's sealed morning debate (added 2026-12-09), if it reached a verdict; else None."""
    try:
        result=read_seal(Path(root)/'state/debate'/day/slot.replace(':','-')/'result.json')['payload']
    except (OSError,ValueError,TypeError,KeyError):
        return None
    if result.get('status')=='DEBATE_INCOMPLETE' or not result.get('adjudication'):
        return None
    return result


def execute(pair,root,day,slot,*,preflight=False,sections=None,a_evidence=(),early_predictions=None,
            reuse_from=None,extra_b_evidence=()):
    root=Path(root)
    # Realized-volatility facts for the fixed drawdown-risk rule (sealed after each close; no model).
    try:
        risk,risk_status=risk_facts(root,pair)
    except (OSError,ValueError,TypeError,KeyError):
        risk,risk_status={},'RISK_FACTS_INVALID'
    # Preserve at least 20 seconds for delivery and normal window exit.
    now=time.time()
    end=now+155 if preflight else (datetime.fromisoformat(day+'T'+slot).replace(tzinfo=ZoneInfo('America/New_York'))+timedelta(minutes=5)).timestamp()-20
    destination=root/'state/debate'/day/slot.replace(':','-')
    if (destination/'result.json').exists():
        result=read_seal(destination/'result.json')['payload']
        if result['source_pair_sha256']!=digest(pair):raise ValueError('debate_input_changed_no_replay')
        if sections is not None and result.get('components_sha256')!=digest(sections):raise ValueError('debate_components_changed_no_replay')
        return dict(result,risk_facts=risk,risk_facts_status=risk_status)
    # One debate a day: the later report reuses the morning verdict (user, 2026-12-09) and only
    # refreshes the Polymarket observations. Without a finished morning verdict it debates as before.
    if reuse_from and reuse_from!=slot and not preflight:
        reused=morning_result(root,day,reuse_from)
        if reused is not None:
            fresh=[r['facts'] for r in (early_predictions or [])]
            return dict(reused,reused_from=reuse_from,prediction_events=fresh or reused.get('prediction_events',[]),
                        risk_facts=risk,risk_facts_status=risk_status)
    community,community_status=collect_community(root,datetime.fromisoformat(pair['data_cutoff']))
    valuation=supplement(root,pair)
    try:
        macro=macro_records(root,day,datetime.fromisoformat(pair['data_cutoff']))
    except (OSError,ValueError,TypeError,KeyError):
        macro=[]
    try:
        cross_market=cross_market_records(root,day,datetime.fromisoformat(pair['data_cutoff']))
    except (OSError,ValueError,TypeError,KeyError):
        cross_market=[]
    fallback=dict(status='DEBATE_INCOMPLETE',research_signal='WAIT',rounds=0,model_calls=0,
                  requests=0,adjudication=None,community=community_status,supplemental_facts=[*valuation,*macro],cross_market=cross_market,
                  risk_facts=risk,risk_facts_status=risk_status)
    if destination.exists():
        return dict(fallback,error_type='INTERRUPTED_NO_REPLAY')
    if min(155,end-time.time())<25:
        return dict(fallback,error_type='INSUFFICIENT_WINDOW_BUDGET')
    try:
        holdings=merge_focus(holdings_focus(root,pair,day))
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        holdings=[]
    technicals=None
    try:
        cutoff=datetime.fromisoformat(pair['data_cutoff'])
        reference=datetime.fromisoformat(pair['a']['date']).date()
        if cutoff.tzinfo is not None and reference==datetime.fromisoformat(pair['b']['date']).date() and reference<cutoff.astimezone(ET).date():
            snapshots=issuer_rows(root,reference,cutoff,day)
            current=datetime.now(timezone.utc)
            live_window=current.astimezone(ET).date().isoformat()==day and scheduled(current)==slot
            technicals=collect_technicals(snapshots,root/'state/constituent-technicals'/day/reference.isoformat(),
                reference.isoformat(),fetch_missing=not preflight and live_window and end-time.time()>=115)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        pass
    news, news_status = [], {}
    if not preflight:
        try:
            news,news_status=collect_news(root,day,slot)
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            news_status={'collector':'UNAVAILABLE'}
        if min(155,end-time.time())>=120:
            try:
                breaking,status=collect_breaking_news(root,day,slot,holdings)
                news.extend(breaking)
                news_status['moomoo-breaking']=status
            except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
                news_status['moomoo-breaking']='UNAVAILABLE'
        else:
            news_status['moomoo-breaking']='DEFERRED_WINDOW_BUDGET'
        news=consolidate_news(news)
    predictions=early_predictions or []
    if not preflight and early_predictions is None:
        try:
            predictions=prediction_agent(root,day,slot,deadline=end)
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            pass
    fallback['prediction_events']=[r['facts'] for r in predictions]
    budget=min(155,end-time.time())
    if budget<25:
        return dict(fallback,error_type='INSUFFICIENT_WINDOW_BUDGET',news_sources=news_status)
    try:
        model=CodexResearch(root/'state/model-sessions'/day/slot.replace(':','-'),max_calls=7,call_seconds=45,judge_seconds=70)
        client=CachedEvidenceClient(day,root/'state/research-retrieval'/day/slot.replace(':','-'),
            root/'state/research-cache',root/'engine/state/shadow.sqlite',max_requests=6,expected_session=pair['a']['date'])
        result=run(pair,destination,model,day=day,max_rounds=2,wall_seconds=budget,client=client,sections=sections,
            a_evidence=a_evidence,b_evidence=[*valuation,*macro,*cross_market,*holdings,*moomoo_evidence(root,pair),*news,*extra_b_evidence],
            c_evidence=predictions,
            e_evidence=community,e_status=community_status,
            shared_evidence=[technicals] if technicals else [],news_status=news_status)
        return dict(result,risk_facts=risk,risk_facts_status=risk_status)
    except Exception as error:
        return dict(fallback,error_type=type(error).__name__,news_sources=news_status,news_evidence_count=len(news))
