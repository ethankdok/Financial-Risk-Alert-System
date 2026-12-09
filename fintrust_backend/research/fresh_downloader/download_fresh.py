"""FinTrust fresh collection. Python 3.10+. No prior ML data or predictions used."""
import argparse, csv, hashlib, io, json, os, re, sqlite3, time, zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
import ssl
import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup

class LegacyTLS(HTTPAdapter):
    # Certificate verification stays ON; only the cipher floor / legacy renegotiation flag is relaxed.
    def init_poolmanager(self,*a,**k):
        ctx=ssl.create_default_context()
        try:ctx.set_ciphers('DEFAULT:@SECLEVEL=1')
        except ssl.SSLError:pass
        ctx.options|=getattr(ssl,'OP_LEGACY_SERVER_CONNECT',0x4)
        k['ssl_context']=ctx;return super().init_poolmanager(*a,**k)

TZ=timezone(timedelta(hours=8))
CASES={'8084':'2021Q4','2358':'2022Q4','8927':'2022Q4','4132':'2020Q4','8935':'2020Q4','1806':'2020Q3','4950':'2021Q3','3191':'2019Q2'}
# A case that is not in the TWSE/TPEx rosters (e.g. an emerging-board company) may get its industry from a documented
# override; every row needs a public source. Controls are then the listed/OTC companies of that industry.
INDUSTRY_OVERRIDES={'4132':dict(industry='22',market='Emerging',name='國鼎',source_url='https://goodinfo.tw/StockInfo/BasicInfo.asp?STOCK_ID=4132')}
DIRECTORIES={'TWSE':'https://openapi.twse.com.tw/v1/opendata/t187ap03_L','TPEx':'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O'}
MOPS='https://mopsov.twse.com.tw/mops/web/ajax_t05st01'
# Endpoints verified live by the team's v3 fetcher.py (2026-12); the original draft used unverified paths.
BULK='https://mopsov.twse.com.tw/server-java/FileDownLoad'      # step=9&functionName=show_file2&fileName=tifrs-YYYYQq.zip&filePath=/ifrs/YYYY/
SINGLE='https://mopsov.twse.com.tw/server-java/FileDownLoad'    # functionName=t164sb01&step=9&co_id&year&season&report_id=C

def qnum(q):
    if not re.fullmatch(r'20\d{2}Q[1-4]',q): raise ValueError(q)
    return int(q[:4])*4+int(q[-1])-1

def qname(n): return f'{n//4}Q{n%4+1}'
def qstart(q): return date(int(q[:4]),3*(int(q[-1])-1)+1,1)
def clean(s): return ' '.join(str(s or '').split())
def parse_date(s):
    s=clean(s); a=re.fullmatch(r'(\d{2,4})[/.\-](\d{1,2})[/.\-](\d{1,2})',s)
    if a: y,m,d=map(int,a.groups())
    elif re.fullmatch(r'\d{6,8}',s): y,m,d=int(s[:-4]),int(s[-4:-2]),int(s[-2:])
    else: raise ValueError(s)
    return date(y+1911 if y<1911 else y,m,d)
def sha(b): return hashlib.sha256(b).hexdigest()
def dump(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(path)
def write_csv(path,rows,fields=None):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp')
    fields=fields or sorted({k for r in rows for k in r})
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    tmp.replace(path)
def read_csv(path):
    with open(path,encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

class Client:
    def __init__(self,root,delay):
        self.root=root; self.delay=delay;self.s=requests.Session();self.legacy=requests.Session();self.legacy.mount('https://',LegacyTLS());self.s.headers.update({'User-Agent':'FinTrust academic research/1.0','Accept':'*/*'}); self.last=0
        self.legacy.headers.update(self.s.headers)
        self.db=sqlite3.connect(root/'progress.sqlite3');self.db.execute('CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY,status TEXT,detail TEXT,updated TEXT)');self.db.commit()
    def record(self,key,status,**detail):
        self.db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)',(key,status,json.dumps(detail,ensure_ascii=False),datetime.now(TZ).isoformat()));self.db.commit();print(key,status,detail.get('count',''),detail.get('error',''),flush=True)
    def detail(self,key):
        row=self.db.execute('SELECT detail FROM jobs WHERE key=?',(key,)).fetchone();return json.loads(row[0]) if row else {}
    def status(self,key):
        row=self.db.execute('SELECT status FROM jobs WHERE key=?',(key,)).fetchone();return row[0] if row else None
    def fetch(self,url,params=None,limit=500_000_000):
        # One serial session, bounded retries; no CAPTCHA/anti-bot circumvention.
        for i in range(3):
            time.sleep(max(0,self.delay-(time.monotonic()-self.last)))
            try:
                with (self.legacy if i%2==0 else self.s).get(url,params=params,timeout=(15,90),stream=True) as r:  # alternate legacy/standard TLS per retry
                    self.last=time.monotonic()
                    if r.status_code in (403,429): raise PermissionError(f'HTTP {r.status_code}; stop and respect source restrictions')
                    r.raise_for_status(); data=bytearray()
                    for chunk in r.iter_content(65536):
                        data.extend(chunk)
                        if len(data)>limit:raise ValueError('response limit')
                    return bytes(data),r.url
            except PermissionError:raise
            except (requests.RequestException,OSError) as e:
                if i==2:raise
                time.sleep(2**(i+1))
    def archive(self,kind,b,suffix):
        p=self.root/'raw'/kind/(sha(b)+suffix);p.parent.mkdir(parents=True,exist_ok=True)
        if not p.exists():
            t=p.with_suffix('.tmp');t.write_bytes(b);t.replace(p)
        return str(p.relative_to(self.root))
    def export_log(self):
        write_csv(self.root/'download_status.csv',[dict(zip(('key','status','detail','updated'),r)) for r in self.db.execute('SELECT * FROM jobs ORDER BY key')])

def directory(c):
    out=[]
    for market,url in DIRECTORIES.items():
        b,u=c.fetch(url,limit=30_000_000);loc=c.archive('directory',b,'.json');rows=json.loads(b)
        if not isinstance(rows,list) or len(rows)<100:raise ValueError('unexpected directory '+market)
        for r in rows:
            code=clean(r.get('公司代號') or r.get('SecuritiesCompanyCode'))
            if not re.fullmatch(r'\d{4,6}',code):continue
            out.append(dict(ticker=code,name=clean(r.get('公司名稱') or r.get('CompanyName')),alias=clean(r.get('公司簡稱') or r.get('CompanyAbbreviation')),industry=clean(r.get('產業別') or r.get('產業類別') or r.get('SecuritiesIndustryCode')),market=market,tax_id=clean(r.get('營利事業統一編號') or r.get('統一編號') or r.get('UnifiedBusinessNo')),snapshot_date=date.today().isoformat(),source_url=u,archive=loc))
    write_csv(c.root/'current_directory.csv',out);return out

def make_cohort(rows,historical,only_cases=False):
    samples={}; unresolved=[]
    for case,target in CASES.items():
        cutoff=qstart(target)-timedelta(days=1)
        if historical:
            dates=sorted({parse_date(r['snapshot_date']) for r in rows if parse_date(r['snapshot_date'])<=cutoff},reverse=True)
            eligible=[r for r in rows if dates and parse_date(r['snapshot_date'])==dates[0]]
            if not dates or (cutoff-dates[0]).days>92 or {r['market'] for r in eligible}!={'TWSE','TPEx'} or not all(r.get('snapshot_complete','').lower()=='true' for r in eligible):
                eligible=[]
        else:eligible=rows
        found=next((r for r in eligible if r['ticker']==case),None)
        override=INDUSTRY_OVERRIDES.get(case) if (not found or not found.get('industry')) and eligible else None
        if override:
            found={'ticker':case,'name':override['name'],'alias':'','industry':override['industry'],'market':override['market'],'snapshot_date':'','source_url':override['source_url'],'tax_id':''}
        elif not found or not found.get('industry'):
            unresolved.append({'ticker':case,'target':target,'reason':'case absent or historical roster incomplete'})
            # Still acquire case itself, but never guess its industry or controls.
            found={'ticker':case,'name':'','alias':'','industry':'','market':'','snapshot_date':'','source_url':'','tax_id':''}; eligible=[]
        for r in [found]+([] if only_cases else [r for r in eligible if r['industry']==found['industry'] and r['ticker'] not in CASES]):
            key=(r['ticker'],target)
            samples[key]={**r,'target_quarter':target,'cutoff':cutoff.isoformat(),'y':1 if r['ticker']==case else 0,'label_status':'project_case' if r['ticker']==case else 'provisional_zero','universe_status':'case_industry_override' if r['ticker']==case and override else 'historical_snapshot' if historical and eligible else 'current_directory_proxy' if eligible else 'unresolved_case_only'}
    return list(samples.values()),unresolved

def soup_of(raw):
    """MOPS pages are UTF-8; letting BeautifulSoup guess the encoding turned one real listing (4915) into mojibake."""
    try:return BeautifulSoup(raw.decode('utf-8'),'html.parser')
    except UnicodeDecodeError:return BeautifulSoup(raw,'html.parser')

class NoRecord(ValueError):
    """'資料庫中查無需求資料': MOPS has no record for that company-year (typically before the company was public).
    Not 'no events': the window is unobserved, so the sample is excluded rather than read as quiet."""

class NotPublicIssuer(ValueError):
    """MOPS answers from its CURRENT registry: a company that stopped public issuance gets no history, for any year."""

def mops_parse(raw,code,year):
    soup=soup_of(raw); body=soup.get_text(' ',strip=True)
    if any(x in body.lower() for x in ('access denied','captcha','查詢過於頻繁','拒絕存取','系統忙碌','請稍後再試','the page cannot be accessed','page cannot be accessed')):raise PermissionError('source restriction / busy response')
    rows=[];header=False;bad=0;foreign=0
    for table in soup.find_all('table'):
        cols=None
        for tr in table.find_all('tr',recursive=False)+[tr for sec in table.find_all(['thead','tbody'],recursive=False) for tr in sec.find_all('tr',recursive=False)]:
            cells=[clean(td.get_text(' ',strip=True)) for td in tr.find_all(['td','th'],recursive=False)]
            if '主旨' in cells and ('發言日期' in cells or '日期' in cells):
                cols={v:i for i,v in enumerate(cells)};header=True;continue
            if not cols or not cells:continue
            try:
                day=parse_date(cells[cols.get('發言日期',cols.get('日期'))]); title=cells[cols['主旨']]
                if day.year!=year:foreign+=1;continue
                if not title:raise ValueError('empty title')
                ti=cols.get('發言時間',cols.get('時間'));clock=cells[ti] if ti is not None else ''
                if clock:
                    if clock.isdigit():clock=clock.zfill(6);clock=f'{clock[:2]}:{clock[2:4]}:{clock[4:]}'
                    tm=datetime.strptime(clock,'%H:%M:%S' if clock.count(':')==2 else '%H:%M').time()
                else:tm=datetime.strptime('23:59:59','%H:%M:%S').time()
                codecol=cols.get('公司代號',cols.get('公司'))
                if codecol is not None and re.fullmatch(r'\d{4,6}',cells[codecol]) and cells[codecol]!=code:raise ValueError('wrong company')
                ts=datetime.combine(day,tm,TZ).isoformat(); identity={x.get('name'):x.get('value','') for x in tr.find_all('input') if x.get('name') in ('co_id','spoke_date','spoke_time','seq_no')}
                if identity.get('co_id') and identity['co_id']!=code:raise ValueError('wrong company identity')
                rows.append(dict(ticker=code,published_at=ts,publication_precision='second' if clock else 'day',title=title,source='MOPS',text_scope='headline',row_identity=json.dumps(identity,ensure_ascii=False),raw_row=str(tr)))
            except (ValueError,IndexError,TypeError):bad+=1
    if not header:
        if '不繼續公開發行' in body:raise NotPublicIssuer(clean(body)[:80])
        if '查無需求資料' in body:raise NoRecord(clean(body)[:80])
        if any(x in body for x in ('查無資料','查無所需資料','無符合條件')):return [],'explicit_empty'
        raise ValueError('unrecognized listing: '+clean(body)[:100])  # keep the page text so the next failure explains itself
    unique={sha((r['ticker']+'|'+r['published_at']+'|'+r['title']+'|'+r['row_identity']).encode()):r for r in rows}
    paging=bool(re.search(r'下一頁|下頁|goPage\s*\(|changePage\s*\(',str(soup),re.I))
    status='partial' if bad or foreign or paging or not unique else 'parsed_unreconciled'
    return list(unique.values()),status

def disclosures(c,samples,months,max_jobs):
    needed={}
    for s in samples:
        end=qstart(s['target_quarter']); n=end.year*12+end.month-1
        for m in range(n-months,n):needed[(s['ticker'],m//12)]=None
    print('MOPS planned company-years',len(needed),flush=True); attempts=0
    for code,year in sorted(needed):
        key=f'mops:{code}:{year}'; dest=c.root/'events'/code/f'{year}.json'
        if c.status(key) in ('source_not_public_issuer','source_no_record'):continue   # permanent answer from MOPS, never retried
        if c.status(key) in ('parsed_unreconciled','explicit_empty') and dest.exists():continue
        if max_jobs and attempts>=max_jobs:break
        attempts+=1
        try:
            params={'encodeURIComponent':'1','step':'1','firstin':'1','off':'1','TYPEK':'all','co_id':code,'year':str(year-1911)}
            b,url=c.fetch(MOPS,params,limit=30_000_000);archive=c.archive('mops',b,'.html');rows,status=mops_parse(b,code,year)
            for r in rows:r.update(source_url=url,archive=archive,sha256=sha(b))
            dump(dest,rows);c.record(key,status,count=len(rows),archive=archive,url=url)
        except PermissionError as e:c.record(key,'blocked',error=str(e));break
        except NotPublicIssuer as e:c.record(key,'source_not_public_issuer',error=str(e))
        except NoRecord as e:c.record(key,'source_no_record',error=str(e))
        except Exception as e:c.record(key,'failed',error=str(e)[:300])

def zip_members(z,period):
    # Only consolidated reports. Case-insensitive exact filename, not individual statements.
    out={};pat=re.compile(r'(?:^|/)tifrs-fr\d+-m\d+-[a-z0-9]+-cr-(\d{4,6})-'+re.escape(period)+r'\.(?:html?|xml)$',re.I)
    for info in z.infolist():
        m=pat.search(info.filename.replace('\\','/'))
        if m:out.setdefault(m[1],[]).append(info)
    return out

def valid_ix(raw,code,period):
    # Context entity identifiers can be tax IDs, so archive identity validation is separate.
    # Inline XBRL (html) or a classic XBRL instance (xml, used in the early 2018-2019 trial quarters).
    return bool(re.search(rb'<(?:ix:nonfraction|ix:nonnumeric|ix:header|(?:xbrli:)?xbrl)\b',raw,re.I)) and len(raw)>1000

def raw_suffix(raw):
    return '.xml' if re.search(rb'<(?:xbrli:)?xbrl\b',raw[:5000],re.I) and not re.search(rb'<html\b',raw[:5000],re.I) else '.html'

def needed_quarters(samples,months,warmup):
    """period -> tickers whose filing could legally exist at each sample's cutoff.
    Cutoff = day before the target quarter starts; the quarter right before the target (end-1) is filed up to
    45 days after the cutoff (annual: 90 days), so it is a look-ahead and is excluded. Latest usable is end-2."""
    needed={}
    for s in samples:
        end=qnum(s['target_quarter']);start=end-(months+2)//3-warmup
        for n in range(start,end-1):
            if n>=qnum('2018Q3'):needed.setdefault(qname(n),set()).add(s['ticker'])
    return needed

def filings(c,samples,months,warmup,max_jobs,single_fallback):
    needed=needed_quarters(samples,months,warmup)
    print('XBRL planned quarters',len(needed),'company-quarters',sum(map(len,needed.values())),flush=True);attempts=0
    for period,codes in sorted(needed.items()):
        pending=[code for code in sorted(codes) if not (c.root/'filings'/code/(period+'.json')).exists()]
        if not pending:continue
        if max_jobs and attempts>=max_jobs:break
        attempts+=1;key='bulk:'+period
        try:
            params={'step':'9','functionName':'show_file2','fileName':f'tifrs-{period}.zip','filePath':f'/ifrs/{period[:4]}/'}
            previous=c.detail(key); cached=c.root/previous.get('archive','')
            if c.status(key)=='downloaded' and cached.is_file() and cached.suffix=='.zip':
                b=cached.read_bytes();url=BULK+'?'+urlencode(params);loc=previous['archive']
            else:
                b,url=c.fetch(BULK,params);loc=c.archive('xbrl_bulk',b,'.zip' if zipfile.is_zipfile(io.BytesIO(b)) else '.response')
            if not zipfile.is_zipfile(io.BytesIO(b)):raise ValueError('not a ZIP; archived response '+loc)
            count=0
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                members=zip_members(z,period)
                for code in pending:
                    if len(members.get(code,[]))!=1:continue
                    member=members[code][0]
                    if member.file_size>100_000_000:continue
                    raw=z.read(member)
                    if not valid_ix(raw,code,period):continue
                    path=c.archive('ixbrl',raw,raw_suffix(raw));dump(c.root/'filings'/code/(period+'.json'),dict(ticker=code,period=period,scope='consolidated_filename',version='unverified',filed_at=None,source_url=url,archive=path,sha256=sha(raw),bulk_archive=loc,member=member.filename,identity_status='filename_only'));count+=1
            c.record(key,'downloaded',count=count,requested=len(pending),archive=loc)
        except PermissionError as e:c.record(key,'blocked',error=str(e));break
        except Exception as e:c.record(key,'failed',error=str(e)[:300])
        if single_fallback:
            for code in pending:
                dest=c.root/'filings'/code/(period+'.json');k=f'ixbrl:{code}:{period}'
                if dest.exists():continue
                if max_jobs and attempts>=max_jobs:return
                attempts+=1
                try:
                    # General-industry consolidated candidate. Other report IDs may be needed.
                    params={'functionName':'t164sb01','step':'9','co_id':code,'year':period[:4],'season':period[-1],'report_id':'C'}
                    raw,url=c.fetch(SINGLE,params,limit=100_000_000)
                    if not valid_ix(raw,code,period):raise ValueError('not recognizable iXBRL')
                    path=c.archive('ixbrl',raw,raw_suffix(raw));dump(dest,dict(ticker=code,period=period,scope='consolidated_filename',version='unverified',filed_at=None,source_url=url,archive=path,sha256=sha(raw),identity_status='requested_filename_only'));c.record(k,'downloaded',archive=path)
                except PermissionError as e:c.record(k,'blocked',error=str(e));return
                except Exception as e:c.record(k,'failed',error=str(e)[:300])

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--out',default='fintrust_fresh');a.add_argument('--historical-roster',help='CSV with ticker,name,alias,industry,market,snapshot_date,snapshot_complete,source_url,tax_id');a.add_argument('--current-roster-proxy',action='store_true',help='explicitly accept current directory proxy, not historical population');a.add_argument('--cases-only',action='store_true');a.add_argument('--months',type=int,default=24);a.add_argument('--warmup-quarters',type=int,default=12);a.add_argument('--stage',choices=['plan','mops','xbrl','all'],default='plan');a.add_argument('--delay',type=float,default=2);a.add_argument('--max-jobs',type=int,default=0,help='0=all, limit per stage');a.add_argument('--single-fallback',action='store_true');args=a.parse_args()
    if args.delay<1 or args.months<1 or args.warmup_quarters<0 or args.max_jobs<0:a.error('invalid bounds')
    root=Path(args.out);root.mkdir(parents=True,exist_ok=True);c=Client(root,args.delay)
    try:
        if args.historical_roster:rows=read_csv(args.historical_roster)
        elif args.current_roster_proxy:rows=directory(c)
        elif args.cases_only:rows=[]
        else:a.error('supply --historical-roster or explicitly select --current-roster-proxy / --cases-only')
        samples,unresolved=make_cohort(rows,bool(args.historical_roster),args.cases_only)
        write_csv(root/'cohort.csv',samples);dump(root/'plan.json',{'samples':len(samples),'companies':len({s['ticker'] for s in samples}),'positive_cases':sum(s['y']==1 for s in samples),'unresolved':unresolved,'training_ready':False,'months':args.months,'historical_roster':bool(args.historical_roster)})
        print('PLAN',len(samples),'company-target pairs; unresolved',len(unresolved),flush=True)
        if args.stage in ('mops','all'):disclosures(c,samples,args.months,args.max_jobs)
        if args.stage in ('xbrl','all'):filings(c,samples,args.months,args.warmup_quarters,args.max_jobs,args.single_fallback)
    finally:c.export_log();c.db.close()
if __name__=='__main__':main()
