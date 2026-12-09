from download_fresh import *
import unittest
class Test(unittest.TestCase):
 def test_mops(self):
  html='<table><tr><th>發言日期</th><th>發言時間</th><th>主旨</th></tr><tr><td>110/09/13</td><td>09:00:00</td><td>測試公告</td></tr></table>'.encode()
  rows,status=mops_parse(html,'8084',2021);self.assertEqual(status,'parsed_unreconciled');self.assertEqual(rows[0]['published_at'],'2021-09-13T09:00:00+08:00')
 def test_empty_and_error(self):
  self.assertEqual(mops_parse('查無資料'.encode(),'8084',2021),([], 'explicit_empty'))
  with self.assertRaises(ValueError):mops_parse(b'<html>error</html>','8084',2021)
 def test_cohort(self):
  a=[{'ticker':'8084','industry':'29','market':'TPEx'},{'ticker':'8096','industry':'29','market':'TPEx'},{'ticker':'1234','industry':'01','market':'TWSE'}]
  rows,unresolved=make_cohort(a,False);self.assertEqual({r['ticker'] for r in rows if r['target_quarter']=='2021Q4'},{'8084','8096'});self.assertEqual(len(unresolved),6)
  self.assertNotIn('4132',{u['ticker'] for u in unresolved})
 def test_industry_override_for_emerging_case(self):
  a=[{'ticker':'4128','industry':'22','market':'TPEx'},{'ticker':'1234','industry':'01','market':'TWSE'},{'ticker':'4129','industry':'22','market':'TWSE'}]
  rows,_=make_cohort(a,False)
  r4132=[r for r in rows if r['ticker']=='4132'];self.assertEqual(len(r4132),1);self.assertEqual(r4132[0]['y'],1)
  self.assertEqual(r4132[0]['industry'],'22');self.assertEqual(r4132[0]['universe_status'],'case_industry_override')
  ctl={r['ticker'] for r in rows if r['target_quarter']=='2020Q4' and r['industry']=='22'};self.assertEqual(ctl,{'4132','4128','4129'})
 def test_zip(self):
  b=io.BytesIO()
  with zipfile.ZipFile(b,'w') as z:z.writestr('tifrs-fr1-m1-ci-cr-8084-2021Q2.html','test');z.writestr('tifrs-fr1-m1-ci-ir-8084-2021Q2.html','wrong')
  with zipfile.ZipFile(b) as z:self.assertEqual(len(zip_members(z,'2021Q2')['8084']),1)

 def test_no_lookahead_quarter(self):
  # target 2021Q4 -> cutoff 2021-09-30; 2021Q3 is filed by 2021-11-14 so it must NOT be requested.
  n=needed_quarters([{'ticker':'8084','target_quarter':'2021Q4'}],24,0)
  self.assertIn('2021Q2',n);self.assertNotIn('2021Q3',n);self.assertNotIn('2021Q4',n)
 def test_endpoints_are_verified_ones(self):
  self.assertIn('mopsov.twse.com.tw/server-java/FileDownLoad',BULK);self.assertEqual(BULK,SINGLE)
 def test_zip_other_industry_and_fr(self):
  b=io.BytesIO()
  with zipfile.ZipFile(b,'w') as z:z.writestr('x/tifrs-fr1-m1-basi-cr-2801-2021Q2.html','t')
  with zipfile.ZipFile(b) as z:self.assertEqual(len(zip_members(z,'2021Q2')['2801']),1)
 def test_zip_xml_instance_early_quarters(self):
  # 2018Q3 bulk ZIP holds classic XBRL instances (.xml), verified against a real ZIP listing.
  b=io.BytesIO()
  with zipfile.ZipFile(b,'w') as z:z.writestr('tifrs-fr1-m1-ci-cr-1806-2018Q3.xml','t');z.writestr('tifrs-fr1-m1-ci-ir-4205-2018Q3.xml','t')
  with zipfile.ZipFile(b) as z:m=zip_members(z,'2018Q3');self.assertEqual(len(m['1806']),1);self.assertNotIn('4205',m)
  raw=b'<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="x">'+b'a'*1200+b'</xbrli:xbrl>'
  self.assertTrue(valid_ix(raw,'1806','2018Q3'));self.assertEqual(raw_suffix(raw),'.xml')
 def test_detail_identity_and_parse(self):
  import fetch_details as fd
  row="<tr><td> 1806</td><td><input onclick=\"document.t05st01_fm.action='ajax_t05st01';document.t05st01_fm.seq_no.value='1';document.t05st01_fm.spoke_time.value='152843';document.t05st01_fm.spoke_date.value='20190108';document.t05st01_fm.co_id.value='1806';document.t05st01_fm.TYPEK.value='sii';openWindow(this.form ,'');\" type=\"button\" value=\"詳細資料\"/></td></tr>"
  ident=fd.row_identity(row);self.assertEqual(ident['spoke_date'],'20190108');self.assertEqual(ident['TYPEK'],'sii');self.assertIsNone(fd.row_identity('<tr><td>x</td></tr>'))
  self.assertEqual(fd.detail_params(ident)['seq_no'],'1')
  page='<table><tr><th>公司代號</th><td>1806 冠軍</td></tr><tr><th>主旨</th><td>代子公司資金貸與公告</td></tr><tr><th>說明</th><td>1.事實發生日:108/01/08 2.貸與金額新台幣一億元</td></tr></table>'.encode()
  body=fd.parse_detail(page,ident)['text'];self.assertIn('貸與金額',body);self.assertNotIn('<',body)
  with self.assertRaises(ValueError):fd.parse_detail('<html>1806 查無資料</html>'.encode(),ident)
  with self.assertRaises(PermissionError):fd.parse_detail('<html>The page cannot be accessed 1806</html>'.encode(),ident)
 def test_not_public_issuer_is_its_own_status(self):
  page='<html>公開資訊觀測站 該 2358 公開發行公司不繼續公開發行！</html>'.encode()
  with self.assertRaises(NotPublicIssuer):mops_parse(page,'2358',2021)
  with self.assertRaises(ValueError) as cm:mops_parse('<html>某個新的提示頁面</html>'.encode(),'1342',2018)
  self.assertIn('某個新的提示頁面',str(cm.exception));self.assertNotIsInstance(cm.exception,NotPublicIssuer)
 def test_no_record_status_and_utf8_decoding(self):
  with self.assertRaises(NoRecord):mops_parse('<html>公開資訊觀測站 資料庫中查無需求資料</html>'.encode(),'6672',2017)
  self.assertIn('致伸',soup_of('<html><meta charset="big5">本資料由 4915 致伸 公司提供</html>'.encode('utf-8')).get_text())
if __name__=='__main__':unittest.main()


import tempfile, fetch_details as fd
class TestFetchDetails(unittest.TestCase):
 def test_pick_skips_routine_and_orders_cases_first(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   def row(title,date,seq):
    raw=f"seq_no.value='{seq}';spoke_time.value='100000';spoke_date.value='{date}';co_id.value='CODE';TYPEK.value='sii';"
    return dict(title=title,raw_row=raw)
   for code in ('8084','2330'):
    (root/'events'/code).mkdir(parents=True)
    rows=[row('公告本公司董事會決議召開109年度股東常會事宜','20200301',1),row('公告本公司為子公司背書保證','20200302',2),row('董事會決議事項','20200303',3)]
    for r in rows:r['raw_row']=r['raw_row'].replace('CODE',code)
    (root/'events'/code/'2020.json').write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8')
   cohort=[{'ticker':'2330','target_quarter':'2020Q4'},{'ticker':'8084','target_quarter':'2020Q4'}]
   allrows=fd.pick(cohort,root,0,False);nonroutine=fd.pick(cohort,root,0,True)
   self.assertEqual(len(allrows),6);self.assertEqual(len(nonroutine),4)
   self.assertEqual(len(fd.pick(cohort,root,1,False)),2)
  self.assertEqual(sorted(['2330','8084'],key=fd.fetch_order)[0],'8084')

 def test_controls_per_case_keeps_cases_and_first_k_hashed_controls(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   codes=['8084','1111','2222','3333','4444','9999']
   for code in codes:
    (root/'events'/code).mkdir(parents=True)
    raw=f"seq_no.value='1';spoke_time.value='100000';spoke_date.value='20200301';co_id.value='{code}';TYPEK.value='sii';"
    (root/'events'/code/'2020.json').write_text(json.dumps([dict(title='為子公司背書保證',raw_row=raw)],ensure_ascii=False),encoding='utf-8')
   (root/'events'/'9999'/'2020.json').write_text('[]',encoding='utf-8')  # no rows: must not take a slot
   cohort=[dict(ticker=c,target_quarter='2020Q4',industry='29',y=1 if c=='8084' else 0) for c in codes]
   cohort.append(dict(ticker='5555',target_quarter='2020Q4',industry='99',y=0))  # industry with no case: dropped
   kept=[s['ticker'] for s in fd.choose_controls(cohort,root,2)]
   expected=sorted(['1111','2222','3333','4444'],key=fd.fetch_order)[:2]
   self.assertEqual(sorted(kept),sorted(['8084']+expected))
   self.assertEqual(len(fd.pick(cohort,root,0,False,2)),3)
   self.assertEqual(len(fd.choose_controls(cohort,root,0)),len(cohort))

 def test_window_days_and_risk_title_only(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);(root/'events'/'2330').mkdir(parents=True)
   def row(title,date,seq):
    return dict(title=title,raw_row=f"seq_no.value='{seq}';spoke_time.value='100000';spoke_date.value='{date}';co_id.value='2330';TYPEK.value='sii';")
   rows=[row('公告本公司為子公司背書保證','20200301',1),row('董事會決議事項','20200302',2),row('公告本公司為子公司背書保證','20190101',3)]
   (root/'events'/'2330'/'2020.json').write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8')
   cohort=[{'ticker':'2330','target_quarter':'2020Q4'}]
   self.assertEqual(len(fd.pick(cohort,root,0,False)),3)
   self.assertEqual(len(fd.pick(cohort,root,0,False,0,365)),2)
   self.assertEqual(len(fd.pick(cohort,root,0,False,0,365,True)),1)

 def test_controls_prefer_already_fetched(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);codes=['8084','1111','2222','3333']
   for code in codes:
    (root/'events'/code).mkdir(parents=True)
    raw=f"seq_no.value='1';spoke_time.value='100000';spoke_date.value='20200301';co_id.value='{code}';TYPEK.value='sii';"
    (root/'events'/code/'2020.json').write_text(json.dumps([dict(title='為子公司背書保證',raw_row=raw)],ensure_ascii=False),encoding='utf-8')
   last=max(['1111','2222','3333'],key=fd.fetch_order)
   (root/'details'/last).mkdir(parents=True);(root/'details'/last/'x.json').write_text('{}',encoding='utf-8')
   cohort=[dict(ticker=c,target_quarter='2020Q4',industry='29',y=1 if c=='8084' else 0) for c in codes]
   self.assertIn(last,[s['ticker'] for s in fd.choose_controls(cohort,root,1)])

 def test_industry_cap_overrides_default(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);codes=['8084','1111','2222','3333','4444','5555','6666']
   for code in codes:
    (root/'events'/code).mkdir(parents=True)
    raw=f"seq_no.value='1';spoke_time.value='100000';spoke_date.value='20200301';co_id.value='{code}';TYPEK.value='sii';"
    (root/'events'/code/'2020.json').write_text(json.dumps([dict(title='為子公司背書保證',raw_row=raw)],ensure_ascii=False),encoding='utf-8')
   cohort=[dict(ticker=c,target_quarter='2020Q4',industry='22',y=1 if c=='8084' else 0) for c in codes]
   self.assertEqual(len(fd.choose_controls(cohort,root,0,caps={'22':2})),3)      # case + 2
   self.assertEqual(len(fd.choose_controls(cohort,root,2,caps={'22':0})),7)      # 0 = all controls of that industry
   self.assertEqual(len(fd.choose_controls(cohort,root,2,caps={'28':1})),3)      # default k for other industries

