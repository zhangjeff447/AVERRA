"""Report-service bridge. Its result never enters the frozen fusion or orders."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo
from debate import run
from research.discord_agent import collect as collect_community
from b_evidence import supplement
from research.moomoo_evidence import evidence as moomoo_evidence
from research.breaking_news import collect as collect_breaking_news
from research.news_evidence import collect as collect_news
from research.holdings_focus import focus as holdings_focus, issuer_rows, merge_focus
from research.holdings_technicals import collect as collect_technicals
from research.macro_gap import records as macro_records
from research.cross_market import records as cross_market_records
from research.prediction_agent import execute as prediction_agent
from research.kit_agent import evidence as kit_evidence
from etf.calendar import ET
from report_calendar import scheduled
from ledger import read_seal,digest
from model import CodexResearch
from sources import CachedEvidenceClient


def execute(pair,root,day,slot,*,preflight=False,sections=None,a_evidence=(),early_predictions=None):
    root=Path(root)
    # Preserve at least 20 seconds for delivery and normal window exit.
    now=time.time()
    end=now+155 if preflight else (datetime.fromisoformat(day+'T'+slot).replace(tzinfo=ZoneInfo('America/New_York'))+timedelta(minutes=5)).timestamp()-20
    destination=root/'state/debate'/day/slot.replace(':','-')
    if (destination/'result.json').exists():
        result=read_seal(destination/'result.json')['payload']
        if result['source_pair_sha256']!=digest(pair):raise ValueError('debate_input_changed_no_replay')
        if sections is not None and result.get('components_sha256')!=digest(sections):raise ValueError('debate_components_changed_no_replay')
        return result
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
                  requests=0,adjudication=None,community=community_status,supplemental_facts=[*valuation,*macro],cross_market=cross_market)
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
    predictions=early_predictions or []
    if not preflight and early_predictions is None:
        try:
            predictions=prediction_agent(root,day,slot,deadline=end)
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            pass
    fallback['prediction_events']=[r['facts'] for r in predictions]
    try:
        model_view,model_status=kit_evidence(root,pair)
    except (OSError,ValueError,TypeError,KeyError):
        model_view,model_status=[],'KIT_FORECAST_INVALID'
    fallback['model_forecasts']=[dict(r['facts'],fund=r['scope'][0],as_of=r['as_of']) for r in model_view]
    fallback['model_forecast_status']=model_status
    budget=min(155,end-time.time())
    if budget<25:
        return dict(fallback,error_type='INSUFFICIENT_WINDOW_BUDGET',news_sources=news_status)
    try:
        model=CodexResearch(root/'state/model-sessions'/day/slot.replace(':','-'),max_calls=7,call_seconds=45,judge_seconds=70)
        client=CachedEvidenceClient(day,root/'state/research-retrieval'/day/slot.replace(':','-'),
            root/'state/research-cache',root/'engine/state/shadow.sqlite',max_requests=6,expected_session=pair['a']['date'])
        return run(pair,destination,model,day=day,max_rounds=2,wall_seconds=budget,client=client,sections=sections,
            a_evidence=a_evidence,b_evidence=[*valuation,*macro,*cross_market,*holdings,*moomoo_evidence(root,pair),*news],
            c_evidence=predictions,d_evidence=model_view,d_status=model_status,
            e_evidence=community,e_status=community_status,
            shared_evidence=[technicals] if technicals else [],news_status=news_status)
    except Exception as error:
        return dict(fallback,error_type=type(error).__name__,news_sources=news_status,news_evidence_count=len(news))
