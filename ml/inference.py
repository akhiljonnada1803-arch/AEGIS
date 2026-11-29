import argparse,json,re
from pathlib import Path
import joblib
ROOT=Path(__file__).resolve().parents[1]; MODELS=ROOT/'models'/'ml'
def normalize(s):
 s=s.lower(); s=re.sub(r'\b\d{1,3}(?:\.\d{1,3}){3}\b',' <ip> ',s); s=re.sub(r'\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}\b',' <timestamp> ',s); s=re.sub(r'\b\d+\b',' <num> ',s); return re.sub(r'\s+',' ',s).strip()
def main():
 p=argparse.ArgumentParser(); p.add_argument('log_file',type=Path); p.add_argument('--output',type=Path); a=p.parse_args()
 names=['root_cause_classifier.pkl','classifier_vectorizer.pkl','anomaly_model.pkl','anomaly_vectorizer.pkl']
 missing=[n for n in names if not (MODELS/n).exists()]
 if missing: raise SystemExit('Missing model files; run python -m ml.train')
 clf,vec,det,dvec=[joblib.load(MODELS/n) for n in names]; out=[]
 with a.log_file.open(encoding='utf-8',errors='ignore') as f:
  for n,line in enumerate(f,1):
   raw=line.strip()
   if len(raw)<5: continue
   s=normalize(raw); x=vec.transform([s]); ax=dvec.transform([s]); out.append({'line':n,'root_cause':str(clf.predict(x)[0]),'confidence':float(max(clf.predict_proba(x)[0])),'is_anomaly':bool(det.predict(ax)[0]==-1),'anomaly_score':float(det.decision_function(ax)[0]),'text':raw})
 rendered=json.dumps(out,indent=2)
 if a.output: a.output.write_text(rendered+'\n',encoding='utf-8')
 else: print(rendered)
if __name__=='__main__': main()
