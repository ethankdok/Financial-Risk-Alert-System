"""Optional new historical external news metadata via GDELT BigQuery.
Requires a billing-enabled GCP project, ADC, explicit byte limit. No full-text claims.
"""
import argparse, csv, json, re
from datetime import date,timedelta,datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from download_fresh import qstart, read_csv, dump, TZ

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',default='fintrust_fresh');p.add_argument('--project',required=True);p.add_argument('--max-gib',type=float,default=5);p.add_argument('--execute',action='store_true');p.add_argument('--aliases',required=True,help='CSV ticker,alias,reviewed (true), includes verified GDELT English names and Chinese names');a=p.parse_args()
    if a.max_gib<=0:p.error('positive budget required')
    from google.cloud import bigquery
    root=Path(a.out);cohort=read_csv(root/'cohort.csv'); aliases=read_csv(a.aliases)
    names={}
    for r in aliases:
        if r.get('reviewed','').lower()=='true' and len(r['alias'].strip())>=3:names.setdefault(r['ticker'],set()).add(r['alias'].strip().lower())
    target={r['ticker'] for r in cohort};missing=sorted(target-set(names));names={k:v for k,v in names.items() if k in target}
    if not names:raise SystemExit('No reviewed company aliases. No query sent.')
    cutoff={}
    for r in cohort:cutoff.setdefault(r['ticker'],[]).append(qstart(r['target_quarter']))
    months=int(json.loads((root/'plan.json').read_text(encoding='utf-8'))['months'])
    def start(d):
        n=d.year*12+d.month-1-months;return date(n//12,n%12+1,1)
    lo=min(start(d) for ds in cutoff.values() for d in ds);hi=max(d for ds in cutoff.values() for d in ds)
    # Match complete organization names only, not arbitrary ticker substrings.
    query='''SELECT DISTINCT DATE AS gkg_date, SourceCommonName AS domain, DocumentIdentifier AS url,
        V2Organizations AS organizations, V2Themes AS themes, V2Tone AS tone
        FROM `gdelt-bq.gdeltv2.gkg_partitioned`
        WHERE _PARTITIONTIME >= TIMESTAMP(@lo) AND _PARTITIONTIME < TIMESTAMP(@hi)
        AND DATE >= @loint AND DATE < @hiint
        AND EXISTS (SELECT 1 FROM UNNEST(SPLIT(IFNULL(V2Organizations,''),';')) org
        WHERE LOWER(TRIM(REGEXP_REPLACE(org,r',\\d+$',''))) IN UNNEST(@aliases))'''
    params=[bigquery.ScalarQueryParameter('lo','DATE',lo),bigquery.ScalarQueryParameter('hi','DATE',hi+timedelta(days=2)),bigquery.ScalarQueryParameter('loint','INT64',int(lo.strftime('%Y%m%d')+'000000')),bigquery.ScalarQueryParameter('hiint','INT64',int(hi.strftime('%Y%m%d')+'000000')),bigquery.ArrayQueryParameter('aliases','STRING',sorted({v for a in names.values() for v in a}))]
    client=bigquery.Client(project=a.project); cap=int(a.max_gib*1024**3)
    dry=client.query(query,job_config=bigquery.QueryJobConfig(dry_run=True,use_query_cache=False,query_parameters=params));size=dry.total_bytes_processed
    print('Estimated bytes:',size,'cap:',cap,'missing aliases:',len(missing),flush=True)
    if not a.execute or size>cap:
        print('Dry run only or budget exceeded. No billed query executed.');return
    job=client.query(query,job_config=bigquery.QueryJobConfig(maximum_bytes_billed=cap,query_parameters=params))
    output=root/'gdelt_news_candidates.jsonl';tmp=output.with_suffix('.tmp');count=0
    with tmp.open('w',encoding='utf-8') as f:
        for row in job.result():
            ts=datetime.strptime(str(row.gkg_date),'%Y%m%d%H%M%S').replace(tzinfo=timezone.utc); orgs={re.sub(r',\d+$','',s).strip().lower() for s in (row.organizations or '').split(';')};url=row.url or ''
            if urlsplit(url).scheme not in ('http','https'):continue
            for ticker,ns in names.items():
                if not orgs&ns or not any(start(d)<=ts.astimezone(TZ).date()<d for d in cutoff[ticker]):continue
                f.write(json.dumps(dict(ticker=ticker,first_seen_at=ts.isoformat(),published_at=None,source='GDELT GKG',source_url=url,domain=row.domain,organizations=row.organizations,themes=row.themes,tone=row.tone,title=None,text=None,entity_status='candidate_exact_org',coverage='not_complete'),ensure_ascii=False)+'\n');count+=1
    tmp.replace(output);dump(root/'gdelt_status.json',dict(rows=count,missing_aliases=missing,bytes_billed=job.total_bytes_billed,scope='metadata_only',training_ready=False));print('Rows:',count)
if __name__=='__main__':main()
