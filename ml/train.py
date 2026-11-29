import argparse, json, re
from collections import Counter
from pathlib import Path
import joblib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, ConfusionMatrixDisplay
from sklearn.model_selection import train_test_split
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'/'incidents'; MODELS=ROOT/'models'/'ml'; EVAL=ROOT/'evaluation'/'ml'
PATTERNS={
'memory':[r'out of memory',r'\boom\b',r'killed process',r'memory leak',r'memory limit',r'allocation failed'],
'cpu':[r'high cpu',r'cpu thrott',r'load average',r'cpu usage'],
'disk':[r'no space left',r'disk full',r'i/o error',r'read-only file system'],
'network':[r'connection timed out',r'connection reset',r'network unreachable',r'broken pipe'],
'database':[r'database error',r'sql exception',r'deadlock',r'connection pool',r'database connection'],
'crash':[r'segmentation fault',r'segfault',r'core dumped',r'fatal error',r'panic:',r'crashed',r'exception'],
'application_server':[r'worker.*error',r'worker.*failed',r'mod_jk',r'tomcat',r'backend.*error'],
'permission':[r'permission denied',r'forbidden',r'access denied'],
'missing_resource':[r'file does not exist',r'script not found',r'not found'],
'authentication':[r'failed password',r'authentication failure',r'invalid user',r'too many authentication failures']}
def normalize(s):
 s=s.lower(); s=re.sub(r'\b\d{1,3}(?:\.\d{1,3}){3}\b',' <ip> ',s); s=re.sub(r'\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}\b',' <timestamp> ',s); s=re.sub(r'\b\d+\b',' <num> ',s); return re.sub(r'\s+',' ',s).strip()
def label(s):
 for name,patterns in PATTERNS.items():
  if any(re.search(p,s.lower()) for p in patterns): return name
 return None
def main():
 p=argparse.ArgumentParser(); p.add_argument('--test-size',type=float,default=.2); p.add_argument('--random-state',type=int,default=42); a=p.parse_args()
 if not 0<a.test_size<1: p.error('--test-size must be in (0,1)')
 rows=[]
 for file in sorted(DATA.rglob('*')):
  if file.is_file() and file.suffix.lower() in {'.log','.txt'}:
   with file.open(encoding='utf-8',errors='ignore') as src:
    for n,line in enumerate(src,1):
     raw=line.strip()
     if len(raw)>=5: rows.append({'text':normalize(raw),'label':label(raw)})
 if not rows: raise SystemExit('No log files found under data/incidents')
 labelled=[r for r in rows if r['label']]; X=[r['text'] for r in labelled]; y=np.array([r['label'] for r in labelled]); counts=Counter(y)
 if len(counts)<2 or min(counts.values())<2: raise SystemExit('Need at least two weak-label classes with two or more samples each')
 tr,te=train_test_split(np.arange(len(y)),test_size=a.test_size,random_state=a.random_state,stratify=y)
 vec=TfidfVectorizer(ngram_range=(1,3),max_features=20000,min_df=2,sublinear_tf=True); xtr=vec.fit_transform([X[i] for i in tr]); xte=vec.transform([X[i] for i in te])
 clf=LogisticRegression(max_iter=1000,class_weight='balanced',random_state=a.random_state).fit(xtr,y[tr]); pred=clf.predict(xte); classes=sorted(set(y)|set(pred))
 report=classification_report(y[te],pred,labels=classes,output_dict=True,zero_division=0); cm=confusion_matrix(y[te],pred,labels=classes)
 MODELS.mkdir(parents=True,exist_ok=True); EVAL.mkdir(parents=True,exist_ok=True)
 dvec=TfidfVectorizer(ngram_range=(1,2),max_features=10000,min_df=2); dx=dvec.fit_transform([r['text'] for r in rows]); anomaly=IsolationForest(n_estimators=200,contamination='auto',random_state=a.random_state,n_jobs=-1).fit(dx)
 joblib.dump(clf,MODELS/'root_cause_classifier.pkl'); joblib.dump(vec,MODELS/'classifier_vectorizer.pkl'); joblib.dump(anomaly,MODELS/'anomaly_model.pkl'); joblib.dump(dvec,MODELS/'anomaly_vectorizer.pkl')
 (MODELS/'label_mappings.json').write_text(json.dumps({str(v):int(i) for i,v in enumerate(clf.classes_)},indent=2)+'\n')
 config={'python_supported':'>=3.10,<3.13','classifier':'LogisticRegression','classifier_max_iter':1000,'class_weight':'balanced','classifier_vectorizer':{'ngram_range':[1,3],'max_features':20000,'min_df':2,'sublinear_tf':True},'anomaly_model':'IsolationForest','anomaly_n_estimators':200,'anomaly_contamination':'auto','anomaly_vectorizer':{'ngram_range':[1,2],'max_features':10000,'min_df':2},'records':len(rows),'weakly_labeled_records':len(labelled),'weak_label_distribution':dict(counts),'random_state':a.random_state,'test_size':a.test_size}
 (MODELS/'model_config.json').write_text(json.dumps(config,indent=2)+'\n')
 disp=ConfusionMatrixDisplay(cm,display_labels=classes); disp.plot(xticks_rotation=45); plt.tight_layout(); plt.savefig(EVAL/'root_cause_confusion_matrix.png',dpi=160); plt.close()
 evaluation={'evaluation_type':'holdout agreement against regex weak labels','caveat':'Not independent human ground truth. The anomaly detector is unsupervised and cannot be scored without labelled anomalies.','records':len(rows),'weakly_labeled_records':len(labelled),'train_records':len(tr),'test_records':len(te),'classes':classes,'classification_report':report,'confusion_matrix':cm.tolist()}
 (EVAL/'evaluation_report.json').write_text(json.dumps(evaluation,indent=2)+'\n')
 md=['# Evaluation report','','Metrics are calculated on a stratified holdout using regex-derived weak labels, not independent human-labelled ground truth.','Isolation Forest is unsupervised; no anomaly precision/recall/F1 is reported without labelled anomalies.','','| Class | Precision | Recall | F1 | Support |','|---|---:|---:|---:|---:|']
 for c in classes:
  z=report.get(c,{}); md.append('| %s | %.4f | %.4f | %.4f | %d |'%(c,z.get('precision',0),z.get('recall',0),z.get('f1-score',0),z.get('support',0)))
 md += ['', 'Confusion matrix (rows=true; columns=predicted), labels: '+', '.join(classes), '', '```text', json.dumps(cm.tolist(),indent=2), '```']
 (EVAL/'evaluation_report.md').write_text('\n'.join(md)+'\n')
 print(json.dumps({'records':len(rows),'weakly_labeled':len(labelled),'classes':classes},indent=2))
if __name__=='__main__': main()
