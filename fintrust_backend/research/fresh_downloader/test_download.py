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
  rows,unresolved=make_cohort(a,False);self.assertEqual({r['ticker'] for r in rows if r['target_quarter']=='2021Q4'},{'8084','8096'});self.assertEqual(len(unresolved),7)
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
if __name__=='__main__':unittest.main()
