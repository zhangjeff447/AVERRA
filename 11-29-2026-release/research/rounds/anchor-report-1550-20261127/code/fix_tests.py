from pathlib import Path
c=Path(__file__).resolve().parent/'candidate'
p=c/'tests/test_components.py';s=p.read_text().replace("len(summary.splitlines()),8", "len(summary.splitlines()),7");p.write_text(s)
p=c/'tests/test_native_review_table.py';s=p.read_text().replace("\\nTQQQ｜收盘 $52.25",'').replace(",['TQQQ','收盘 $52.25']",'').replace("len(table['cells'])==5","len(table['cells'])==4").replace(",'TQQQ'",'');p.write_text(s)
p=c/'tests/test_review_rows.py';s=p.read_text().replace("summary.splitlines()[-6:]","summary.splitlines()[-5:]").replace("assert 'TQQQ｜11 月 6 日收盘 $52.25。增配杠杆的证据不足。' in summary","assert 'TQQQ' not in body").replace(",'TQQQ｜复核未完成，证据待确认。'",'');p.write_text(s)
p=c/'plain.py';s=p.read_text().replace('QQQ、SMH、TQQQ 都没有突破或跌破关键价位','QQQ、SMH 都没有突破或跌破关键价位');p.write_text(s)
p=c/'tests/test_plain_details.py';s=p.read_text().replace('QQQ、SMH、TQQQ 都没有突破或跌破关键价位','QQQ、SMH 都没有突破或跌破关键价位');p.write_text(s)
