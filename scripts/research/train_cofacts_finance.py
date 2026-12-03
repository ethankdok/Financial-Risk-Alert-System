"""Reproduce the Cofacts SVM experiment using the five authorized input archives.
Source: Cofacts 真的假的, CC BY-SA 4.0.
Do not publish raw messages, split IDs or model weights automatically.
"""
import argparse, hashlib, json, re, unicodedata, gc
from pathlib import Path
import pandas as pd, numpy as np, joblib, sklearn
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC
from sklearn.naive_bayes import ComplementNB
from sklearn.pipeline import Pipeline
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, average_precision_score, confusion_matrix, precision_recall_curve, roc_auc_score
FIN = re.compile(r'股票|股價|股市|投資|證券|上市櫃|上市公司|上櫃公司|台股|臺股|ETF|基金|財報|營收|獲利|股利|股息|除權息|金融市場|期貨|外匯|虛擬貨幣|加密貨幣|比特幣|內線交易|金管會|證交所|公開資訊觀測站',re.I)
LABELS={'RUMOR':1,'NOT_RUMOR':0}
LIMIT=1500

def normalize(s):
 s=unicodedata.normalize('NFKC',str(s)).lower();s=re.sub(r'https?://\S+|www\.\S+', ' ',s);return re.sub(r'\s+','',s)

def read(data_dir,name,cols):
 return pd.read_csv(data_dir/(name+'.csv.zip'),dtype=str,keep_default_na=False,usecols=cols)

def prepare(d):
 a=read(d,'articles',['id','articleType','status','text','createdAt']); audit={'raw_articles':len(a),'raw_text_articles':int((a.articleType=='TEXT').sum())};a=a[(a.status=='NORMAL')&(a.articleType=='TEXT')].copy();audit['normal_text_articles']=len(a)
 ar=read(d,'article_replies',['articleId','replyId','status','replyType']);r=read(d,'replies',['id','type','reference']);ac=read(d,'article_categories',['articleId','categoryId','status']);cats=read(d,'categories',['id','title','description'])
 ar=ar[ar.status=='NORMAL'].merge(r,left_on='replyId',right_on='id',how='left',validate='many_to_one'); del r
 ar['valid']=(ar.replyType==ar.type)&ar.type.isin(LABELS)&ar.reference.fillna('').str.strip().ne('');votes=ar.groupby('articleId').agg(valid=('valid','all'),kinds=('type','nunique'),label=('type','first'));votes=votes[votes.valid&(votes.kinds==1)];audit['unanimous_referenced_articles']=len(votes)
 df=a.merge(votes[['label']],left_on='id',right_index=True,validate='one_to_one');del a,votes
 df['norm']=df.text.map(normalize);df=df[df.norm.str.len()>=12].copy();audit['eligible_text_with_label']=len(df);df['y']=df.label.map(LABELS).astype(int)
 cat_ids=set(cats.loc[cats.title.str.contains(r'金融|股市|證券|投資|財經',regex=True),'id']);finance=set(ac.loc[(ac.status=='NORMAL')&ac.categoryId.isin(cat_ids),'articleId']);audit['finance_category_titles']=cats[cats.id.isin(cat_ids)].title.tolist();df['finance']=df.text.str.contains(FIN)|df.id.isin(finance)
 df=df[df.groupby('norm').y.transform('nunique')==1].copy();audit['after_conflicting_duplicates']=len(df)
 df['model_text']=df.norm.str.slice(0,LIMIT);df=df[df.groupby('model_text').y.transform('nunique')==1].copy();audit['after_conflicting_truncated_text']=len(df)
 parent={x:x for x in df.id}
 def root(x):
  while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
  return x
 def union(x,y):
  x,y=root(x),root(y)
  if x!=y:parent[max(x,y)]=min(x,y)
 for _,b in ar[ar.articleId.isin(parent)].groupby('replyId',sort=False):
  ids=b.articleId.tolist()
  for i in ids[1:]:union(ids[0],i)
 for _,b in df.groupby('model_text',sort=False):
  ids=b.id.tolist()
  for i in ids[1:]:union(ids[0],i)
 a2=ar[ar.articleId.isin(parent)].copy();a2['link']=a2.reference.str.extract(r'(https?://[^\s<>\]）)]+)',expand=False).fillna('').str.rstrip('.,。；，')
 a2=a2[a2.link.str.match(r'https?://[^/]+/.{8,}')]
 for _,b in a2.groupby('link',sort=False):
  ids=b.articleId.tolist()
  if len(ids)<=100:
   for i in ids[1:]:union(ids[0],i)
 df['group']=df.id.map(root);df=df.sort_values(['createdAt','id']).drop_duplicates('model_text').reset_index(drop=True);audit['unique_labeled_articles']=len(df);audit['truncated_articles']=int((df.norm.str.len()>LIMIT).sum());audit['groups']=df.group.nunique();audit['finance_articles']=int(df.finance.sum());print('AUDIT',json.dumps(audit,ensure_ascii=False),flush=True)
 return df,audit

def score(m,X):return m.decision_function(X) if hasattr(m,'decision_function') else m.predict_proba(X)[:,1]
def metrics(y,s,t):
 p=s>=t;return dict(accuracy=accuracy_score(y,p),precision=precision_score(y,p,zero_division=0),recall=recall_score(y,p,zero_division=0),f1=f1_score(y,p,zero_division=0),average_precision=average_precision_score(y,s),roc_auc=roc_auc_score(y,s),confusion_matrix=confusion_matrix(y,p,labels=[0,1]).tolist())
def train(args):
 out=args.out_dir;out.mkdir(parents=True,exist_ok=True);df,audit=prepare(args.data_dir);df['stratum']=df.y.astype(str)+'_'+df.finance.astype(str);folds=list(StratifiedGroupKFold(n_splits=5,shuffle=True,random_state=42).split(df,df.stratum,df.group));test_i,val_i=folds[0][1],folds[1][1];te=df.iloc[test_i];va=df.iloc[val_i];tr=df.drop(index=np.r_[test_i,val_i]);assert not (set(tr.group)&set(va.group) or set(tr.group)&set(te.group) or set(va.group)&set(te.group));v=va[va.finance];t=te[te.finance]
 counts={k:{str(y):int(n) for y,n in x.y.value_counts().items()} for k,x in [('train_all',tr),('train_finance',tr[tr.finance]),('validation_finance',v),('test_finance',t),('validation_all',va),('test_all',te)]};print('COUNTS',counts,flush=True)
 for x in [tr[tr.finance],v,t]:assert min(x.y.value_counts().reindex([0,1],fill_value=0))>=args.min_per_class
 manifest=pd.concat([tr.assign(split='train'),va.assign(split='validation'),te.assign(split='test')]);manifest[['id','createdAt','y','finance','group','split']].to_csv(out/'split_manifest.csv',index=False)
 report={'source':'https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw','attribution':'Cofacts 真的假的, CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)','audit':audit,'counts':counts,'configuration':{'seed':42,'folds':5,'normalization':'NFKC lower, strip URLs and whitespace, first 1500 chars','ngram_range':[2,3],'max_features':80000,'min_df':2,'sklearn':sklearn.__version__,'finance_regex':FIN.pattern},'candidates':[]};best=None
 for scope,sub in [('finance_tw',tr[tr.finance]),('all_tw',tr)]:
  print('VECTORIZING',scope,len(sub),flush=True);vec=TfidfVectorizer(analyzer='char',ngram_range=(2,3),min_df=2,max_features=80000,sublinear_tf=True,dtype=np.float32);X=vec.fit_transform(sub.model_text);V=vec.transform(v.model_text);print('MATRIX',X.shape,X.nnz,flush=True)
  for name,m in [('logistic',LogisticRegression(class_weight='balanced',max_iter=300,random_state=42,solver='liblinear')),('svm',LinearSVC(class_weight='balanced',random_state=42,dual='auto',max_iter=3000)),('complement_nb',ComplementNB(alpha=.5))]:
   m.fit(X,sub.y);s=score(m,V);p,r,th=precision_recall_curve(v.y,s);f=2*p[:-1]*r[:-1]/np.maximum(p[:-1]+r[:-1],1e-12);threshold=float(th[np.argmax(f)]);result=metrics(v.y,s,threshold);item={'scope':scope,'model':name,'threshold':threshold,'train_n':len(sub),'validation':result};report['candidates'].append(item);rank=(result['f1'],result['average_precision']);print('RESULT',json.dumps(item),flush=True)
   if best is None or rank>best[0]:
    best=(rank,item);joblib.dump({'pipeline':Pipeline([('tfidf',vec),('classifier',m)]),'threshold':threshold,'normalization':report['configuration']['normalization'],'selected':item},out/'candidate.joblib',compress=3)
   (out/'metrics_partial.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
  del X,V,vec;gc.collect()
 model=joblib.load(out/'candidate.joblib');s=score(model['pipeline'],t.model_text);report['selected']=best[1];report['test_finance']=metrics(t.y,s,best[1]['threshold']);report['test_positive_baseline_ap']=float(t.y.mean());report['file_sha256']={p.name:hashlib.file_digest(p.open('rb'),'sha256').hexdigest() for p in [args.data_dir/(name+'.csv.zip') for name in ['articles','article_replies','replies','article_categories','categories']]};report['limitations']='Crowdsourced referenced labels, keyword-based financial domain, no independent Taiwan financial-news ground truth; exact/truncated duplicates, shared replies and some shared references grouped, paraphrases may still cross splits. Scores not truth probabilities.';model['metadata']=report;joblib.dump(model,out/'candidate.joblib',compress=3);(out/'metrics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));pd.DataFrame({'id':t.id,'y':t.y,'score':s,'predicted':(s>=best[1]['threshold']).astype(int)}).to_csv(out/'test_predictions.csv',index=False);print('FINAL',json.dumps(report['test_finance']),flush=True)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--data-dir',type=Path,required=True);p.add_argument('--out-dir',type=Path,required=True);p.add_argument('--min-per-class',type=int,default=20);train(p.parse_args())
