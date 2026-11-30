from datetime import datetime
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
import service
CONFIG=json.loads((Path(service.__file__).parent/'config/service.json').read_text())
@pytest.mark.parametrize('date',['2026-11-27','2026-12-24','2026-11-30'])
def test_report_precedes_optional_valuation_even_after_early_close(date,tmp_path):
 now=datetime.fromisoformat(date+'T15:50:10-05:00')
 report=Mock(return_value={'status':'PROCESSED'});valuation=Mock(side_effect=AssertionError('maintenance must not run'))
 assert service.scheduled_tick(now,CONFIG,tmp_path,report=report,valuation=valuation)['status']=='PROCESSED'
 report.assert_called_once()
@pytest.mark.parametrize('date',['2026-11-26','2026-12-25','2026-11-28'])
def test_full_closure_no_analysis_or_valuation(date,tmp_path):
 report=Mock();valuation=Mock()
 assert service.scheduled_tick(datetime.fromisoformat(date+'T15:50:10-05:00'),CONFIG,tmp_path,report=report,valuation=valuation)['network_requests']==0
 report.assert_not_called();valuation.assert_not_called()
def test_deferred_valuation_before_window_does_not_poison_report(tmp_path):
 report=Mock(return_value={'status':'PROCESSED'});v=Mock(return_value={'status':'VALUATION_RETRY_DEFERRED'})
 for clock in ['15:49:00','15:50:10']:
  result=service.scheduled_tick(datetime.fromisoformat('2026-11-27T'+clock+'-05:00'),CONFIG,tmp_path,report=report,valuation=v)
 assert result['status']=='PROCESSED';assert v.call_count==1;assert report.call_count==1
